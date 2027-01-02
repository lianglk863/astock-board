#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成可独立打开的龙头工作台预览。

完整 Pages 版 dashboard/leader.html 会在线读取 data.json / detail.json；
本脚本把行情与每个行业量价强度前12只股票的日K嵌入单个HTML，便于离线验收。

用法：
  python tools/build_leader_preview.py --download   # 下载当前Pages快照并构建
  python tools/build_leader_preview.py              # 使用本地已有数据构建
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "dashboard"
sys.path.insert(0, str(ROOT))
import industry_data  # noqa: E402

BASE_URL = "https://lianglk863.github.io/astock-board"


def download(name):
    path = DASH / name
    url = f"{BASE_URL}/{name}"
    print(f"下载 {url}", flush=True)
    r = requests.get(url, timeout=120, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    path.write_bytes(r.content)
    return path


def safe_json(obj):
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
            .replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def add_pct20(data, detail):
    sym_map = data.get("sym_map") or {}
    dates = detail.get("dates") or []
    for row in data.get("screen") or []:
        if row.get("pct20") is not None:
            continue
        sym = sym_map.get(row.get("code"))
        arr = (detail.get("d") or {}).get(sym)
        if not arr or len(arr) < 4:
            continue
        closes = [x for x in arr[3] if x is not None and float(x) > 0]
        if len(closes) >= 21:
            row["pct20"] = (float(closes[-1]) / float(closes[-21]) - 1) * 100


def rank_map(rows, field):
    valid = sorted((s for s in rows if isinstance(s.get(field), (int, float))), key=lambda s: s[field])
    return {s["code"]: (i + 1) / len(valid) * 100 for i, s in enumerate(valid)} if valid else {}


def boot_klines(data, detail, per_sector=12):
    groups = {}
    for row in data.get("screen") or []:
        if row.get("industry_key") and row.get("industry") != "未分类":
            groups.setdefault(row["industry_key"], []).append(row)
    picked = {}
    for members in groups.values():
        ranks = {f: rank_map(members, f) for f in ("pct", "pct5", "pct10", "amount", "turnover")}
        for s in members:
            s["_preview_score"] = sum(weight * ranks[f].get(s["code"], 0) for f, weight in (
                ("pct", .30), ("pct5", .25), ("pct10", .20), ("amount", .15), ("turnover", .10)))
        members.sort(key=lambda s: s["_preview_score"], reverse=True)
        for s in members[:per_sector]:
            s.pop("_preview_score", None)
            sym = (data.get("sym_map") or {}).get(s["code"])
            arr = (detail.get("d") or {}).get(sym)
            if sym and arr:
                picked[sym] = arr
        for s in members[per_sector:]:
            s.pop("_preview_score", None)
    return {"dates": detail.get("dates") or [], "d": picked}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--download", action="store_true", help="从当前Pages下载 data.json / detail.json")
    ap.add_argument("--refresh-industry", action="store_true", help="强制更新申万行业成分")
    ap.add_argument("--output", default=str(DASH / "leader-preview.html"))
    args = ap.parse_args()
    data_path, detail_path = DASH / "data.json", DASH / "detail.json"
    if args.download or not data_path.exists():
        download("data.json")
    if args.download or not detail_path.exists():
        download("detail.json")
    data = json.loads(data_path.read_text(encoding="utf-8"))
    detail = json.loads(detail_path.read_text(encoding="utf-8"))
    industry_data.enrich_downloaded_data(data, force=args.refresh_industry)
    add_pct20(data, detail)
    data_path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    boot = boot_klines(data, detail)
    template = (DASH / "leader.html").read_text(encoding="utf-8")
    html = template.replace("const EMBEDDED_DATA = null;", "const EMBEDDED_DATA = " + safe_json(data) + ";")
    html = html.replace('const BOOT_KLINES = {"dates":[],"d":{}};', "const BOOT_KLINES = " + safe_json(boot) + ";")
    # 独立预览不包含原首页，市场总览按钮回到用户现有 Pages，避免发布后出现空链接。
    html = html.replace('href="./index.html"', f'href="{BASE_URL}/"')
    if "const EMBEDDED_DATA = null;" in html or 'const BOOT_KLINES = {"dates":[],"d":{}};' in html:
        raise RuntimeError("页面数据占位符替换失败")
    out = Path(args.output)
    out.write_text(html, encoding="utf-8")
    print(f"预览已生成: {out} ({out.stat().st_size / 1024 / 1024:.2f} MB)")
    print(f"行业: {data.get('industry_meta')}；内置K线: {len(boot['d'])} 只")


if __name__ == "__main__":
    main()
