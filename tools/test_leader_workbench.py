#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""龙头工作台核心数据逻辑的离线回归测试（不访问网络）。"""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import industry_data
import build_leader_preview as preview


class IndustryCatalogTest(unittest.TestCase):
    def test_only_first_level_industries(self):
        raw = {f"sw_{chr(97 + i) * 2}": f"sw_{chr(97 + i) * 2},行业{i},10,0" for i in range(20)}
        raw.update({"sw_dz": "sw_dz,电子,525,0", "sw_tx": "sw_tx,通信,120,0",
                    "sw2_dzq": "sw2_dzq,电子器件,20,0", "sw3_chip": "sw3_chip,芯片,10,0"})
        rows = industry_data.parse_catalog("var x=" + json.dumps(raw, ensure_ascii=False))
        self.assertEqual(len(rows), 22)
        self.assertEqual({r["name"] for r in rows if r["key"] in ("sw_dz", "sw_tx")}, {"电子", "通信"})
        self.assertFalse(any(r["key"].startswith(("sw2_", "sw3_")) for r in rows))

    def test_invalid_catalog_is_rejected(self):
        with self.assertRaises(ValueError):
            industry_data.parse_catalog("not-json")

    def test_sector_pagination_and_dedup(self):
        sector = {"key": "sw_tx", "name": "通信", "count": 101}
        page1 = [{"code": f"{i:06d}"} for i in range(100)]
        page2 = [{"code": "000099"}, {"code": "300502"}]

        def fake_get(url, retries=3, encoding="gbk"):
            if "page=1" in url:
                return json.dumps(page1)
            if "page=2" in url:
                return json.dumps(page2)
            return "[]"

        with patch.object(industry_data.az, "get_with_retry", side_effect=fake_get):
            _, codes = industry_data._fetch_sector(sector)
        self.assertEqual(len(codes), 101)
        self.assertIn("300502", codes)


class PreviewDataTest(unittest.TestCase):
    def test_pct20_uses_twenty_trading_days(self):
        data = {"sym_map": {"300502": "sz300502"}, "screen": [{"code": "300502", "pct20": None}]}
        detail = {"dates": [], "d": {"sz300502": [[], [], [], list(range(1, 22)), []]}}
        preview.add_pct20(data, detail)
        self.assertAlmostEqual(data["screen"][0]["pct20"], (21 / 1 - 1) * 100)

    def test_boot_contains_only_available_klines(self):
        rows = []
        for i in range(15):
            rows.append({"code": f"{i:06d}", "industry_key": "sw_tx", "industry": "通信",
                         "pct": i, "pct5": i, "pct10": i, "amount": i, "turnover": i})
        data = {"screen": rows, "sym_map": {f"{i:06d}": f"sz{i:06d}" for i in range(15)}}
        arr = [[1], [2], [1], [1, 2], [100]]
        detail = {"dates": ["d1", "d2"], "d": {"sz000014": arr, "sz000013": arr}}
        boot = preview.boot_klines(data, detail, per_sector=12)
        self.assertEqual(set(boot["d"]), {"sz000014", "sz000013"})
        self.assertNotIn("_preview_score", data["screen"][0])

    def test_snapshot_inherits_industry_and_pct20(self):
        import snapshot_data
        self.assertIn("industry", snapshot_data.INHERIT_SCREEN_FIELDS)
        self.assertIn("industry_key", snapshot_data.INHERIT_SCREEN_FIELDS)
        self.assertIn("pct20", snapshot_data.INHERIT_SCREEN_FIELDS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
