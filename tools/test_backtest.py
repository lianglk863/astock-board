#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回测框架与情绪阈值配置的纯函数回归测试（不访问网络、不依赖大缓存）。"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import backtest as bt
import sentiment_config as sc


class SentimentConfigTest(unittest.TestCase):
    def test_default_thresholds_match_legacy(self):
        self.assertEqual(sc.mood_level(80, 50), ("亢奋", "hot"))
        self.assertEqual(sc.mood_level(80, 49), ("偏强", "warm"))
        self.assertEqual(sc.mood_level(65, 30), ("偏强", "warm"))
        self.assertEqual(sc.mood_level(44.9, 99), ("偏弱", "cold"))
        self.assertEqual(sc.mood_level(45, 0), ("中性", "neutral"))

    def test_custom_thresholds_change_level(self):
        cfg = sc.MoodThresholds(90, 60, 75, 40, 55)
        self.assertEqual(sc.mood_level(74, 50, cfg), ("中性", "neutral"))
        self.assertEqual(sc.mood_level(90, 60, cfg), ("亢奋", "hot"))


class NoLookaheadTest(unittest.TestCase):
    def _kline(self, tail_mult=1.0):
        days = [f"2026-01-{i:02d}" for i in range(1, 16)]
        c = [100.0] * 15
        c[10] = 110.0
        for i in range(11, 15):
            c[i] = 110.0 * tail_mult
        return {"sh600519": {"d": days, "o": [100.0] * 15, "h": [101.0] * 15,
                             "l": [99.0] * 15, "c": c, "v": [1000.0] * 15}}

    def test_cross_section_ignores_future_bars(self):
        a = self._kline(1.0)
        b = self._kline(2.0)
        idx = {sym: {d: i for i, d in enumerate(k["d"])} for sym, k in a.items()}
        ra = bt.cross_section(a, "2026-01-11", idx)
        rb = bt.cross_section(b, "2026-01-11", idx)
        self.assertEqual(ra, rb, "T 日截面不应受 T+1 之后K线影响")

    def test_align_dates(self):
        data = self._kline()
        dates = bt.align_dates(data, min_coverage=0.5)
        self.assertEqual(len(dates), 15)
        self.assertEqual(dates[0], "2026-01-01")

    def test_window_start_date(self):
        # 含末端日期在内的最近 N 个自然月起点
        self.assertEqual(bt.window_start_date("2026-12-31", 3), "2026-10-01")
        self.assertEqual(bt.window_start_date("2027-01-02", 3), "2026-11-01")
        self.assertEqual(bt.window_start_date("2026-03-15", 2), "2026-02-01")

    def test_collect_signals_respects_start_date(self):
        # 120 根K线：前 60 根预热，窗口只取 5 月；窗口内信号须与全样本尾部逐条一致
        days = [f"2026-{m:02d}-{d:02d}" for m in range(1, 7) for d in range(1, 21)]
        bar = {"d": days, "o": [10.0] * 120, "h": [10.5] * 120,
               "l": [9.5] * 120, "c": [10.1] * 120, "v": [1000.0] * 120}
        data = {f"sh{600001 + i}": bar for i in range(101)}
        idx = {s: {d: i for i, d in enumerate(k["d"])} for s, k in data.items()}
        s1, st1 = bt.collect_signals(data, days, idx, {}, start_date="2026-05-01")
        self.assertTrue(st1 and all(x["date"] >= "2026-05-01" for x in st1))
        self.assertTrue(all(x["date"] >= "2026-05-01" for x in s1))
        s2, st2 = bt.collect_signals(data, days, idx, {}, start_date=None)
        self.assertGreaterEqual(len(st2), len(st1) + 10, "全样本应覆盖预热期之后的交易日")
        self.assertEqual(st1, st2[-len(st1):], "窗口信号须与全样本尾部逐条一致")


