"""研究级情绪重算：聚合口径沿用产品端（update_index_llm L243-294 同口径），仅窗口不同。

产品口径：剔除 ai_marketing → 平台内 fear/greed 均值 → 四平台等权 → /3*100。
研究差异：严格 15 自然日窗 + 观察日时刻截断；任一平台当日无有效评分帖 → 整日记缺失（不填 0）。
"""
from .windows import in_window
from .loaders import PLATFORMS

SCALE_MAX = 3


def _clean_score(v):
    """严格评分校验（P1）：fear/greed 协议为 0~3 整数。
    拒绝 None/NaN/±Inf/负数/>3/非整数/布尔/非法字符串 → None（按缺失处理）。
    不自动截断或修正。"""
    import math
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int):
        return float(v) if 0 <= v <= 3 else None
    if isinstance(v, float):
        if not math.isfinite(v) or v < 0 or v > 3 or not v.is_integer():
            return None
        return v
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        try:
            f = float(s)
        except ValueError:
            return None
        return _clean_score(f)
    return None


def _is_valid_score(e):
    return isinstance(e, dict) and "fear" in e and "greed" in e


def aggregate_window(posts, obs_date, store, diag=None, coverage=None):
    """posts=[(platform, post)] → {"fear":v,"greed":v,"composite":v,"nScored":n} 或 None(缺失)。

    只统计窗口内、有 STORE 评分、非营销帖的帖子。两道完整性防线：
    1) 覆盖证明（P0-1）：每平台在窗口内覆盖的不同自然日必须 ≥15 天，
       否则无法证明 15 天窗口完整 → 整日记缺失，绝不按日期范围认定完整；
    2) 平台均值缺失即整体缺失。非法评分按缺失跳过并计数，不填 0 不截断。
    """
    from .windows import WINDOW_DAYS
    per = {p: {"fear": [], "greed": [], "days": set()} for p in PLATFORMS}
    # P0-2：覆盖判定来自采集台账（传 coverage 时）；否则回退按帖子日（兼容旧调用）
    cov_days = None
    if coverage is not None:
        from .research_store import covered_days
        cov_days = {p: set(covered_days(coverage, p, obs_date)) for p in PLATFORMS}
    n_scored = 0
    n_invalid = 0
    for plat, post in posts:
        if plat not in per:
            continue
        pt = str(post.get("publishTime", ""))
        if not in_window(pt, obs_date):
            continue
        per[plat]["days"].add(pt[:10])          # 覆盖证明：先记日，不等评分
        e = store.get(str(post.get("id")))
        if not _is_valid_score(e) or e.get("ai_marketing"):
            continue
        f, g = _clean_score(e["fear"]), _clean_score(e["greed"])
        if f is None or g is None:
            n_invalid += 1                      # 非法评分：None/NaN/Inf/越界/非整数
            continue
        per[plat]["fear"].append(f)
        per[plat]["greed"].append(g)
        n_scored += 1
    if diag is not None:
        diag["invalidScores"] = diag.get("invalidScores", 0) + n_invalid
        diag["coverageDays"] = ({p: len(cov_days[p]) for p in PLATFORMS}
                                if cov_days is not None
                                else {p: len(per[p]["days"]) for p in PLATFORMS})
    for p in PLATFORMS:
        if cov_days is not None:
            if len(cov_days[p]) < WINDOW_DAYS:   # 台账口径：ok 日不足 15 → 缺失
                return None
        elif len(per[p]["days"]) < WINDOW_DAYS:  # 回退口径
            return None
        if not per[p]["fear"]:
            return None
    f_means = [sum(per[p]["fear"]) / len(per[p]["fear"]) for p in PLATFORMS]
    g_means = [sum(per[p]["greed"]) / len(per[p]["greed"]) for p in PLATFORMS]
    fear = sum(f_means) / len(f_means) / SCALE_MAX * 100
    greed = sum(g_means) / len(g_means) / SCALE_MAX * 100
    return {"fear": round(fear, 2), "greed": round(greed, 2),
            "composite": round(greed - fear, 2), "nScored": n_scored}


def build_emotion_series(trading_days, platform_posts, store):
    """trading_days=[YYYY-MM-DD] → [{date, fear, greed, composite, nScored, missing}]。

    platform_posts: {platform: [post,...]} 全量池（窗口过滤在此发生）。
    """
    series = []
    for d in trading_days:
        pool = [(p, x) for p, lst in platform_posts.items() for x in lst]
        agg = aggregate_window(pool, d, store)
        if agg is None:
            series.append({"date": d, "fear": None, "greed": None,
                           "composite": None, "nScored": 0, "missing": True})
        else:
            series.append({"date": d, **agg, "missing": False})
    return series
