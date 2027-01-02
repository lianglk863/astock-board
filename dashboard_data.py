#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dashboard_data.py - 为网页看板生成数据 JSON

复用 astock_analyze 的全市场数据与缓存，输出看板所需的全部数据到
dashboard/data.json，供 dashboard.html 内嵌读取。

包含板块：概览 / 板块温度 / 涨幅榜 / 创新高 / K线 / 涨停连板 /
成交量榜 / 条件选股器数据 / 预警快照。

用法:
    python3 dashboard_data.py            # 生成数据
    python3 dashboard_data.py --refresh  # 强制刷新历史缓存
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

# GitHub Actions runner 为 UTC，显式固定北京时间（UTC+8），避免版本戳与交易日判断偏差 8 小时
BJ_TZ = timezone(timedelta(hours=8))

try:
    import astock_analyze as az
except ImportError:
    sys.exit("需要 astock_analyze.py 同目录")

try:
    import astock_alert as al
except ImportError:
    al = None

try:
    import pattern_engine as pe
except ImportError:
    pe = None

try:
    import limitup_engine as lu
except ImportError:
    lu = None

try:
    import news_engine as ne
except ImportError:
    ne = None

try:
    import industry_data as ind_data
except ImportError:
    ind_data = None

try:
    import index_data
except ImportError:
    index_data = None

try:
    import source_health
except ImportError:
    source_health = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE_DIR, "dashboard", "data.json")
MARKET_SNAPSHOT = os.path.join(BASE_DIR, ".astock_cache", "market_snapshot.json")
# 本轮构建的局部失败/降级告警，最终写入 DATA.warnings 并在页面顶部显式提示
WARNINGS = []


def board_of(sym):
    return az.board_of(sym)


def _parse_kline_rows(text):
    """安全解析新浪日K响应：只接受长度>=30的 dict 行列表，脏响应返回 None。

    新浪限流/异常时会返回 {"message": ...} 等非列表 JSON 或带脏元素的列表；
    所有类型与字段校验都在 try 内完成，避免 len()/下标在 try 外抛 TypeError
    中断整轮构建。
    """
    try:
        rows = json.loads(text)
        if not isinstance(rows, list) or len(rows) < 30:
            return None
        out = []
        for r in rows:
            if not isinstance(r, dict):
                return None
            out.append({
                "day": str(r["day"]),
                "open": float(r["open"]),
                "close": float(r["close"]),
                "low": float(r["low"]),
                "high": float(r["high"]),
                "volume": float(r.get("volume", 0) or 0),
            })
        return out
    except (ValueError, TypeError, KeyError):
        return None


def _valid_hist(h, full=False):
    """校验单只股票K线缓存结构，防止脏缓存触发下标/属性异常。"""
    if not isinstance(h, dict) or not isinstance(h.get("d"), list) or len(h["d"]) < 30:
        return False
    n = len(h["d"])
    keys = ("o", "c", "l", "v") if full else ("o", "c", "v")
    return all(isinstance(h.get(k), list) and len(h[k]) == n for k in keys)


def _dedup_market(rows):
    """先过滤脏行，再按 symbol 去重，防止上游/回退快照带入脏响应或重复代码。"""
    raw = rows if isinstance(rows, (list, tuple)) else []
    clean = az.clean_market_rows(raw)
    seen = {}
    for r in clean:
        sym = r["symbol"]
        old = seen.get(sym)
        if old is None or (float(r.get("trade", 0) or 0) > 0
                           and float(old.get("trade", 0) or 0) <= 0):
            seen[sym] = r
    out = list(seen.values())
    if len(out) != len(raw):
        print(f"[清洗去重] 行情快照 {len(raw)} 行 -> {len(out)} 只唯一代码", file=sys.stderr)
    return out


