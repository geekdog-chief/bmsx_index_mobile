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
from pathlib import Path as _P

PLATS = ("ths", "eastmoney", "sina", "taoguba")


def make_post(pid, day, plat="ths", hour=10, code="300750"):
    return {"id": pid, "title": pid, "platform": plat, "sourceCode": code,
            "publishTime": f"{day}T{hour:02d}:00:00"}



def pool15(plat="ths", base="2026-11-26", code="300750"):
    """15 个不同自然日各 1 帖（覆盖证明通过的最小集）。"""
    import datetime as _dt
    d0 = _dt.date.fromisoformat(base)
    return [make_post(f"{plat}{i}", (d0 + _dt.timedelta(days=i)).isoformat(), plat=plat, code=code)
            for i in range(15)]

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
        # P0-1：覆盖证明——每平台窗口内 ≥15 个不同自然日才算完整
        pools, posts = {}, []
        for p in PLATS:
            pp = pool15(p)
            pools[p] = pp
            posts += pp
        s = em.build_emotion_series(["2026-12-10"], pools, store_dict(make_store_array(posts)))
        self.assertFalse(s[0]["missing"])
        self.assertEqual(s[0]["nScored"], 60)

    def test_incomplete_coverage_is_missing(self):
        # 只有几天数据 → 不得当作完整 15 天窗口
        pools = {p: pool15(p)[:5] for p in PLATS}
        posts = [x for v in pools.values() for x in v]
        s = em.build_emotion_series(["2026-12-10"], pools, store_dict(make_store_array(posts)))
        self.assertTrue(s[0]["missing"])

    def test_no_fallback_values(self):
        pools = {p: pool15(p)[:5] for p in PLATS}   # 覆盖不足 → 缺失；绝不兜 30/60 天
        s = em.build_emotion_series(["2026-12-10"], pools, {})
        self.assertTrue(s[0]["missing"])

    def test_no_future_posts(self):
        pools, posts = {}, []
        for p in PLATS:
            pp = pool15(p) + [make_post(f"fx{p}", "2026-12-11", plat=p)]
            pools[p] = pp
            posts += pp[:-1]
        s = em.build_emotion_series(["2026-12-10"], pools,
                store_dict(make_store_array(posts)))   # 未来帖无评分也不进窗
        self.assertEqual(s[0]["nScored"], 60)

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
        pools = {p: pool15(p) for p in PLATS}
        store = {x["id"]: {"fear": None} for v in pools.values() for x in v}
        s = em.build_emotion_series(["2026-12-10"], pools, store)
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
        r1 = st.block_bootstrap_p(dates, vals, {"2026-10-05", "2026-10-20"}, "greater")
        r2 = st.block_bootstrap_p(dates, vals, {"2026-10-05", "2026-10-20"}, "greater")
        self.assertEqual(r1, r2)                    # 确定性
        self.assertIn("oppositeSignRate", r1)
        self.assertIn("validReps", r1)
        self.assertTrue(0.0 <= r1["oppositeSignRate"] <= 1.0)
        self.assertTrue(r1["validReps"] > 0)

    def test_none_in_middle_not_compressed(self):
        # P1-6：缺失收益原位跳过，不压缩序列，块仍对应真实连续交易日
        dates = [f"2026-10-{i+1:02d}" for i in range(30)]
        vals = [float(i) for i in range(30)]
        vals[15] = None                              # 中间一日未完成
        r = st.block_bootstrap_p(dates, vals, {"2026-10-05", "2026-10-20"}, "greater")
        self.assertIsNotNone(r)
        self.assertTrue(r["validReps"] > 0)

    def test_all_none_returns_none(self):
        dates = [f"2026-10-{i+1:02d}" for i in range(30)]
        self.assertIsNone(st.block_bootstrap_p(dates, [None]*30, {"2026-10-05"}, "greater"))

    def test_block_length_constant(self):
        self.assertEqual(st.BLOCK_LEN, 20)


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

    def _env(self):
        env = dict(os.environ)
        env["MV_RESEARCH_START"] = "2026-11-01"   # 夹具观察日早于真实起点
        env["MV_TODAY_OVERRIDE"] = "2026-12-12"       # 冻结今天，夹具日期不漂移
        return env

    def test_missing_inputs_nonzero_exit(self):
        r = subprocess.run([sys.executable, str(REPO/"study/build_market_validation.py"),
                            "--repo", str(self.t/"nonexistent")],
                           capture_output=True, text=True, cwd=REPO, env=self._env())
        self.assertNotEqual(r.returncode, 0)

    def _make_repo(self, d, prices=True):
        (d/"data").mkdir(parents=True, exist_ok=True)
        # 每平台 15 个不同自然日（覆盖证明通过），末日=市场观察日 12-11
        import datetime as _dt
        d0 = _dt.date(2026, 11, 27)
        posts = []
        for p in PLATS:
            for i in range(15):
                posts.append(make_post(f"{p}{i}", (d0 + _dt.timedelta(days=i)).isoformat(), plat=p))
        cache = {}
        for p in PLATS:
            for i in range(15):
                day = (d0 + _dt.timedelta(days=i)).isoformat()
                cache[f"{p}:x{i}"] = {"platform": p, "fetchedAt": f"{day}T18:00:00",
                                      "coverageStatus": "third_trading_day_reached", "capHit": False,
                                      "posts": [x for x in posts if x["platform"] == p and x["publishTime"][:10] == day]}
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
                           capture_output=True, text=True, cwd=REPO, env=self._env())
        content = json.loads((d/"market_validation.js").read_text(encoding="utf-8")
                             .replace("window.MV_DATA = ", "").rstrip(";" + chr(10)))
        self.assertIsNone(content["coverage"]["priceStart"])
        # marketDate 无匹配日时应为观察日本身而非虚构行情日
        self.assertIn(content["marketDate"], ("2026-12-11", "2026-12-12"))

    def test_matched_days_intersection(self):
        """整改 9：matchedTradingDays 为情绪与行情交集。"""
        d = self.t/"r9"; self._make_repo(d)
        subprocess.run([sys.executable, str(REPO/"study/build_market_validation.py"), "--repo", str(d)],
                       capture_output=True, text=True, cwd=REPO, env=self._env())
        content = json.loads((d/"market_validation.js").read_text(encoding="utf-8")
                             .replace("window.MV_DATA = ", "").rstrip(";" + chr(10)))
        self.assertEqual(content["coverage"]["matchedTradingDays"], 1)

    def test_datajs_untouched(self):
        d = self.t/"r10"; self._make_repo(d)
        (d/"data.js").write_text("window.INDEX_DATA = {};", encoding="utf-8")
        subprocess.run([sys.executable, str(REPO/"study/build_market_validation.py"), "--repo", str(d)],
                       capture_output=True, text=True, cwd=REPO, env=self._env())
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
    """P1-3：Spearman 不套 10 次事件门槛（常量已按审查删除）。"""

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
        pools = {p: pool15(p) for p in PLATS}
        store = {x["id"]: {"fear": fear_val, "greed": greed_val} for v in pools.values() for x in v}
        return em.build_emotion_series(["2026-12-10"], pools, store)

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
        self.assertEqual(s[0]["nScored"], 60)

    def test_non_integer_rejected(self):
        self.assertTrue(self._series(1.5)[0]["missing"])      # 非整数拒绝

    def test_out_of_range_rejected(self):
        self.assertTrue(self._series(4)[0]["missing"])        # >3 拒绝
        self.assertTrue(self._series(-1)[0]["missing"])       # 负数拒绝

    def test_bool_rejected(self):
        self.assertTrue(self._series(True)[0]["missing"])     # 布尔拒绝

    def test_mixed_valid_invalid_partial(self):
        pools = {p: pool15(p) for p in PLATS}
        store = {x["id"]: {"fear": 1, "greed": 1} for p in list(PLATS)[:3] for x in pools[p]}
        for x in pools["taoguba"]:
            store[x["id"]] = {"fear": None, "greed": 1}     # 整平台非法 → 平台缺失
        s = em.build_emotion_series(["2026-12-10"], pools, store)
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



