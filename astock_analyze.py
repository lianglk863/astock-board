#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
astock_analyze.py - A 股全市场统计分析工具

功能:
  1) 新高统计: 创历史新高 / 破百日新高，附主力意图解读（量价关系）
  2) 涨幅榜: 当日 / 5日 / 10日，按 沪深主板 / 科创板 / 创业板 区分
  3) 成交量榜: 1日 / 2日 / 3日 累计，观察资金流向

数据源: 新浪财经（全市场列表 + 历史K线）
历史数据本地缓存，每个交易日只拉取一次。

示例:
    python3 astock_analyze.py newhigh              # 新高统计+主力意图
    python3 astock_analyze.py gain                  # 当日涨幅榜(分板块)
    python3 astock_analyze.py gain --days 5         # 5日涨幅榜
    python3 astock_analyze.py gain --days 10        # 10日涨幅榜
    python3 astock_analyze.py volume                # 1日成交量榜
    python3 astock_analyze.py volume --days 2       # 2日累计成交量榜
    python3 astock_analyze.py volume --days 3       # 3日累计成交量榜
    python3 astock_analyze.py all                   # 全部报告
    python3 astock_analyze.py gain --days 5 --board 创业板 --top 15
    python3 astock_analyze.py newhigh --refresh     # 强制刷新历史数据
