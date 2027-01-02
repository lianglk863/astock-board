#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多源冗余与接口契约校验的离线回归测试（不访问网络）。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = str(Path(__file__).resolve().parents[1])
sys.path.insert(0, ROOT)

import astock_analyze as az
import index_data
import market_fallback as fb
import public_content as pc
import source_health as sh


def fake_market(n=5100):
    return [{"symbol": f"sh{600000 + i:06d}", "code": f"{600000 + i:06d}",
             "name": f"测试{i}", "trade": 10.0 + i * 0.001} for i in range(n)]


class ContractTest(unittest.TestCase):
    def test_accepts_valid_rows(self):
        ok, detail = sh.check_contract(fake_market(100), min_rows=50, positive_field="trade")
        self.assertTrue(ok, detail)

    def test_rejects_short_dirty_and_duplicate(self):
        self.assertFalse(sh.check_contract([], min_rows=10)[0])
        self.assertFalse(sh.check_contract(["not-dict"] * 20, min_rows=10)[0])
        dup = [{"symbol": "sh600000", "trade": 10.0}] * 20
        self.assertFalse(sh.check_contract(dup, min_rows=10)[0])
        zero = [{"symbol": f"sh{600000 + i}", "trade": 0} for i in range(20)]
        self.assertFalse(sh.check_contract(zero, min_rows=10, positive_field="trade")[0])

    def test_health_registry_counts(self):
        reg = sh.HealthRegistry()
        reg.record("unit_src", True, 12, 100)
        reg.record("unit_src", False, 30, 0, "timeout")
        s = reg.summary()["sources"]["unit_src"]
        self.assertEqual((s["attempts"], s["ok"], s["fail"]), (2, 1, 1))
        self.assertFalse(s["last_ok"])


class MappingTest(unittest.TestCase):
    def test_eastmoney_row_to_sina(self):
        row = fb.em_row_to_sina({
            "f12": "600519", "f14": "贵州茅台", "f2": 1568.0, "f3": 0.5,
            "f4": 7.8, "f5": 28825, "f6": 4513419388.0, "f8": 0.23,
            "f18": 1560.2, "f20": 1970000000000, "f21": 1970000000000,
        })
        self.assertEqual(row["symbol"], "sh600519")
        self.assertEqual(row["pricechange"], 7.8)
        self.assertEqual(row["volume"], 2882500)
        self.assertEqual(row["mktcap"], 197000000.0)
        self.assertEqual(row["_source"], "eastmoney_clist")


class FallbackTest(unittest.TestCase):
    def test_sina_failure_switches_to_eastmoney(self):
        backup = fake_market(5100)
        with patch.object(az, "_fetch_sina_market_list", return_value=[]), \
             patch.object(fb, "fetch_eastmoney_market", return_value=backup):
            rows = az.fetch_market_list()
        self.assertEqual(len(rows), 5100)
        self.assertTrue(az.LAST_FETCH_STATS["fallback_used"])
        self.assertEqual(az.LAST_FETCH_STATS["source"], "eastmoney_clist")

    def test_sina_success_keeps_primary(self):
        primary = fake_market(5200)
        with patch.object(az, "_fetch_sina_market_list", return_value=primary), \
             patch.object(fb, "fetch_eastmoney_market", side_effect=AssertionError("不应调用备用")):
            rows = az.fetch_market_list()
        self.assertIs(rows, primary)
        self.assertFalse(az.LAST_FETCH_STATS["fallback_used"])

    def test_index_kline_falls_back_to_tencent(self):
        bars = [{"day": f"2026-01-{i:02d}", "close": 3000.0 + i} for i in range(1, 31)]
        with patch.object(index_data, "_fetch_kline_sina", side_effect=ValueError("sina down")), \
             patch.object(index_data, "_fetch_kline_tencent", return_value=bars):
            got = index_data._fetch_kline("sh000001")
        self.assertEqual(got, bars)
        self.assertTrue(sh.HEALTH.summary()["sources"]["index_kline_tencent"]["last_ok"])


class PublicContentTest(unittest.TestCase):
    def test_long_content_clipped_with_source(self):
        obj = {"resonance": {"news": [{"title": "标题", "content": "甲" * 300}]},
               "summary": {"count": 5}}
        pc.sanitize_public(obj)
        item = obj["resonance"]["news"][0]
        self.assertTrue(item["summary_only"])
        self.assertEqual(item["source_url"], pc.CLS_ORIGIN)
        self.assertLessEqual(len(item["content"]), pc.LIMIT + len(pc.SUFFIX))
        self.assertIn("摘要", item["content"])
        self.assertEqual(obj["summary"]["count"], 5)

    def test_short_content_untouched(self):
        obj = {"content": "短文本"}
        pc.sanitize_public(obj)
        self.assertEqual(obj["content"], "短文本")
        self.assertNotIn("summary_only", obj)


if __name__ == "__main__":
    unittest.main(verbosity=2)
