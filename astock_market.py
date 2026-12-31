#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
astock_market.py - A 股全市场行情榜单工具

数据源: 新浪财经全市场列表接口 + 腾讯单股接口(自选股置顶)
两种用法:
  1) 全市场榜单: 按涨幅/跌幅/成交额/换手率排序 Top N，支持筛选与搜索
  2) 自选股置顶: 自选股固定在顶部，其余按榜单展示

示例:
    python3 astock_market.py                              # 涨幅榜 Top 20
    python3 astock_market.py --sort fall --top 30         # 跌幅榜 Top 30
    python3 astock_market.py --sort amount --top 20       # 成交额榜
    python3 astock_market.py --sort turnover --top 20     # 换手率榜
    python3 astock_market.py --min-amount 10 --exclude-st # 筛选: 成交额>10亿且排除ST
    python3 astock_market.py --search 茅台                 # 搜索股票
    python3 astock_market.py --pin 600519 000001 300750   # 自选股置顶 + 榜单
    python3 astock_market.py --pin 600519 000001 --sort amount --top 15
    python3 astock_market.py --json                       # JSON 输出
    python3 astock_market.py --watch 10                   # 每 10 秒刷新
"""

import argparse
import json
import math
import re
import sys
import time
import unicodedata
from datetime import datetime

try:
    import requests
except ImportError:
    sys.exit("需要 requests 库: pip install requests")

try:
    import astock  # 复用其代码规范化与单股接口
except ImportError:
    astock = None

BASE = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/"
        "json_v2.php/Market_Center.getHQNodeData")
SUGGEST = "https://suggest3.sinajs.cn/suggest/type=11,12&key="
COUNT_URL = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/"
             "json_v2.php/Market_Center.getHQNodeStockCount?node=hs_a")

# 排序键 -> (新浪字段名, 升序?)
SORT_MAP = {
    "rise": ("changepercent", 0),
    "fall": ("changepercent", 1),
    "amount": ("amount", 0),
    "turnover": ("turnoverratio", 0),
    "price": ("trade", 0),
}

MIN_INTERVAL = 0.3     # 分页请求最小间隔
CACHE_TTL = 3.0        # 页面缓存秒数
MAX_RETRIES = 3

_last_request = 0.0
_page_cache = {}       # key: (page, field, asc) -> (ts, rows)

RED, GREEN, GRAY, RESET = "\033[91m", "\033[92m", "\033[90m", "\033[0m"
SINA_HEADERS = {"Referer": "https://finance.sina.com.cn", "User-Agent": "Mozilla/5.0"}


def _rate_limit():
    global _last_request
    wait = MIN_INTERVAL - (time.monotonic() - _last_request)
    if wait > 0:
        time.sleep(wait)
    _last_request = time.monotonic()


def _sina_get(url, encoding="gbk"):
    """带限速与重试的 GET。"""
    for attempt in range(MAX_RETRIES):
        try:
            _rate_limit()
            r = requests.get(url, timeout=12, headers=SINA_HEADERS)
            r.encoding = encoding
            if r.text and r.text.strip():
                return r.text
        except Exception as e:
            print(f"警告: 请求失败({attempt + 1}/{MAX_RETRIES}): {e}", file=sys.stderr)
        if attempt < MAX_RETRIES - 1:
            time.sleep(0.5 * (2 ** attempt))
    return None


def fetch_page(page, field, asc, use_cache=True):
    """拉取一页全市场数据，返回原始 dict 列表。"""
    key = (page, field, asc)
    if use_cache and key in _page_cache:
        ts, rows = _page_cache[key]
        if time.monotonic() - ts < CACHE_TTL:
            return rows
    num = 100
    url = (f"{BASE}?page={page}&num={num}&sort={field}&asc={asc}&node=hs_a")
    text = _sina_get(url)
    if not text:
        return []
    try:
        rows = json.loads(text)
    except Exception as e:
        print(f"警告: 解析第 {page} 页失败: {e}", file=sys.stderr)
        return []
    if not isinstance(rows, list):
        print(f"警告: 第 {page} 页响应非列表(type={type(rows).__name__})，已跳过", file=sys.stderr)
        return []
    rows = [r for r in rows if isinstance(r, dict) and r.get("symbol") and r.get("code")]
    _page_cache[key] = (time.monotonic(), rows)
    return rows


def to_stock(r):
    """把新浪行转成统一结构。"""
    r = r if isinstance(r, dict) else {}
    def num(k, default=0.0):
        try:
            return float(r.get(k, default))
        except (ValueError, TypeError):
            return default
    prev = num("settlement")
    high, low = num("high"), num("low")
    amplitude = ((high - low) / prev * 100) if prev else 0.0
    return {
        "symbol": r.get("symbol", ""), "code": r.get("code", ""),
        "name": r.get("name", ""), "price": num("trade"),
        "change": num("pricechange"), "pct": num("changepercent"),
        "open": num("open"), "high": high, "low": low, "prev_close": prev,
        "amount": num("amount"), "volume": num("volume"),
        "turnover": num("turnoverratio"), "pe": num("per"), "pb": num("pb"),
        "mktcap": num("mktcap"), "nmc": num("nmc"), "amplitude": amplitude,
        "time": r.get("ticktime", ""),
    }


def astock_to_stock(a):
    """把 astock 的单股结构转成统一结构。"""
    def g(k, d=0.0):
        v = a.get(k)
        return v if v is not None else d
    prev = g("prev_close")
    high, low = g("high"), g("low")
    amplitude = ((high - low) / prev * 100) if prev else 0.0
    return {
        "symbol": a.get("market", "") + a.get("code", ""),
        "code": a.get("code", ""), "name": a.get("name", ""),
        "price": g("price"), "change": g("change"), "pct": g("pct"),
        "open": g("open"), "high": high, "low": low, "prev_close": prev,
        "amount": g("amount_wan") * 10000, "volume": g("volume_hand") * 100,
        "turnover": g("turnover"), "pe": g("pe"), "pb": g("pb"),
        "mktcap": g("total_mv") * 10000, "nmc": g("float_mv") * 10000,
        "amplitude": amplitude, "time": a.get("time", ""),
    }


def fetch_pinned(codes):
    """通过腾讯单股接口拉取自选股。"""
    if astock is None or not codes:
        return []
    normalized = []
    for raw in codes:
        c = astock.normalize(raw)
        if c and c not in normalized:
            normalized.append(c)
    data = astock.fetch(normalized)
    return [astock_to_stock(a) for a in data]


def search_stocks(keyword):
    """用新浪搜索建议按名称/代码检索，再拉实时行情。"""
    url = SUGGEST + requests.utils.quote(keyword, encoding="utf-8")
    text = _sina_get(url)
    if not text:
        return []
    m = re.search(r'="(.*)"', text, re.S)
    if not m:
        return []
    codes = []
    for item in m.group(1).split(";"):
        parts = item.split(",")
        if len(parts) >= 4 and re.match(r"^(sh|sz|bj)\d{6}$", parts[3]):
            codes.append(parts[3])
    if not codes:
        return []
    if astock is None:
        return []
    return [astock_to_stock(a) for a in astock.fetch(codes)]


def market_count():
    text = _sina_get(COUNT_URL)
    if text:
        m = re.search(r'"(\d+)"', text)
        if m:
            return int(m.group(1))
    return None


def disp_width(s):
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in str(s))


def pad(s, width, align="left"):
    s = str(s)
    space = max(0, width - disp_width(s))
    return (" " * space + s) if align == "right" else (s + " " * space)


def colorize(s, value, enabled):
    if not enabled or value is None:
        return s
    c = RED if value > 0 else GREEN if value < 0 else GRAY
    return f"{c}{s}{RESET}"


def fmt(v, digits=2, sign=False):
    if v is None:
        return "-"
    return f"{v:+,.{digits}f}" if sign else f"{v:,.{digits}f}"


COLS = [
    ("#", 4, "right"), ("名称", 12, "left"), ("代码", 9, "left"),
    ("现价", 10, "right"), ("涨跌", 9, "right"), ("涨跌幅", 9, "right"),
    ("成交额(亿)", 11, "right"), ("换手%", 7, "right"),
    ("振幅%", 7, "right"), ("市盈", 8, "right"), ("时间", 10, "left"),
]


def print_table(rows, color=True, pinned_codes=None):
    pinned_codes = set(pinned_codes or [])
    header = "  ".join(pad(t, w, a) for t, w, a in COLS)
    print(header)
    print("-" * disp_width(header))
    for idx, s in enumerate(rows, 1):
        is_pin = s["code"] in pinned_codes
        mark = "★" if is_pin else str(idx)
        name = s["name"] + (" *" if is_pin else "")
        cells = {
            "#": pad(mark, 4, "right"),
            "名称": pad(name, 12, "left"),
            "代码": pad(s["code"], 9, "left"),
            "现价": pad(fmt(s["price"]), 10, "right"),
            "涨跌": pad(fmt(s["change"], sign=True), 9, "right"),
            "涨跌幅": pad(fmt(s["pct"], sign=True) + "%", 9, "right"),
            "成交额(亿)": pad(fmt(s["amount"] / 1e8), 11, "right"),
            "换手%": pad(fmt(s["turnover"]), 7, "right"),
            "振幅%": pad(fmt(s["amplitude"]), 7, "right"),
            "市盈": pad(fmt(s["pe"]) if s["pe"] else "-", 8, "right"),
            "时间": pad(s["time"][-8:] if len(s["time"]) >= 8 else s["time"], 10, "left"),
        }
        parts = []
        for title, _, _ in COLS:
            text = cells[title]
            if title in ("涨跌", "涨跌幅", "现价"):
                text = colorize(text, s["change"] if title != "涨跌幅" else s["pct"], color)
            parts.append(text)
        print("  ".join(parts))


def apply_filters(rows, args):
    out = []
    for s in rows:
        if args.exclude_st and ("ST" in s["name"].upper() or "退" in s["name"]):
            continue
        if args.min_pct is not None and s["pct"] < args.min_pct:
            continue
        if args.max_pct is not None and s["pct"] > args.max_pct:
            continue
        if args.min_amount is not None and s["amount"] / 1e8 < args.min_amount:
            continue
        if args.market:
            mk = s["symbol"][:2]
            if mk not in args.market:
                continue
        out.append(s)
    return out


def main():
    global MIN_INTERVAL
    ap = argparse.ArgumentParser(description="A 股全市场行情榜单工具 (数据源: 新浪财经)")
    ap.add_argument("--sort", choices=list(SORT_MAP), default="rise",
                    help="排序: rise涨幅/fall跌幅/amount成交额/turnover换手率/price价格 (默认 rise)")
    ap.add_argument("--top", type=int, default=20, help="榜单条数 (默认 20)")
    ap.add_argument("--pin", nargs="+", metavar="CODE", help="自选股代码置顶显示")
    ap.add_argument("--search", metavar="KEY", help="按名称/代码搜索股票")
    ap.add_argument("--min-pct", type=float, help="最低涨幅%%")
    ap.add_argument("--max-pct", type=float, help="最高涨幅%%")
    ap.add_argument("--min-amount", type=float, help="最低成交额(亿元)")
    ap.add_argument("--market", nargs="+", choices=["sh", "sz", "bj"], help="板块筛选")
    ap.add_argument("--exclude-st", action="store_true", help="排除 ST 与退市股")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    ap.add_argument("--watch", type=int, metavar="SEC", help="每 SEC 秒刷新")
    ap.add_argument("--no-color", action="store_true", help="关闭颜色")
    ap.add_argument("--min-interval", type=float, default=MIN_INTERVAL, metavar="SEC",
                    help=f"分页请求最小间隔(默认 {MIN_INTERVAL})")
    args = ap.parse_args()
    MIN_INTERVAL = max(0.1, args.min_interval)
    color = not args.no_color and not args.json
    args.top = max(1, args.top)

    def build():
        # 搜索模式: 直接返回命中结果
        if args.search:
            rows = search_stocks(args.search)
            label = f"搜索「{args.search}」结果"
            return rows, [], label

        field, asc = SORT_MAP[args.sort]
        # 有筛选时多拉几页，保证过滤后仍有足够条数
        need = args.top
        if any([args.min_pct is not None, args.max_pct is not None,
                args.min_amount is not None, args.market, args.exclude_st]):
            need = args.top * 5
        pages = max(1, math.ceil(need / 100))
        pages = min(pages, 60)

        raw = []
        for p in range(1, pages + 1):
            chunk = fetch_page(p, field, asc)
            if not chunk:
                break
            raw.extend(chunk)
        rows = [to_stock(r) for r in raw]

        pinned = []
        if args.pin:
            pinned = fetch_pinned(args.pin)
            pin_codes = {s["code"] for s in pinned}
            rows = [s for s in rows if s["code"] not in pin_codes]

        rows = apply_filters(rows, args)

        # 换手率/价格等若筛选后不足，本地再按当前排序键兜底排序
        if args.sort in ("fall",):
            rows.sort(key=lambda s: s["pct"])
        elif args.sort in ("rise", "turnover", "price", "amount"):
            key = {"rise": "pct", "fall": "pct", "turnover": "turnover",
                   "price": "price", "amount": "amount"}[args.sort]
            rows.sort(key=lambda s: s[key], reverse=True)

        rows = rows[:args.top]
        names = {"rise": "涨幅榜", "fall": "跌幅榜", "amount": "成交额榜",
                 "turnover": "换手率榜", "price": "价格榜"}
        label = f"全市场{names[args.sort]} Top {args.top}"
        return rows, pinned, label

    def run_once():
        rows, pinned, label = build()
        if args.json:
            print(json.dumps({"label": label, "pinned": pinned, "list": rows},
                             ensure_ascii=False, indent=2))
            return
        print(f"\n{label}")
        if pinned:
            print_table(pinned, color=color, pinned_codes=[s["code"] for s in pinned])
            print("  " + "-" * 20)
        if rows:
            print_table(rows, color=color, pinned_codes=[s["code"] for s in pinned])
        else:
            print("没有符合条件的股票")
        total = market_count()
        ts = (rows or pinned)[0]["time"] if (rows or pinned) else ""
        print(f"\n数据源: 新浪财经  |  全市场 {total or '~'} 只  |  报价时间: {ts or '未知'}"
              f"  |  {datetime.now():%H:%M:%S} 获取")
        if ts and ts[:10] != datetime.now().strftime("%Y-%m-%d"):
            print("提示: 当前非交易日或已收盘，显示的是最近一次行情。")

    if args.watch:
        try:
            while True:
                print("\033[2J\033[H", end="") if color else None
                run_once()
                print(f"\n(每 {args.watch} 秒刷新 | Ctrl+C 退出)")
                time.sleep(args.watch)
        except KeyboardInterrupt:
            print("\n已退出")
    else:
        run_once()


if __name__ == "__main__":
    main()
