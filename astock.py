#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
astock.py - A 股实时行情小工具

基于腾讯行情接口 (qt.gtimg.cn)，无需 token，支持沪深京 A 股、指数。
用法:
    python3 astock.py 600519                 # 单只股票
    python3 astock.py 600519 000001 300750   # 多只
    python3 astock.py 上证指数 创业板指 沪深300 # 指数(中文别名)
    python3 astock.py 600519 --detail        # 详细字段
    python3 astock.py 600519 --json          # JSON 输出
    python3 astock.py 600519 --watch 3       # 每 3 秒刷新
    python3 astock.py 600519 --no-color      # 关闭颜色

内置保护: 全局最小请求间隔 + 失败退避重试 + 短时结果缓存，降低被限流风险。
"""

import argparse
import json
import re
import sys
import time
import unicodedata
from datetime import datetime

try:
    import requests
except ImportError:
    sys.exit("需要 requests 库: pip install requests")

API = "https://qt.gtimg.cn/q="

# ---- 限流保护配置 ----
MIN_INTERVAL = 1.0     # 任意两次网络请求之间的最小间隔（秒）
CACHE_TTL = 2.0        # 结果缓存有效期（秒）
MAX_RETRIES = 3        # 单次请求失败后的最大重试次数

_last_request_time = 0.0   # 上次发起请求的单调时间
_cache = {}                # key: tuple(codes) -> (缓存时间, 结果列表)

# 常用指数 / 名称别名
ALIASES = {
    "上证指数": "sh000001", "沪指": "sh000001", "大盘": "sh000001", "上证": "sh000001",
    "深证成指": "sz399001", "深成指": "sz399001",
    "创业板指": "sz399006", "创业板": "sz399006",
    "科创50": "sh000688", "沪深300": "sh000300", "沪深300指数": "sh000300",
    "上证50": "sh000016", "中证500": "sh000905", "中证1000": "sh000852",
    "北证50": "bj899050",
}

RED, GREEN, GRAY, RESET = "\033[91m", "\033[92m", "\033[90m", "\033[0m"


def normalize(code: str):
    """把用户输入规范化为 sh600519 形式；无法识别返回 None。"""
    code = code.strip()
    if not code:
        return None
    if code in ALIASES:
        return ALIASES[code]
    if code.lower() in ALIASES:
        return ALIASES[code.lower()]
    m = re.match(r"^(sh|sz|bj)(\d{6})$", code, re.I)
    if m:
        return m.group(1).lower() + m.group(2)
    if re.match(r"^\d{6}$", code):
        p = code[0]
        if p == "6":
            return "sh" + code
        if p in "03":
            return "sz" + code
        if p in "48":
            return "bj" + code
        if p == "9":
            return "sh" + code  # 沪市 B 股
        if p == "2":
            return "sz" + code  # 深市 B 股
        return "sh" + code
    return None


def _rate_limit():
    """全局限速：保证任意两次网络请求之间至少间隔 MIN_INTERVAL 秒。"""
    global _last_request_time
    wait = MIN_INTERVAL - (time.monotonic() - _last_request_time)
    if wait > 0:
        time.sleep(wait)
    _last_request_time = time.monotonic()


def _parse_quote(text, results):
    """解析腾讯行情文本，把结果追加到 results。"""
    for line in text.split(";"):
        line = line.strip()
        if not line.startswith("v_"):
            continue
        m = re.match(r'v_(\w+)="(.*)"', line)
        if not m:
            continue
        full_code, payload = m.group(1), m.group(2)
        f = payload.split("~")
        if len(f) < 35:
            continue
        try:
            price = float(f[3])
            prev = float(f[4])
            change = float(f[31]) if len(f) > 31 and f[31] else 0.0
            pct = float(f[32]) if len(f) > 32 and f[32] else 0.0
        except ValueError:
            continue
        results.append({
            "code": f[2],
            "market": full_code[:2],
            "name": f[1],
            "price": price,
            "prev_close": prev,
            "open": _f(f, 5),
            "change": change,
            "pct": pct,
            "high": _f(f, 33),
            "low": _f(f, 34),
            "volume_hand": _f(f, 36),           # 手
            "amount_wan": _f(f, 37),            # 万元
            "turnover": _f(f, 38),              # 换手率 %
            "pe": _f(f, 39),                    # 市盈率 TTM
            "amplitude": _f(f, 43),             # 振幅 %
            "float_mv": _f(f, 44),              # 流通市值(亿)
            "total_mv": _f(f, 45),              # 总市值(亿)
            "pb": _f(f, 46),                    # 市净率
            "limit_up": _f(f, 47),
            "limit_down": _f(f, 48),
            "time": _time(f[30]) if len(f) > 30 else "",
        })


def fetch(codes, use_cache=True):
    """批量拉取行情，内置限速 / 失败退避重试 / 短时缓存。"""
    key = tuple(codes)

    # 1) 命中缓存直接返回，避免重复请求
    if use_cache and key in _cache:
        ts, data = _cache[key]
        if time.monotonic() - ts < CACHE_TTL and data:
            return data

    results = []
    for i in range(0, len(codes), 50):
        batch = codes[i:i + 50]
        url = API + ",".join(batch)
        text = None
        for attempt in range(MAX_RETRIES):
            try:
                _rate_limit()
                r = requests.get(url, timeout=10,
                                 headers={"User-Agent": "Mozilla/5.0"})
                r.encoding = "gbk"
                candidate = r.text
                # 有效响应必须包含数据行；空数据往往是被限流或临时故障
                if candidate and "v_" in candidate:
                    text = candidate
                    break
                print(f"警告: 第 {attempt + 1} 次请求返回空数据，可能触发限流",
                      file=sys.stderr)
            except Exception as e:
                print(f"警告: 第 {attempt + 1} 次请求失败: {e}", file=sys.stderr)
            if attempt < MAX_RETRIES - 1:
                time.sleep(0.5 * (2 ** attempt))  # 退避: 0.5s, 1s, 2s
        if not text:
            print(f"错误: 重试 {MAX_RETRIES} 次仍未获取到 {','.join(batch)} 的行情",
                  file=sys.stderr)
            continue
        _parse_quote(text, results)

    if results:
        _cache[key] = (time.monotonic(), results)
    return results


def _f(f, idx):
    try:
        return float(f[idx]) if idx < len(f) and f[idx] != "" else None
    except (ValueError, IndexError):
        return None


def _time(s):
    if len(s) >= 14 and s.isdigit():
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}:{s[12:14]}"
    return s


def disp_width(s):
    w = 0
    for ch in str(s):
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


def pad(s, width, align="left"):
    s = str(s)
    space = max(0, width - disp_width(s))
    return (" " * space + s) if align == "right" else (s + " " * space)


def colorize(s, value, enabled):
    if not enabled or value is None:
        return s
    c = RED if value > 0 else GREEN if value < 0 else GRAY
    return f"{c}{s}{RESET}"


def fmt_num(v, digits=2):
    if v is None:
        return "-"
    return f"{v:,.{digits}f}"


def print_table(data, detail=False, color=True):
    if detail:
        cols = [
            ("名称", 12, "left"), ("代码", 9, "left"), ("现价", 10, "right"),
            ("涨跌", 9, "right"), ("涨跌幅", 9, "right"), ("今开", 9, "right"),
            ("昨收", 9, "right"), ("最高", 9, "right"), ("最低", 9, "right"),
            ("成交量(万手)", 13, "right"), ("成交额(亿)", 11, "right"),
            ("换手%", 7, "right"), ("市盈", 8, "right"), ("振幅%", 7, "right"),
            ("时间", 19, "left"),
        ]
    else:
        cols = [
            ("名称", 12, "left"), ("代码", 9, "left"), ("现价", 10, "right"),
            ("涨跌", 9, "right"), ("涨跌幅", 9, "right"), ("今开", 9, "right"),
            ("最高", 9, "right"), ("最低", 9, "right"), ("成交额(亿)", 11, "right"),
            ("时间", 19, "left"),
        ]

    def row_text(item):
        def g(key):
            return item.get(key)
        cells = {
            "名称": item["name"], "代码": item["code"],
            "现价": fmt_num(item["price"]),
            "涨跌": fmt_num(g("change")),
            "涨跌幅": (f"{g('pct'):+.2f}%" if g("pct") is not None else "-"),
            "今开": fmt_num(g("open")), "昨收": fmt_num(g("prev_close")),
            "最高": fmt_num(g("high")), "最低": fmt_num(g("low")),
            "成交量(万手)": (fmt_num(g("volume_hand") / 10000) if g("volume_hand") is not None else "-"),
            "成交额(亿)": (fmt_num(g("amount_wan") / 10000) if g("amount_wan") is not None else "-"),
            "换手%": (fmt_num(g("turnover")) if g("turnover") is not None else "-"),
            "市盈": (fmt_num(g("pe")) if g("pe") is not None else "-"),
            "振幅%": (fmt_num(g("amplitude")) if g("amplitude") is not None else "-"),
            "时间": item["time"],
        }
        parts = []
        for title, width, align in cols:
            text = pad(cells[title], width, align)
            if title in ("涨跌", "涨跌幅", "现价"):
                text = colorize(text, g("change") if title != "涨跌幅" else g("pct"), color)
            parts.append(text)
        return "  ".join(parts)

    header = "  ".join(pad(t, w, a) for t, w, a in cols)
    print(header)
    print("-" * disp_width(header))
    for item in data:
        print(row_text(item))
    if detail:
        print("注: 成交量按数据源原始单位换算，主板为手、科创板/北交所通常为股，仅供参考；成交额(亿)准确。")


def main():
    global MIN_INTERVAL
    ap = argparse.ArgumentParser(description="A 股实时行情小工具 (数据源: 腾讯行情)")
    ap.add_argument("codes", nargs="+", help="股票代码/名称/指数别名，可多个")
    ap.add_argument("--detail", action="store_true", help="显示详细字段")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出")
    ap.add_argument("--watch", type=int, metavar="SEC", help="每 SEC 秒刷新一次")
    ap.add_argument("--no-color", action="store_true", help="关闭颜色")
    ap.add_argument("--min-interval", type=float, default=MIN_INTERVAL, metavar="SEC",
                    help=f"最小请求间隔秒数(默认 {MIN_INTERVAL})")
    ap.add_argument("--no-cache", action="store_true", help="禁用结果缓存")
    args = ap.parse_args()

    MIN_INTERVAL = max(0.2, args.min_interval)  # 下限 0.2 秒，防止设得过低

    normalized = []
    for raw in args.codes:
        code = normalize(raw)
        if not code:
            print(f"无法识别的代码: {raw}", file=sys.stderr)
        elif code not in normalized:
            normalized.append(code)
    if not normalized:
        sys.exit("没有有效的股票代码")

    color = not args.no_color and not args.json

    def run_once():
        data = fetch(normalized, use_cache=not args.no_cache)
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            if not data:
                print("未获取到行情数据")
                return
            print_table(data, detail=args.detail, color=color)
            ts = data[0].get("time", "")
            print(f"\n数据源: 腾讯行情  |  报价时间: {ts or '未知'}  |  {datetime.now():%H:%M:%S} 获取")
            if ts and ts[:10] != datetime.now().strftime("%Y-%m-%d"):
                print("提示: 当前非交易日或已收盘，显示的是最近一次行情。")

    if args.watch:
        try:
            while True:
                print("\033[2J\033[H", end="") if color else None
                run_once()
                print(f"\n(每 {args.watch} 秒刷新 | 最小请求间隔 {MIN_INTERVAL}s | Ctrl+C 退出)")
                time.sleep(args.watch)
        except KeyboardInterrupt:
            print("\n已退出")
    else:
        run_once()


if __name__ == "__main__":
    main()
