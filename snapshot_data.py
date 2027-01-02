#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
snapshot_data.py - 60 秒档轻量快照：只刷新行情/涨停池/消息共振，深度字段复用上一版。

分层思路（2026-12-31）：
  完整档（refresh_dashboard.py）盘中实测 4分41秒，其中分时全市场重抓 47s、
  detail.json 生成 23s、两次实时 bar 叠加 43s、缓存判读 87s。
  而全市场行情 16s + 涨停池 9s + 财联社共振 3s 合计不到 30s。
  本脚本只走轻量链路，复用上一版 data.json 的 K线/形态/分时/详情字段，
  让 5 分钟调度内线上价格与涨跌停口径保持新鲜，深度档随后覆盖补齐。

安全约束：
  - 没有可用上一版、或上一版股票数低于门槛时直接失败，不发布残缺快照。
  - 跨交易日首轮快照拒绝发布（口径落后），交给完整档重建。
  - 复用 dashboard_data._fetch_market_safe() 的脏响应过滤、快照回退与 warnings 链路。
"""
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

import astock_analyze as az
import dashboard_data as dd

try:
    import limitup_engine as lu
except ImportError:
    lu = None
try:
    import news_engine as ne
except ImportError:
    ne = None
try:
    import index_data
except ImportError:
    index_data = None

try:
    import source_health
except ImportError:
    source_health = None

BJ_TZ = timezone(timedelta(hours=8))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE_DIR, "dashboard", "data.json")
TOP_N = 100
MIN_TOTAL = 5000

# 快照档需要继承的逐股字段（来自上一版 screen，按 code 对齐）
INHERIT_SCREEN_FIELDS = ("industry_key", "industry", "pct5", "pct10", "pct20",
                         "vol_ratio", "newhigh", "pats", "pat_desc", "st_anomaly")
# 深度档字段整块继承，不在快照档重算
INHERIT_BLOCKS = ("pattern_results", "multi_resonance", "kline", "alerts",
                  "kline_date", "kline_live", "pattern_date", "pattern_live",
                  "quote_date", "volume_boards")


def _mood(zt_n, seal, up_cnt, down_cnt, heat):
    """与 dashboard_data.build() 完全一致的市场情绪研判口径。"""
    updown_ratio = up_cnt / max(1, up_cnt + down_cnt)
    board_avg = sum(h["avg_pct"] for h in heat) / len(heat) if heat else 0
    board_pos = sum(1 for h in heat if h["avg_pct"] > 0)
    import sentiment_config
    mood, mood_cls = sentiment_config.mood_level(seal, zt_n)
    if (updown_ratio < 0.45 or board_avg < -0.5 or board_pos <= len(heat) / 2) and mood in ("亢奋", "偏强"):
        mood, mood_cls = "中性", "neutral"
    if updown_ratio < 0.3 and board_avg < -1:
        mood, mood_cls = "偏弱", "cold"
    return mood, mood_cls, updown_ratio, board_avg


def _warnings_from_stats(stocks):
    """把脏分页/漏股统计写入 warnings，口径与 dashboard_data.build() 一致。"""
    ws = []
    st = getattr(az, "LAST_FETCH_STATS", {}) or {}
    dirty = int(st.get("dirty_pages", 0) or 0)
    skipped = int(st.get("skipped_pages", 0) or 0)
    if dirty or skipped:
        ws.append(
            f"行情源脏响应 {dirty} 次、跳过 {skipped} 页，可能漏股"
            f"（原始 {st.get('raw_rows', 0)} 行、唯一 {st.get('unique', 0)} 只）"
        )
    if 0 < len(stocks) < MIN_TOTAL:
        ws.append(f"有效股票仅 {len(stocks)} 只（低于 {MIN_TOTAL} 只门槛），可能漏股")
    if st.get("fallback_used"):
        ws.append(f"行情主源降级至 {st.get('source')}：{st.get('fallback_note', '备用源接管')}")
    return ws


def build():
    if not os.path.exists(DATA_FILE):
        print("[快照档] 缺少上一版 data.json，跳过并等待完整档", file=sys.stderr)
        return 2
    try:
        prev = json.load(open(DATA_FILE, encoding="utf-8"))
    except Exception as e:
        print(f"[快照档] 上一版 data.json 不可解析({e})，等待完整档", file=sys.stderr)
        return 2
    if (prev.get("total") or 0) < MIN_TOTAL or not prev.get("screen"):
        print("[快照档] 上一版数据不足门槛，跳过并等待完整档", file=sys.stderr)
        return 2

    dd.WARNINGS.clear()
    print("[快照档] 拉取全市场行情...", file=sys.stderr)
    market = dd._fetch_market_safe()
    if not market:
        print("[快照档] 无法获取全市场行情，保留上一版", file=sys.stderr)
        return 1
    print(f"[快照档] 全市场 {len(market)} 只", file=sys.stderr)

    ts = market[0].get("ticktime", "") if market else ""
    live_date = ts[:10] if ts and len(ts) >= 10 else datetime.now(BJ_TZ).strftime("%Y-%m-%d")
    # 跨交易日首轮：日K/形态/分时仍是昨日口径，快照档不得抢发
    if prev.get("live_date") and prev["live_date"] != live_date:
        print(f"[快照档] 跨交易日 ({prev['live_date']} -> {live_date})，"
              f"口径落后，交给完整档重建", file=sys.stderr)
        return 2

    # 按 code 继承上一版深度派生字段，只更新实时价格/涨幅/成交额等快照字段
    prev_by_code = {r["code"]: r for r in prev.get("screen", []) if r.get("code")}
    stocks = []
    for r in market:
        price = float(r.get("trade", 0))
        if price <= 0:
            continue
        old = prev_by_code.get(r["code"], {})
        s = {
            "symbol": r["symbol"], "code": r["code"], "name": r["name"],
            "board": az.board_of(r["symbol"]), "price": price,
            "pct": float(r.get("changepercent", 0)),
            "turnover": float(r.get("turnoverratio", 0)),
            "amount": float(r.get("amount", 0)) / 1e8,
            "pe": float(r.get("per", 0)),
        }
        for k in INHERIT_SCREEN_FIELDS:
            fallback = (False if k == "newhigh" else
                        [] if k in ("pats", "pat_desc") else
                        "未分类" if k == "industry" else
                        "" if k == "industry_key" else None)
            s[k] = old.get(k) if k in old else fallback
        stocks.append(s)
    if len(stocks) < MIN_TOTAL:
        print(f"[快照档] 有效股票仅 {len(stocks)} 只（< {MIN_TOTAL}），保留上一版", file=sys.stderr)
        return 1

    def top_by(field, n=TOP_N, board=None):
        arr = [s for s in stocks if s.get(field) is not None]
        if board:
            arr = [s for s in arr if s["board"] == board]
        arr.sort(key=lambda x: x[field], reverse=True)
        return arr[:n]

    boards = ["沪深主板", "科创板", "创业板"]
    leaderboards = {}
    for label, field in [("当日", "pct"), ("5日", "pct5"), ("10日", "pct10"), ("20日", "pct20")]:
        leaderboards[f"涨幅榜-{label}"] = {
            "all": top_by(field),
            **{b: top_by(field, TOP_N, b) for b in boards},
        }
    leaderboards["成交额榜"] = {"all": top_by("amount")}

    heat = []
    for b in boards + ["北交所"]:
        arr = [s for s in stocks if s["board"] == b]
        if not arr:
            continue
        heat.append({
            "board": b, "count": len(arr),
            "avg_pct": round(sum(s["pct"] for s in arr) / len(arr), 2),
            "amount": round(sum(s["amount"] for s in arr), 1),
            "up_ratio": round(sum(1 for s in arr if s["pct"] > 0) / len(arr) * 100, 1),
        })
    up_cnt = sum(1 for s in stocks if s["pct"] > 0)
    down_cnt = sum(1 for s in stocks if s["pct"] < 0)
    flat_cnt = len(stocks) - up_cnt - down_cnt

    # 涨停池：盘中超过 TTL 才重抓（与完整档同口径，约 9 秒）
    lu_res = None
    if lu is not None:
        try:
            force_pool = False
            cp = lu._cache_path(live_date)
            if os.path.exists(cp) and az.is_trade_session():
                force_pool = (time.time() - os.path.getmtime(cp)) >= 180
            lu_res = lu.analyze(lu.load_pool(live_date, force=force_pool))
        except Exception as e:
            print(f"[快照档] 涨停池获取失败，回退实时涨幅统计: {e}", file=sys.stderr)

    # 连板数沿用上一版涨停明细（快照档不重算历史日K）
    prev_streak = {}
    for d in (prev.get("limitup") or {}).get("all_details") or []:
        if d.get("code") and d.get("streak") is not None:
            prev_streak[d["code"]] = d["streak"]
    limit_up, limit_down, near_up = [], [], []
    for s in stocks:
        thr = az.limit_threshold(s["symbol"], s["name"])
        item = {**s, "thr": thr, "streak": prev_streak.get(s["code"], 0)}
        if s["pct"] >= thr - 0.5:
            limit_up.append(item)
        elif s["pct"] <= -thr + 0.5:
            limit_down.append(item)
        elif s["pct"] >= thr - 2.5:
            near_up.append(item)
    limit_up.sort(key=lambda x: (x["streak"], x["amount"]), reverse=True)
    seal_ratio = len(limit_up) / max(1, len(limit_up) + len(near_up)) * 100
    streak_dist = Counter(x["streak"] for x in limit_up)
    board_dist = Counter(x["board"] for x in limit_up)

    if lu_res:
        sentiment = lu_res["sentiment"]
        zt_n, dt_n = sentiment["zt"], sentiment["dt"]
        seal = sentiment["seal_ratio"]
        mood, mood_cls, _, _ = _mood(zt_n, seal, up_cnt, down_cnt, heat)
        limitup = {
            "source": "东财涨停池+同花顺涨停原因",
            "count": zt_n, "down_count": dt_n,
            "near_count": sentiment["zb"], "seal_ratio": seal,
            "mood": mood, "mood_cls": mood_cls,
            "max_streak": sentiment["max_streak"],
            "leaders": lu_res["details"][:20],
            "all_details": lu_res["details"],
            "top_leaders": lu_res["leaders"],
            "concept_board": lu_res["concept_board"],
            "industry_board": lu_res["industry_board"],
            "streak_dist": {str(k): v for k, v in sorted(Counter(
                d["streak"] for d in lu_res["details"]).items(), reverse=True)},
            "board_dist": sentiment["board_dist"],
            "down_list": sentiment["down_list"],
        }
        ov_limit_up, ov_limit_down = zt_n, dt_n
    else:
        ov_limit_up, ov_limit_down = len(limit_up), len(limit_down)
        limitup = {
            "source": "日K估算",
            "count": ov_limit_up, "down_count": ov_limit_down,
            "near_count": len(near_up), "seal_ratio": round(seal_ratio, 1),
            "leaders": [{k: x[k] for k in ("name", "code", "board", "price", "pct", "streak", "amount")}
                        for x in limit_up[:12]],
            "top_leaders": [], "concept_board": [], "industry_board": [],
            "streak_dist": {str(k): v for k, v in sorted(streak_dist.items(), reverse=True)},
            "board_dist": dict(board_dist),
            "down_list": [{k: x[k] for k in ("name", "code", "board", "pct")} for x in limit_down[:8]],
        }

    # 新高榜沿用上一版（依赖日K历史，快照档不重算）
    newhigh = prev.get("newhigh", [])
    screen_fields = ("code", "name", "board", "price", "industry_key", "industry",
                     "pct", "pct5", "pct10", "pct20", "turnover", "amount", "pe",
                     "vol_ratio", "newhigh", "pats", "pat_desc", "st_anomaly")
    screen_data = [{k: s.get(k) for k in screen_fields} for s in stocks]

    warnings = list(dd.WARNINGS) + _warnings_from_stats(stocks)
    # 指数点位在快照档实时刷新（5 个轻量请求）；失败回退上一版并显式告警
    try:
        indices = index_data.build() if index_data else None
    except Exception as e:
        indices = None
        warnings.append(f"真实指数点位获取失败（{type(e).__name__}: {e}），沿用上一版")
    if indices and indices.get("items"):
        warnings.extend(indices.get("warnings") or [])
    else:
        indices = prev.get("indices") or {
            "source": "", "generated": "", "trade_date": "", "default": "sh000001",
            "items": {}, "warnings": ["真实指数点位不可用，02 确认的指数窗口条件不通过"],
        }
        if not indices.get("items"):
            warnings.append("真实指数点位不可用，02 确认的指数窗口条件不通过")
    data = {**prev}
    for k in INHERIT_BLOCKS:
        if k in prev:
            data[k] = prev[k]
    data.update({
        "tier": "snapshot",
        "generated": datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "generated_ts": int(time.time()),
        "quote_time": ts,
        "live_date": live_date,
        "total": len(stocks),
        "overview": {
            "up": up_cnt, "down": down_cnt, "flat": flat_cnt,
            "limit_up": ov_limit_up, "limit_down": ov_limit_down,
            "newhigh": len(newhigh),
        },
        "heat": heat,
        "indices": indices,
        "leaderboards": leaderboards,
        "limitup": limitup,
        "newhigh": newhigh,
        "screen": screen_data,
        "sym_map": {r["code"]: r["symbol"] for r in market if r.get("code")},
        "warnings": warnings,
        "source_health": (source_health.HEALTH.summary() if source_health else None),
    })

    # 消息共振刷新（约 3 秒）；失败时保留上一版并显式告警
    if ne:
        try:
            data["resonance"] = ne.build_resonance(data)
        except Exception as e:
            msg = f"消息面共振数据生成失败（{type(e).__name__}: {e}），沿用上一版"
            print("[news] " + msg, file=sys.stderr)
            data["resonance"] = prev.get("resonance", {"summary": {}, "mainline": [], "pending": [], "divergence": [], "risk": []})
            data["warnings"].append(msg)

    try:
        import public_content
        public_content.sanitize_public(data)
    except ImportError:
        pass
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print(f"[快照档] 数据已生成: {DATA_FILE} ({os.path.getsize(DATA_FILE)/1024:.0f} KB), "
          f"warnings={data['warnings']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(build())
