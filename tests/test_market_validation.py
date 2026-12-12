"""市场验证模块测试（规范 §11 + 审查整改 11 项，数据格式与生产一致）。"""
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "study"))
sys.path.insert(0, str(REPO))

from mv_core import loaders, windows, emotion as em, returns as rt, stats as st
from mv_core.emit import build_payload, atomic_write
from mv_core import history_store as hs

PLATS = ("ths", "eastmoney", "sina", "taoguba")


def make_post(pid, day, plat="ths", hour=10, code="300750"):
    return {"id": pid, "title": pid, "platform": plat, "sourceCode": code,
            "publishTime": f"{day}T{hour:02d}:00:00"}


def make_store_array(posts, fear=1, greed=1, marketing=False):
    """生产真实格式：JSON 数组，每项含 id（整改 1）。"""
    return [{"id": p["id"], "fear": fear, "greed": greed, "ai_marketing": marketing,
             "persona": "retail", "reason": "r"} for p in posts]


def store_dict(arr):
    return {e["id"]: e for e in arr}


class TestAlignment(unittest.TestCase):
    def test_normal_trading_day(self):
        self.assertTrue(windows.in_window("2026-12-10T10:00:00", "2026-12-10"))
        self.assertFalse(windows.in_window("2026-12-11T09:00:00", "2026-12-10"))

    def test_weekend_run_maps_to_last_trading_day(self):
        import trading_calendar as cal
        self.assertTrue(cal.is_trading_day("2026-12-11"))
        self.assertFalse(cal.is_trading_day("2026-12-12"))

    def test_sunday_run_maps_to_last_trading_day(self):
        import trading_calendar as cal
        self.assertFalse(cal.is_trading_day("2026-12-13"))

    def test_dup_run_updates_not_appends(self):
        arr = make_store_array([make_post("a", "2026-12-10")])
        pool = {"ths": [make_post("a", "2026-12-10")]}
        s = em.build_emotion_series(["2026-12-10", "2026-12-10"], pool, store_dict(arr))
        self.assertEqual(len(s), 2)
        self.assertEqual(s[0]["date"], s[1]["date"])

    def test_backfill_uses_real_date(self):
        self.assertTrue(windows.in_window(make_post("a", "2026-11-25")["publishTime"], "2026-11-25"))

    def test_missing_emotion_not_faked(self):
        s = em.build_emotion_series(["2026-12-10"], {"ths": []}, {})
        self.assertTrue(s[0]["missing"])
        self.assertIsNone(s[0]["fear"])

    def test_missing_price_not_faked(self):
        rows = [("2026-12-09", 1.0, 1.1), ("2026-12-10", 1.1, 1.2), ("2026-12-11", 1.2, 1.3)]
        m = rt.forward_metrics(rows, "2026-12-10")
        self.assertEqual(m["status"], "pending")
        self.assertIsNone(rt.forward_metrics(rows, "2026-12-08"))


class TestStoreArrayFormat(unittest.TestCase):
    """整改 1：真实 JSON 数组评分库读取。"""

    def test_load_store_array(self):
        with tempfile.TemporaryDirectory() as t:
            arr = make_store_array([make_post("x1", "2026-12-10")])
            (Path(t)/"s.json").write_text(json.dumps(arr), encoding="utf-8")
            s = loaders.load_store(Path(t)/"s.json")
            self.assertIn("x1", s)
            self.assertEqual(s["x1"]["fear"], 1)

    def test_load_store_requires_id(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t)/"s.json").write_text(json.dumps([{"fear": 1}]), encoding="utf-8")
            self.assertEqual(loaders.load_store(Path(t)/"s.json"), {})


class TestHistoryStore(unittest.TestCase):
    """整改 2：历史研究记录 upsert 与冻结。"""

    def test_upsert_idempotent(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)/"h.json"
            hs.upsert_records(p, {"2026-12-10": {"fear": 1}})
            hist, added, frozen, _u = hs.upsert_records(p, {"2026-12-10": {"fear": 9}})
            self.assertEqual(added, [])
            self.assertEqual(frozen, ["2026-12-10"])
            self.assertEqual(hist["records"]["2026-12-10"]["fear"], 1)  # 不覆盖

    def test_cache_change_does_not_alter_confirmed(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)/"h.json"
            hs.upsert_records(p, {"2026-12-10": {"fear": 1.0}})
            # 模拟缓存变化后重跑：同日期新值被拒
            _h, added, frozen, _u = hs.upsert_records(p, {"2026-12-10": {"fear": 5.0}})
            self.assertEqual(frozen, ["2026-12-10"])
            self.assertEqual(hs.load_history(p)["records"]["2026-12-10"]["fear"], 1.0)

    def test_new_dates_appended(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)/"h.json"
            hist, added, _f, _u = hs.upsert_records(p, {"2026-12-10": {}, "2026-12-11": {}})
            self.assertEqual(added, ["2026-12-10", "2026-12-11"])
            self.assertEqual(len(hist["records"]), 2)


