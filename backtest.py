#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backtest.py - 形态/评分/情绪阈值的历史回放与参数敏感性框架（无未来函数）。

目的：把「算法未经验证」从口头判断变成可复现的数字。
口径（严格时序）：
  T 日收盘后生成信号（只访问 [:T+1] 的历史） → T+1 开盘等权买入 →
  T+1 / T+3 / T+5 日收盘卖出；同期全市场等权为基准。
  不计手续费、滑点、停牌与涨跌停不可成交，结果只说明规则历史表现，
  不构成有效性证明或投资建议。

情绪阈值说明：生产链路的真实封板率来自东财涨停池+炸板池，历史缓存未保存
逐日炸板明细，故回测用日K构造代理指标（收盘涨幅≥9.5% 且收在最高价 ≈ 封板；
盘中最高涨幅≥9.5% 但收盘未封 ≈ 未封），只用于参数敏感性观察，不等同生产口径。

用法：
  python backtest.py --kline .astock_cache/kline_full_2026-12-31.json.gz
  python backtest.py --max-stocks 600 --out backtest_report.json
"""
import argparse
import gzip
import json
import math
import os
import random
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pattern_engine as pe
import sentiment_config

MIN_HISTORY = 60          # 形态识别所需最小K线根数
HORIZONS = (1, 3, 5)
LIMIT_PCT = 9.5           # 日K代理封板阈值（创业板/科创20cm另按19.5%处理）
STOCK_LIMIT = 9.5


def _f(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def load_kline(path):
    """加载 {sym: {d,o,h,l,c,v}} 压缩或明文 JSON。"""
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("K线缓存顶层不是 dict")
    out = {}
    for sym, raw in data.items():
        if not isinstance(raw, dict):
            continue
        cols = {k: raw.get(k) for k in ("d", "o", "h", "l", "c", "v")}
        if not all(isinstance(cols[k], list) for k in cols):
            continue
        n = min(len(cols[k]) for k in cols)
        if n < MIN_HISTORY + max(HORIZONS) + 1:
            continue
        out[sym] = {k: cols[k][:n] for k in cols}
    return out


def align_dates(data, min_coverage=0.5):
    """取覆盖 >= min_coverage 只股票的交易日，按时间升序。"""
    cnt = defaultdict(int)
    for v in data.values():
        for d in set(v["d"]):
            cnt[d] += 1
    threshold = max(1, int(len(data) * min_coverage))
    return sorted(d for d, n in cnt.items() if n >= threshold)


def window_start_date(end_date, months):
    """从 end_date（YYYY-MM-DD）回推 months 个自然月的首日，作为窗口起点。"""
    y, m, _ = map(int, end_date[:10].split("-"))
    total = y * 12 + (m - 1) - (months - 1)
    sy, sm = divmod(total, 12)
    sm += 1
    return f"{sy:04d}-{sm:02d}-01"


def cross_section(data, date_str, date_index):
    """构造某一交易日收盘后的截面指标（只使用截至当日的数据）。"""
    rows = {}
    for sym, k in data.items():
        i = date_index.get(sym, {}).get(date_str)
        if i is None or i < 1:
            continue
        c, o, h, l, v = _f(k["c"][i]), _f(k["o"][i]), _f(k["h"][i]), _f(k["l"][i]), _f(k["v"][i])
        prev = _f(k["c"][i - 1])
        if None in (c, o, h, l, v, prev) or prev <= 0 or c <= 0:
            continue
        pct = (c / prev - 1) * 100
        pct5 = (c / _f(k["c"][i - 5]) - 1) * 100 if i >= 5 and _f(k["c"][i - 5]) else None
        pct10 = (c / _f(k["c"][i - 10]) - 1) * 100 if i >= 10 and _f(k["c"][i - 10]) else None
        pct20 = (c / _f(k["c"][i - 20]) - 1) * 100 if i >= 20 and _f(k["c"][i - 20]) else None
        rows[sym] = {"pct": pct, "high_pct": (h / prev - 1) * 100,
                     "pct5": pct5, "pct10": pct10, "pct20": pct20,
                     "amount": c * v, "turnover": v, "close": c, "open": o, "high": h, "low": l}
    return rows


def _rank_pct(rows, field):
    valid = sorted((r[field] for r in rows.values() if r.get(field) is not None and math.isfinite(r[field])))
    if not valid:
        return {}
    n = len(valid)
    out = {}
    for sym, r in rows.items():
        val = r.get(field)
        if val is None or not math.isfinite(val):
            continue
        lo, hi = 0, n
        while lo < hi:
            mid = (lo + hi) // 2
            if valid[mid] < val:
                lo = mid + 1
            else:
                hi = mid
        out[sym] = (lo + 1) / n * 100
    return out


def score_stocks(rows, industry_map=None):
    """复刻 leader.html 的行业内分位 + 跨行业板块强度评分（0-100）。"""
    ranks = {f: _rank_pct(rows, f) for f in ("pct", "pct5", "pct10", "amount", "turnover")}
    groups = defaultdict(list)
    for sym, r in rows.items():
        ind = (industry_map or {}).get(sym[2:] if len(sym) > 2 else sym) or ""
        groups[ind].append(sym)
    scores = {}
    for sym, r in rows.items():
        s = (0.30 * ranks["pct"].get(sym, 0) + 0.25 * ranks["pct5"].get(sym, 0)
             + 0.20 * ranks["pct10"].get(sym, 0) + 0.15 * ranks["amount"].get(sym, 0)
             + 0.10 * ranks["turnover"].get(sym, 0))
        scores[sym] = round(s)
    return scores


def sentiment_proxy(rows):
    """用日K代理封板率与涨停家数，仅供参数敏感性演示（不等同东财真实封板率）。"""
    sealed, broken = 0, 0
    for sym, r in rows.items():
        lim = 19.5 if sym.startswith(("sz30", "sh68")) else STOCK_LIMIT
        # 日K代理：收盘涨幅达标且收在当日最高附近 ≈ 封板；最高触及涨停但收盘未封 ≈ 炸板
        if r["pct"] >= lim and r["close"] >= r["high"] * 0.998:
            sealed += 1
        elif r["high_pct"] >= lim and r["pct"] < lim:
            broken += 1
    return sealed, (sealed / max(1, sealed + broken) * 100)


def collect_signals(data, dates, date_index, industry_map, max_pattern_stocks=None, start_date=None, name_map=None):
    """逐日逐股调用生产 pattern_engine 与评分，产出 T 日收盘信号表。

    start_date 只限制「信号采集区间」；形态与指标仍使用完整前置历史做预热，
    避免缩短样本后因 MIN_HISTORY 预热不足导致信号归零，且不引入未来函数。
    """
    universe = sorted(data.keys())
    if max_pattern_stocks and max_pattern_stocks < len(universe):
        rng = random.Random(20261231)
        universe = sorted(rng.sample(universe, max_pattern_stocks))
    signals = []
    daily_stats = []
    for ti in range(MIN_HISTORY, len(dates) - max(HORIZONS)):
        d = dates[ti]
        if start_date and d < start_date:
            continue
        rows = cross_section(data, d, date_index)
        if len(rows) < 100:
            continue
        scores = score_stocks(rows, industry_map)
        sealed, seal_ratio = sentiment_proxy(rows)
        mood, _ = sentiment_config.mood_level(seal_ratio, sealed)
        daily_stats.append({"date": d, "sealed_proxy": sealed,
                            "seal_proxy": round(seal_ratio, 2), "mood": mood, "universe": len(rows)})
        for sym in universe:
            k = data.get(sym)
            if not k or sym not in rows or sym not in scores:
                continue
            i = date_index[sym].get(d)
            if i is None or i < MIN_HISTORY or i + max(HORIZONS) >= len(k["d"]):
                continue
            hist = {c: k[c][:i + 1] for c in ("o", "h", "l", "c", "v")}
            try:
                # 与生产 dashboard_data.py 一致传入证券简称，避免 ST 涨停阈值误判
                pat = pe.recognize(sym, hist, name=(name_map or {}).get(sym))
            except Exception:
                continue
            hits = [key for key, (ok, _) in pat.items() if ok]
            if not hits:
                continue
            signals.append({"date": d, "di": ti, "sym": sym, "score": scores[sym],
                            "patterns": hits, "pct": round(rows[sym]["pct"], 2)})
    return signals, daily_stats


def evaluate(signals, data, dates, date_index, horizon=1, max_per_day=50, cost_pct=0.0, sort_by_score=False):
    """等权组合的逐笔收益与组合最大回撤。买入=T+1 开盘，卖出=T+horizon 收盘。

    cost_pct 为往返摩擦成本（百分点，含佣金/印花税/滑点），默认 0 保持历史口径。
    sort_by_score=True 时每日按量价强度分降序取前 max_per_day 只（集中度口径）。
    """
    by_day = defaultdict(list)
    for s in signals:
        by_day[s["di"]].append(s)
    equity, curve, wins, rets, gross = 1.0, [], 0, [], []
    for di in sorted(by_day):
        picks = by_day[di]
        if sort_by_score:
            picks = sorted(picks, key=lambda x: -x["score"])[:max_per_day] if max_per_day else picks
        else:
            picks = picks[:max_per_day] if max_per_day else picks
        day_rets = []
        for s in picks:
            k = data.get(s["sym"])
            idx = date_index[s["sym"]].get(dates[di])
            buy_i, sell_i = idx + 1, idx + horizon
            if buy_i >= len(k["c"]) or sell_i >= len(k["c"]):
                continue
            buy = _f(k["o"][buy_i])
            sell = _f(k["c"][sell_i])
            if not buy or not sell or buy <= 0:
                continue
            g = (sell / buy - 1) * 100
            r = g - cost_pct
            day_rets.append(r)
            rets.append(r)
            gross.append(g)
            if r > 0:
                wins += 1
        if not day_rets:
            continue
        avg = sum(day_rets) / len(day_rets)
        equity *= (1 + avg / 100)
        curve.append(equity)
    peak, max_dd = 1.0, 0.0
    for x in curve:
        peak = max(peak, x)
        max_dd = max(max_dd, (peak - x) / peak * 100)
    pos = [r for r in rets if r > 0]
    neg = [r for r in rets if r < 0]
    return {
        "horizon": horizon, "trades": len(rets), "active_days": len(curve),
        "win_rate": round(wins / len(rets) * 100, 2) if rets else None,
        "avg_ret": round(sum(rets) / len(rets), 3) if rets else None,
        "gross_avg": round(sum(gross) / len(gross), 3) if gross else None,
        "median_ret": round(sorted(rets)[len(rets) // 2], 3) if rets else None,
        "profit_factor": round(sum(pos) / abs(sum(neg)), 3) if neg and sum(neg) else None,
        "total_ret": round((equity - 1) * 100, 2),
        "max_dd": round(max_dd, 2),
        "cost_pct": cost_pct,
    }


def split_windows(signal_dates, is_ratio=0.65, folds=3):
    """把信号日按时序切为样本内/样本外及等长滚动折，纯函数、无随机。"""
    ds = sorted(signal_dates)
    cut = int(len(ds) * is_ratio)
    is_dates, oos_dates = ds[:cut], ds[cut:]
    fold_dates = [ds[int(len(ds) * i / folds):int(len(ds) * (i + 1) / folds)] for i in range(folds)]
    return is_dates, oos_dates, fold_dates


def robust_pass(is_m, oos_m, fold_metrics, min_oos_trades=100, min_pos_folds=2):
    """稳健判据：样本内外净均值均>0、样本外笔数达标、滚动折至少 2 段为正。"""
    ia, oa = is_m.get("avg_ret"), oos_m.get("avg_ret")
    pos = sum(1 for m in fold_metrics if (m.get("avg_ret") or 0) > 0)
    return bool(ia is not None and oa is not None and ia > 0 and oa > 0
                and oos_m.get("trades", 0) >= min_oos_trades and pos >= min_pos_folds)


def walk_forward_report(signals, data, dates, date_index, cost_pct=0.15, topns=(5, 8, 10, 20, 50)):
    """评分集中度（每日 TopN）的样本内外 + 滚动折验证，用于替代拍脑袋调参。"""
    sig_dates = sorted({s["date"] for s in signals})
    is_dates, oos_dates, fold_dates = split_windows(sig_dates)
    sets = [set(is_dates), set(oos_dates)] + [set(x) for x in fold_dates]
    buckets = [[s for s in signals if s["date"] in d] for d in sets]
    out = {}
    for topn in topns:
        ms = [evaluate(b, data, dates, date_index, 1, max_per_day=topn,
                       cost_pct=cost_pct, sort_by_score=True) for b in buckets]
        rec = {"topn": topn, "is": ms[0], "oos": ms[1], "folds": ms[2:],
               "robust": robust_pass(ms[0], ms[1], ms[2:])}
        out[f"top{topn}"] = rec
    return {"cost_pct": cost_pct, "is_dates": [is_dates[0], is_dates[-1]],
            "oos_dates": [oos_dates[0], oos_dates[-1]],
            "fold_ranges": [[x[0], x[-1]] for x in fold_dates],
            "concentration": out}


def sweep(signals, daily_stats, data, dates, date_index, horizon=1, cost_pct=0.0):
    """参数敏感性：评分 TopN × 情绪代理阈值档（来自 sentiment_config 默认与变体）。"""
    mood_by_date = {x["date"]: x for x in daily_stats}
    variants = {
        "default(80/65/45)": sentiment_config.DEFAULT,
        "loose(65/50/35)": sentiment_config.MoodThresholds(65, 30, 50, 20, 35),
        "strict(90/75/55)": sentiment_config.MoodThresholds(90, 60, 75, 40, 55),
    }
    out = {}
    for name, cfg in variants.items():
        ok_dates = {d for d, st in mood_by_date.items()
                    if sentiment_config.mood_level(st["seal_proxy"], st["sealed_proxy"], cfg)[0] in ("偏强", "亢奋")}
        base = [s for s in signals if s["date"] in ok_dates]
        for topn in (20, 50, 100):
            by_day = defaultdict(list)
            for s in base:
                by_day[s["di"]].append(s)
            picked = []
            for di, lst in by_day.items():
                lst.sort(key=lambda x: -x["score"])
                picked.extend(lst[:topn])
            out[f"{name}|top{topn}"] = evaluate(picked, data, dates, date_index, horizon,
                                                max_per_day=topn, cost_pct=cost_pct)
    return out


def main():
    ap = argparse.ArgumentParser(description="历史回放与参数敏感性（无未来函数）")
    ap.add_argument("--kline", default=os.path.join(ROOT, ".astock_cache", "kline_full_2026-12-31.json.gz"))
    ap.add_argument("--industry-map", default=os.path.join(ROOT, "dashboard", "data.json"))
    ap.add_argument("--max-stocks", type=int, default=600, help="参与形态识别的股票数上限；0 表示全市场")
    ap.add_argument("--months", type=int, default=None, help="仅统计最近 N 个自然月的信号（前置历史仍用于形态预热）")
    ap.add_argument("--start-date", default=None, help="显式指定信号采集起点 YYYY-MM-DD（优先于 --months）")
    ap.add_argument("--cost", type=float, default=0.0, help="往返交易成本（百分点，如 0.15）；默认 0 保持历史口径")
    ap.add_argument("--walk-forward", action="store_true", help="附带输出样本内外+滚动折的评分集中度验证报告")
    ap.add_argument("--out", default=os.path.join(ROOT, "backtest_report.json"))
    args = ap.parse_args()

    data = load_kline(args.kline)
    dates = align_dates(data)
    date_index = {sym: {d: i for i, d in enumerate(k["d"])} for sym, k in data.items()}
    industry_map, name_map = {}, {}
    if os.path.exists(args.industry_map):
        try:
            dj = json.load(open(args.industry_map, encoding="utf-8"))
            sym_map = dj.get("sym_map", {}) or {}
            for s in dj.get("screen", []):
                code = str(s.get("code", ""))
                industry_map[code] = s.get("industry_key", "")
                if s.get("name"):
                    name_map[sym_map.get(code, code)] = s.get("name")
        except Exception:
            pass
    start_date = args.start_date or (window_start_date(dates[-1], args.months) if args.months else None)
    print(f"加载 {len(data)} 只 × {len(dates)} 个交易日（{dates[0]} ~ {dates[-1]}），行业映射 {len(industry_map)} 只，简称 {len(name_map)} 只", flush=True)
    if start_date:
        print(f"信号窗口：{start_date} ~ {dates[-1]}（前置历史 {dates[0]} ~ {start_date} 仅用于形态预热）", flush=True)
    signals, daily_stats = collect_signals(data, dates, date_index, industry_map,
                                           args.max_stocks or None, start_date=start_date,
                                           name_map=name_map)
    print(f"形态信号事件 {len(signals)} 条，情绪代理覆盖 {len(daily_stats)} 日", flush=True)
    by_pattern = {}
    for key in pe.ALL_PATTERNS:
        k = key[0] if isinstance(key, tuple) else key
        subset = [s for s in signals if k in s["patterns"]]
        by_pattern[k] = evaluate(subset, data, dates, date_index, 1, cost_pct=args.cost)
    result = {
        "method": "T日收盘信号→T+1开盘买入→T+h收盘卖出；只访问[:T+1]；等权每日最多50只；往返成本由 --cost 指定",
        "sample": {"stocks": len(data), "pattern_stocks": args.max_stocks or len(data),
                   "dates": len(dates), "start": dates[0], "end": dates[-1], "signals": len(signals),
                   "signal_window_start": start_date or dates[0], "signal_days": len(daily_stats),
                   "window_months": args.months, "cost_pct": args.cost},
        "limitations": [
            "情绪口径为日K代理封板率，不等同生产链路的东财涨停池+炸板池",
            "行业映射为当前快照回溯历史，存在行业变更与幸存者偏差",
            f"信号样本 {len(daily_stats)} 个交易日、单一市场阶段，成本 {args.cost}% 为固定假设，未计停牌/涨跌停不可成交",
            "历史表现不能证明未来有效，不构成投资建议",
        ],
        "patterns_t1": by_pattern,
        "sensitivity_t1": sweep(signals, daily_stats, data, dates, date_index, 1, cost_pct=args.cost),
        "horizons": {str(h): evaluate(signals, data, dates, date_index, h, cost_pct=args.cost) for h in HORIZONS},
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"\n报告已写入 {args.out}")
    print("9种形态 T+1 表现（信号数 / 胜率 / 平均收益 / 最大回撤）：")
    for k, v in by_pattern.items():
        print(f"  {k:<20} n={v['trades']:>5} win={v['win_rate']} avg={v['avg_ret']} dd={v['max_dd']}")
    print("参数敏感性（默认阈值+Top50）：", result["sensitivity_t1"].get("default(80/65/45)|top50"))
    if args.walk_forward:
        wf = walk_forward_report(signals, data, dates, date_index, cost_pct=max(args.cost, 0.15))
        wf_path = os.path.splitext(args.out)[0] + "_walk_forward.json"
        with open(wf_path, "w", encoding="utf-8") as f:
            json.dump(wf, f, ensure_ascii=False, indent=2)
        print(f"\n评分集中度分段验证（成本 {wf['cost_pct']}%）→ {wf_path}")
        for key, rec in wf["concentration"].items():
            print(f"  {key:<7} IS {rec['is']['win_rate']}%/{rec['is']['avg_ret']}%  "
                  f"OOS {rec['oos']['win_rate']}%/{rec['oos']['avg_ret']}%  "
                  f"稳健={'是' if rec['robust'] else '否'}")


if __name__ == "__main__":
    main()