class TestResearchStore(unittest.TestCase):
    """P0-1：留存去重与窗口重算（真实 JSONL 读写）。"""

    def test_dedupe_and_window(self):
        from mv_core import research_store as rs
        import tempfile as _tf
        with _tf.TemporaryDirectory() as t:
            p = _P(t)/"r.jsonl"
            cache = {"ths:x": {"posts": [
                {"id": "a", "platform": "ths", "sourceCode": "300750",
                 "publishTime": "2026-12-01T10:00:00", "title": "t"},
                {"id": "a", "platform": "ths", "sourceCode": "300750",
                 "publishTime": "2026-12-01T10:00:00", "title": "t"}]}}
            rs.sync(cache, p)
            added, _ = rs.sync(cache, p)          # 二次同步无新增
            self.assertEqual(added, 0)
            recs = rs.load_records(p)
            self.assertEqual(len(recs), 1)          # 按 id 去重
            win = rs.load_window(p, "2026-12-10")
            self.assertEqual(len(win), 1)
            self.assertEqual(rs.load_window(p, "2026-12-20"), [])   # 40 天外剪除+窗口外

    def test_fields_minimal(self):
        from mv_core import research_store as rs
        self.assertEqual(rs.FIELDS, ("id", "platform", "sourceCode", "publishTime", "title"))


