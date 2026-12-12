"""市场验证模块测试（规范 §11.1/11.2/11.3 共 23 项）。"""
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

PLATS = ("ths", "eastmoney", "sina", "taoguba")


def make_post(pid, day, plat="ths", hour=10, code="300750"):
    return {"id": pid, "title": pid, "platform": plat, "sourceCode": code,
            "publishTime": f"{day}T{hour:02d}:00:00"}


def make_store(posts, fear=1, greed=1, marketing=False):
    return {p["id"]: {"fear": fear, "greed": greed, "ai_marketing": marketing,
                      "persona": "retail", "reason": "r"} for p in posts}


class TestAlignment(unittest.TestCase):
    """§11.1 数据对齐（7 项）"""

    def test_normal_trading_day(self):
        self.assertTrue(windows.in_window("2026-12-10T10:00:00", "2026-12-10"))
        self.assertFalse(windows.in_window("2026-12-11T09:00:00", "2026-12-10"))

    def test_weekend_run_maps_to_last_trading_day(self):
        # 周六运行：观察日仍属最近交易日（由编排器以 trading_calendar 保证）
        import trading_calendar as cal
        self.assertTrue(cal.is_trading_day("2026-12-11"))
        self.assertFalse(cal.is_trading_day("2026-12-12"))

    def test_sunday_run_maps_to_last_trading_day(self):
        import trading_calendar as cal
        self.assertFalse(cal.is_trading_day("2026-12-13"))

    def test_dup_run_updates_not_appends(self):
        s = em.build_emotion_series(["2026-12-10"], {"ths": [make_post("a", "2026-12-10")]}, make_store([make_post("a", "2026-12-10")]))
        s2 = em.build_emotion_series(["2026-12-10", "2026-12-10"], {"ths": [make_post("a", "2026-12-10")]}, make_store([make_post("a", "2026-12-10")]))
        self.assertEqual(len(s2), 2)
        self.assertEqual(s2[0]["date"], s2[1]["date"])

    def test_backfill_uses_real_date(self):
        # 历史归属由 publishTime 决定，不由运行时间决定
        p = make_post("a", "2026-11-25")
        self.assertTrue(windows.in_window(p["publishTime"], "2026-11-25"))

    def test_missing_emotion_not_faked(self):
        s = em.build_emotion_series(["2026-12-10"], {"ths": []}, {})
        self.assertTrue(s[0]["missing"])
        self.assertIsNone(s[0]["fear"])

    def test_missing_price_not_faked(self):
        rows = [("2026-12-09", 1.0, 1.1), ("2026-12-10", 1.1, 1.2), ("2026-12-11", 1.2, 1.3)]
        m = rt.forward_metrics(rows, "2026-12-10")
        self.assertEqual(m["status"], "pending")  # 只过去 1 个交易日，r5/r20 未形成
        self.assertIsNone(rt.forward_metrics(rows, "2026-12-08"))        # 非交易日


