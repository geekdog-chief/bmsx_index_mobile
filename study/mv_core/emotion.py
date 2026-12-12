"""研究级情绪重算：聚合口径沿用产品端（update_index_llm L243-294 同口径），仅窗口不同。

产品口径：剔除 ai_marketing → 平台内 fear/greed 均值 → 四平台等权 → /3*100。
研究差异：严格 15 自然日窗 + 观察日时刻截断；任一平台当日无有效评分帖 → 整日记缺失（不填 0）。
"""
from .windows import in_window
from .loaders import PLATFORMS

SCALE_MAX = 3


def _clean_score(v):
    """合法评分→float；None/NaN/±Inf/非法字符串→None（按缺失处理，不填0）。"""
    import math
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        f = float(v)
        return f if math.isfinite(f) else None
    if isinstance(v, str):
        try:
            f = float(v)
        except ValueError:
            return None
        return f if math.isfinite(f) else None
    return None


def _is_valid_score(e):
    return isinstance(e, dict) and "fear" in e and "greed" in e


def aggregate_window(posts, obs_date, store):
    """posts=[(platform, post)] → {"fear":v,"greed":v,"composite":v,"nScored":n} 或 None(缺失)。

    只统计窗口内、有 STORE 评分、非营销帖的帖子。平台均值缺失即整体缺失。
    """
    per = {p: {"fear": [], "greed": []} for p in PLATFORMS}
    n_scored = 0
    for plat, post in posts:
        if plat not in per:
            continue
        e = store.get(str(post.get("id")))
        if not _is_valid_score(e) or e.get("ai_marketing"):
            continue
        if not in_window(str(post.get("publishTime", "")), obs_date):
            continue
        f, g = _clean_score(e["fear"]), _clean_score(e["greed"])
        if f is None or g is None:
            continue                          # 非法评分按缺失跳过，单条不崩溃
        per[plat]["fear"].append(f)
        per[plat]["greed"].append(g)
        n_scored += 1
    f_means, g_means = [], []
    for p in PLATFORMS:
        if not per[p]["fear"]:
            return None  # 平台样本不足 → 缺失，严禁填充
        f_means.append(sum(per[p]["fear"]) / len(per[p]["fear"]))
        g_means.append(sum(per[p]["greed"]) / len(per[p]["greed"]))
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