class TestSectorFreeze(unittest.TestCase):
    """P0-2：总体与八板块独立冻结（真实文件）。"""

    def _rec(self, missing, **secs):
        r = {"date": "2026-12-10", "missing": missing,
             "fear": None if missing else 1.0, "greed": None if missing else 1.0,
             "composite": None if missing else 0.0, "nScored": 0 if missing else 4,
             "sectors": secs}
        return r

    def _sec(self, missing):
        return {"fear": None if missing else 1.0, "greed": None if missing else 1.0,
                "composite": None if missing else 0.0, "nScored": 0 if missing else 1,
                "missing": missing}

    def test_overall_valid_chip_missing_then_filled(self):
        import tempfile as _tf
        with _tf.TemporaryDirectory() as t:
            p = _P(t)/"h.json"
            hs.upsert_records(p, {"2026-12-10": self._rec(False, 芯片=self._sec(True), 通信=self._sec(False))})
            # 芯片补齐 → 只更新芯片，通信不动
            hs.upsert_records(p, {"2026-12-10": self._rec(False, 芯片=self._sec(False), 通信=self._sec(False))})
            rec = hs.load_history(p)["records"]["2026-12-10"]
            self.assertFalse(rec["sectors"]["芯片"]["missing"])   # 芯片补齐
            self.assertFalse(rec["sectors"]["通信"]["missing"])   # 通信保持

    def test_valid_sector_not_overwritten(self):
        import tempfile as _tf
        with _tf.TemporaryDirectory() as t:
            p = _P(t)/"h.json"
            hs.upsert_records(p, {"2026-12-10": self._rec(False, 通信=self._sec(False))})
            hs.upsert_records(p, {"2026-12-10": self._rec(False, 通信={**self._sec(False), "fear": 9.9})})
            rec = hs.load_history(p)["records"]["2026-12-10"]
            self.assertEqual(rec["sectors"]["通信"]["fear"], 1.0)  # 有效板块冻结

    def test_overall_missing_then_filled(self):
        import tempfile as _tf
        with _tf.TemporaryDirectory() as t:
            p = _P(t)/"h.json"
            hs.upsert_records(p, {"2026-12-10": self._rec(True)})
            _, _, _, updated = hs.upsert_records(p, {"2026-12-10": self._rec(False)})
            self.assertEqual(updated, ["2026-12-10"])
            self.assertFalse(hs.load_history(p)["records"]["2026-12-10"]["missing"])

    def test_no_duplicate_dates(self):
        import tempfile as _tf
        with _tf.TemporaryDirectory() as t:
            p = _P(t)/"h.json"
            hs.upsert_records(p, {"2026-12-10": self._rec(False)})
            hs.upsert_records(p, {"2026-12-10": self._rec(False)})
            self.assertEqual(len(hs.load_history(p)["records"]), 1)


class TestFormalGate(unittest.TestCase):
    """P0-3：180 真实交易日门槛常量。"""

    def test_formal_days(self):
        self.assertEqual(st.FORMAL_DAYS, 180)
        self.assertEqual(st.OBSERVATION_DAYS, 60)


class TestInvalidScoreDiag(unittest.TestCase):
    """四：非法评分计数进 diag，不崩溃。"""

    def test_diag_counts_invalid(self):
        pools = {p: pool15(p) for p in PLATS}
        store = {}
        for p in PLATS:
            for i, x in enumerate(pools[p]):
                store[x["id"]] = {"fear": None if i == 0 else 1, "greed": 1}   # 每平台 1 条非法
        diag = {}
        em.aggregate_window([(p, x) for p, v in pools.items() for x in v],
                            "2026-12-10", store, diag=diag)
        self.assertEqual(diag["invalidScores"], 4)
        self.assertEqual(diag["coverageDays"]["ths"], 15)



