#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pattern_engine.py - K线形态识别引擎

识别四种短线形态：
  1. N字反包        - 涨→回调→再反包创/逼前高，形似 N
  2. 低位放量N字反包 - N字反包 + 处于低位区间 + 放量
  3. 老鸭头          - 均线鸭头形态（5/10/20/60日线，两金叉夹死叉）
  4. 分歧转强        - 高位分歧（长上影/放量滞涨）后放量阳线反包转强

依赖完整K线（含low），单独缓存到 .astock_cache/kline_full_{date}.json.gz。

用法:
    import pattern_engine as pe
    full = pe.load_full_kline(market_rows)   # {symbol: {d,o,h,l,c,v}}
    tags = pe.recognize(symbol, full[symbol])
"""

import gzip
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import requests

import astock_analyze as az

CACHE_DIR = az.CACHE_DIR
KLINE = az.KLINE
HEADERS = az.SINA_HEADERS
FULL_DAYS = 150          # 形态识别所需历史长度
CONCURRENCY = 20


def _full_cache_path(trade_date):
    return os.path.join(CACHE_DIR, f"kline_full_{trade_date}.json.gz")


def fetch_full_kline(symbol):
    """拉取单只完整K线（含low），返回精简 dict。"""
    url = f"{KLINE}?symbol={symbol}&scale=240&ma=no&datalen={FULL_DAYS}"
    try:
        r = requests.get(url, headers=HEADERS, timeout=12)
        r.encoding = "gbk"
        rows = json.loads(r.text)
        if not rows:
            return symbol, None
        return symbol, {
            "d": [x["day"] for x in rows],
            "o": [float(x["open"]) for x in rows],
            "h": [float(x["high"]) for x in rows],
            "l": [float(x["low"]) for x in rows],
            "c": [float(x["close"]) for x in rows],
            "v": [float(x["volume"]) for x in rows],
        }
    except Exception:
        return symbol, None


def load_full_kline(market_rows, force_refresh=False):
    """加载全市场完整K线，优先读缓存。"""
    symbols = [r["symbol"] for r in az.clean_market_rows(market_rows)]
    trade_date = az.deep_cache_date()
    path = _full_cache_path(trade_date)

    if not force_refresh and os.path.exists(path):
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                cached = json.load(f)
            if len(cached) >= len(symbols) * 0.8:
                print(f"使用完整K线缓存 ({trade_date}, {len(cached)} 只)", file=sys.stderr)
                return cached
        except Exception:
            pass

    print(f"拉取全市场完整K线 {len(symbols)} 只（并发 {CONCURRENCY}）...", file=sys.stderr)
    result = {}
    done = 0
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as ex:
        futs = {ex.submit(fetch_full_kline, s): s for s in symbols}
        for fut in as_completed(futs):
            sym, data = fut.result()
            if data:
                result[sym] = data
            done += 1
            if done % 1000 == 0:
                print(f"  进度 {done}/{len(symbols)}", file=sys.stderr)
    os.makedirs(CACHE_DIR, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, separators=(",", ":"))
    print(f"完整K线缓存完成: {len(result)} 只", file=sys.stderr)
    return result


def ma(vals, n, i):
    """第 i 根（含）往前 n 日均线。"""
    if i < n - 1:
        return None
    return sum(vals[i - n + 1:i + 1]) / n


# ---------- 形态 1 / 2：N字反包 系列 ----------
def pattern_n_shape(h, low_pos=False):
    """
    N字反包：上涨→回调(不破起涨点)→放量反包前高。
    返回 (bool, 说明)。low_pos=True 时附加"低位放量"约束。
    """
    if not h or len(h["c"]) < 45:
        return False, ""
    c, hi, lo, v = h["c"], h["h"], h["l"], h["v"]
    n = len(c)
    cur = c[-1]

    # 在近 40 天中定位：前高 P（窗口 [t-30, t-8]），回调低点 T（P 之后）
    seg_start = n - 40
    # 前高：近 30~8 天区间的最高价及其位置
    ph_idx = seg_start
    for i in range(n - 30, n - 7):
        if i >= n or i < seg_start:
            continue
        if hi[i] > hi[ph_idx]:
            ph_idx = i
    ph = hi[ph_idx]
    # 回调低点：前高之后到昨天的最低价
    tv_idx = ph_idx
    for i in range(ph_idx + 1, n - 1):
        if lo[i] < lo[tv_idx]:
            tv_idx = i
    tv = lo[tv_idx]
    # 起涨点：前高之前 5~25 天的最低价（N 的左下角）
    base_idx = max(seg_start, ph_idx - 25)
    base = min(lo[base_idx:ph_idx]) if ph_idx > base_idx else lo[ph_idx]

    # 基本N字结构
    if not (ph > tv * 1.06):          # 高点明显高于回调低点（有回调空间）
        return False, ""
    if not (tv >= base * 0.97):       # 回调低点不破起涨点（抬高，才是N不是M/头肩）
        return False, ""
    if not (cur > tv * 1.05):         # 从回调低点反弹有力
        return False, ""
    if not (cur >= ph * 0.97):        # 逼近或反包前高
        return False, ""
    # 近3日确实处于上涨（避免下跌途中因前高在低位而误判）
    if not (cur > c[-4] * 1.01):
        return False, ""
    if not (c[-1] > c[-2]):           # 当日收阳，反包 underway
        return False, ""

    # 放量确认：近3日均量 / 近20日均量
    v3 = sum(v[-3:]) / 3
    v20 = sum(v[-20:]) / 20 if n >= 20 else v3
    vr = v3 / v20 if v20 else 1.0

    if low_pos:
        # 低位：当前价距近 120 天最高价有较大空间，或处于历史区间下半部
        lookback = min(120, n)
        period_high = max(hi[-lookback:])
        period_low = min(lo[-lookback:])
        pos = (cur - period_low) / max(1e-9, (period_high - period_low))
        if pos > 0.55:                # 位置不能在区间上半部
            return False, ""
        if vr < 1.5:                  # 低位反包要求放量更强
            return False, ""
        return True, f"低位反包·位置{pos*100:.0f}%·量比{vr:.1f}"

    if vr < 1.2:
        return False, ""
    return True, f"N字反包·量比{vr:.1f}"


# ---------- 形态 3：老鸭头 ----------
def pattern_laoyatou(h):
    """
    老鸭头：5/10/20/60均线，两次金叉夹一次死叉，回调不破60线，
    当前处于二次金叉初期且放量。
    """
    if not h or len(h["c"]) < 75:
        return False, ""
    c, v = h["c"], h["v"]
    n = len(c)
    ma5 = [ma(c, 5, i) for i in range(n)]
    ma10 = [ma(c, 10, i) for i in range(n)]
    ma60 = [ma(c, 60, i) for i in range(n)]

    # 在近 25 天内找最近一次 5上穿10（金叉2，鸭头抬起）
    cross2 = -1
    for i in range(n - 25, n):
        if ma5[i] is None or ma10[i] is None or ma5[i - 1] is None or ma10[i - 1] is None:
            continue
        if ma5[i - 1] <= ma10[i - 1] and ma5[i] > ma10[i]:
            cross2 = i
    # 若最近没金叉但当前已多头排列且金叉就在26~35天前，也接受
    if cross2 < 0:
        for i in range(n - 35, n - 25):
            if ma5[i] is not None and ma10[i] is not None and ma5[i - 1] is not None \
                    and ma5[i - 1] <= ma10[i - 1] and ma5[i] > ma10[i]:
                cross2 = i
                break
    if cross2 < 0:
        return False, ""

    # 在金叉2 之前找一次死叉（5下穿10，鸭头回调）；窗口放宽到50天
    dead = -1
    cross1 = -1
    for i in range(max(60, cross2 - 50), cross2):
        if ma5[i] is None or ma10[i] is None or ma5[i - 1] is None or ma10[i - 1] is None:
            continue
        if ma5[i - 1] >= ma10[i - 1] and ma5[i] < ma10[i]:
            dead = i                      # 记录最近的死叉（鸭嘴）
        if ma5[i - 1] <= ma10[i - 1] and ma5[i] > ma10[i]:
            cross1 = i                    # 记录更早的金叉（鸭颈启动）
    if dead < 0 or cross1 < 0 or not (cross1 < dead < cross2):
        return False, ""

    # 回调不破60线太多（鸭嘴不深跌，容差放宽到0.92）
    if ma60[cross2] is None:
        return False, ""
    if min(c[dead:cross2 + 1]) < ma60[cross2] * 0.92:
        return False, ""
    # 60线向上（近10日）
    if ma60[-1] <= ma60[max(0, n - 11)]:
        return False, ""
    # 当前多头排列
    if not (ma5[-1] > ma10[-1]):
        return False, ""
    # 选股聚焦：金叉后近3日重心上移（排除二次金叉后又深度回调的）
    if not (c[-1] > c[-4] * 1.005):
        return False, ""
    v3 = sum(v[-3:]) / 3
    v20 = sum(v[-20:]) / 20
    vr = v3 / v20 if v20 else 1.0
    if vr < 1.0:
        return False, ""
    return True, f"老鸭头·二次金叉{n-1-cross2}日前·量比{vr:.1f}"


# ---------- 形态 4：分歧转强 ----------
def pattern_fenqi(h):
    """
    分歧转强：近几日出现放量分歧（长上影/放量滞涨/大阴），
    随后放量阳线反包，收盘收复分歧日失地并创近高。
    """
    if not h or len(h["c"]) < 40:
        return False, ""
    c, o, hi, lo, v = h["c"], h["o"], h["h"], h["l"], h["v"]
    n = len(c)
    v20 = sum(v[-20:]) / 20

    # 找近 6 天内的分歧日：长上影 or 放量振幅大 but 涨幅有限
    fq = -1
    for i in range(n - 6, n - 1):
        if i < 1 or i >= n:
            continue
        body = abs(c[i] - o[i])
        upper = hi[i] - max(c[i], o[i])
        amp = hi[i] - lo[i]
        vr_i = v[i] / v20 if v20 else 1.0
        pct_i = (c[i] / c[i - 1] - 1) * 100
        is_fenqi = (upper > body * 1.5 and upper / c[i] > 0.02 and vr_i > 1.3) or \
                   (amp / c[i] > 0.06 and vr_i > 1.5 and pct_i < 3)
        if is_fenqi:
            fq = i
    if fq < 0:
        return False, ""

    # 分歧日之后（含今日）出现转强：放量阳线，收盘 > 分歧日收盘，逼近/超过分歧日最高
    for j in range(fq + 1, n):
        if c[j] > o[j] and c[j] > c[fq] * 1.02:
            vr_j = v[j] / v20 if v20 else 1.0
            if vr_j > 1.2 and c[j] >= hi[fq] * 0.98:
                return True, f"分歧转强·分歧后{n-1-j}日反包·量比{vr_j:.1f}"
    return False, ""


# ---------- 形态 5：海龟突破（唐奇安通道20日新高）----------
def pattern_turtle(h):
    """海龟突破：收盘创近20日新高（突破唐奇安上轨），放量、多头。"""
    if not h or len(h["c"]) < 40:
        return False, ""
    c, hi, v = h["c"], h["h"], h["v"]
    n = len(c)
    cur = c[-1]
    # 前20日最高（不含今日）
    prior_high = max(hi[-21:-1])
    if cur <= prior_high:                # 未突破上轨
        return False, ""
    v5 = sum(v[-5:]) / 5
    v20 = sum(v[-20:]) / 20 if n >= 20 else v5
    vr = v5 / v20 if v20 else 1.0
    if vr < 1.2:                         # 突破需放量
        return False, ""
    if not (c[-1] > c[-2] > c[-3]):      # 近3日连强
        return False, ""
    return True, f"海龟突破·破20日高{prior_high:.2f}·量比{vr:.1f}"


# ---------- 形态 6：均线放量（多头排列+放量启动）----------
def pattern_ma_volume(h):
    """均线放量：5>10>20>60多头排列，回调到5/10线附近后放量阳线启动。"""
    if not h or len(h["c"]) < 70:
        return False, ""
    c, o, v = h["c"], h["o"], h["v"]
    n = len(c)
    ma5 = [ma(c, 5, i) for i in range(n)]
    ma10 = [ma(c, 10, i) for i in range(n)]
    ma20 = [ma(c, 20, i) for i in range(n)]
    ma60 = [ma(c, 60, i) for i in range(n)]
    if not (ma5[-1] > ma10[-1] > ma20[-1] > ma60[-1]):
        return False, ""
    # 今日放量阳线
    v5 = sum(v[-5:]) / 5
    v20 = sum(v[-20:]) / 20
    vr = v5 / v20 if v20 else 1.0
    if vr < 1.3 or not (c[-1] > o[-1]):
        return False, ""
    # 昨日或前日曾回踩5/10线（不远离）
    touched = any(abs(c[i] - ma10[i]) / c[i] < 0.03 for i in range(n - 4, n - 1) if ma10[i])
    if not touched:
        return False, ""
    return True, f"均线放量·多头排列·量比{vr:.1f}"


# ---------- 形态 7：高窄旗形（强势整理后突破）----------
def pattern_flag(h):
    """高窄旗形：前期快速拉升（旗杆），近10日窄幅横盘（旗面），今日放量突破。"""
    if not h or len(h["c"]) < 40:
        return False, ""
    c, hi, lo, v = h["c"], h["h"], h["l"], h["v"]
    n = len(c)
    # 旗杆：15~30天前有一段快速上涨（区间涨幅>15%）
    pole_start = n - 30
    pole_end = n - 12
    if c[pole_end] <= c[pole_start] * 1.15:
        return False, ""
    # 旗面：近10日振幅收窄（最高/最低 < 8%）
    face = c[-11:-1]
    fh, fl = max(hi[-11:-1]), min(lo[-11:-1])
    if fh / fl > 1.10:
        return False, ""
    # 今日放量突破旗面上沿
    v5 = sum(v[-5:]) / 5
    v20 = sum(v[-20:]) / 20
    vr = v5 / v20 if v20 else 1.0
    if not (c[-1] >= fh * 0.99 and vr > 1.2):
        return False, ""
    return True, f"高窄旗形·旗面振幅{(fh/fl-1)*100:.1f}%·量比{vr:.1f}"


# ---------- 形态 8：涨停回踩（涨停后缩量回调再启动）----------
def pattern_limitup_pullback(h, symbol=None, name=None):
    """涨停回踩：近5~12日出现过涨停，随后缩量回调不破涨停起点，今日放量转强。
    涨停阈值按个股板块/ST 规则计算（主板10%、ST5%、创业板/科创20%、北交30%），
    不能对全市场统一用 9.5%：否则创业板+10%误判涨停、ST 5%涨停被漏掉。
    """
    if not h or len(h["c"]) < 30:
        return False, ""
    c, o, v = h["c"], h["o"], h["v"]
    n = len(c)
    v20 = sum(v[-20:]) / 20
    thr = (az.limit_threshold(symbol, name) - 0.3) if symbol else 9.5
    # 找近5~12日的涨停日
    zt = -1
    for i in range(n - 12, n - 4):
        if i < 1:
            continue
        pct = (c[i] / c[i - 1] - 1) * 100
        if pct >= thr:
            zt = i
    if zt < 0:
        return False, ""
    zt_close = c[zt]
    # 回调：涨停后最低不破涨停日前收盘的97%
    if min(c[zt + 1:n - 1]) < c[zt - 1] * 0.97:
        return False, ""
    # 回调缩量
    pull_v = sum(v[zt + 1:n - 1]) / max(1, n - 2 - zt)
    if pull_v > v[zt] * 0.9:
        return False, ""
    # 今日放量转强
    vr = v[-1] / v20 if v20 else 1.0
    if not (c[-1] > o[-1] and c[-1] >= zt_close * 0.98 and vr > 1.2):
        return False, ""
    return True, f"涨停回踩·涨停{n-1-zt}日前·量比{vr:.1f}"


# ---------- 形态 9：动量新高（近20日绝对涨幅+创60日新高，非横截面RPS排名）----------
def pattern_rps(h):
    """动量新高：近20日绝对涨幅 >18% 且创60日新高、近5日延续上行。
    说明：这是绝对动量条件，不做全市场横截面相对强度排名，故不称「RPS突破」；
    保留 key 'rps' 仅为兼容历史数据结构。
    """
    if not h or len(h["c"]) < 70:
        return False, ""
    c, hi = h["c"], h["h"]
    n = len(c)
    r20 = (c[-1] / c[-21] - 1) * 100
    if r20 < 18:                         # 近20日涨幅需强劲
        return False, ""
    cur = c[-1]
    prior60 = max(hi[-61:-1])
    if cur <= prior60:                   # 创60日新高
        return False, ""
    # 强度持续：近5日涨幅也为正
    if not (c[-1] > c[-6]):
        return False, ""
    return True, f"动量新高·20日+{r20:.0f}%·创60日新高"


ALL_PATTERNS = [
    ("n_shape", "N字反包"),
    ("n_shape_low", "低位放量N字反包"),
    ("laoyatou", "老鸭头"),
    ("fenqi", "分歧转强"),
    ("turtle", "海龟突破"),
    ("ma_volume", "均线放量"),
    ("flag", "高窄旗形"),
    ("limitup_pullback", "涨停回踩"),
    ("rps", "动量新高"),
]


def overlay_live_bar(klines, market_rows, live_date=None, force=False):
    """盘中用实时行情快照把"当天实时K线"叠加到日K缓存末尾（通用版）。

    新浪日K的当天数据要收盘后才生成，盘中缓存末根停在上一交易日。本函数用实时
    快照（open/high/low/trade/volume）构造当天这一根K线，让所有依赖日K的功能栏
    盘中也能反映当天：
      - 缓存末根日期 == 当天：用实时值覆盖末根；
      - 缓存末根日期 <  当天：追加一根当天K线；
      - 非盘中且非 force：原样返回，不改动（避免用快照污染收盘后的稳定历史）。
    支持两种结构：full {d,o,h,l,c,v} 和 hist {d,c,h,v,o}——只叠加实际存在的字段，
    缺 low 的 hist 自动跳过 l。返回 (叠加后的 dict, 叠加只数, 生效交易日)。
    全市场零额外网络请求。force=True 用于收盘后实测叠加逻辑。
    """
    if not klines or not market_rows:
        return klines, 0, None
    market_rows = az.clean_market_rows(market_rows)
    if not market_rows:
        return klines, 0, None
    if live_date is None:
        try:
            live_date = az.live_trade_date()
        except Exception:
            live_date = datetime.now().strftime("%Y-%m-%d")
    try:
        trading = az.is_trade_session()
    except Exception:
        trading = False
    # 保护窗口（含午休与 15:00-15:35 盘后缓冲）直接叠加；
    # 盘后/窗口外仅当快照交易日确实比缓存末根更新时才叠加，避免用旧快照污染收盘历史。
    # 注意：不能用 ts[:10] > live_date 自比——live_date 本身就取自同一份快照 ticktime，
    # 该条件几乎永远不成立，会导致 15:00 后发布回退成昨日口径。
    if not force and not trading:
        snap_date = ""
        for r in market_rows[:50]:
            ts = r.get("ticktime", "")
            if ts and len(ts) >= 10 and ts[:10] != "1970-01-01":
                snap_date = ts[:10]
                break
        cache_last = ""
        for h in klines.values():
            if h.get("d"):
                cache_last = h["d"][-1]
                break
        if not snap_date or (cache_last and snap_date <= cache_last):
            return klines, 0, None
        live_date = snap_date

    # 实时快照键值：字段 -> 值（只取存在的 OHLCV）
    by_sym = {}
    for r in market_rows:
        try:
            price = float(r.get("trade", 0))
            if price <= 0:
                continue
            by_sym[r["symbol"]] = {
                "o": float(r.get("open") or price),
                "h": float(r.get("high") or price),
                "l": float(r.get("low") or price),
                "c": price,
                "v": float(r.get("volume", 0)),
            }
        except Exception:
            continue

    out = {}
    overwritten = 0
    for sym, h in klines.items():
        q = by_sym.get(sym)
        if not q or not h.get("d"):
            out[sym] = h
            continue
        new = {k: list(v) for k, v in h.items() if isinstance(v, list)}
        if h["d"][-1] == live_date:
            for key in ("o", "h", "l", "c", "v"):
                if key in new and key in q:      # 缺 low 的 hist 自动跳过
                    new[key][-1] = q[key]
            overwritten += 1
        elif h["d"][-1] < live_date:
            new["d"].append(live_date)
            for key in ("o", "h", "l", "c", "v"):
                if key in new and key in q:
                    new[key].append(q[key])
            overwritten += 1
        out[sym] = new
    return out, overwritten, live_date


def slice_last(h):
    """去掉最后一根K线，得到"截至昨天"的历史，用于判定当日新触发/失效信号。"""
    if not h or len(h.get("c", [])) < 2:
        return None
    return {k: v[:-1] for k, v in h.items() if isinstance(v, list)}


def recognize(symbol, h, name=None):
    """返回 {pattern_key: (bool, desc)}。name 用于 ST 涨停阈值判定。"""
    out = {}
    ok, desc = pattern_n_shape(h, low_pos=False)
    out["n_shape"] = (ok, desc)
    ok, desc = pattern_n_shape(h, low_pos=True)
    out["n_shape_low"] = (ok, desc)
    ok, desc = pattern_laoyatou(h)
    out["laoyatou"] = (ok, desc)
    ok, desc = pattern_fenqi(h)
    out["fenqi"] = (ok, desc)
    ok, desc = pattern_turtle(h)
    out["turtle"] = (ok, desc)
    ok, desc = pattern_ma_volume(h)
    out["ma_volume"] = (ok, desc)
    ok, desc = pattern_flag(h)
    out["flag"] = (ok, desc)
    ok, desc = pattern_limitup_pullback(h, symbol, name)
    out["limitup_pullback"] = (ok, desc)
    ok, desc = pattern_rps(h)
    out["rps"] = (ok, desc)
    return out