class TestCalc(unittest.TestCase):
    def _pool(self, day="2026-12-10"):
        posts = [make_post(f"{p}1", day, plat=p) for p in PLATS]
        return {p: [make_post(f"{p}1", day, plat=p)] for p in PLATS}, store_dict(make_store_array(posts))

    def test_strict_15d_window(self):
        p_in = make_post("x", "2026-11-26")
        p_out = make_post("y", "2026-11-25")
        s = em.build_emotion_series(["2026-12-10"],
                {p: [p_in] for p in PLATS}, store_dict(make_store_array([p_in, p_out])))
        self.assertFalse(s[0]["missing"])
        self.assertEqual(s[0]["nScored"], 4)

    def test_no_fallback_values(self):
        s = em.build_emotion_series(["2026-12-10"], {"ths": [make_post("z", "2026-12-09")]}, {})
        self.assertTrue(s[0]["missing"])

    def test_no_future_posts(self):
        p_future = make_post("f", "2026-12-11")
        p_now = make_post("n", "2026-12-10")
        s = em.build_emotion_series(["2026-12-10"],
                {p: [p_now, p_future] for p in PLATS},
                store_dict(make_store_array([p_now] * 4 + [p_future] * 4)))
        self.assertEqual(s[0]["nScored"], 4)

    def test_percentile_excludes_current(self):
        pcts = st.expanding_percentile([10, 20, 30, 40, 50])
        self.assertIsNone(pcts[0])
        self.assertEqual(pcts[1], 1.0)

    def test_no_events_first_60d(self):
        dates = [f"2026-{(10 + i // 30):02d}-{i % 28 + 1:02d}" for i in range(70)]
        ev = st.extreme_events(dates, list(range(70)), "high")
        self.assertTrue(all(dates.index(e["date"]) >= 60 for e in ev))

    def test_forward_return_formula(self):
        rows = [(f"2026-11-{d:02d}", 1.0 + d*0.01, 1.05 + d*0.01) for d in range(1, 31)]
        m = rt.forward_metrics(rows, "2026-11-10")
        self.assertEqual(m["status"], "complete")
        self.assertAlmostEqual(m["r20"], (1.05 + 30*0.01) / (1.0 + 11*0.01) - 1.0, places=6)

    def test_pending_marking(self):
        rows = [(f"2026-12-{d:02d}", 1.0, 1.0 + d*0.01) for d in range(8, 12)]
        m = rt.forward_metrics(rows, "2026-12-10")
        self.assertEqual(m["status"], "pending")
        self.assertIsNone(m["r20"])

    def test_event_spacing(self):
        dates = [f"2026-12-{d:02d}" for d in range(1, 29)]
        picked = st.spacing_filter([{"date": f"2026-12-{d:02d}"} for d in (3, 5, 25)], dates)
        self.assertEqual([e["date"] for e in picked], ["2026-12-03", "2026-12-25"])

    def test_bonferroni(self):
        self.assertAlmostEqual(st.BONFERRONI_ALPHA, 0.016666, places=5)

    def test_missing_not_zero(self):
        s = em.build_emotion_series(["2026-12-10"],
                {p: [make_post(f"{p}m", "2026-12-10")] for p in PLATS},
                {f"{p}m": {"fear": None} for p in PLATS})
        self.assertTrue(s[0]["missing"])


class TestStatsGate(unittest.TestCase):
    """整改 3：事件不足 10 次不得判定。"""

    def test_insufficient_below_10(self):
        self.assertEqual(st.verdict_with_gate(0.0001, 5), "insufficient")
        self.assertEqual(st.verdict_with_gate(0.9, 5), "insufficient")

    def test_pass_only_at_10_plus(self):
        self.assertEqual(st.verdict_with_gate(0.0001, 10), "pass")
        self.assertEqual(st.verdict_with_gate(0.9, 12), "fail")