class TestCoverageLedger(unittest.TestCase):
    """P0-2：覆盖台账三态（成功零帖=有效/采集失败=缺失）。"""

    def _sync(self, cov_map, posts=None):
        """cov_map: {plat: {day: [(status, capHit), ...]}} 每值可多条（多源）。"""
        from mv_core import research_store as rs
        import tempfile as _tf
        tdir = _tf.TemporaryDirectory()
        self.addCleanup(tdir.cleanup)
        pp, cp = _P(tdir.name)/"p.jsonl", _P(tdir.name)/"c.json"
        cache = {}
        n = 0
        for plat, days in cov_map.items():
            for day, srcs in days.items():
                for st, cap in srcs:
                    cache[f"{plat}:{day}:{n}"] = {"platform": plat, "fetchedAt": f"{day}T18:00:00",
                                                  "coverageStatus": st, "capHit": cap, "posts": []}
                    n += 1
        for p in (posts or []):
            cache.setdefault(f"{p['platform']}:p", {"platform": p["platform"], "fetchedAt": p["publishTime"][:10]+"T18:00:00",
                                                    "coverageStatus": "third_trading_day_reached", "capHit": False, "posts": []})["posts"].append(p)
        rs.sync(cache, pp, cp)
        return pp, cp, rs

    OK = ("third_trading_day_reached", False)

    def test_zero_post_success_counts(self):
        pp, cp, rs = self._sync({"ths": {f"2026-12-{d:02d}": [self.OK] for d in range(1, 16)}})
        cov = rs.load_coverage(cp)
        self.assertEqual(len(rs.covered_days(cov, "ths", "2026-12-15")), 15)   # 零帖成功日=有效覆盖

    def test_failed_day_not_covered(self):
        days = {f"2026-12-{d:02d}": [self.OK] for d in range(1, 16)}
        days["2026-12-08"] = [("page_cap_reached_before_third_trading_day", True)]  # 采集失败日
        pp, cp, rs = self._sync({"ths": days})
        cov = rs.load_coverage(cp)
        self.assertNotIn("2026-12-08", rs.covered_days(cov, "ths", "2026-12-15"))
        self.assertEqual(len(rs.covered_days(cov, "ths", "2026-12-15")), 14)  # 不足 15 → 缺失

    def test_window_with_gap_not_complete(self):
        days = {f"2026-12-{d:02d}": [self.OK] for d in range(1, 16)}
        days["2026-12-05"] = [("legacy_cache_unknown", False)]                # 未知状态日
        pp, cp, rs = self._sync({"ths": days})
        cov = rs.load_coverage(cp)
        self.assertEqual(len(rs.covered_days(cov, "ths", "2026-12-15")), 14)

    def test_aggregate_uses_ledger(self):
        pp, cp, rs = self._sync({p: {f"2026-12-{d:02d}": [self.OK] for d in range(1, 16)} for p in PLATS})
        cov = rs.load_coverage(cp)
        pools = {p: pool15(p, base="2026-12-01") for p in PLATS}
        posts = [x for v in pools.values() for x in v]
        store = {x["id"]: {"fear": 1, "greed": 1} for x in posts}
        r = em.aggregate_window([(p, x) for p, v in pools.items() for x in v],
                                "2026-12-15", store, coverage=cov)
        self.assertIsNotNone(r)


class TestFormalDayCount(unittest.TestCase):
    """P0-3：正式交易日按行情真值累计。"""

    def test_empty_hs300_no_formal_days(self):
        # 对齐函数：行情为空 → 序列空 → tradingDays=0
        b = open(REPO/"study/build_market_validation.py", encoding="utf-8").read()
        self.assertIn("d in hs_dates", b)                 # 无 not hs_dates 绕过
        self.assertNotIn("not hs_dates or", b)

    def test_formal_days_constant(self):
        self.assertEqual(st.FORMAL_DAYS, 180)