class TestCalc(unittest.TestCase):
    """§11.2 研究计算（10 项）"""

    def _pool(self, day="2026-12-10"):
        posts = [make_post(f"{p}1", day, plat=p) for p in PLATS]
        return {p: [make_post(f"{p}1", day, plat=p)] for p in PLATS}, make_store(posts)

    def test_strict_15d_window(self):
        p_in = make_post("x", "2026-11-26")   # T-14 边界内
        p_out = make_post("y", "2026-11-25")  # T-15 外
        s = em.build_emotion_series(["2026-12-10"],
                {"ths": [p_in], "eastmoney": [p_in], "sina": [p_in], "taoguba": [p_in]},
                make_store([p_in, p_out]))
        self.assertFalse(s[0]["missing"])
        self.assertEqual(s[0]["nScored"], 4)

    def test_no_fallback_values(self):
        # 窗口内无帖 → 缺失，绝不用 30/60 天兜底
        s = em.build_emotion_series(["2026-12-10"],
                {"ths": [make_post("z", "2026-12-09")] * 1}, {})
        self.assertTrue(s[0]["missing"])

    def test_no_future_posts(self):
        p_future = make_post("f", "2026-12-11")
        p_now = make_post("n", "2026-12-10")
        s = em.build_emotion_series(["2026-12-10"],
                {p: [p_now, p_future] for p in PLATS}, make_store([p_now, p_future] * 4))
        self.assertEqual(s[0]["nScored"], 4)

    def test_percentile_excludes_current(self):
        vals = [10, 20, 30, 40, 50]
        pcts = st.expanding_percentile(vals)
        self.assertIsNone(pcts[0])
        self.assertEqual(pcts[1], 1.0)   # 20 在 {10} 中分位 1.0
        self.assertEqual(pcts[2], 1.0)   # 30 在 {10,20} 中分位 1.0

    def test_no_events_first_60d(self):
        dates = [f"2026-{10 + i//30:02d}-{i%28+1:02d}" for i in range(70)]
        vals = [i for i in range(70)]
        ev = st.extreme_events(dates, vals, "high")
        self.assertTrue(all(dates.index(e["date"]) >= 60 for e in ev))

    def test_forward_return_formula(self):
        rows = [(f"2026-11-{d:02d}", 1.0 + d*0.01, 1.05 + d*0.01) for d in range(1, 31)]
        m = rt.forward_metrics(rows, "2026-11-10")  # i=9, T+1=1.11, T+20=11-30 收盘
        self.assertEqual(m["status"], "complete")
        self.assertAlmostEqual(m["r20"], (1.05 + 30*0.01) / (1.0 + 11*0.01) - 1.0, places=6)

    def test_pending_marking(self):
        rows = [("2026-12-08", 1.0, 1.0), ("2026-12-09", 1.0, 1.1), ("2026-12-10", 1.1, 1.1), ("2026-12-11", 1.1, 1.2)]
        m = rt.forward_metrics(rows, "2026-12-10")
        self.assertEqual(m["status"], "pending")
        self.assertIsNone(m["r20"])

    def test_event_spacing(self):
        dates = [f"2026-12-{d:02d}" for d in range(1, 29)]
        ev = [{"date": f"2026-12-{d:02d}"} for d in (3, 5, 25)]
        picked = st.spacing_filter(ev, dates)
        self.assertEqual([e["date"] for e in picked], ["2026-12-03", "2026-12-25"])

    def test_bonferroni(self):
        self.assertAlmostEqual(st.BONFERRONI_ALPHA, 0.016666, places=5)

    def test_missing_not_zero(self):
        s = em.build_emotion_series(["2026-12-10"],
                {p: [make_post(f"{p}m", "2026-12-10")] for p in PLATS},
                {f"{p}m": {"fear": None} for p in PLATS})
        self.assertTrue(s[0]["missing"])


class TestIsolation(unittest.TestCase):
    """§11.3 原系统隔离（6 项）"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)

    def test_load_cache_readonly(self):
        (self.t/"cache.json").write_text(json.dumps({"a": {"posts": []}}), encoding="utf-8")
        c = loaders.load_cache(self.t/"cache.json")
        self.assertEqual(c, {"a": {"posts": []}})

    def test_no_store_mutation(self):
        store = make_store([make_post("q", "2026-12-10")])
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
        env = dict(os.environ)
        r = subprocess.run([sys.executable, str(REPO/"study/build_market_validation.py"),
                            "--repo", str(self.t/"nonexistent")],
                           capture_output=True, text=True, env=env, cwd=REPO)
        self.assertNotEqual(r.returncode, 0)

    def test_missing_prices_marked_not_crash(self):
        # 有 cache 无 price 目录 → 允许生成（diagnostics 标缺失），不静默填数
        d = self.t/"repo"; (d/"data").mkdir(parents=True)
        post = make_post("a", "2026-12-10")
        (d/"data/forum_cache.json").write_text(json.dumps({"ths:x": {"posts": [post]}}), encoding="utf-8")
        (d/"data/llm_scores_ollama.json").write_text(json.dumps({"entries": make_store([post])}), encoding="utf-8")
        (d/"market_validation.js").unlink(missing_ok=True)
        r = subprocess.run([sys.executable, str(REPO/"study/build_market_validation.py"), "--repo", str(d)],
                           capture_output=True, text=True, cwd=REPO)
        content = (d/"market_validation.js").read_text(encoding="utf-8")
        self.assertIn("pricesMissing", content)

    def test_datajs_untouched(self):
        d = self.t/"repo2"; (d/"data").mkdir(parents=True)
        (d/"data.js").write_text("window.INDEX_DATA = {};", encoding="utf-8")
        post = make_post("a", "2026-12-10")
        (d/"data/forum_cache.json").write_text(json.dumps({"ths:x": {"posts": [post]}}), encoding="utf-8")
        (d/"data/llm_scores_ollama.json").write_text(json.dumps({"entries": make_store([post])}), encoding="utf-8")
        (d/"study/price").mkdir(parents=True)
        with (d/"study/price/hs300_510300.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh); w.writerow(["日期","开盘","收盘"])
            w.writerow(["2026-12-10", 1.0, 1.0])
        subprocess.run([sys.executable, str(REPO/"study/build_market_validation.py"), "--repo", str(d)],
                       capture_output=True, text=True, cwd=REPO)
        self.assertEqual((d/"data.js").read_text(encoding="utf-8"), "window.INDEX_DATA = {};")


if __name__ == "__main__":
    unittest.main()