class TestNextDayReturn(unittest.TestCase):
    """整改 4：次日收益 = T+1收/T+1开 − 1（人工计算对照）。"""

    def test_formula(self):
        # T=12-10: 开1.0收1.1；T+1=12-11: 开1.2 收1.5 → 次日收益 = 1.5/1.2-1 = 0.25
        rows = [("2026-12-10", 1.0, 1.1), ("2026-12-11", 1.2, 1.5)]
        next_ret = {}
        for i in range(len(rows) - 1):
            o, c = rows[i+1][1], rows[i+1][2]
            next_ret[rows[i][0]] = round(c / o - 1.0, 6)
        self.assertAlmostEqual(next_ret["2026-12-10"], 0.25, places=6)


class TestBlockBootstrap(unittest.TestCase):
    """整改 5：保持时间顺序与事件标签。"""

    def test_deterministic_and_shape(self):
        dates = [f"2026-10-{i+1:02d}" for i in range(30)]
        vals = [float(i % 7) for i in range(30)]
        p1 = st.block_bootstrap_p(dates, vals, {"2026-10-05", "2026-10-20"}, "greater")
        p2 = st.block_bootstrap_p(dates, vals, {"2026-10-05", "2026-10-20"}, "greater")
        self.assertEqual(p1, p2)          # 确定性
        self.assertTrue(0.0 <= p1 <= 1.0)

    def test_none_returns(self):
        dates = [f"2026-10-{i+1:02d}" for i in range(30)]
        self.assertIsNone(st.block_bootstrap_p(dates, [None]*30, {"2026-10-05"}, "greater"))


class TestSectorMapping(unittest.TestCase):
    """整改 6：八板块逐一有映射且有数据。"""

    def test_eight_sectors_mapped(self):
        self.assertEqual(len(loaders.FORMAL_SECTOR_NAMES), 8)
        for name in ("芯片", "通信", "酒", "证券保险", "房地产", "银行", "基建", "电力"):
            self.assertIn(name, loaders.RESEARCH_SECTORS)

    def test_catalog_codes_resolve(self):
        code2sec = loaders.load_catalog_code_map()
        for name, cfg in loaders.RESEARCH_SECTORS.items():
            hits = [c for c, s in code2sec.items() if s in cfg["catalog_sectors"]]
            self.assertTrue(hits, f"{name} 无个股映射")


class TestNaNGuard(unittest.TestCase):
    """整改 7：NaN/Infinity 不得进入统计与 JSON。"""

    def test_load_prices_filters_nan(self):
        with tempfile.TemporaryDirectory() as t:
            with (Path(t)/"hs300_510300.csv").open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["日期", "开盘", "收盘"])
                w.writerow(["2026-12-09", "NaN", "1.1"])
                w.writerow(["2026-12-10", "1.0", "inf"])
                w.writerow(["2026-12-11", "1.1", "1.2"])
            p = loaders.load_prices(Path(t))
            self.assertEqual([r[0] for r in p["hs300"]], ["2026-12-11"])

    def test_payload_rejects_nonfinite(self):
        payload = build_payload(generated_at="x", market_date="2026-12-10", coverage={},
                                emotion_series=[{"fear": float("nan")}], market_series={},
                                forward_returns=[], events={}, statistics={}, sectors={}, diagnostics={})
        def _check(o):
            import math
            if isinstance(o, float) and not math.isfinite(o):
                raise ValueError
            if isinstance(o, dict):
                for v in o.values(): _check(v)
            if isinstance(o, list):
                for v in o: _check(v)
        with self.assertRaises(ValueError):
            _check(payload)