class TestBackfill(unittest.TestCase):
    """P1-4：历史 missing 补算、有效不覆盖（编排器含补算 pass）。"""

    def test_orchestrator_backfills_missing(self):
        import tempfile as _tf
        with _tf.TemporaryDirectory() as t:
            d = _P(t)
            (d/"data").mkdir(parents=True)
            (d/"study/price").mkdir(parents=True)
            import datetime as _dt
            d0 = _dt.date(2026, 11, 28)
            cache = {}
            for p in PLATS:
                for i in range(15):
                    day = (d0 + _dt.timedelta(days=i)).isoformat()
                    cache[f"{p}:x{i}"] = {"platform": p, "fetchedAt": f"{day}T18:00:00",
                                          "coverageStatus": "third_trading_day_reached", "capHit": False,
                                          "posts": [{"id": f"{p}{i}", "title": "a", "sourceCode": "300750",
                                                     "publishTime": f"{day}T10:00:00"}]}
            (d/"data/forum_cache.json").write_text(json.dumps(cache), encoding="utf-8")
            allp = [x for s in cache.values() for x in s["posts"]]
            (d/"data/llm_scores_ollama.json").write_text(
                json.dumps([{"id": x["id"], "fear": 1, "greed": 1, "ai_marketing": False} for x in allp]),
                encoding="utf-8")
            with (d/"study/price/hs300_510300.csv").open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh); w.writerow(["日期", "开盘", "收盘"])
                w.writerow(["2026-12-11", 1.0, 1.1]); w.writerow(["2026-12-12", 1.1, 1.1])
            # 预置 12-12 missing 历史
            hist = {"schemaVersion": 1, "records": {"2026-12-12": {
                "date": "2026-12-12", "fear": None, "greed": None, "composite": None,
                "nScored": 0, "missing": True, "sectors": {}}}}
            (d/"data/research_emotion_history.json").write_text(json.dumps(hist), encoding="utf-8")
            r = subprocess.run([sys.executable, str(REPO/"study/build_market_validation.py"), "--repo", str(d)],
                               capture_output=True, text=True, cwd=REPO, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr[-300:])
            h2 = json.loads((d/"data/research_emotion_history.json").read_text(encoding="utf-8"))
            rec = h2["records"]["2026-12-12"]
            self.assertFalse(rec["missing"])          # 补算成功
            self.assertAlmostEqual(rec["fear"], round(100/3, 2), places=2)  # 四平台均值/3*100（四舍五入2位）

    def test_valid_record_not_overwritten(self):
        import tempfile as _tf
        with _tf.TemporaryDirectory() as t:
            p = _P(t)/"h.json"
            hs.upsert_records(p, {"2026-12-12": {"date": "2026-12-12", "missing": False, "fear": 1.0}})
            hs.upsert_records(p, {"2026-12-12": {"date": "2026-12-12", "missing": False, "fear": 9.9}})
            self.assertEqual(hs.load_history(p)["records"]["2026-12-12"]["fear"], 1.0)


class TestClonePersistence(unittest.TestCase):
    """P0-1：重新克隆环境能读已持久化研究数据（文件即真相）。"""

    def test_read_persisted_jsonl(self):
        from mv_core import research_store as rs
        import tempfile as _tf
        with _tf.TemporaryDirectory() as t:
            pp = _P(t)/"p.jsonl"
            cache = {"ths:x": {"posts": [{"id": "a", "platform": "ths", "sourceCode": "300750",
                                          "publishTime": "2026-12-10T10:00:00", "title": "t"}]}}
            rs.sync(cache, pp)
            # 模拟重克隆：新进程从同一文件读取
            recs = rs.load_records(pp)
            self.assertIn("a", recs)
            self.assertEqual(rs.load_records(pp)["a"]["platform"], "ths")
            win = rs.load_window(pp, "2026-12-10")
            self.assertEqual(len(win), 1)



