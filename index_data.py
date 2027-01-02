#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
index_data.py - 真实指数点位与均线窗口（供主线龙头工作台 02 确认条件使用）。

数据源：新浪财经指数日K（CN_MarketDataService.getKLineData）+ 指数实时快照（hq.sinajs.cn）。
与项目其余行情链路一致，仅依赖 requests；抓取失败显式降级，不伪造点位、不阻断发布。

输出字段（写入 data.json 的 indices 键）：
  source     数据源说明
  generated  北京时间生成时间
  trade_date 指数日K最新交易日
  default    默认参考指数代码
  items      {code: {name, date, close, pct, ma5, ma10, ma20,
                     above_ma5, above_ma20, ma5_above_ma20, window_ok}}
  warnings   抓取异常说明
"""
import json
import math
import re
import sys
from datetime import datetime, timedelta, timezone

import requests

BJ_TZ = timezone(timedelta(hours=8))
KLINE_URL = ("https://quotes.sina.cn/cn/api/json_v2.php/"
             "CN_MarketDataService.getKLineData?symbol={sym}&scale=240&ma=no&datalen=60")
QUOTE_URL = "https://hq.sinajs.cn/list={syms}"
TX_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,,,60,qfq"
HEADERS = {"Referer": "https://finance.sina.com.cn", "User-Agent": "Mozilla/5.0"}
TX_HEADERS = {"Referer": "https://gu.qq.com", "User-Agent": "Mozilla/5.0"}
TIMEOUT = (5, 12)
DEFAULT_INDEX = "sh000001"
MAX_STALE_DAYS = 5
INDICES = [
    ("sh000001", "上证指数"),
    ("sh000300", "沪深300"),
    ("sh000010", "上证180"),
    ("sh000016", "上证50"),
    ("sh000903", "中证100"),
    ("sz399001", "深证成指"),
    ("sz399006", "创业板指"),
    ("sz399673", "创业板50"),
    ("sh000905", "中证500"),
    ("sh000852", "中证1000"),
    ("sz399303", "国证2000"),
    ("sh000688", "科创50"),
    ("bj899050", "北证50"),
]


def _is_trade_session():
    """北京时间周一至周五 09:30-15:05 视为盘中，可用实时点位覆盖/补当日 bar。"""
    now = datetime.now(BJ_TZ)
    if now.weekday() >= 5:
        return False
    hm = now.hour * 60 + now.minute
    return 9 * 60 + 30 <= hm <= 15 * 60 + 5


def _clean(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _ma(closes, n):
    if len(closes) < n:
        return None
    seg = closes[-n:]
    if any(x is None for x in seg):
        return None
    return round(sum(seg) / n, 3)


def _day(s):
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d")
    except ValueError:
        return None


def _fetch_kline_sina(sym):
    r = requests.get(KLINE_URL.format(sym=sym), headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    rows = r.json()
    if not isinstance(rows, list):
        raise ValueError("日K响应不是列表")
    out = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        day = str(item.get("day") or "")[:10]
        close = _clean(item.get("close"))
        if len(day) == 10 and close is not None and close > 0:
            out.append({"day": day, "close": close})
    out.sort(key=lambda x: x["day"])
    if len(out) < 21:
        raise ValueError(f"有效日K仅 {len(out)} 根")
    return out


def _fetch_kline_tencent(sym):
    """新浪日K失败时的备用源：腾讯前复权日K（列序 [日期,开,收,高,低,量]）。"""
    r = requests.get(TX_KLINE_URL.format(sym=sym), headers=TX_HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    d = r.json()
    node = ((d.get("data") or {}).get(sym) or {}) if isinstance(d, dict) else {}
    raw = node.get("qfqday") or node.get("day") or []
    if not isinstance(raw, list):
        raise ValueError("腾讯日K响应不是列表")
    out = []
    for item in raw:
        if not isinstance(item, list) or len(item) < 3:
            continue
        day = str(item[0])[:10]
        close = _clean(item[2])
        if len(day) == 10 and close is not None and close > 0:
            out.append({"day": day, "close": close})
    out.sort(key=lambda x: x["day"])
    if len(out) < 21:
        raise ValueError(f"腾讯有效日K仅 {len(out)} 根")
    return out


def _fetch_kline(sym):
    """主源新浪 → 备用腾讯，并记入 source_health 台账。"""
    import time as _t
    try:
        import source_health as _sh
    except ImportError:
        _sh = None
    t0 = _t.monotonic()
    try:
        out = _fetch_kline_sina(sym)
        if _sh:
            _sh.HEALTH.record("index_kline_sina", True, round((_t.monotonic() - t0) * 1000), len(out))
        return out
    except Exception as e:
        if _sh:
            _sh.HEALTH.record("index_kline_sina", False, round((_t.monotonic() - t0) * 1000), 0, f"{type(e).__name__}: {e}")
        t1 = _t.monotonic()
        try:
            out = _fetch_kline_tencent(sym)
            if _sh:
                _sh.HEALTH.record("index_kline_tencent", True, round((_t.monotonic() - t1) * 1000), len(out),
                                  contract=f"备用接管 {sym}")
            return out
        except Exception as e2:
            if _sh:
                _sh.HEALTH.record("index_kline_tencent", False, round((_t.monotonic() - t1) * 1000), 0,
                                  f"{type(e2).__name__}: {e2}")
            raise e


def _fetch_realtime(syms):
    """返回 {sym: 最新点位}；实时源异常时返回空字典。"""
    try:
        r = requests.get(QUOTE_URL.format(syms=",".join("s_" + s for s in syms)),
                         headers=HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
        text = r.content.decode("gbk", errors="replace")
    except Exception:
        return {}
    out = {}
    for m in re.finditer(r'hq_str_s_([a-z0-9]+)="([^"]*)"', text):
        sym, body = m.group(1), m.group(2)
        parts = body.split(",")
        if len(parts) >= 3:
            price = _clean(parts[1])
            if price is not None and price > 0:
                out[sym] = price
    return out


def _summarize(name, rows):
    closes = [x["close"] for x in rows]
    last, prev = closes[-1], closes[-2]
    ma5, ma10, ma20 = _ma(closes, 5), _ma(closes, 10), _ma(closes, 20)
    pct = round((last / prev - 1) * 100, 3) if prev else None
    above_ma5 = ma5 is not None and last > ma5
    above_ma20 = ma20 is not None and last > ma20
    window_ok = bool(above_ma5 and above_ma20 and pct is not None and pct >= 0)
    return {
        "name": name,
        "date": rows[-1]["day"],
        "close": round(last, 3),
        "pct": pct,
        "ma5": ma5,
        "ma10": ma10,
        "ma20": ma20,
        "above_ma5": above_ma5,
        "above_ma20": above_ma20,
        "ma5_above_ma20": bool(ma5 is not None and ma20 is not None and ma5 > ma20),
        "window_ok": window_ok,
    }


def build():
    warnings = []
    items = {}
    fetched = {}
    syms = [s for s, _ in INDICES]
    realtime = _fetch_realtime(syms) if _is_trade_session() else {}
    today = datetime.now(BJ_TZ).strftime("%Y-%m-%d")
    for sym, name in INDICES:
        try:
            rows = _fetch_kline(sym)
            if sym in realtime:
                price = realtime[sym]
                if rows[-1]["day"] == today:
                    rows[-1]["close"] = price
                elif _is_trade_session():
                    rows.append({"day": today, "close": price})
            if len(rows) < 21:
                raise ValueError("补充实时点位后日K不足 21 根")
            fetched[sym] = (name, rows)
        except Exception as e:
            warnings.append(f"指数 {name}({sym}) 获取失败（{type(e).__name__}: {e}）")
    # 新鲜度门禁：剔除长期停更的指数源（例如返回数年前历史的旧代码），避免陈旧点位进入 02 窗口
    dates = [r[-1]["day"] for _, r in fetched.values()]
    ref_date = max(dates) if dates else ""
    ref_day = _day(ref_date)
    for sym, (name, rows) in fetched.items():
        day = _day(rows[-1]["day"])
        if ref_day and day and (ref_day - day).days > MAX_STALE_DAYS:
            warnings.append(f"指数 {name}({sym}) 日K最新 {rows[-1]['day']} 滞后于参考 {ref_date} 超 {MAX_STALE_DAYS} 天，已排除")
            continue
        items[sym] = _summarize(name, rows)
    trade_date = max((v["date"] for v in items.values()), default="")
    if DEFAULT_INDEX not in items and items:
        warnings.append("默认参考指数不可用，前端需显式选择可用指数")
    if not items:
        warnings.append("全部真实指数点位获取失败，02 确认的指数窗口条件将不通过")
    return {
        "source": "新浪财经·指数日K与实时点位",
        "generated": datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "trade_date": trade_date,
        "default": DEFAULT_INDEX,
        "items": items,
        "warnings": warnings,
    }


if __name__ == "__main__":
    res = build()
    print(json.dumps(res, ensure_ascii=False, indent=2))
    sys.exit(1 if not res["items"] else 0)
