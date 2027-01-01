#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
detail_data.py - 生成全市场个股详情数据（K线 + 成交量 + 分时），供看板点击股票时查看。

由于看板发布为静态站点，手机端无法实时请求行情接口，因此把全市场详情
预抓取为单个明文文件 dashboard/detail.json。GitHub Pages(Fastly) 会对 .json
自动 gzip 传输并由浏览器原生解压，前端直接 resp.json() 解析、缓存在内存；
不依赖 DecompressionStream，兼容旧版手机浏览器 / WebView。

数据格式（紧凑数组，尽量压缩体积）:
  {
    "dates": [40个交易日期, 共享],
    "mtime": ["09:35", ..., "11:30", "13:05", ..., "15:00", 当天真实5分钟时间点, 共享],
    "minute_date": "YYYY-MM-DD", 分时数据所属交易日
    "d": {
      symbol: [o(40), h(40), l(40), c(40), v(40,万股), mp(len(mtime),分时价), mv(len(mtime),分时量)]
    }
  }
  说明：分时按真实 day 字段过滤到 minute_date，禁止混入上一交易日尾盘；
  缺失时段用 null 占位，前端不得连线填充。日K缺失日期同样用 null，禁止前/后向填充。

用法:
    python3 detail_data.py              # 生成(分时数据有缓存则复用)
    python3 detail_data.py --refresh    # 强制重抓分时
