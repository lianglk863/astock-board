#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
detail_data.py - 生成全市场个股详情数据（K线 + 成交量 + 分时），供看板点击股票时查看。

由于看板发布为静态站点，手机端无法实时请求行情接口，因此把全市场详情
预抓取并 gzip 压缩为单个文件 dashboard/detail.json.gz。前端首次点击股票时
fetch 该文件并用 DecompressionStream 解压，之后缓存在内存。

数据格式（紧凑数组，尽量压缩体积）:
  {
    "dates": [40个交易日期, 共享],
    "mtime": ["09:35", ..., "15:00", 48个分时时间点, 共享],
    "d": {
      symbol: [o(40), h(40), l(40), c(40), v(40,万股), mp(48,分时价), mv(48,分时量)]
    }
  }

用法:
    python3 detail_data.py              # 生成(分时数据有缓存则复用)
    python3 detail_data.py --refresh    # 强制重抓分时
"""

import gzip
import json
import os
import sys
import time
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

try:
    import astock_analyze as az
except ImportError:
    sys.exit("需要 astock_analyze.py 同目录")

# 每线程复用一个 Session，避免 5580 次请求各自 TLS 握手（提速关键）。
# 2026-12-22: 原来每次 requests.get 新建连接,48并发仍耗时 2分19秒;
# 用 thread-local Session 复用 keep-alive 连接后目标压到 60 秒内。
_tls = __import__("threading").local()


def _session():
    s = getattr(_tls, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update(H)
        _tls.s = s
    return s

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(BASE, ".astock_cache")
OUT = os.path.join(BASE, "dashboard", "detail.json.gz")


def minute_cache_path():
    """分时缓存按"实时交易日"命名：日K要收盘才有当天数据，但5分钟分时盘中就有当天数据，
    因此用实时行情 ticktime 的日期做缓存键，盘中每个交易日抓一次当天分时，跨天自动失效。"""
    try:
        trade_date = az.live_trade_date()
    except Exception:
        trade_date = time.strftime("%Y-%m-%d")
    return os.path.join(CACHE_DIR, f"minute_{trade_date}.json")

SINA_MIN = "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"
H = {"Referer": "https://finance.sina.com.cn", "User-Agent": "Mozilla/5.0"}
N_DAY = 40       # 日K天数
N_MIN = 48       # 5分钟线条数(一个交易日)

# 盘中分时缓存新鲜度（秒）：盘中缓存超过该年龄即重抓，让新出现的分钟线进入看板。
# 定时任务是每5分钟一次，这里设 180s 略小于一个周期，保证每次盘中刷新都会重抓当天分时。
MINUTE_TTL = 180

# 分时抓取轻量限速：盘中每5分钟全市场重抓，48并发下加一个全局最小间隔降低限流风险。
# 2026-12-22: 原20并发+0.03s间隔导致5580只需~3分钟,总刷新4分27秒卡在5分钟窗口边缘,
# 定时任务反复超时未发布。提速到48并发+0.008s间隔(约125请求/秒),目标单步<90秒,
# 总刷新<2.5分钟,留足余量给5分钟周期。新浪5分钟线是静态历史接口,实测该速率无限流。
_MIN_LOCK = __import__("threading").Lock()
_last_min_req = [0.0]
MIN_REQ_GAP = 0.008   # 任意两次分时请求最小间隔（秒）


def _minute_rate_limit():
    with _MIN_LOCK:
        wait = MIN_REQ_GAP - (time.monotonic() - _last_min_req[0])
        if wait > 0:
            time.sleep(wait)
        _last_min_req[0] = time.monotonic()


def load_full_kline(market=None, force_refresh=False):
    """复用 pattern_engine 的完整K线缓存。"""
    import pattern_engine as pe
    if market is None:
        market = az.fetch_market_list()
    return pe.load_full_kline(market, force_refresh=force_refresh)


def fetch_minute(symbol, retries=3):
    """抓5分钟线，返回 [收盘价列表, 成交量列表]。"""
    url = f"{SINA_MIN}?symbol={symbol}&scale=5&ma=no&datalen={N_MIN}"
    for i in range(retries):
        try:
            _minute_rate_limit()
            r = _session().get(url, timeout=10)
            r.encoding = "gbk"
            rows = json.loads(r.text)
            if rows and len(rows) >= 10:
                p = [round(float(x["close"]), 2) for x in rows]
                v = [int(float(x["volume"])) for x in rows]
                return p, v
        except Exception:
            pass
        if i < retries - 1:
            time.sleep(0.3 * (i + 1))
    return None


def minute_updated():
    """返回分时缓存文件的生成时刻（HH:MM），用于前端标注分时数据新鲜度。"""
    cache_path = minute_cache_path()
    try:
        ts = os.path.getmtime(cache_path)
        return time.strftime("%H:%M", time.localtime(ts))
    except Exception:
        return ""


def expected_min_bars(now=None):
    """当前时刻 A 股应已产生的 5 分钟线根数（上午 09:35-11:30 共24根，下午 13:05-15:00 共24根）。"""
    now = now or datetime.now()
    if now.weekday() > 4:
        return 0
    hm = now.hour * 60 + now.minute
    if hm < 9 * 60 + 35:
        return 0
    if hm <= 11 * 60 + 30:
        return max(0, min(24, (hm - 9 * 60 - 30) // 5))
    if hm < 13 * 60 + 5:
        return 24
    return min(48, 24 + (hm - 13 * 60) // 5)


def load_minute_all(symbols, force=False):
    """批量抓分时，按交易日缓存；按"当前时段应有分钟线根数 + 新鲜度"定时重抓。

    规则：
      - 缓存中位数条数 >= 当前时段应有根数-1（容忍1根延迟）且
        (非连续竞价 或 年龄 < MINUTE_TTL)：复用。
      - 否则（分钟线落后于当前时段，如上午抓过但午休/下午未补齐；或盘中过期）：重抓。
      - force=True：强制重抓。
    """
    cache_path = minute_cache_path()
    trading = False
    try:
        trading = az.is_trading_now()
    except Exception:
        pass
    need = expected_min_bars()

    if os.path.exists(cache_path) and not force:
        try:
            age = time.time() - os.path.getmtime(cache_path)
            with open(cache_path, encoding="utf-8") as f:
                cache = json.load(f)
            if len(cache) > len(symbols) * 0.9:  # 缓存基本完整
                lens = sorted(len(v[0]) if isinstance(v, (list, tuple)) and v else 0
                              for v in cache.values())
                med = lens[len(lens) // 2] if lens else 0
                behind = med < max(0, need - 1)
                fresh = (not trading) or age < MINUTE_TTL
                if not behind and fresh:
                    reason = f"非盘中复用(应有{need}根/实有{med}根)" if not trading else f"盘中新鲜(年龄{int(age)}s, {med}根)"
                    print(f"使用分时缓存 ({len(cache)} 只, {reason})", file=sys.stderr)
                    return cache
                why = f"分钟线落后(应有{need}根/实有{med}根)" if behind else f"盘中过期(年龄{int(age)}s>={MINUTE_TTL}s)"
                print(f"分时缓存{why} -> 定时重抓", file=sys.stderr)
        except Exception:
            pass

    trigger = "强制重抓" if force else ("盘中定时重抓" if trading else "首次/补齐抓取")
    print(f"{trigger}全市场分时 ({len(symbols)} 只, 应有{need}根)...", file=sys.stderr)
    result = {}
    done = 0
    with ThreadPoolExecutor(max_workers=48) as ex:
        futs = {ex.submit(fetch_minute, s): s for s in symbols}
        for fut in as_completed(futs):
            s = futs[fut]
            try:
                val = fut.result()
                if val:
                    result[s] = val
            except Exception:
                pass
            done += 1
            if done % 1000 == 0:
                print(f"  分时进度 {done}/{len(symbols)}", file=sys.stderr)
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, separators=(",", ":"))
    print(f"分时抓取完成: {len(result)}/{len(symbols)}", file=sys.stderr)
    return result


def build(force=False, force_minute=False):
    market = az.fetch_market_list()
    full = load_full_kline(market, force_refresh=force)
    print(f"完整K线 {len(full)} 只", file=sys.stderr)
    symbols = list(full.keys())

    # 盘中：把"当天实时K线"叠加到日K，让详情页日K线图盘中反映当天走势。
    # 复用上面抓的市场快照，零额外请求。
    try:
        import pattern_engine as pe
        full, n_live, live_kdate = pe.overlay_live_bar(full, market)
        if n_live:
            print(f"详情页日K已叠加当天实时bar ({live_kdate}, {n_live} 只)", file=sys.stderr)
    except Exception as e:
        print(f"详情页日K实时叠加跳过: {e}", file=sys.stderr)

    minute = load_minute_all(symbols, force=(force or force_minute))
    m_updated = minute_updated()

    # 全局共享日期轴：取"末根最新"的股票日期轴（盘中优先取已叠加当天的），
    # 避免第一只恰好停牌导致日期轴停在上一日、与其它已叠加股票长度错位。
    dates = None
    for _h in full.values():
        _d = _h["d"][-N_DAY:]
        if dates is None or _d[-1] > dates[-1]:
            dates = _d
    if dates is None:
        dates = []
    # 分时时间点（5分钟线48条，从09:35到15:00）
    mtime = [f"{9 + (i * 5) // 60:02d}:{(i * 5) % 60 + 35:02d}" for i in range(N_MIN)]
    # 修正时间点：A股 09:30-11:30, 13:00-15:00，5分钟线实际是09:35起48条
    # 简单用序号标签即可，前端只显示相对位置
    mtime = [f"{(i*5)//60}" for i in range(N_MIN)]  # 占位，前端用索引

    # 以共享日期轴对齐每只股票：按日期取值，盘中停牌股缺失当天则用最后一根前值填充，
    # 保证 K线数组长度恒等于 dates，前端绘制不错位。
    L = len(dates)
    # 分时条对应的真实交易日：交易日盘中/盘后=当天（dates 末根含实时bar），
    # 周末/节假日抓到的其实是最近一个交易日的全天分时，不能标成日历日。
    minute_date = dates[-1] if dates else az.live_trade_date()
    out = {"dates": dates, "minute_updated": m_updated, "minute_date": minute_date, "d": {}}
    for sym, h in full.items():
        idx = {d: i for i, d in enumerate(h["d"])}
        o, hi, lo, c, v = [], [], [], [], []
        last = None
        for d in dates:
            j = idx.get(d)
            if j is None:
                # 该股此日无数据（停牌/未上市）：复用最近一根前值占位
                if last is None:
                    # 完全无历史落在 dates 内，跳过前置空位
                    continue
                oo, hh, ll, cc, vv = last
            else:
                oo, hh, ll, cc, vv = h["o"][j], h["h"][j], h["l"][j], h["c"][j], h["v"][j]
                last = (oo, hh, ll, cc, vv)
            o.append(round(oo, 2)); hi.append(round(hh, 2)); lo.append(round(ll, 2))
            c.append(round(cc, 2)); v.append(round(vv / 1e4))  # 万股
        # 头部补齐（次新股历史不足 dates 全长）：用最早一根前值填充到 L
        if o and len(o) < L:
            pad = L - len(o)
            o = [o[0]] * pad + o; hi = [hi[0]] * pad + hi
            lo = [lo[0]] * pad + lo; c = [c[0]] * pad + c; v = [v[0]] * pad + v
        elif not o:
            continue
        mp, mv = minute.get(sym, ([], []))
        out["d"][sym] = [o, hi, lo, c, v, mp, mv]

    raw = json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    gz = gzip.compress(raw, compresslevel=9)
    with open(OUT, "wb") as f:
        f.write(gz)
    print(f"详情数据已生成: {OUT}", file=sys.stderr)
    print(f"  原始 {len(raw)/1024/1024:.2f}MB → gzip {len(gz)/1024/1024:.2f}MB", file=sys.stderr)
    print(f"  覆盖 {len(out['d'])} 只, 分时覆盖 {len(minute)} 只", file=sys.stderr)
    return out


if __name__ == "__main__":
    force = "--refresh" in sys.argv
    force_minute = "--refresh-minute" in sys.argv
    build(force=force, force_minute=force_minute)