class EvaluateTest(unittest.TestCase):
    def test_metrics_on_known_returns(self):
        data = {
            "sh600001": {"d": ["d0", "d1", "d2", "d3"], "o": [10, 10, 10, 10],
                         "h": [10] * 4, "l": [10] * 4, "c": [10, 11, 12, 13], "v": [1] * 4},
            "sh600002": {"d": ["d0", "d1", "d2", "d3"], "o": [10, 10, 10, 10],
                         "h": [10] * 4, "l": [10] * 4, "c": [10, 9, 9, 7], "v": [1] * 4},
        }
        idx = {s: {d: i for i, d in enumerate(k["d"])} for s, k in data.items()}
        signals = [{"di": 1, "date": "d1", "sym": "sh600001", "score": 90, "patterns": ["turtle"]},
                   {"di": 1, "date": "d1", "sym": "sh600002", "score": 80, "patterns": ["turtle"]}]
        r = bt.evaluate(signals, data, ["d0", "d1", "d2", "d3"], idx, horizon=1)
        # T=d1 收盘信号 → T+1(d2) 开盘 10 买入 → T+1 收盘：+20% 与 -10%，等权均值 +5%
        self.assertEqual(r["trades"], 2)
        self.assertEqual(r["win_rate"], 50.0)
        self.assertAlmostEqual(r["avg_ret"], 5.0, places=3)
        self.assertEqual(r["active_days"], 1)
        self.assertAlmostEqual(r["total_ret"], 5.0, places=2)
        self.assertAlmostEqual(r["max_dd"], 0.0, places=3)

    def test_cost_and_score_sort(self):
        data = {
            "sh600001": {"d": ["d0", "d1", "d2"], "o": [10, 10, 10],
                         "h": [10] * 3, "l": [10] * 3, "c": [10, 12, 13], "v": [1] * 3},
            "sh600002": {"d": ["d0", "d1", "d2"], "o": [10, 10, 10],
                         "h": [10] * 3, "l": [10] * 3, "c": [10, 9, 8], "v": [1] * 3},
        }
        idx = {s: {d: i for i, d in enumerate(k["d"])} for s, k in data.items()}
        signals = [{"di": 1, "date": "d1", "sym": "sh600001", "score": 50},
                   {"di": 1, "date": "d1", "sym": "sh600002", "score": 90}]
        gross = bt.evaluate(signals, data, ["d0", "d1", "d2"], idx, 1,
                            max_per_day=1, sort_by_score=False)
        net = bt.evaluate(signals, data, ["d0", "d1", "d2"], idx, 1,
                          max_per_day=1, cost_pct=0.15, sort_by_score=True)
        self.assertAlmostEqual(gross["avg_ret"], 30.0, places=3)
        self.assertAlmostEqual(net["avg_ret"], -20.15, places=3)
        self.assertAlmostEqual(net["gross_avg"], -20.0, places=3)


class WalkForwardTest(unittest.TestCase):
    def test_split_windows_is_ordered_and_disjoint(self):
        ds = [f"2026-01-{i:02d}" for i in range(1, 31)]
        is_d, oos_d, folds = bt.split_windows(ds, is_ratio=0.65, folds=3)
        self.assertEqual(len(is_d), 19)
        self.assertEqual(len(oos_d), 11)
        self.assertEqual(set(is_d) & set(oos_d), set())
        self.assertEqual(sorted(sum(folds, [])), ds)
        self.assertEqual(len(folds), 3)

    def test_robust_pass_requires_both_segments_and_folds(self):
        good_is = {"avg_ret": 0.2}
        good_oos = {"avg_ret": 0.3, "trades": 150}
        folds = [{"avg_ret": 0.1}, {"avg_ret": -0.1}, {"avg_ret": 0.4}]
        self.assertTrue(bt.robust_pass(good_is, good_oos, folds))
        self.assertFalse(bt.robust_pass({"avg_ret": -0.1}, good_oos, folds))
        self.assertFalse(bt.robust_pass(good_is, {"avg_ret": 0.3, "trades": 10}, folds))
        self.assertFalse(bt.robust_pass(good_is, good_oos, [{"avg_ret": -0.1}] * 3))


if __name__ == "__main__":
    unittest.main(verbosity=2)