"""

import argparse
import gzip
import json
import os
import re
import sys
import threading
import time
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

try:
    import requests
except ImportError:
    sys.exit("需要 requests 库: pip install requests")

BASE = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/"
        "json_v2.php/Market_Center.getHQNodeData")
KLINE = ("https://money.finance.sina.com.cn/quotes_service/api/"
         "json_v2.php/CN_MarketData.getKLineData")
SINA_HEADERS = {"Referer": "https://finance.sina.com.cn", "User-Agent": "Mozilla/5.0"}

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".astock_cache")
HIST_DAYS = 2000          # 历史K线深度（约8年，用于历史新高）
CONCURRENCY = 20          # 并发拉取线程数

RED, GREEN, GRAY, YELLOW, CYAN, RESET = (
    "\033[91m", "\033[92m", "\033[90m", "\033[93m", "\033[96m", "\033[0m")


def board_of(symbol):
    """根据代码判断板块。"""
    code = symbol[2:]
    if symbol.startswith("sh"):
        if code.startswith(("688", "689")):
            return "科创板"
        return "沪深主板"
    if symbol.startswith("sz"):
        if code.startswith(("300", "301")):
            return "创业板"
        return "沪深主板"
    return "北交所"


_SESSION_LOCAL = threading.local()

# 最近一次 fetch_market_list() 的脏响应统计，供 dashboard_data 生成前端可见告警
LAST_FETCH_STATS = {"dirty_pages": 0, "skipped_pages": 0, "raw_rows": 0,
                    "unique": 0, "pages": 0}


def _session():
    """每线程复用一个 Session，启用连接池复用，降低海外 runner 建连开销。"""
    s = getattr(_SESSION_LOCAL, "session", None)
    if s is None:
        s = requests.Session()
        s.headers.update(SINA_HEADERS)
        _SESSION_LOCAL.session = s
    return s


def get_with_retry(url, retries=5, encoding="gbk"):
    for i in range(retries):
        try:
            r = _session().get(url, timeout=12)
            r.encoding = encoding
            if r.text and r.text.strip():
                return r.text
        except Exception:
            pass
        if i < retries - 1:
            time.sleep(0.3 * (2 ** i))
    return None


def clean_market_rows(rows):
    """过滤上游脏响应，只保留 dict 且带非空字符串 symbol 的行情行。

    新浪分页偶发返回 {"message": ...} 错误对象或混入字符串/None 元素，
    直接遍历会在 r["symbol"] / r.get("symbol") 抛异常导致整轮构建崩溃。
    """
    if not isinstance(rows, (list, tuple)):
        return []
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        sym = r.get("symbol")
        if not isinstance(sym, str) or not sym:
            continue
        try:
            float(r.get("trade", 0) or 0)
        except (TypeError, ValueError):
            continue
        out.append(r)
    return out


def _valid_market_page(parsed):
    """校验单页响应是否为合法行情列表。"""
    return (isinstance(parsed, list) and len(parsed) > 0
            and all(isinstance(r, dict) and isinstance(r.get("symbol"), str)
                    and r.get("symbol") for r in parsed))


def _fetch_sina_market_list():
    """新浪主源：稳定排序 + 脏响应重试 + 按代码去重。

    新浪分页接口若按 changepercent 排序，翻页期间个股排名实时变动，
    会导致同一代码重复出现在多页、同时漏掉其它股票（实测 5586 行仅 5290 唯一），
    污染 total/涨跌家数/涨幅榜/成交量榜/新高榜，并使部分个股无法叠加当日实时K线。
    改按 symbol 升序分页后顺序稳定（实测 56 页 5586 行全部唯一），
    再叠加单页类型校验、脏分页重试 3 次、symbol 去重与总量校验兜底。
    """
    all_rows = []
    page = 1
    dirty_pages = 0
    dirty_attempts = 0
    skipped_pages = 0
    end = False
    while not end and page <= 80:
        url = (f"{BASE}?page={page}&num=100&sort=symbol&asc=1&node=hs_a")
        rows = None
        for attempt in range(3):
            text = get_with_retry(url, retries=2)
            if not text:
                break
            try:
                parsed = json.loads(text)
            except Exception:
                parsed = None
            if parsed == []:          # 正常翻到末页
                end = True
                break
            if _valid_market_page(parsed):
                rows = parsed
                break
            dirty_attempts += 1
            print(f"[警告] 新浪第 {page} 页脏响应(第 {attempt + 1}/3 次): "
                  f"type={type(parsed).__name__}", file=sys.stderr)
            time.sleep(0.3 * (attempt + 1))
        if end:
            break
        if rows is None:
            dirty_pages += 1
            skipped_pages += 1
            print(f"[警告] 跳过脏分页 page={page} (连续 {dirty_pages}/3)", file=sys.stderr)
            if dirty_pages >= 3:
                break
            page += 1
            continue
        dirty_pages = 0
        for row in rows:
            if "name" in row:
                row["name"] = clean_name(row["name"])
        all_rows.extend(rows)
        page += 1

    clean = clean_market_rows(all_rows)
    dedup = {}
    for r in clean:
        sym = r["symbol"]
        old = dedup.get(sym)
        if old is None or (float(r.get("trade", 0) or 0) > 0
                           and float(old.get("trade", 0) or 0) <= 0):
            dedup[sym] = r
    out = list(dedup.values())
    global LAST_FETCH_STATS
    LAST_FETCH_STATS = {"dirty_pages": dirty_attempts, "skipped_pages": skipped_pages,
                        "raw_rows": len(all_rows), "unique": len(out), "pages": page - 1,
                        "source": "sina", "fallback_used": False}
    if len(out) < 5000:
        print(f"[警告] 全市场快照唯一代码偏少: {len(out)} (原始 {len(all_rows)} 行)", file=sys.stderr)
    return out


def fetch_market_list():
    """全市场行情调度：新浪主源 → 契约门禁(>=5000) → 东财备用源显式降级。"""
    import time as _time
    t0 = _time.monotonic()
    LAST_FETCH_STATS["fallback_used"] = False
    try:
        rows = _fetch_sina_market_list()
    except Exception as e:
        rows = []
        LAST_FETCH_STATS.update({"source": "sina_error", "sina_error": f"{type(e).__name__}: {e}"})
        print(f"[警告] 新浪主源异常: {e}", file=sys.stderr)
    try:
        import source_health as _sh
        _sh.HEALTH.record("sina_market", len(rows) >= 5000,
                          round((_time.monotonic() - t0) * 1000), len(rows),
                          LAST_FETCH_STATS.get("sina_error", ""),
                          f"unique={LAST_FETCH_STATS.get('unique', 0)}")
    except ImportError:
        pass
    if len(rows) >= 5000:
        return rows
    print("[降级] 新浪主源不足 5000 只，切换东财全市场备用源", file=sys.stderr)
    try:
        import market_fallback as _fb
        backup = _fb.fetch_eastmoney_market()
    except Exception as e:
        backup = []
        print(f"[警告] 东财备用源异常: {e}", file=sys.stderr)
    if len(backup) >= 5000:
        LAST_FETCH_STATS.update({"source": "eastmoney_clist", "fallback_used": True,
                                 "raw_rows": len(backup), "unique": len(backup),
                                 "fallback_note": "东财备用源无真实高低价，振幅/形态字段降级"})
        return backup
    LAST_FETCH_STATS["source"] = "all_failed"
    LAST_FETCH_STATS["fallback_used"] = True
    print(f"[严重] 新浪与东财全市场行情均不可用，保留低质量结果 {len(rows)} 行", file=sys.stderr)
    return rows


def cache_path(trade_date):
    return os.path.join(CACHE_DIR, f"kline_{trade_date}.json.gz")


def load_cache(trade_date):
    path = cache_path(trade_date)
    if not os.path.exists(path):
        return None
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_cache(trade_date, data):
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = cache_path(trade_date)
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def fetch_kline(symbol):
    """拉取单只股票历史K线，返回精简结构。"""
    url = f"{KLINE}?symbol={symbol}&scale=240&ma=no&datalen={HIST_DAYS}"
    text = get_with_retry(url)
    if not text:
        return symbol, None
    try:
        rows = json.loads(text)
        if not rows:
            return symbol, None
        # 精简存储: 日期、收盘、最高、成交量(手), 开盘
        slim = {
            "d": [r["day"] for r in rows],
            "c": [float(r["close"]) for r in rows],
            "h": [float(r["high"]) for r in rows],
            "v": [float(r["volume"]) for r in rows],
            "o": [float(r["open"]) for r in rows],
        }
        return symbol, slim
    except Exception:
        return symbol, None


def get_latest_trade_date(days_back=0):
    """从样本股的最新K线推断交易日，作为稳定缓存键。days_back=1 取倒数第2根。"""
    n = max(2, int(days_back) + 1)
    text = get_with_retry(f"{KLINE}?symbol=sh600519&scale=240&ma=no&datalen={n}")
    if text:
        try:
            rows = json.loads(text)
            if rows and len(rows) > days_back:
                return rows[-1 - days_back]["day"]
        except Exception:
            pass
    return datetime.now().strftime("%Y-%m-%d")


def deep_cache_date():
    """全市场深度缓存（两套日K）的统一交易日键。

    盘中 15:05 前新浪日K一旦提前切到当天，若按「最新日K日期」作键，
    而盘前 08:30 deep-refresh 缓存的是上一完整交易日，就会缓存未命中、
    导致 5 分钟任务现场冷抓 5500 只全市场数据并超时断更。
    因此盘中/盘前固定锁定「上一完整交易日」，收盘后（>=15:05）才切到当天。
    """
    latest = get_latest_trade_date(days_back=0)
    now = datetime.now()
    hm = now.hour * 60 + now.minute
    if hm < 15 * 60 + 5 and latest == now.strftime("%Y-%m-%d"):
        return get_latest_trade_date(days_back=1)
    return latest


def live_trade_date():
    """从实时行情 ticktime 推断"当前交易日"（盘中即为当天），用于分时缓存键与实时价标签。
    与 get_latest_trade_date()（日K收盘日，滞后）区分：日K要收盘才有当天数据，
    但实时价与5分钟分时盘中就有当天数据。"""
    try:
        rows = fetch_market_list()
        for r in rows[:50]:
            ts = r.get("ticktime", "")
            if ts and len(ts) >= 10 and ts[:10] != "1970-01-01":
                return ts[:10]
    except Exception:
        pass
    return datetime.now().strftime("%Y-%m-%d")


def is_trading_now():
    """当前是否处于 A 股连续竞价时段（北京时间，周一至周五 09:30-11:30 / 13:00-15:00）。
    系统时区为 CST(GMT+8)，直接用 datetime.now() 即北京时间。
    分时缓存据此决定：盘中按新鲜度定时重抓，非盘中复用当天缓存。"""
    now = datetime.now()
    if now.weekday() > 4:            # 周六/周日
        return False
    hm = now.hour * 60 + now.minute
    return (9 * 60 + 30 <= hm <= 11 * 60 + 30) or (13 * 60 <= hm <= 15 * 60)


def is_trade_session():
    """是否处于看板口径保护窗口：周一至周五 09:00-15:35（含午休与盘后缓冲）。

    用途：
      - 判断是否用实时快照叠加当天K线（午休 11:30-13:00 快照停在上午收盘，
        仍是当天数据，应继续叠加，否则盘中刷新会把当日回退成昨日收盘）；
      - 发布前口径校验与深度缓存缺失保护（15:00-15:35 为日K口径切换与
        15:30 deep-refresh 重建缓存的窗口，期间禁止发布昨日口径或冷抓全市场）。
    与 is_trading_now() 的区别：后者只认连续竞价，用于分时重抓（午休/盘后无需重抓）。
    """
    now = datetime.now()
    if now.weekday() > 4:
        return False
    hm = now.hour * 60 + now.minute
    return 9 * 60 <= hm <= 15 * 60 + 35


def load_history(market_rows, force_refresh=False):
    """加载全市场历史K线，优先读缓存。"""
    symbols = [r["symbol"] for r in clean_market_rows(market_rows)]
    trade_date = deep_cache_date()

    if not force_refresh:
        cached = load_cache(trade_date)
        if cached and len(cached) >= len(symbols) * 0.8:
            print(f"使用本地缓存 ({trade_date}, {len(cached)} 只)", file=sys.stderr)
            return cached

    print(f"首次运行/强制刷新: 拉取 {len(symbols)} 只股票历史数据（并发 {CONCURRENCY}）...",
          file=sys.stderr)
    result = {}
    done = 0
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as ex:
        futs = {ex.submit(fetch_kline, s): s for s in symbols}
        for fut in as_completed(futs):
            sym, data = fut.result()
            if data:
                result[sym] = data
            done += 1
            if done % 500 == 0:
                print(f"  进度 {done}/{len(symbols)}", file=sys.stderr)
    print(f"历史数据拉取完成: {len(result)} 只", file=sys.stderr)
    save_cache(trade_date, result)
    return result


def disp_width(s):
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in str(s))


def pad(s, width, align="left"):
    s = str(s)
    gap = max(0, width - disp_width(s))
    return (" " * gap + s) if align == "right" else (s + " " * gap)


def colorize(s, value, enabled):
    if not enabled or value is None:
        return s
    c = RED if value > 0 else GREEN if value < 0 else GRAY
    return f"{c}{s}{RESET}"


def fmt(v, digits=2, sign=False):
    if v is None:
        return "-"
    return f"{v:+,.{digits}f}" if sign else f"{v:,.{digits}f}"


def pct_change(hist, days):
    """计算 N 日涨幅（用最新收盘 / N个交易日前收盘 - 1）。"""
    if not hist or len(hist["c"]) < days + 1:
        return None
    c = hist["c"]
    return (c[-1] / c[-1 - days] - 1) * 100


def vol_sum(hist, days):
    """最近 N 日成交量合计（手）。"""
    if not hist or len(hist["v"]) < days:
        return None
    return sum(hist["v"][-days:])


def new_high_info(hist, market_row):
    """判断新高强度与主力意图。"""
    if not hist or len(hist["c"]) < 100:
        return None
    c, h, v = hist["c"], hist["h"], hist["v"]
    last_close = c[-1]
    # 历史新高: 收盘价 >= 此前所有交易日的最高收盘价
    prev_close_max = max(c[:-1]) if len(c) > 1 else 0
    is_hist_high = last_close >= prev_close_max
    # 百日新高: 收盘价 >= 此前100个交易日的最高收盘价
    prev100 = c[:-1][-100:]
    prev100_close_max = max(prev100) if prev100 else 0
    is_100_high = (not is_hist_high) and last_close >= prev100_close_max
    if not (is_hist_high or is_100_high):
        return None
    # 量价关系判断主力意图
    vol5 = sum(v[-5:]) / 5
    vol20 = sum(v[-20:]) / 20 if len(v) >= 20 else vol5
    vol_ratio = vol5 / vol20 if vol20 else 1.0
    pct = float(market_row.get("changepercent", 0))
    turnover = float(market_row.get("turnoverratio", 0))
    if is_hist_high:
        strength = "历史新高"
    else:
        strength = "百日新高"
    if vol_ratio > 1.8 and pct > 3:
        intent = "放量突破·主力强攻"
    elif vol_ratio > 1.3:
        intent = "温和放量·资金进场"
    elif vol_ratio < 0.8:
        intent = "缩量新高·惜售控盘"
    else:
        intent = "量能平稳·关注续涨"
    return {
        "strength": strength, "intent": intent, "vol_ratio": vol_ratio,
        "pct": pct, "turnover": turnover, "price": last_close,
    }


def print_table(headers, rows, color=True, color_col=None):
    """通用表格输出。headers: [(title, width, align)]"""
    header_line = "  ".join(pad(t, w, a) for t, w, a in headers)
    print(header_line)
    print("-" * disp_width(header_line))
    for row in rows:
        cells = []
        for idx, (title, w, a) in enumerate(headers):
            val = row[idx] if idx < len(row) else ""
            text = pad(val, w, a)
            if color_col is not None and idx == color_col:
                num = row.get_color_value() if hasattr(row, "get_color_value") else None
                if num is not None:
                    text = colorize(text, num, color)
            cells.append(text)
        print("  ".join(cells))


def section(title):
    print(f"\n{'=' * 70}")
    print(f"  {title}")
    print('=' * 70)


def cmd_newhigh(market_rows, history, args):
    color = not args.no_color
    results = []
    for r in clean_market_rows(market_rows):
        sym = r["symbol"]
        if float(r.get("trade", 0)) <= 0:
            continue
        info = new_high_info(history.get(sym), r)
        if info:
            info["symbol"] = sym
            info["code"] = r["code"]
            info["name"] = r["name"]
            info["board"] = board_of(sym)
            results.append(info)
    # 按强度+涨幅排序
    results.sort(key=lambda x: (x["strength"] == "历史新高", x["pct"]), reverse=True)
    results = results[:args.top]

    section(f"新高统计与主力意图（共扫描 {len(market_rows)} 只，Top {args.top}）")
    headers = [
        ("名称", 12, "left"), ("代码", 9, "left"), ("板块", 10, "left"),
        ("现价", 10, "right"), ("涨幅", 9, "right"), ("类型", 11, "left"),
        ("量比5/20", 10, "right"), ("换手%", 8, "right"), ("主力意图", 22, "left"),
    ]
    header_line = "  ".join(pad(t, w, a) for t, w, a in headers)
    print(header_line)
    print("-" * disp_width(header_line))
    for x in results:
        cells = [
            pad(x["name"], 12), pad(x["code"], 9), pad(x["board"], 10),
            pad(fmt(x["price"]), 10, "right"),
            colorize(pad(fmt(x["pct"], sign=True) + "%", 9, "right"), x["pct"], color),
            pad(x["strength"], 11), pad(fmt(x["vol_ratio"]), 10, "right"),
            pad(fmt(x["turnover"]), 8, "right"), pad(x["intent"], 22),
        ]
        print("  ".join(cells))
    if not results:
        print("当前无创新高股票（或非交易时段）")
    hist_cnt = sum(1 for x in results if x["strength"] == "历史新高")

    print(f"\n小结: 历史新高 {hist_cnt} 只 | 百日新高 {len(results) - hist_cnt} 只（Top{args.top}内）")
    print("主力意图说明: 放量突破=主力积极进攻 | 温和放量=资金持续进场 | "
          "缩量新高=筹码锁定良好 | 量能平稳=需观察后续")


def cmd_gain(market_rows, history, args):
    color = not args.no_color
    days = args.days
    board_filter = args.board
    label = {0: "当日", 5: "5日", 10: "10日"}.get(days, f"{days}日")
    results = []
    for r in clean_market_rows(market_rows):
        sym = r["symbol"]
        if float(r.get("trade", 0)) <= 0:
            continue
        board = board_of(sym)
        if board_filter and board != board_filter:
            continue
        if days == 0:
            pct = float(r.get("changepercent", 0))
        else:
            pct = pct_change(history.get(sym), days)
        if pct is None:
            continue
        results.append({
            "name": r["name"], "code": r["code"], "board": board,
            "pct": pct, "price": float(r.get("trade", 0)),
            "turnover": float(r.get("turnoverratio", 0)),
        })
    results.sort(key=lambda x: x["pct"], reverse=True)
    results = results[:args.top]

    section(f"{label}涨幅榜（分板块，Top {args.top}）{'  [' + board_filter + ']' if board_filter else ''}")
    headers = [
        ("#", 4, "right"), ("名称", 12, "left"), ("代码", 9, "left"),
        ("板块", 10, "left"), ("现价", 10, "right"),
        ("涨幅", 10, "right"), ("换手%", 8, "right"),
    ]
    hl = "  ".join(pad(t, w, a) for t, w, a in headers)
    print(hl)
    print("-" * disp_width(hl))
    for i, x in enumerate(results, 1):
        cells = [
            pad(str(i), 4, "right"), pad(x["name"], 12), pad(x["code"], 9),
            pad(x["board"], 10), pad(fmt(x["price"]), 10, "right"),
            colorize(pad(fmt(x["pct"], sign=True) + "%", 10, "right"), x["pct"], color),
            pad(fmt(x["turnover"]), 8, "right"),
        ]
        print("  ".join(cells))

    # 分板块统计
    print("\n板块分布:")
    board_counts = defaultdict(int)
    for x in results:
        board_counts[x["board"]] += 1
    for b in ["沪深主板", "科创板", "创业板", "北交所"]:
        if b in board_counts:
            print(f"  {b}: {board_counts[b]} 只")


def cmd_volume(market_rows, history, args):
    color = not args.no_color
    days = args.days
    label = {1: "1日", 2: "2日累计", 3: "3日累计"}.get(days, f"{days}日累计")
    results = []
    for r in clean_market_rows(market_rows):
        sym = r["symbol"]
        if float(r.get("trade", 0)) <= 0:
            continue
        vol = vol_sum(history.get(sym), days)
        if vol is None:
            continue
        # 当日涨幅
        pct = float(r.get("changepercent", 0))
        amount = float(r.get("amount", 0)) / 1e8  # 当日成交额(亿)
        results.append({
            "name": r["name"], "code": r["code"], "board": board_of(sym),
            "vol": vol, "amount": amount, "pct": pct,
        })
    results.sort(key=lambda x: x["vol"], reverse=True)
    results = results[:args.top]

    section(f"成交量榜（{label}，Top {args.top}）— 观察资金流向")
    headers = [
        ("#", 4, "right"), ("名称", 12, "left"), ("代码", 9, "left"),
        ("板块", 10, "left"), (f"{label}量(万手)", 14, "right"),
        ("当日额(亿)", 11, "right"), ("当日涨幅", 10, "right"),
    ]
    hl = "  ".join(pad(t, w, a) for t, w, a in headers)
    print(hl)
    print("-" * disp_width(hl))
    for i, x in enumerate(results, 1):
        cells = [
            # vol 单位为股，1万手 = 1e6 股（原 /10000 得万股却标成万手，放大100倍）
            pad(str(i), 4, "right"), pad(x["name"], 12), pad(x["code"], 9),
            pad(x["board"], 10), pad(fmt(x["vol"] / 1e6, 0), 14, "right"),
            pad(fmt(x["amount"]), 11, "right"),
            colorize(pad(fmt(x["pct"], sign=True) + "%", 10, "right"), x["pct"], color),
        ]
        print("  ".join(cells))

    print("\n资金流向板块分布（按入榜数量）:")
    bc = defaultdict(int)
    for x in results:
        bc[x["board"]] += 1
    for b in ["沪深主板", "科创板", "创业板", "北交所"]:
        if b in bc:
            print(f"  {b}: {bc[b]} 只")


def clean_name(name):
    """清洗行情名称中的空格（如 '英 力 特' -> '英力特'），保证搜索/匹配/ST识别一致。"""
    return re.sub(r"\s+", "", str(name or ""))


def limit_threshold(symbol, name):
    """返回该股的涨停幅度(%)。
    按板块 + 风险警示(ST)规则：
      - 北交所 30%（含 ST）
      - 创业板/科创板 20%（含 ST，风险警示股仍为 20%）
      - 沪深主板 ST/*ST 5%，普通主板 10%
    """
    board = board_of(symbol)
    if board == "北交所":
        return 30.0
    if board in ("创业板", "科创板"):
        return 20.0
    if "ST" in clean_name(name).upper():
        return 5.0
    return 10.0


def streak_count(hist, threshold):
    """从历史收盘价推算连续涨停天数（末尾连续涨停）。"""
    if not hist or len(hist["c"]) < 2:
        return 0
    c = hist["c"]
    streak = 0
    for i in range(len(c) - 1, 0, -1):
        pct = (c[i] / c[i - 1] - 1) * 100
        if pct >= threshold - 0.5:  # 容差，接近涨停即算
            streak += 1
        else:
            break
    return streak


def cmd_limitup(market_rows, history, args):
    color = not args.no_color
    limit_up, limit_down, near_up = [], [], []
    for r in clean_market_rows(market_rows):
        sym = r["symbol"]
        price = float(r.get("trade", 0))
        if price <= 0:
            continue
        pct = float(r.get("changepercent", 0))
        thr = limit_threshold(sym, r["name"])
        item = {
            "name": r["name"], "code": r["code"], "board": board_of(sym),
            "price": price, "pct": pct, "thr": thr,
            "streak": streak_count(history.get(sym), thr),
            "turnover": float(r.get("turnoverratio", 0)),
            "amount": float(r.get("amount", 0)) / 1e8,
        }
        if pct >= thr - 0.5:
            limit_up.append(item)
        elif pct <= -thr + 0.5:
            limit_down.append(item)
        elif pct >= thr - 2.5:
            near_up.append(item)  # 接近涨停(炸板/未封稳)

    section(f"涨停 / 跌停 / 连板分析（共扫描 {len(market_rows)} 只）")
    print(f"涨停 {len(limit_up)} 只 | 跌停 {len(limit_down)} 只 | "
          f"触及涨停未封稳 {len(near_up)} 只")
    up_ratio = len(limit_up) / max(1, len(limit_up) + len(near_up)) * 100
    print(f"封板率(涨停/(涨停+触板未封)): {up_ratio:.1f}%")

    # 连板梯队
    limit_up.sort(key=lambda x: (x["streak"], x["amount"]), reverse=True)
    print(f"\n连板梯队（Top {args.top}）:")
    headers = [
        ("#", 4, "right"), ("名称", 12, "left"), ("代码", 9, "left"),
        ("板块", 10, "left"), ("连板", 7, "right"), ("现价", 10, "right"),
        ("涨幅", 9, "right"), ("额(亿)", 9, "right"),
    ]
    hl = "  ".join(pad(t, w, a) for t, w, a in headers)
    print(hl)
    print("-" * disp_width(hl))
    for i, x in enumerate(limit_up[:args.top], 1):
        streak_label = f"{x['streak']}连板" if x["streak"] >= 2 else "首板"
        cells = [
            pad(str(i), 4, "right"), pad(x["name"], 12), pad(x["code"], 9),
            pad(x["board"], 10), pad(streak_label, 7, "right"),
            pad(fmt(x["price"]), 10, "right"),
            colorize(pad(fmt(x["pct"], sign=True) + "%", 9, "right"), x["pct"], color),
            pad(fmt(x["amount"]), 9, "right"),
        ]
        print("  ".join(cells))

    # 连板高度分布
    dist = defaultdict(int)
    for x in limit_up:
        dist[x["streak"]] += 1
    print("\n连板高度分布:")
    for k in sorted(dist.keys(), reverse=True):
        label = f"{k}连板" if k >= 2 else "首板"
        print(f"  {label}: {dist[k]} 只")

    # 分板块涨停数
    print("\n涨停板块分布:")
    bc = defaultdict(int)
    for x in limit_up:
        bc[x["board"]] += 1
    for b in ["沪深主板", "科创板", "创业板", "北交所"]:
        if b in bc:
            print(f"  {b}: {bc[b]} 只")

    if limit_down:
        print(f"\n跌停股({len(limit_down)}只，前10):")
        for x in limit_down[:10]:
            print(f"  {x['name']}({x['code']}) {x['board']} {fmt(x['pct'], sign=True)}%")

    print("\n说明: 封板率/炸板基于日K收盘与涨幅估算，非盘中实时封单数据，仅供参考")


def main():
    ap = argparse.ArgumentParser(description="A 股全市场统计分析工具")
    ap.add_argument("command", choices=["newhigh", "gain", "volume", "limitup", "all"],
                    help="newhigh新高 / gain涨幅榜 / volume成交量榜 / limitup涨停连板 / all全部")
    ap.add_argument("--days", type=int, default=None,
                    help="gain: 0/5/10; volume: 1/2/3")
    ap.add_argument("--board", choices=["沪深主板", "科创板", "创业板", "北交所"],
                    help="板块筛选(仅 gain)")
    ap.add_argument("--top", type=int, default=20, help="榜单条数(默认20)")
    ap.add_argument("--no-color", action="store_true", help="关闭颜色")
    ap.add_argument("--refresh", action="store_true", help="强制刷新历史数据缓存")
    args = ap.parse_args()

    if args.command == "gain" and args.days is None:
        args.days = 0
    if args.command == "volume" and args.days is None:
        args.days = 1

    print("拉取全市场行情...", file=sys.stderr)
    market_rows = fetch_market_list()
    if not market_rows:
        sys.exit("无法获取全市场数据")
    print(f"全市场 {len(market_rows)} 只", file=sys.stderr)
    history = load_history(market_rows, force_refresh=args.refresh)

    cmd = args.command
    if cmd == "newhigh":
        cmd_newhigh(market_rows, history, args)
    elif cmd == "gain":
        cmd_gain(market_rows, history, args)
    elif cmd == "volume":
        cmd_volume(market_rows, history, args)
    elif cmd == "limitup":
        cmd_limitup(market_rows, history, args)
    elif cmd == "all":
        a = argparse.Namespace(no_color=args.no_color, top=args.top, board=None)
        cmd_newhigh(market_rows, history, a)
        for d in [0, 5, 10]:
            a = argparse.Namespace(no_color=args.no_color, top=args.top, days=d, board=None)
            cmd_gain(market_rows, history, a)
        for d in [1, 2, 3]:
            a = argparse.Namespace(no_color=args.no_color, top=args.top, days=d)
            cmd_volume(market_rows, history, a)
        cmd_limitup(market_rows, history, argparse.Namespace(no_color=args.no_color, top=args.top))

    print(f"\n数据源: 新浪财经 | 历史缓存: {CACHE_DIR} | {datetime.now():%H:%M:%S}")
    if market_rows:
        ts = market_rows[0].get("ticktime", "")
        if ts and ts[:10] != datetime.now().strftime("%Y-%m-%d"):
            print("提示: 当前非交易日或已收盘，显示的是最近一次行情。")


if __name__ == "__main__":
    main()