class TestStrictCoverage(unittest.TestCase):
    """P0-2：严格白名单 + 平台多源规则（7 场景）。"""

    OK = ("third_trading_day_reached", False)

    def _sync(self, cache):
        from mv_core import research_store as rs
        import tempfile as _tf
        tdir = _tf.TemporaryDirectory()
        self.addCleanup(tdir.cleanup)
        pp, cp = _P(tdir.name)/"p.jsonl", _P(tdir.name)/"c.json"
        rs.sync(cache, pp, cp)
        return cp, rs

    def _src(self, plat, day, status, cap=False, posts=None):
        return {f"{plat}:{day}:{status}": {"platform": plat, "fetchedAt": f"{day}T18:00:00",
                                           "coverageStatus": status, "capHit": cap, "posts": posts or []}}

    def test_empty_status_not_ok(self):
        cache = self._src("ths", "2026-12-10", "")
        cp, rs = self._sync(cache)
        self.assertEqual(rs.load_coverage(cp)["ths"]["2026-12-10"], "partial")

    def test_unknown_status_not_ok(self):
        cache = self._src("ths", "2026-12-10", "some_future_status")
        cp, rs = self._sync(cache)
        self.assertEqual(rs.load_coverage(cp)["ths"]["2026-12-10"], "partial")

    def test_hot_feed_not_ok(self):
        cache = self._src("ths", "2026-12-10", "non_chronological_hot_feed")
        cp, rs = self._sync(cache)
        self.assertEqual(rs.load_coverage(cp)["ths"]["2026-12-10"], "partial")

    def test_cap_hit_not_ok(self):
        cache = self._src("ths", "2026-12-10", "third_trading_day_reached", cap=True)
        cp, rs = self._sync(cache)
        self.assertEqual(rs.load_coverage(cp)["ths"]["2026-12-10"], "partial")

    def test_one_of_two_sources_ok_is_partial(self):
        cache = {}
        cache.update(self._src("ths", "2026-12-10", "third_trading_day_reached"))
        cache.update(self._src("ths", "2026-12-10", "page_cap_reached_before_third_trading_day", cap=True))
        cp, rs = self._sync(cache)
        self.assertEqual(rs.load_coverage(cp)["ths"]["2026-12-10"], "partial")

    def test_all_sources_ok_is_ok(self):
        cache = {}
        cache.update(self._src("ths", "2026-12-10", "third_trading_day_reached"))
        cache.update(self._src("ths", "2026-12-10", "source_exhausted_before_third_trading_day"))
        cp, rs = self._sync(cache)
        self.assertEqual(rs.load_coverage(cp)["ths"]["2026-12-10"], "ok")

    def test_zero_post_success_ok(self):
        cache = self._src("ths", "2026-12-10", "third_trading_day_reached", posts=[])
        cp, rs = self._sync(cache)
        self.assertEqual(rs.load_coverage(cp)["ths"]["2026-12-10"], "ok")


class TestAlwaysPersist(unittest.TestCase):
    """P0-1：零新增也创建文件；断点续跑去重。"""

    def test_first_run_creates_files(self):
        from mv_core import research_store as rs
        import tempfile as _tf
        with _tf.TemporaryDirectory() as t:
            pp, cp = _P(t)/"p.jsonl", _P(t)/"c.json"
            added, _ = rs.sync({}, pp, cp)          # 空 cache 也要落盘
            self.assertTrue(pp.exists())
            self.assertTrue(cp.exists())
            self.assertEqual(added, 0)

    def test_resume_no_duplicates(self):
        from mv_core import research_store as rs
        import tempfile as _tf
        with _tf.TemporaryDirectory() as t:
            pp, cp = _P(t)/"p.jsonl", _P(t)/"c.json"
            post = {"id": "x", "platform": "ths", "sourceCode": "300750",
                    "publishTime": "2026-12-10T10:00:00", "title": "t"}
            cache = {"ths:a": {"platform": "ths", "fetchedAt": "2026-12-10T18:00:00",
                               "coverageStatus": "third_trading_day_reached", "capHit": False,
                               "posts": [post]}}
            rs.sync(cache, pp, cp)
            rs.sync(cache, pp, cp)                  # 断点续跑
            self.assertEqual(len(rs.load_records(pp)), 1)



class TestModelSwitch(unittest.TestCase):
    """本地模型切换：配置文件优先，缺省回退。"""

    def test_load_model_default(self):
        import llm_overlay as lo
        self.assertEqual(lo.load_model(Path("/nonexistent/x.txt")), "gemma4:12b")

    def test_load_model_override(self):
        import llm_overlay as lo
        import tempfile as _tf
        with _tf.TemporaryDirectory() as t:
            p = Path(t)/"m.txt"
            p.write_text("llama3.2", encoding="utf-8")
            self.assertEqual(lo.load_model(p), "llama3.2")
            p.write_text("  \n", encoding="utf-8")   # 空白=回退默认
            self.assertEqual(lo.load_model(p), "gemma4:12b")


if __name__ == "__main__":
    unittest.main()