def _fetch_market_safe():
    """拉取全市场行情；若实时接口返回异常（如周末/盘前价格清零），回退到最近一次完好快照。"""
    market = _dedup_market(az.fetch_market_list())
    priced = sum(1 for r in market if float(r.get("trade", 0)) > 0)
    if market and priced >= 1000:
        # 行情完好，刷新快照
        try:
            os.makedirs(os.path.dirname(MARKET_SNAPSHOT), exist_ok=True)
            with open(MARKET_SNAPSHOT, "w", encoding="utf-8") as f:
                json.dump(market, f, ensure_ascii=False)
        except Exception:
            pass
        return market
    # 实时数据异常（priced 过少）——回退快照
    if os.path.exists(MARKET_SNAPSHOT):
        try:
            snap = _dedup_market(json.load(open(MARKET_SNAPSHOT, encoding="utf-8")))
            snap_priced = sum(1 for r in snap if float(r.get("trade", 0)) > 0)
            if snap_priced >= 1000:
                msg = f"实时行情异常(仅{priced}只有效)，已回退到旧快照({snap_priced}只)"
                print(msg, file=sys.stderr)
                WARNINGS.append(msg)
                return snap
        except Exception:
            pass
    WARNINGS.append(f"实时行情异常(仅{priced}只有效)且无可用快照，数据可能滞后")
    return market