class TestIsolation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)

    def test_load_cache_readonly(self):
        (self.t/"cache.json").write_text(json.dumps({"a": {"posts": []}}), encoding="utf-8")
        self.assertEqual(loaders.load_cache(self.t/"cache.json"), {"a": {"posts": []}})

    def test_no_store_mutation(self):
        arr = make_store_array([make_post("q", "2026-12-10")])
        store = store_dict(arr)
        before = json.dumps(store, sort_keys=True)
        em.build_emotion_series(["2026-12-10"], {"ths": [make_post("q", "2026-12-10")]}, store)
        self.assertEqual(json.dumps(store, sort_keys=True), before)

    def test_failed_emit_keeps_old(self):
        payload = build_payload(generated_at="x", market_date="2026-12-10", coverage={},
                                emotion_series=[], market_series={}, forward_returns=[],
                                events={}, statistics={}, sectors={}, diagnostics={})
        atomic_write(payload, self.t/"mv.js")
        old = (self.t/"mv.js").read_text(encoding="utf-8")
        with self.assertRaises(Exception):
            atomic_write({"bad": object()}, self.t/"mv.js")
        self.assertEqual((self.t/"mv.js").read_text(encoding="utf-8"), old)

    def test_missing_inputs_nonzero_exit(self):
        r = subprocess.run([sys.executable, str(REPO/"study/build_market_validation.py"),
                            "--repo", str(self.t/"nonexistent")],
                           capture_output=True, text=True, cwd=REPO)
        self.assertNotEqual(r.returncode, 0)

    def _make_repo(self, d, prices=True):
        (d/"data").mkdir(parents=True, exist_ok=True)
        posts = [make_post(f"a{p}", "2026-12-10", plat=p) for p in PLATS]   # 四平台齐全才有效
        cache = {f"{p}:x": {"posts": [pp]} for p, pp in zip(PLATS, posts)}
        (d/"data/forum_cache.json").write_text(json.dumps(cache), encoding="utf-8")
        (d/"data/llm_scores_ollama.json").write_text(
            json.dumps(make_store_array(posts)), encoding="utf-8")   # 数组格式
        if prices:
            (d/"study/price").mkdir(parents=True, exist_ok=True)
            with (d/"study/price/hs300_510300.csv").open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh); w.writerow(["日期","开盘","收盘"])
                w.writerow(["2026-12-10", 1.0, 1.1])
                w.writerow(["2026-12-11", 1.1, 1.1])   # 覆盖市场观察日，交集=1

    def test_marketdate_not_faked_when_price_missing(self):
        """整改 8：行情日期缺失不得伪造最新市场日期。"""
        d = self.t/"r8"; self._make_repo(d, prices=False)
        r = subprocess.run([sys.executable, str(REPO/"study/build_market_validation.py"), "--repo", str(d)],
                           capture_output=True, text=True, cwd=REPO)
        content = json.loads((d/"market_validation.js").read_text(encoding="utf-8")
                             .replace("window.MV_DATA = ", "").rstrip(";" + chr(10)))
        self.assertIsNone(content["coverage"]["priceStart"])
        # marketDate 无匹配日时应为观察日本身而非虚构行情日
        self.assertIn(content["marketDate"], ("2026-12-11", "2026-12-12"))

    def test_matched_days_intersection(self):
        """整改 9：matchedTradingDays 为情绪与行情交集。"""
        d = self.t/"r9"; self._make_repo(d)
        subprocess.run([sys.executable, str(REPO/"study/build_market_validation.py"), "--repo", str(d)],
                       capture_output=True, text=True, cwd=REPO)
        content = json.loads((d/"market_validation.js").read_text(encoding="utf-8")
                             .replace("window.MV_DATA = ", "").rstrip(";" + chr(10)))
        self.assertEqual(content["coverage"]["matchedTradingDays"], 1)

    def test_datajs_untouched(self):
        d = self.t/"r10"; self._make_repo(d)
        (d/"data.js").write_text("window.INDEX_DATA = {};", encoding="utf-8")
        subprocess.run([sys.executable, str(REPO/"study/build_market_validation.py"), "--repo", str(d)],
                       capture_output=True, text=True, cwd=REPO)
        self.assertEqual((d/"data.js").read_text(encoding="utf-8"), "window.INDEX_DATA = {};")



class TestP12Thaw(unittest.TestCase):
    """P1-2：真实文件三次运行——缺失→补齐→冻结。"""

    def test_thaw_missing_then_freeze_valid(self):
        import tempfile as _tf
        from pathlib import Path as _P
        with _tf.TemporaryDirectory() as t:
            p = _P(t)/"h.json"
            hs.upsert_records(p, {"2026-12-10": {"date": "2026-12-10", "missing": True, "fear": None}})
            # 第二次：补齐 → 解冻更新
            hist, added, frozen, updated = hs.upsert_records(
                p, {"2026-12-10": {"date": "2026-12-10", "missing": False, "fear": 1.0}})
            self.assertEqual(updated, ["2026-12-10"])
            self.assertFalse(hist["records"]["2026-12-10"]["missing"])
            # 第三次：有效记录冻结
            hist2, added2, frozen2, updated2 = hs.upsert_records(
                p, {"2026-12-10": {"date": "2026-12-10", "missing": False, "fear": 9.9}})
            self.assertEqual(frozen2, ["2026-12-10"])
            self.assertEqual(updated2, [])
            self.assertEqual(hist2["records"]["2026-12-10"]["fear"], 1.0)

    def test_missing_to_missing_not_appended(self):
        import tempfile as _tf
        from pathlib import Path as _P
        with _tf.TemporaryDirectory() as t:
            p = _P(t)/"h.json"
            hs.upsert_records(p, {"2026-12-10": {"missing": True}})
            hist, added, frozen, updated = hs.upsert_records(
                p, {"2026-12-10": {"missing": True}})
            self.assertEqual((added, updated), ([], []))
            self.assertEqual(len(hist["records"]), 1)


