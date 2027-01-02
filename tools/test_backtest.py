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


if __name__ == "__main__":
    unittest.main(verbosity=2)
