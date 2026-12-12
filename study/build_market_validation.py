"""市场验证研究数据编排器（规范 §5/§9）。

用法：python study/build_market_validation.py [--repo ROOT]
只读 data/forum_cache.json、data/llm_scores_ollama.json、study/price/*.csv、trading_calendar.py，
生成 market_validation.js。失败时打印错误并以非零码退出，不触碰原指数任何文件。
"""
import argparse
import datetime as dt
import json
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "study"))

from mv_core import loaders, emotion as em, returns as rt, stats as st  # noqa: E402
from mv_core.emit import build_payload, atomic_write                     # noqa: E402
import trading_calendar as cal                                           # noqa: E402

RESEARCH_START = "2026-11-25"


def _collect_platform_posts(cache):
    pool = defaultdict(list)
    for _key, plat, post in loaders.iter_posts(cache):
        if plat:
            pool[plat].append(post)
    return pool


def _sector_posts(cache):
    """post.sourceCode → 宽板块近似（C8：diagnostics 标注 approximation）。"""
    from sector_catalog import SECTORS  # 冻结模块，只读
    code2sector = {}
    for _key, sec in SECTORS.items():
        for code, _name in sec["sourceStocks"]:
            code2sector[str(code)] = str(sec["name"])
    out = defaultdict(list)
    for _key, plat, post in loaders.iter_posts(cache):
        sec = code2sector.get(str(post.get("sourceCode", "")))
        if sec:
            out[sec].append((plat, post))
    return out, "ok"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(REPO))
    args = ap.parse_args(argv)
    root = Path(args.repo)
    cache_path = root / "data" / "forum_cache.json"
    store_path = root / "data" / "llm_scores_ollama.json"
    price_dir = root / "study" / "price"
    target = root / "market_validation.js"

    cache = loaders.load_cache(cache_path)
    store = loaders.load_store(store_path)
    prices = loaders.load_prices(price_dir)

    # 交易日索引（规范 4.1：按真实交易日对齐）
    today = dt.date.today()
    start = dt.date.fromisoformat(RESEARCH_START)
    obs_days = []
    d = start
    while d <= today:
        ds = d.isoformat()
        if cal.is_trading_day(ds):
            obs_days.append(ds)
        d += dt.timedelta(days=1)
    if not obs_days:
        obs_days = [cal.latest_trading_day(today.isoformat())]
    market_date = obs_days[-1]

    # 1) 研究级情绪严格重算（含板块近似）
    pool = _collect_platform_posts(cache)
    emotion_series = em.build_emotion_series(obs_days, pool, store)
    sec_posts, sec_status = _sector_posts(cache)
    sectors = {}
    for sec_name, cfg in loaders.SECTOR_ETF_MAP.items():
        posts = sec_posts.get(sec_name, [])
        plat_posts = defaultdict(list)
        for plat, p in posts:
            plat_posts[plat].append(p)
        s = em.build_emotion_series(obs_days, dict(plat_posts), store)
        sectors[sec_name] = {
            "series": s,
            "etfs": cfg["etfs"],
            "researchSectors": cfg["research_sectors"],
            "approximation": "parent-catalog-sector",
        }

    # 2) 行情：标准化序列（规范 5.4）+ 前向收益（规范 5.3/4.3）
    market_series = {}
    forward_rows = []
    for key, rows in prices.items():
        meta = loaders.ETF_MAP[key]
        first = rows[0][2] if rows else None
        norm = [{"date": d, "close": c, "norm": (round(c / first * 100, 3) if first else None)}
                for d, _o, c in rows]
        market_series[key] = {**meta, "firstValidPrice": first,
                              "data": norm[-2600:],  # 全部历史压缩于共享日历
                              "normBaseDate": rows[0][0] if rows else None}
        if key in ("hs300",) or meta["group"] in ("core", "cold"):
            for d in obs_days:
                m = rt.forward_metrics(rows, d)
                if m:
                    forward_rows.append({"etf": key, "date": d, **m})

    # 3) 事件 + 三项正式检验（规范 §6）
    dates = [e["date"] for e in emotion_series]
    fear_vals = [e["fear"] for e in emotion_series]
    greed_vals = [e["greed"] for e in emotion_series]
    comp_vals = [e["composite"] for e in emotion_series]

    fear_events = st.extreme_events(dates, fear_vals, "high")
    greed_events = st.extreme_events(dates, greed_vals, "high")
    fear_valid = st.spacing_filter(fear_events, dates)
    greed_valid = st.spacing_filter(greed_events, dates)

    events_out = {
        "fear": {**{ "rawCount": len(fear_events), "validCount": len(fear_valid)},
                 "raw": fear_events, "valid": fear_valid},
        "greed": {**{ "rawCount": len(greed_events), "validCount": len(greed_valid)},
                  "raw": greed_events, "valid": greed_valid},
    }

    hs_rows = prices.get("hs300", [])
    r20 = {r["date"]: r["r20"] for r in forward_rows if r["etf"] == "hs300" and r["r20"] is not None}
    next_ret = {}
    for i, r in enumerate(hs_rows[:-1]):
        if hs_rows[i + 1][1]:
            next_ret[r[0]] = round(r[2] / hs_rows[i + 1][1] - 1.0, 6)

    ev_ret = {e["date"]: r20.get(e["date"]) for e in fear_valid}
    sample = [v for v in ev_ret.values() if v is not None]
    rest = [v for d_, v in r20.items() if d_ not in {e["date"] for e in fear_valid}]
    t1 = st.welch_t(sample, rest)
    t1_boot = st.block_bootstrap_p(sample, rest, "greater") if len(sample) >= st.MIN_EVENTS else None

    ev_ret_g = {e["date"]: r20.get(e["date"]) for e in greed_valid}
    sample_g = [v for v in ev_ret_g.values() if v is not None]
    rest_g = [v for d_, v in r20.items() if d_ not in {e["date"] for e in greed_valid}]
    t2 = st.welch_t(sample_g, rest_g)
    t2_boot = st.block_bootstrap_p(sample_g, rest_g, "less") if len(sample_g) >= st.MIN_EVENTS else None

    xs, ys = [], []
    for e in emotion_series:
        v = next_ret.get(e["date"])
        if e["composite"] is not None and v is not None:
            xs.append(e["composite"])
            ys.append(v)
    t3 = st.spearman(xs, ys)

    def _verdict(p):
        if p is None:
            return "insufficient"
        return "pass" if p < st.BONFERRONI_ALPHA else "fail"

    statistics_out = {
        "bonferroniAlpha": st.BONFERRONI_ALPHA,
        "observationDays": st.OBSERVATION_DAYS,
        "minEvents": st.MIN_EVENTS,
        "eventSpacing": st.EVENT_SPACING,
        "blockLength": st.BLOCK_LEN,
        "test1_fear_contrarian": {**t1, "nEvents": len(sample), "bootstrapP": t1_boot,
                                  "verdict": _verdict(t1.get("p"))},
        "test2_greed_reversal": {**t2, "nEvents": len(sample_g), "bootstrapP": t2_boot,
                                 "verdict": _verdict(t2.get("p"))},
        "test3_composite_nextday_spearman": {**t3, "verdict": _verdict(t3.get("p"))},
    }
    passes = sum(1 for t in (t1.get("p"), t2.get("p"), t3.get("p")) if t is not None and t < st.BONFERRONI_ALPHA)
    statistics_out["overallVerdict"] = {
        "passes": passes,
        "needed": 2,
        "conclusion": ("effective" if passes >= 2 else
                       "observing" if len(dates) < st.OBSERVATION_DAYS + 1 else "not_effective"),
    }

    # 4) 覆盖与诊断（规范 7.2/7.3）
    matched = sum(1 for e in emotion_series if not e["missing"])
    diagnostics = {
        "cacheSources": len(cache),
        "storeEntries": len(store),
        "pricesLoaded": sorted(prices.keys()),
        "pricesMissing": sorted(set(loaders.ETF_MAP) - set(prices)),
        "sectorMappingStatus": sec_status,
        "sectorMappingApproximation": "C8: 细分板块（芯片/通信/…）无帖子级映射定义，暂用宽板块近似",
        "constituentWeights": "unavailable",
        "emotionMissingDays": sum(1 for e in emotion_series if e["missing"]),
        "researchStart": RESEARCH_START,
        "build": "study/build_market_validation.py",
    }

    payload = build_payload(
        generated_at=dt.datetime.now().isoformat(timespec="seconds"),
        market_date=market_date,
        coverage={
            "emotionStart": dates[0], "emotionEnd": dates[-1],
            "priceStart": min((r[0][0] for r in prices.values()), default=None),
            "priceEnd": max((r[-1][0] for r in prices.values()), default=None),
            "matchedTradingDays": matched,
            "missingEmotionDays": sum(1 for e in emotion_series if e["missing"]),
            "missingPriceDays": len(dates) - sum(1 for d in dates if hs_rows and d in {r[0] for r in hs_rows}),
        },
        emotion_series=emotion_series,
        market_series=market_series,
        forward_returns=forward_rows,
        events=events_out,
        statistics=statistics_out,
        sectors=sectors,
        diagnostics=diagnostics,
    )
    atomic_write(payload, target)
    print(f"[market_validation] OK marketDate={market_date} days={len(dates)} "
          f"matched={matched} missing={diagnostics['emotionMissingDays']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