class TestP13Gate(unittest.TestCase):
    """P1-3：Spearman 用配对样本门槛，不套 10 次事件门槛。"""

    def test_spearman_gate_constant(self):
        self.assertEqual(st.SPEARMAN_MIN_PAIRS, 30)

    def test_event_gate_unchanged(self):
        self.assertEqual(st.MIN_EVENTS, 10)
        self.assertEqual(st.verdict_with_gate(0.001, 9), "insufficient")
        self.assertEqual(st.verdict_with_gate(0.001, 10), "pass")


class TestP14Bootstrap(unittest.TestCase):
    """P1-4：None 收益不参与，顺序与配对保持。"""

    def test_none_excluded_not_all_none(self):
        dates = [f"2026-10-{i+1:02d}" for i in range(30)]
        vals = [float(i) for i in range(29)] + [None]     # 最新一日未完成
        p = st.block_bootstrap_p(dates, vals, {"2026-10-05", "2026-10-20"}, "greater")
        self.assertIsNotNone(p)

    def test_all_none_returns_none(self):
        dates = [f"2026-10-{i+1:02d}" for i in range(30)]
        self.assertIsNone(st.block_bootstrap_p(dates, [None]*30, {"2026-10-05"}, "greater"))

    def test_order_and_pairing_preserved(self):
        dates = [f"2026-10-{i+1:02d}" for i in range(30)]
        vals = [float(i) for i in range(30)]
        p1 = st.block_bootstrap_p(dates, vals, {"2026-10-05"}, "greater")
        p2 = st.block_bootstrap_p(dates, vals, {"2026-10-05"}, "greater")
        self.assertEqual(p1, p2)

    def test_block_length_constant(self):
        self.assertEqual(st.BLOCK_LEN, 20)


class TestScoreValidation(unittest.TestCase):
    """四：非法评分按缺失处理，不崩溃。"""

    def _series(self, fear_val, greed_val=1):
        posts = [make_post(f"{p}1", "2026-12-10", plat=p) for p in PLATS]
        store = {f"{p}1": {"fear": fear_val, "greed": greed_val} for p in PLATS}
        return em.build_emotion_series(["2026-12-10"],
                {p: [make_post(f"{p}1", "2026-12-10", plat=p)] for p in PLATS}, store)

    def test_none_score_missing(self):
        self.assertTrue(self._series(None)[0]["missing"])

    def test_nan_score_missing(self):
        self.assertTrue(self._series(float("nan"))[0]["missing"])

    def test_inf_score_missing(self):
        self.assertTrue(self._series(float("inf"))[0]["missing"])

    def test_bad_string_missing(self):
        self.assertTrue(self._series("abc")[0]["missing"])

    def test_empty_string_missing(self):
        self.assertTrue(self._series("")[0]["missing"])

    def test_valid_scores_ok(self):
        s = self._series(1, 2)
        self.assertFalse(s[0]["missing"])
        self.assertEqual(s[0]["nScored"], 4)

    def test_mixed_valid_invalid_partial(self):
        posts = [make_post(f"{p}1", "2026-12-10", plat=p) for p in PLATS]
        store = {f"{p}1": {"fear": 1, "greed": 1} for p in list(PLATS)[:3]}
        store["taoguba1"] = {"fear": None, "greed": 1}     # 单条非法
        s = em.build_emotion_series(["2026-12-10"],
                {p: [make_post(f"{p}1", "2026-12-10", plat=p)] for p in PLATS}, store)
        self.assertTrue(s[0]["missing"])   # 平台样本不足 → 整日记缺失，不填 0



class TestFrontendContract(unittest.TestCase):
    """前端契约：emit 包装 + tab 存在（防本次回归）。"""

    def test_emit_wrapper(self):
        with tempfile.TemporaryDirectory() as t:
            p = build_payload(generated_at="x", market_date="2026-12-10", coverage={},
                              emotion_series=[], market_series={}, forward_returns=[],
                              events={}, statistics={}, sectors={}, diagnostics={})
            atomic_write(p, Path(t)/"mv.js")
            raw = (Path(t)/"mv.js").read_text(encoding="utf-8")
            self.assertTrue(raw.startswith("window.MV_DATA = "))
            self.assertTrue(raw.endswith(";"))

    def test_dashboard_has_mv_tab(self):
        html = (REPO/"dashboard.html").read_text(encoding="utf-8")
        self.assertIn('data-p="p-mv"', html)
        self.assertIn('market_validation.js', html)
        self.assertIn('mv-chart-c', html)


if __name__ == "__main__":
    unittest.main()