"""

import glob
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
OUT = os.path.join(BASE, "dashboard", "detail.json")


_VALID_MINUTE = {}


def _valid_minute_cache(path):
    """判断分时缓存文件是否有效（非空、足量个股、含真实分钟时间点）。"""
    try:
        if not path or not os.path.exists(path) or os.path.getsize(path) < 100000:
            return False
        st = os.stat(path)
        sig = (st.st_mtime_ns, st.st_size)
        if _VALID_MINUTE.get(path) == sig:
            return True
        with open(path, encoding="utf-8") as f:
            cache = json.load(f)
        ok = (isinstance(cache, dict) and len(cache) >= 1000 and any(
            isinstance(v, (list, tuple)) and len(v) == 3 and isinstance(v[2], list) and len(v[2]) > 0
            for v in list(cache.values())[:50]
        ))
        if ok:
            _VALID_MINUTE[path] = sig
        return ok
    except Exception:
        return False


def latest_minute_cache():
    """返回最近一个有效交易日分时缓存 (YYYY-MM-DD, path)，无有效缓存时返回 (None, None)。"""
    valid = []
    for p in glob.glob(os.path.join(CACHE_DIR, "minute_????-??-??.json")):
        day = os.path.basename(p)[7:17]
        if _valid_minute_cache(p):
            valid.append((day, p))
    if not valid:
        return None, None
    valid.sort(reverse=True)
    return valid[0]


def minute_cache_path():
    """分时缓存按"实时交易日"命名：日K要收盘才有当天数据，但5分钟分时盘中就有当天数据，
    因此用实时行情 ticktime 的日期做缓存键，盘中每个交易日抓一次当天分时，跨天自动失效。
    休市日/节假日 ticktime 可能仍是当天却没有分时数据，此时回退最近有效交易日缓存，
    避免全市场重抓 0 条导致详情页分时图空白。"""
    try:
        trade_date = az.live_trade_date()
    except Exception:
        trade_date = time.strftime("%Y-%m-%d")
    path = os.path.join(CACHE_DIR, f"minute_{trade_date}.json")
    if _valid_minute_cache(path):
        return path
    try:
        trading = az.is_trading_now()
    except Exception:
        trading = False
    if not trading:
        day, fallback = latest_minute_cache()
        if fallback:
            print(f"非盘中且当日无分时缓存({trade_date})，回退 {day} 分时缓存", file=sys.stderr)
            return fallback
    return path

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


def fetch_minute(symbol, target_date=None, retries=3):
    """抓5分钟线，只保留 target_date 当天的 bar，返回 [收盘价, 成交量, 时间标签HH:MM]。

    新浪 scale=5 接口固定返回最近 48 根，盘中前半天会同时包含上一交易日尾盘
    （如 11:30 时返回 12-30 13:05~15:00 + 12-31 09:35~11:30）。必须按 day 字段
    过滤，否则分时图前半天实际是昨日数据、时间轴还会被前端错标。
    """
    if not target_date:
        target_date = minute_cache_path().rsplit("minute_", 1)[-1][:-5]
    url = f"{SINA_MIN}?symbol={symbol}&scale=5&ma=no&datalen={N_MIN}"
    for i in range(retries):
        try:
            _minute_rate_limit()
            r = _session().get(url, timeout=10)
            r.encoding = "gbk"
            rows = json.loads(r.text)
            if rows and len(rows) >= 10:
                picked = [x for x in rows if str(x.get("day", ""))[:10] == target_date]
                if not picked:
                    return None
                p = [round(float(x["close"]), 2) for x in picked]
                v = [int(float(x["volume"])) for x in picked]
                t = [str(x["day"])[11:16] for x in picked]
                return p, v, t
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
            # 新缓存为 [p, v, times] 三元组；旧两元组缓存含跨日脏数据，必须重抓
            has_times = all(isinstance(v, (list, tuple)) and len(v) == 3 for v in cache.values())
            if has_times and len(cache) > len(symbols) * 0.9:  # 缓存基本完整
                lens = sorted(len(v[2]) if isinstance(v, (list, tuple)) and v else 0
                              for v in cache.values())
                med = lens[len(lens) // 2] if lens else 0
                # 非盘中市场已收盘/休市，分时已定型，无需追平"应有根数"（法定节假日
                # expected_min_bars 仍按工作日算 48，会误触发无效重抓）
                behind = trading and med < max(0, need - 1)
                fresh = (not trading) or age < MINUTE_TTL
                if not behind and fresh:
                    reason = f"非盘中复用(应有{need}根/实有{med}根)" if not trading else f"盘中新鲜(年龄{int(age)}s, {med}根)"
                    print(f"使用分时缓存 ({len(cache)} 只, {reason})", file=sys.stderr)
                    return cache
                why = f"分钟线落后(应有{need}根/实有{med}根)" if behind else f"盘中过期(年龄{int(age)}s>={MINUTE_TTL}s)"
                print(f"分时缓存{why} -> 定时重抓", file=sys.stderr)
            elif cache:
                print("分时缓存为旧格式(缺真实时间戳/含跨日数据) -> 强制重抓", file=sys.stderr)
        except Exception:
            pass

    trigger = "强制重抓" if force else ("盘中定时重抓" if trading else "首次/补齐抓取")
    target_date = minute_cache_path().rsplit("minute_", 1)[-1][:-5]
    print(f"{trigger}全市场分时 ({len(symbols)} 只, 交易日={target_date}, 应有{need}根)...", file=sys.stderr)
    result = {}
    done = 0
    with ThreadPoolExecutor(max_workers=48) as ex:
        futs = {ex.submit(fetch_minute, s, target_date): s for s in symbols}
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
    if not result:
        # 休市日/源站无当日分时：绝不把空结果写成缓存，回退最近有效交易日缓存
        day, fallback = latest_minute_cache()
        if fallback:
            print(f"分时抓取 0/{len(symbols)}，回退 {day} 分时缓存", file=sys.stderr)
            with open(fallback, encoding="utf-8") as f:
                return json.load(f)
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
    # 全局分时时间轴：用当天真实 HH:MM（来自新浪 day 字段）而不是猜测的固定序号。
    # 下午首根按接口实际返回（13:05 或 13:15），避免时间轴标错。
    minute_times = sorted({t for val in minute.values()
                           if isinstance(val, (list, tuple)) and len(val) == 3
                           for t in val[2]})[:N_MIN]
    tmap = {t: i for i, t in enumerate(minute_times)}
    M = len(minute_times)

    # 以共享日期轴对齐每只股票：按日期取值，停牌/次新股缺失日留 null，
    # 绝不用前值/最早K线填充，否则详情图会出现平直假K线和重复量柱。
    # 分时条对应的真实交易日：交易日盘中/盘后=当天（dates 末根含实时bar），
    # 周末/节假日抓到的其实是最近一个交易日的全天分时，不能标成日历日。
    minute_date = dates[-1] if dates else az.live_trade_date()
    mcp = minute_cache_path()
    if minute and _valid_minute_cache(mcp):
        minute_date = os.path.basename(mcp)[7:17]
    out = {"dates": dates, "mtime": minute_times, "minute_updated": m_updated,
           "minute_date": minute_date, "d": {}}
    for sym, h in full.items():
        idx = {d: i for i, d in enumerate(h["d"])}
        o, hi, lo, c, v = [], [], [], [], []
        for d in dates:
            j = idx.get(d)
            if j is None:
                o.append(None); hi.append(None); lo.append(None)
                c.append(None); v.append(None)
            else:
                o.append(round(h["o"][j], 2)); hi.append(round(h["h"][j], 2))
                lo.append(round(h["l"][j], 2)); c.append(round(h["c"][j], 2))
                v.append(round(h["v"][j] / 1e4))  # 万股
        mp, mv = [None] * M, [None] * M
        val = minute.get(sym)
        if isinstance(val, (list, tuple)) and len(val) == 3:
            p, vv, tt = val
            for k, t in enumerate(tt):
                slot = tmap.get(t)
                if slot is not None and k < len(p) and k < len(vv):
                    mp[slot] = p[k]
                    mv[slot] = vv[k]
        out["d"][sym] = [o, hi, lo, c, v, mp, mv]

    raw = json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with open(OUT, "wb") as f:
        f.write(raw)
    print(f"详情数据已生成: {OUT}", file=sys.stderr)
    print(f"  原始 {len(raw)/1024/1024:.2f}MB（Pages 自动 gzip 传输，前端无需解压）", file=sys.stderr)
    print(f"  覆盖 {len(out['d'])} 只, 分时覆盖 {len(minute)} 只", file=sys.stderr)
    return out


if __name__ == "__main__":
    force = "--refresh" in sys.argv
    force_minute = "--refresh-minute" in sys.argv
    build(force=force, force_minute=force_minute)
