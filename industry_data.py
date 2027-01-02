#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""新浪申万一级行业成分映射。

行业分类变化频率低，默认缓存 7 天；完整档刷新映射，5 分钟快照档直接继承
上一版 screen.industry，不增加快照耗时。接口失败时优先回退旧缓存，绝不
阻断行情主链路。

缓存结构：
{
  "source": "新浪财经·申万一级行业",
  "generated": "YYYY-MM-DD HH:MM:SS",
  "mapping": {"600519": ["sw_spyl", "食品饮料"], ...},
  "sectors": [{"key": "sw_spyl", "name": "食品饮料", "count": 128}, ...]
}
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import astock_analyze as az

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE_FILE = os.path.join(BASE, ".astock_cache", "industry_map.json")
CATALOG_URL = "https://vip.stock.finance.sina.com.cn/q/view/SwHy.php"
HQ_URL = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/"
          "json_v2.php/Market_Center.getHQNodeData")
SOURCE = "新浪财经·申万一级行业"
TTL_SECONDS = 7 * 24 * 3600
_PRINT_LOCK = threading.Lock()


def _read_cache():
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            obj = json.load(f)
        if isinstance(obj.get("mapping"), dict) and isinstance(obj.get("sectors"), list):
            return obj
    except Exception:
        pass
    return None


def _coverage(obj, codes):
    if not obj or not codes:
        return 0.0
    mapping = obj.get("mapping") or {}
    return sum(1 for c in codes if c in mapping) / max(1, len(codes))


def _cache_is_fresh(obj, codes):
    if not obj:
        return False
    try:
        stamp = datetime.strptime(obj.get("generated", ""), "%Y-%m-%d %H:%M:%S").timestamp()
    except Exception:
        return False
    return time.time() - stamp < TTL_SECONDS and _coverage(obj, codes) >= 0.80


def parse_catalog(text):
    """解析 SwHy.php，只保留 sw_ 一级行业，排除 sw2_/sw3_ 等二三级行业。"""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("行业目录响应不是有效 JSON 对象")
    raw = json.loads(text[start:end + 1])
    out = []
    for key, value in raw.items():
        if not re.fullmatch(r"sw_[a-z]+", str(key)):
            continue
        parts = str(value).split(",")
        if len(parts) < 3 or not parts[1]:
            continue
        try:
            count = int(float(parts[2]))
        except (TypeError, ValueError):
            count = 0
        out.append({"key": key, "name": parts[1], "count": count})
    out.sort(key=lambda x: x["name"])
    if len(out) < 20:
        raise ValueError(f"一级行业数量异常: {len(out)}")
    return out


def _fetch_sector(sector):
    """按 symbol 稳定排序抓取单行业全部分页；新浪单页最多返回 100 只。"""
    node = sector["key"]
    expected = max(0, int(sector.get("count") or 0))
    rows_by_code = {}
    max_pages = max(2, (expected + 99) // 100 + 2)
    for page in range(1, min(max_pages, 15) + 1):
        url = (f"{HQ_URL}?page={page}&num=100&sort=symbol&asc=1&node={node}")
        text = az.get_with_retry(url, retries=3, encoding="gbk")
        if not text:
            raise RuntimeError(f"{sector['name']} 第{page}页无响应")
        try:
            rows = json.loads(text)
        except Exception as exc:
            raise RuntimeError(f"{sector['name']} 第{page}页解析失败") from exc
        if rows == []:
            break
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise RuntimeError(f"{sector['name']} 第{page}页响应结构异常")
        for row in rows:
            code = str(row.get("code") or "")
            if re.fullmatch(r"\d{6}", code):
                rows_by_code[code] = True
        if len(rows) < 100:
            break
    codes = sorted(rows_by_code)
    # 上游目录数可能滞后，允许小幅差异；严重缺页则视为失败并回退缓存。
    if expected >= 20 and len(codes) < expected * 0.65:
        raise RuntimeError(f"{sector['name']} 成分不足: {len(codes)}/{expected}")
    if not codes:
        raise RuntimeError(f"{sector['name']} 无成分股")
    return sector, codes


def fetch_industries(codes=None, max_workers=8):
    text = az.get_with_retry(CATALOG_URL, retries=4, encoding="gbk")
    if not text:
        raise RuntimeError("申万行业目录无响应")
    catalog = parse_catalog(text)
    mapping = {}
    sectors = []
    failures = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(_fetch_sector, s): s for s in catalog}
        for fut in as_completed(futures):
            sector = futures[fut]
            try:
                s, members = fut.result()
                sectors.append({"key": s["key"], "name": s["name"], "count": len(members)})
                for code in members:
                    mapping[code] = [s["key"], s["name"]]
            except Exception as exc:
                failures.append(f"{sector['name']}: {exc}")
    if failures:
        raise RuntimeError("；".join(failures[:4]))
    obj = {
        "source": SOURCE,
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "mapping": dict(sorted(mapping.items())),
        "sectors": sorted(sectors, key=lambda x: x["name"]),
    }
    if codes and _coverage(obj, codes) < 0.80:
        raise RuntimeError(f"行业映射覆盖率过低: {_coverage(obj, codes):.1%}")
    return obj


def load_industries(market_rows=None, force=False):
    """加载行业映射；新抓取失败时回退旧缓存，并返回 warnings。"""
    codes = sorted({str(r.get("code") or "") for r in (market_rows or []) if r.get("code")})
    cached = _read_cache()
    if not force and _cache_is_fresh(cached, codes):
        return cached, []
    try:
        obj = fetch_industries(codes=codes)
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        tmp = CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, CACHE_FILE)
        with _PRINT_LOCK:
            print(f"行业映射已更新: {len(obj['sectors'])} 个一级行业 / {len(obj['mapping'])} 只", file=sys.stderr)
        return obj, []
    except Exception as exc:
        if cached:
            with _PRINT_LOCK:
                print(f"行业映射刷新失败，回退缓存: {exc}", file=sys.stderr)
            return cached, [f"行业映射刷新失败，沿用 {cached.get('generated', '旧')} 缓存：{exc}"]
        with _PRINT_LOCK:
            print(f"行业映射不可用: {exc}", file=sys.stderr)
        return {"source": SOURCE, "generated": "", "mapping": {}, "sectors": []}, [
            f"行业映射暂不可用：{exc}；龙头工作台将在下次完整刷新后补齐"
        ]


def metadata(obj, market_rows=None):
    codes = {str(r.get("code") or "") for r in (market_rows or []) if r.get("code")}
    mapped = sum(1 for c in codes if c in (obj.get("mapping") or {}))
    return {
        "source": obj.get("source", SOURCE),
        "generated": obj.get("generated", ""),
        "count": len(obj.get("sectors") or []),
        "mapped": mapped,
        "coverage": round(mapped / len(codes) * 100, 1) if codes else 0,
    }


def enrich_downloaded_data(data, force=False):
    """供本地预览/回归脚本使用：给已有 data.json 补齐行业字段与元数据。"""
    rows = data.get("screen") or []
    obj, warnings = load_industries(rows, force=force)
    mapping = obj.get("mapping") or {}
    for row in rows:
        hit = mapping.get(str(row.get("code") or ""))
        if hit:
            row["industry_key"], row["industry"] = hit
    data["industry_meta"] = metadata(obj, rows)
    data.setdefault("warnings", []).extend(warnings)
    return data


if __name__ == "__main__":
    market = az.fetch_market_list()
    result, ws = load_industries(market, force="--refresh" in sys.argv)
    print(json.dumps({"meta": metadata(result, market), "warnings": ws}, ensure_ascii=False, indent=2))
