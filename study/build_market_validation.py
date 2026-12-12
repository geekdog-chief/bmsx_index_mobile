"""市场验证研究数据编排器（规范 §5/§9 + 审查整改 1/2/3/4/6/8/9/10）。

架构：每日运行只计算"当日"研究情绪（严格15自然日窗、无兜底），按市场观察日
upsert 进 data/research_emotion_history.json；历史已确认记录冻结，绝不重算。
market_validation.js 从冻结历史 + 行情生成，含收益/事件/统计/板块。
只读 cache/STORE/CSV/日历；失败不触碰原指数任何文件。
"""
import argparse
import datetime as dt
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "study"))

from mv_core import loaders, emotion as em, returns as rt, stats as st  # noqa: E402
from mv_core.emit import build_payload, atomic_write                     # noqa: E402
from mv_core import history_store as hs                                  # noqa: E402
import trading_calendar as cal                                           # noqa: E402

RESEARCH_START = "2026-11-25"
HISTORY_PATH_REL = "data/research_emotion_history.json"


def _collect_platform_posts(cache):
    pool = defaultdict(list)
    for _key, plat, post in loaders.iter_posts(cache):
        if plat:
            pool[plat].append(post)
    return pool


def _research_sector_posts(cache):
    """八板块细映射：post.sourceCode → SECTORS 细分板块 → 研究板块（整改 6）。"""
    code2sec = loaders.load_catalog_code_map()
    out = {name: [] for name in loaders.FORMAL_SECTOR_NAMES}
    for _key, plat, post in loaders.iter_posts(cache):
        sec = code2sec.get(str(post.get("sourceCode", "")))
        if not sec:
            continue
        for name, cfg in loaders.RESEARCH_SECTORS.items():
            if sec in cfg["catalog_sectors"]:
                out[name].append((plat, post))
    return out


def _compute_day(obs_date, pool, store):
    flat = [(p, x) for p, lst in pool.items() for x in lst]
    return em.aggregate_window(flat, obs_date, store)