def build(force=False):
    WARNINGS.clear()
    print("拉取全市场数据...", file=sys.stderr)
    market = _fetch_market_safe()
    if not market:
        sys.exit("无法获取全市场数据")
    print(f"全市场 {len(market)} 只", file=sys.stderr)
    hist = az.load_history(market, force_refresh=force)

    # 盘中：把"当天实时K线"叠加到基础日K，让所有依赖日K的功能栏盘中反映当天：
    # 量比、涨幅5/10日、成交量榜、新高榜、连板统计都基于 hist 计算。
    hist_live = 0
    if pe is not None:
        hist, hist_live, _ = pe.overlay_live_bar(hist, market)
        if hist_live:
            print(f"基础日K已叠加当天实时bar ({hist_live} 只) -> 量比/涨幅/成交量/新高/连板 盘中实时", file=sys.stderr)

    # 完整K线 + 形态识别（今天 + 昨天，用于判定当日新触发/失效信号）
    full_kline = {}
    pattern_map = {}
    pattern_prev = {}  # 截至昨天的命中，{sym: {key: (bool, desc)}}
    n_live = 0         # 盘中叠加实时K线的只数（供形态口径标注）
    if pe is not None:
        full_kline = pe.load_full_kline(market)
        # 盘中：用实时快照构造当天K线叠加到缓存末尾，让形态随盘中价格实时变化
        # （新浪日K当天数据要收盘后才生成，盘中缓存末根停在上一交易日）。
        full_kline, n_live, live_kdate = pe.overlay_live_bar(full_kline, market)
        if n_live:
            print(f"形态识别已叠加当天实时K线 ({live_kdate}, {n_live} 只)", file=sys.stderr)
        name_map = {r["symbol"]: r["name"] for r in market}
        for sym, h in full_kline.items():
            pattern_map[sym] = pe.recognize(sym, h, name=name_map.get(sym))
            hp = pe.slice_last(h)
            pattern_prev[sym] = pe.recognize(sym, hp, name=name_map.get(sym)) if hp else {}
        print("形态识别完成（含昨日对比）", file=sys.stderr)

    # 申万一级行业映射：仅供龙头工作台分组，失败不阻断原看板。
    industry_obj = {"source": "新浪财经·申万一级行业", "generated": "", "mapping": {}, "sectors": []}
    industry_meta = {"source": industry_obj["source"], "generated": "", "count": 0, "mapped": 0, "coverage": 0}
    if ind_data is not None:
        industry_obj, industry_warnings = ind_data.load_industries(market, force=False)
        industry_meta = ind_data.metadata(industry_obj, market)
        WARNINGS.extend(industry_warnings)
    else:
        WARNINGS.append("industry_data 模块不可用，龙头工作台行业分组为空")
    industry_mapping = industry_obj.get("mapping") or {}

    # 统一股票基础数据 + 选股器所需字段
    stocks = []
    for r in market:
        price = float(r.get("trade", 0))
        if price <= 0:
            continue
        symbol = r["symbol"]
        h = hist.get(symbol)
        v = h["v"] if h else []
        vol5 = sum(v[-5:]) / 5 if len(v) >= 5 else 0
        vol20 = sum(v[-20:]) / 20 if len(v) >= 20 else vol5
        vol_ratio = vol5 / vol20 if vol20 else 1.0
        nh = az.new_high_info(h, r)
        # 形态标签（今天命中）
        pats = pattern_map.get(symbol, {})
        pat_keys = [k for k, (ok, d) in pats.items() if ok]
        pat_desc = {k: d for k, (ok, d) in pats.items() if ok}
        # 昨天命中（用于判定当日新触发/失效）
        prev = pattern_prev.get(symbol, {})
        prev_keys = {k for k, (ok, d) in prev.items() if ok}
        pat_new = [k for k in pat_keys if k not in prev_keys]   # 今日新触发
        pat_del = [k for k in prev_keys if k not in pat_keys]   # 今日失效
        industry_hit = industry_mapping.get(str(r.get("code") or ""))
        stocks.append({
            "symbol": symbol, "code": r["code"], "name": r["name"],
            "board": board_of(symbol), "price": price,
            "industry_key": industry_hit[0] if industry_hit else "",
            "industry": industry_hit[1] if industry_hit else "未分类",
            "pct": float(r.get("changepercent", 0)),
            "turnover": float(r.get("turnoverratio", 0)),
            "amount": float(r.get("amount", 0)) / 1e8,
            "pe": float(r.get("per", 0)),
            "pct5": az.pct_change(h, 5),
            "pct10": az.pct_change(h, 10),
            "pct20": az.pct_change(h, 20),
            "vol_ratio": round(vol_ratio, 2),
            "newhigh": nh is not None,
            "pats": pat_keys,
            "pat_desc": pat_desc,
            "pat_new": pat_new,
            "pat_del": pat_del,
        })
        # ST 涨跌幅口径校验：名称含 ST 却超过对应板块 ST 上限，属数据源名称/涨跌幅不同步
        # （如已摘帽但名称未更新），如实保留行情源涨跌幅并打标，供前端提示，不伪造价格。
        if "ST" in r["name"].upper():
            st_cap = 5.0 if board_of(symbol) == "沪深主板" else (30.0 if board_of(symbol) == "北交所" else 20.0)
            if abs(float(r.get("changepercent", 0))) > st_cap + 0.5:
                stocks[-1]["st_anomaly"] = True

    # 榜单: 涨幅榜(当日/5日/10日) 各板块
    TOP_N = 100  # 各榜单统一展示前100只（不足则按实际数量）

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

    # 成交量榜: 1日/2日/3日累计成交量(万手)
    # 新浪日K volume 单位为「股」；1手=100股，1万手=1e6股，故除以 1e6（原 /1e4 放大了100倍）
    volume_boards = {}
    for label, days in [("1日", 1), ("2日", 2), ("3日", 3)]:
        arr = []
        for s in stocks:
            vs = az.vol_sum(hist.get(s["symbol"]), days)
            if vs is None:
                continue
            arr.append({**s, "vol": round(vs / 1e6, 1)})  # 万手
        arr.sort(key=lambda x: x["vol"], reverse=True)
        volume_boards[label] = arr[:TOP_N]

    # 板块热力: 各板块平均涨幅 + 成交额占比
    heat = []
    for b in boards + ["北交所"]:
        arr = [s for s in stocks if s["board"] == b]
        if not arr:
            continue
        avg_pct = sum(s["pct"] for s in arr) / len(arr)
        total_amt = sum(s["amount"] for s in arr)
        up = sum(1 for s in arr if s["pct"] > 0)
        heat.append({
            "board": b, "count": len(arr),
            "avg_pct": round(avg_pct, 2),
            "amount": round(total_amt, 1),
            "up_ratio": round(up / len(arr) * 100, 1),
        })

    # 涨跌分布
    up_cnt = sum(1 for s in stocks if s["pct"] > 0)
    down_cnt = sum(1 for s in stocks if s["pct"] < 0)
    flat_cnt = len(stocks) - up_cnt - down_cnt

    # 行情日期：优先从K线最新交易日提取（真实数据日），而非快照生成时间
    quote_date = ""
    for _h in hist.values():
        if _h and _h.get("d"):
            quote_date = _h["d"][-1]
            break
    if not quote_date and market:
        _ts = market[0].get("ticktime", "")
        if _ts:
            quote_date = _ts[:10]
    if not quote_date:
        quote_date = datetime.now(BJ_TZ).strftime("%Y-%m-%d")

    # 涨停 / 跌停 / 连板梯队（增强版：行业/概念/涨停原因/带动性）
    from collections import Counter
    # 涨停池对齐实时交易日（盘中即当天），不用滞后的日K末根 quote_date；
    # 盘中按缓存新鲜度重抓，避免集合竞价抓到的空池被缓存一整天。
    _ts0 = market[0].get("ticktime", "") if market else ""
    trade_date = _ts0[:10] if _ts0 and len(_ts0) >= 10 else datetime.now(BJ_TZ).strftime("%Y-%m-%d")
    lu_res = None
    if lu is not None:
        try:
            force_pool = ("--refresh" in sys.argv)
            cp = lu._cache_path(trade_date)
            if os.path.exists(cp) and az.is_trade_session() and not force_pool:
                age = time.time() - os.path.getmtime(cp)
                if age >= 180:   # 盘中缓存超过3分钟即重抓当日涨停池
                    force_pool = True
            lu_pool = lu.load_pool(trade_date, force=force_pool)
            lu_res = lu.analyze(lu_pool)
        except Exception as e:
            print(f"涨停池数据获取失败，回退日K统计: {e}", file=sys.stderr)

    # 基础日K统计（兜底 + 板块分布）
    limit_up, limit_down, near_up = [], [], []
    for s in stocks:
        thr = az.limit_threshold(s["symbol"], s["name"])
        streak = az.streak_count(hist.get(s["symbol"]), thr)
        item = {**s, "thr": thr, "streak": streak}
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
        # 用东财+同花顺增强数据；所有口径（顶部概览/涨停池/板块/连板/跌停列表）统一到东财真实涨停池
        sentiment = lu_res["sentiment"]
        zt_n, dt_n = sentiment["zt"], sentiment["dt"]
        limitup = {
            "source": "东财涨停池+同花顺涨停原因",
            "count": zt_n, "down_count": dt_n,
            "near_count": sentiment["zb"], "seal_ratio": sentiment["seal_ratio"],
            "mood": sentiment["mood"], "mood_cls": sentiment["mood_cls"],
            "max_streak": sentiment["max_streak"],
            "leaders": lu_res["details"][:20],       # 涨停梯队明细(含行业/概念/原因/带动性)
            "all_details": lu_res["details"],        # 全量涨停明细(供共振题材聚合，口径与涨停数一致)
            "top_leaders": lu_res["leaders"],        # 带动性龙头榜
            "concept_board": lu_res["concept_board"],# 概念题材榜(共振)
            "industry_board": lu_res["industry_board"],  # 行业涨停榜
            "streak_dist": {str(k): v for k, v in sorted(Counter(
                d["streak"] for d in lu_res["details"]).items(), reverse=True)},
            "board_dist": sentiment["board_dist"],
            "down_list": sentiment["down_list"],
        }
        # 顶部大数字与涨停池口径保持一致（消除 119 vs 86 等矛盾）
        ov_limit_up, ov_limit_down = zt_n, dt_n

        # 情绪综合研判：不只看封板率，还要结合全市场涨跌家数与板块均涨，
        # 避免"四大板块全绿、下跌远多于上涨却标偏强"的自相矛盾。
        updown_ratio = up_cnt / max(1, up_cnt + down_cnt)
        board_avg = sum(h["avg_pct"] for h in heat) / len(heat) if heat else 0
        board_pos = sum(1 for h in heat if h["avg_pct"] > 0)
        seal = sentiment["seal_ratio"]
        # 基础档位（封板率+涨停数，阈值统一由 sentiment_config 管理）
        import sentiment_config
        mood, mood_cls = sentiment_config.mood_level(seal, zt_n)
        # 市场广度硬约束：下跌占多数 或 板块普遍下跌时，情绪不得高于"中性"
        if (updown_ratio < 0.45 or board_avg < -0.5 or board_pos <= len(heat) / 2) and mood in ("亢奋", "偏强"):
            mood, mood_cls = "中性", "neutral"
        # 普跌行情进一步下调
        if updown_ratio < 0.3 and board_avg < -1:
            mood, mood_cls = "偏弱", "cold"
        limitup["mood"] = mood
        limitup["mood_cls"] = mood_cls
        print(f"情绪综合研判: 封板{seal}% 涨跌比{updown_ratio:.0%} 板块均涨{board_avg:.2f}% -> {mood}", file=sys.stderr)
    else:
        # 兜底：原日K统计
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

    # 新高统计
    newhigh = []
    for s in stocks:
        if not s["newhigh"]:
            continue
        info = az.new_high_info(hist.get(s["symbol"]), {"symbol": s["symbol"],
                    "name": s["name"], "changepercent": s["pct"],
                    "turnoverratio": s["turnover"]})
        if info:
            newhigh.append({
                "name": s["name"], "code": s["code"], "board": s["board"],
                "price": info["price"], "pct": info["pct"],
                "strength": info["strength"], "intent": info["intent"],
                "vol_ratio": round(info["vol_ratio"], 2),
            })
    newhigh.sort(key=lambda x: x["pct"], reverse=True)

    # 全市场精简数据（供前端交互筛选 + 搜索排序翻页）
    screen_fields = ("code", "name", "board", "price", "industry_key", "industry",
                     "pct", "pct5", "pct10", "pct20", "turnover", "amount", "pe",
                     "vol_ratio", "newhigh", "pats", "pat_desc", "st_anomaly")
    screen_data = [{k: s.get(k) for k in screen_fields} for s in stocks]

    # 形态选股结果：按形态归类，排序规则 = 今日新触发("新") → 延续 → 今日失效("删")
    pattern_results = {}
    multi_resonance = []  # 多共振：同一只股票今日同时符合多个形态
    if pe is not None:
        pfields = ("code", "name", "board", "price", "pct", "turnover", "amount",
                   "vol_ratio", "pct5", "pct10", "pat_desc")

        def pack(s, sig):
            d = {k: s[k] for k in pfields}
            d["sig"] = sig  # 'new' / '' / 'del'
            return d

        for key, label in pe.ALL_PATTERNS:
            hit = [s for s in stocks if key in s["pats"]]
            # 三组：新触发 / 延续 / 失效（失效股来自"昨日命中但今日不命中"，用今日行情展示）
            g_new = [s for s in hit if key in s["pat_new"]]
            g_old = [s for s in hit if key not in s["pat_new"]]
            g_del = [s for s in stocks if key in s["pat_del"]]
            for g in (g_new, g_old, g_del):
                g.sort(key=lambda x: x["pct"], reverse=True)
            rows = [pack(s, "new") for s in g_new] + \
                   [pack(s, "") for s in g_old] + \
                   [pack(s, "del") for s in g_del]
            pattern_results[key] = {
                "label": label,
                "count": len(hit),
                "new_count": len(g_new),
                "del_count": len(g_del),
                "stocks": rows[:100],
            }

        # 多共振：今日命中 >= 2 个形态的股票，按命中形态数、再按涨幅排序
        for s in stocks:
            if len(s["pats"]) >= 2:
                d = pack(s, "new" if s["pat_new"] else "")
                d["pats"] = s["pats"]
                d["n"] = len(s["pats"])
                multi_resonance.append(d)
        multi_resonance.sort(key=lambda x: (x["n"], x["pct"]), reverse=True)
        multi_resonance = multi_resonance[:100]

    # 预警规则快照（用当日行情评估触发状态）
    alerts = []
    if al is not None:
        cfg = al.load_config()
        qmap = {s["symbol"]: s for s in stocks}
        for code, rule in cfg.items():
            q = qmap.get(code)
            hits = []
            if q:
                for typ, desc, val in al.evaluate(
                        {"price": q["price"], "pct": q["pct"], "turnover": q["turnover"]}, rule):
                    hits.append(desc)
            alerts.append({
                "code": code,
                "name": q["name"] if q else code,
                "price": q["price"] if q else None,
                "pct": q["pct"] if q else None,
                "summary": al.rule_summary(rule),
                "above": rule.get("above"), "below": rule.get("below"),
                "pct_up": rule.get("pct_up"), "pct_down": rule.get("pct_down"),
                "turnover": rule.get("turnover"),
                "note": rule.get("note", ""),
                "added": rule.get("added", ""),
                "hits": hits,
                "triggered": bool(hits),
            })

    # K线数据: 取成交额前若干只 + 涨幅榜前列，每只最近60日（直接拉完整K线）
    # 关键: 剔除次新股（历史<30天），否则新股只有1天数据会画出巨型红柱
    kline_map = {}
    focus = leaderboards["涨幅榜-当日"]["all"][:6] + leaderboards["成交额榜"]["all"][:6]
    seen = set()
    bad_kline = 0
    for s in focus:
        if len(kline_map) >= 6:
            break
        if s["symbol"] in seen:
            continue
        seen.add(s["symbol"])
        # 优先用已叠加实时bar的 full_kline（盘中含当天实时一根），省请求且口径统一；
        # 缺失时回退到直接抓取 + 实时叠加。
        fh = full_kline.get(s["symbol"])
        if _valid_hist(fh, full=True):
            k = 60
            kline_map[s["symbol"]] = {
                "name": s["name"], "code": s["code"],
                "dates": fh["d"][-k:],
                "ohlc": [[fh["o"][i], fh["c"][i], fh["l"][i], fh["h"][i]]
                         for i in range(len(fh["d"]) - k, len(fh["d"]))],
                "vol": [round(fh["v"][i] / 1e4) for i in range(len(fh["d"]) - k, len(fh["d"]))],
            }
            continue
        h = hist.get(s["symbol"])
        if not _valid_hist(h):
            continue
        url = f"{az.KLINE}?symbol={s['symbol']}&scale=240&ma=no&datalen=60"
        text = az.get_with_retry(url)
        if not text:
            continue
        rows = _parse_kline_rows(text)
        if not rows:
            bad_kline += 1
            continue
        kline_map[s["symbol"]] = {
            "name": s["name"], "code": s["code"],
            "dates": [r["day"] for r in rows],
            "ohlc": [[r["open"], r["close"], r["low"], r["high"]] for r in rows],
            "vol": [round(r["volume"] / 1e4) for r in rows],  # 成交量(万股)
        }
    if bad_kline:
        msg = f"个股K线接口异常 {bad_kline} 次（非列表/字段缺失），已跳过相关K线"
        print(msg, file=sys.stderr)
        WARNINGS.append(msg)

    ts = market[0].get("ticktime", "") if market else ""
    live_date = ts[:10] if ts and len(ts) >= 10 else datetime.now(BJ_TZ).strftime("%Y-%m-%d")
    # 口径：盘中叠加了当天实时K线则所有日K功能栏为盘中实时（live_date），否则为收盘日
    kline_live = bool(n_live or hist_live)
    kline_date = live_date if kline_live else quote_date
    pattern_date = live_date if n_live else quote_date
    pattern_live = bool(n_live)
    # 脏分页/漏股/快照回退必须前端可见，避免静默发布少股或旧快照版本
    warnings = list(WARNINGS)
    st = getattr(az, "LAST_FETCH_STATS", {}) or {}
    dirty = int(st.get("dirty_pages", 0) or 0)
    skipped = int(st.get("skipped_pages", 0) or 0)
    if dirty or skipped:
        warnings.append(
            f"行情源脏响应 {dirty} 次、跳过 {skipped} 页，可能漏股"
            f"（原始 {st.get('raw_rows', 0)} 行、唯一 {st.get('unique', 0)} 只）"
        )
    if 0 < len(stocks) < 5000:
        warnings.append(f"有效股票仅 {len(stocks)} 只（低于 5000 只门槛），可能漏股")
    if st.get("fallback_used"):
        warnings.append(f"行情主源降级至 {st.get('source')}：{st.get('fallback_note', '备用源接管')}")
    # 真实指数点位与均线窗口（02 确认条件使用）；失败显式告警，不伪造点位
    try:
        indices = index_data.build() if index_data else {
            "source": "", "generated": "", "trade_date": "", "default": "sh000001",
            "items": {}, "warnings": ["index_data 模块不可用，真实指数窗口条件不通过"],
        }
    except Exception as e:
        msg = f"真实指数点位获取失败（{type(e).__name__}: {e}），02 确认的指数窗口条件不通过"
        print("[index] " + msg, file=sys.stderr)
        indices = {"source": "", "generated": "", "trade_date": "", "default": "sh000001",
                   "items": {}, "warnings": [msg]}
    warnings.extend(indices.get("warnings") or [])

    data = {
        "tier": "full",
        "generated": datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "generated_ts": int(time.time()),  # epoch 秒，与时区无关，供前端新鲜度自检
        "quote_time": ts,
        "quote_date": quote_date,          # 日K收盘交易日（收盘后才更新，可能滞后）
        "live_date": live_date,            # 实时价/分时交易日（盘中即当天）
        "kline_date": kline_date,          # 日K口径日（盘中=当天实时，收盘=收盘日）
        "kline_live": kline_live,          # 所有日K功能栏是否盘中实时口径
        "pattern_date": pattern_date,      # 形态识别口径日（盘中=当天实时，收盘=收盘日）
        "pattern_live": pattern_live,      # 形态是否基于盘中实时K线
        "total": len(stocks),
        "overview": {
            "up": up_cnt, "down": down_cnt, "flat": flat_cnt,
            "limit_up": ov_limit_up, "limit_down": ov_limit_down,
            "newhigh": len(newhigh),
        },
        "heat": heat,
        "industry_meta": industry_meta,
        "indices": indices,
        "leaderboards": leaderboards,
        "volume_boards": volume_boards,
        "limitup": limitup,
        "newhigh": newhigh[:TOP_N],
        "screen": screen_data,
        "pattern_results": pattern_results,
        "multi_resonance": multi_resonance,
        "alerts": alerts,
        "warnings": warnings,    # 脏分页/漏股/回退/共振失败均显式告警，前端顶部展示
        "source_health": (source_health.HEALTH.summary() if source_health else None),
        "kline": kline_map,
        # code -> symbol 映射，供详情页按代码反查（涨停/形态/榜单各表字段不一）
        "sym_map": {r["code"]: r["symbol"] for r in market if r.get("code")},
    }

    # 消息 × 盘面共振：财联社电报 × 涨停池/自选股（失败不阻断看板，但显式写 warnings 并在页面提示）
    empty_resonance = {"summary": {}, "mainline": [], "pending": [], "divergence": [], "risk": []}
    if ne:
        try:
            data["resonance"] = ne.build_resonance(data)
            print("[news] 共振数据已生成: %s" % data["resonance"].get("summary"), file=sys.stderr)
        except Exception as e:
            msg = f"消息面共振数据生成失败（{type(e).__name__}: {e}）"
            print("[news] " + msg, file=sys.stderr)
            data["resonance"] = empty_resonance
            data["warnings"].append(msg)
    else:
        data["resonance"] = empty_resonance
        data["warnings"].append("news_engine 模块不可用，消息面共振栏为空")

    # 可选盘后 zzshare 增强（默认关闭；仅深度档读取盘后缓存，失败写 warnings 不阻断发布）
    if (os.environ.get("ZZSHARE_ENABLE", "").strip().lower() in ("1", "true", "yes", "on")
            and os.environ.get("ZZSHARE_ALLOW_PUBLISH", "").strip().lower() in ("1", "true", "yes", "on")):
        try:
            import zzshare_adapter as za
            za.merge(data)
        except Exception as e:
            msg = f"zzshare 盘后增强合并失败（{type(e).__name__}: {e}）"
            print("[zzshare] " + msg, file=sys.stderr)
            data["warnings"].append(msg)

    # 公开产物版权收敛：第三方电报正文仅保留短摘要 + 原文来源，不全文再发布
    try:
        import public_content
        public_content.sanitize_public(data)
    except ImportError:
        pass
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    size = os.path.getsize(OUT) / 1024
    print(f"数据已生成: {OUT} ({size:.0f} KB)", file=sys.stderr)
    return data


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="生成看板数据")
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    build(force=args.refresh)