def _finite(x):
    return x is not None and math.isfinite(x)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(REPO))
    args = ap.parse_args(argv)
    root = Path(args.repo)
    cache = loaders.load_cache(root / "data" / "forum_cache.json")
    store = loaders.load_store(root / "data" / "llm_scores_ollama.json")
    prices = loaders.load_prices(root / "study" / "price")
    hist_path = root / HISTORY_PATH_REL
    target = root / "market_validation.js"

    today = dt.date.today()
    today_s = today.isoformat()
    market_date = cal.latest_trading_day(today_s).isoformat()  # 市场观察日
    if market_date < RESEARCH_START:
        raise RuntimeError(f"市场观察日 {market_date} 早于研究起点")

    # 1) 当日研究情绪严格计算 → 历史 upsert（已确认日期冻结，整改 2）
    pool = _collect_platform_posts(cache)
    sec_pool = _research_sector_posts(cache)
    new_records = {}
    agg = _compute_day(market_date, pool, store)
    sec_aggs = {}
    for name, posts in sec_pool.items():
        plat_posts = defaultdict(list)
        for plat, p in posts:
            plat_posts[plat].append(p)
        sec_aggs[name] = em.build_emotion_series([market_date], dict(plat_posts), store)[0]
    new_records[market_date] = {
        "date": market_date,
        "fear": agg["fear"] if agg else None,
        "greed": agg["greed"] if agg else None,
        "composite": agg["composite"] if agg else None,
        "nScored": agg["nScored"] if agg else 0,
        "missing": agg is None,
        "sectors": {n: {k: s[k] for k in ("fear", "greed", "composite", "nScored", "missing")}
                    for n, s in sec_aggs.items()},
        "confirmedAt": dt.datetime.now().isoformat(timespec="seconds"),
    }
    hist, added, frozen, updated = hs.upsert_records(hist_path, new_records)
    records = hist["records"]

    # 2) 行情：标准化基准=研究区间首个有效价格（整改 10）；marketDate 取真实可用日（整改 8）
    market_series, forward_rows = {}, []
    price_dates = {}
    for key, rows in prices.items():
        meta = loaders.ETF_MAP[key]
        price_dates[key] = {r[0] for r in rows}
        # 研究区间首个有效价格
        base = next((r for r in rows if r[0] >= RESEARCH_START and _finite(r[2])), None)
        base_price = base[2] if base else None
        norm = [{"date": d, "close": c, "norm": (round(c / base_price * 100, 3) if _finite(c) and base_price else None)}
                for d, _o, c in rows if _finite(c)]
        market_series[key] = {**meta, "normBaseDate": base[0] if base else None,
                              "normBasePrice": base_price, "data": norm[-2600:]}
        if key == "hs300" or meta["group"] in ("core", "cold"):
            for d in sorted(records):
                m = rt.forward_metrics(rows, d)
                if m:
                    forward_rows.append({"etf": key, "date": d, **m})

    # 3) 冻结历史 → 对齐序列（仅历史内日期，不再依赖当前 cache 重建，整改 2）
    dates = sorted(d for d in records if d >= RESEARCH_START)
    emotion_series = [records[d] for d in dates]
    fear_vals = [e["fear"] for e in emotion_series]
    greed_vals = [e["greed"] for e in emotion_series]
    comp_vals = [e["composite"] for e in emotion_series]

    # marketDate/matched 按真实数据可用性（整改 8/9）
    hs_dates = price_dates.get("hs300", set())
    matched = [d for d in dates if not records[d]["missing"] and d in hs_dates]
    market_date_avail = matched[-1] if matched else None

    # 4) 事件 + 三项检验（整改 3：门槛 10 次有效独立事件）
    fear_events = st.extreme_events(dates, fear_vals, "high")
    greed_events = st.extreme_events(dates, greed_vals, "high")
    fear_valid = st.spacing_filter(fear_events, dates)
    greed_valid = st.spacing_filter(greed_events, dates)
    events_out = {
        "fear": {"rawCount": len(fear_events), "validCount": len(fear_valid),
                 "raw": fear_events, "valid": fear_valid},
        "greed": {"rawCount": len(greed_events), "validCount": len(greed_valid),
                  "raw": greed_events, "valid": greed_valid},
    }

    r20 = {r["date"]: r["r20"] for r in forward_rows if r["etf"] == "hs300" and r["r20"] is not None}
    hs_rows = prices.get("hs300", [])
    next_ret = {}
    for i in range(len(hs_rows) - 1):   # 整改 4：次日收益 = T+1收/T+1开 - 1
        o, c = hs_rows[i + 1][1], hs_rows[i + 1][2]
        if _finite(o) and _finite(c) and o != 0:
            next_ret[hs_rows[i][0]] = round(c / o - 1.0, 6)

    fear_set = {e["date"] for e in fear_valid}
    sample = [r20[d] for d in fear_set if d in r20]
    rest = [v for d, v in r20.items() if d not in fear_set]
    t1 = st.welch_t(sample, rest)
    t1_boot = st.block_bootstrap_p(dates, [r20.get(d) for d in dates], fear_set, "greater")
    t1v = st.verdict_with_gate(t1.get("p"), len(sample))

    greed_set = {e["date"] for e in greed_valid}
    sample_g = [r20[d] for d in greed_set if d in r20]
    rest_g = [v for d, v in r20.items() if d not in greed_set]
    t2 = st.welch_t(sample_g, rest_g)
    t2_boot = st.block_bootstrap_p(dates, [r20.get(d) for d in dates], greed_set, "less")
    t2v = st.verdict_with_gate(t2.get("p"), len(sample_g))

    xs, ys = [], []
    for e in emotion_series:
        v = next_ret.get(e["date"])
        if e["composite"] is not None and v is not None:
            xs.append(e["composite"]); ys.append(v)
    t3 = st.spearman(xs, ys)
    t3v = st.verdict_with_gate(t3.get("p"), len(xs))   # 样本以配对数计门槛

    passes = sum(1 for v in (t1v, t2v, t3v) if v == "pass")
    all_gated = all(v != "insufficient" for v in (t1v, t2v, t3v))
    statistics_out = {
        "bonferroniAlpha": st.BONFERRONI_ALPHA, "observationDays": st.OBSERVATION_DAYS,
        "minEvents": st.MIN_EVENTS, "eventSpacing": st.EVENT_SPACING, "blockLength": st.BLOCK_LEN,
        "test1_fear_contrarian": {**t1, "nEvents": len(sample), "bootstrapP": t1_boot, "verdict": t1v},
        "test2_greed_reversal": {**t2, "nEvents": len(sample_g), "bootstrapP": t2_boot, "verdict": t2v},
        "test3_composite_nextday_spearman": {**t3, "nPairs": len(xs), "verdict": t3v},
        "overallVerdict": {
            "passes": passes, "needed": 2, "gateComplete": all_gated,
            "conclusion": ("effective" if (all_gated and passes >= 2) else
                           "not_effective" if all_gated else "observing"),
        },
    }

    sectors_out = {}
    for name in loaders.FORMAL_SECTOR_NAMES:
        series = [records[d]["sectors"].get(name, {"missing": True, "fear": None, "greed": None,
                                                   "composite": None, "nScored": 0}) | {"date": d}
                  for d in dates]
        svals = [s["composite"] for s in series]
        sev = st.extreme_events(dates, svals, "high")
        sectors_out[name] = {"series": series, "etfs": loaders.RESEARCH_SECTORS[name]["etfs"],
                             "events": {"rawCount": len(sev), "validCount": len(st.spacing_filter(sev, dates))}}

    diagnostics = {
        "cacheSources": len(cache), "storeEntries": len(store),
        "pricesLoaded": sorted(prices.keys()),
        "pricesMissing": sorted(set(loaders.ETF_MAP) - set(prices)),
        "historyRecords": len(records), "historyAdded": added, "historyFrozen": frozen, "historyUpdated": updated,
        "sectorMapping": "RESEARCH_SECTORS 细映射（sector_catalog 细分板块逐一对应）",
        "constituentWeights": "unavailable",
        "emotionMissingDays": sum(1 for e in emotion_series if e["missing"]),
        "researchStart": RESEARCH_START, "build": "study/build_market_validation.py",
    }

    payload = build_payload(
        generated_at=dt.datetime.now().isoformat(timespec="seconds"),
        market_date=market_date_avail or market_date,
        coverage={
            "emotionStart": dates[0], "emotionEnd": dates[-1],
            "priceStart": min((r[0][0] for r in prices.values()), default=None),
            "priceEnd": max((r[-1][0] for r in prices.values()), default=None),
            "matchedTradingDays": len(matched),
            "missingEmotionDays": sum(1 for e in emotion_series if e["missing"]),
            "missingPriceDays": len(dates) - sum(1 for d in dates if d in hs_dates),
        },
        emotion_series=emotion_series, market_series=market_series,
        forward_returns=forward_rows, events=events_out,
        statistics=statistics_out, sectors=sectors_out, diagnostics=diagnostics,
    )
    # NaN/Infinity 最终防线：序列化前校验（整改 7）
    def _check(o):
        if isinstance(o, float) and not math.isfinite(o):
            raise ValueError("non-finite value in payload")
        if isinstance(o, dict):
            for v in o.values(): _check(v)
        elif isinstance(o, list):
            for v in o: _check(v)
    _check(payload)
    atomic_write(payload, target)
    print(f"[market_validation] OK marketDate={market_date_avail or market_date} "
          f"history={len(records)} added={len(added)} matched={len(matched)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
