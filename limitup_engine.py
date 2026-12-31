#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
limitup_engine.py - 涨停池数据聚合与带动性分析引擎

数据源:
  - 东方财富涨停/炸板/跌停池: 行业(hybk)、连板(lbc)、封板时间(fbt)、
    炸板次数(zbc)、封单额(fund)、涨停统计(zttj)、成交额、流通市值
  - 同花顺涨停池: 涨停原因/概念(reason_type)、封板成功率、封单额

功能:
  - 概念题材聚类(涨停原因拆词 → 多只共振的概念 = 主线)
  - 行业涨停家数排名
  - 龙头判定(连板高度 + 封板时间 + 封单额)
  - 带动性评分(板块联动 + 概念热度 + 封板质量)
  - 大盘情绪指标(涨停/跌停/炸板/封板率/最高连板)

按交易日缓存到 .astock_cache/limitup_YYYY-MM-DD.json，避免重复请求。
"""

import gzip
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict

import requests

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".astock_cache")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
EM_H = {**UA, "Referer": "https://quote.eastmoney.com/ztb/detail"}
THS_H = {**UA, "Referer": "https://data.10jqka.com.cn/"}

EM_UT = "7eea3edcaed734bea9cbfc24409ed989"
EM_BASE = "https://push2ex.eastmoney.com/getTopic{}Pool"
THS_URL = "https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool"


def _as_dict(v):
    return v if isinstance(v, dict) else {}


def _as_list(v):
    return v if isinstance(v, list) else []


def _dict_rows(v):
    """只保留 dict 行，避免上游返回字符串/数字时后续 .get 抛 AttributeError。"""
    return [x for x in _as_list(v) if isinstance(x, dict)]


def _get(url, headers, params=None, retries=3):
    for i in range(retries):
        try:
            r = requests.get(url, headers=headers, params=params, timeout=15)
            d = r.json()
            if isinstance(d, dict) and (d.get("data") or d.get("status_code") == 0):
                return d
        except Exception:
            pass
        if i < retries - 1:
            time.sleep(0.5 * (i + 1))
    return None


def _em_pool(kind, date):
    """东财涨停(ZT)/炸板(ZB)/跌停(DT)池。date: YYYYMMDD。"""
    # 跌停池无封板时间，用 fbt 排序会返回空 pool，改用 zdp 排序
    sort = "zdp:asc" if kind == "DT" else "fbt:asc"
    p = {"ut": EM_UT, "dpt": "wz.ztzt", "Pageindex": 0, "pagesize": 200,
         "sort": sort, "date": date}
    d = _get(EM_BASE.format(kind), EM_H, p)
    if not isinstance(d, dict):
        return []
    return _dict_rows(_as_dict(d.get("data")).get("pool"))


def _ths_pool(date):
    """同花顺涨停池，取涨停原因/概念。date: YYYYMMDD。
    单页 limit 上限 50，涨涨停超过 50 只时必须分页，否则后半批涨停原因缺失。"""
    out = []
    for page in range(1, 11):   # 最多 10 页（500 只），足够覆盖全市场涨停
        p = {"page": page, "limit": 50,
             "field": "199112,10,9001,330323,330324,330325,9002,330329,133971,133970,1968584,3475914,9003,9004",
             "filter": "HS,GEM2STAR", "order_field": "330324", "order_type": 0,
             "date": date}
        d = _get(THS_URL, THS_H, p)
        if not isinstance(d, dict):
            break
        info = _dict_rows(_as_dict(d.get("data")).get("info"))
        out.extend(info)
        if len(info) < 50:
            break
        time.sleep(0.3)
    return out


def _cache_path(date_dash):
    return os.path.join(CACHE_DIR, f"limitup_{date_dash}.json")


def load_pool(date_dash, force=False):
    """date_dash: YYYY-MM-DD。返回聚合后的原始池数据。"""
    os.makedirs(CACHE_DIR, exist_ok=True)
    cp = _cache_path(date_dash)
    if os.path.exists(cp) and not force:
        try:
            with open(cp, encoding="utf-8") as f:
                cached = json.load(f)
            if isinstance(cached, dict):
                return cached
        except Exception:
            pass

    dcomp = date_dash.replace("-", "")
    print(f"抓取涨停池 {date_dash} (东财+同花顺)...", file=sys.stderr)
    # 各源之间加间隔，避免连续请求触发限流导致空数据被缓存
    zt = _em_pool("ZT", dcomp)
    time.sleep(0.6)
    zb = _em_pool("ZB", dcomp)
    time.sleep(0.6)
    dt = _em_pool("DT", dcomp)
    time.sleep(0.6)
    ths = _ths_pool(dcomp)
    # 关键源为空时重试一次(限流可能返回空)
    if not zt:
        time.sleep(1.5); zt = _em_pool("ZT", dcomp)
    if not ths:
        time.sleep(1.5); ths = _ths_pool(dcomp)
    ths_map = {str(x.get("code")): x for x in ths if x.get("code") is not None}

    result = {
        "date": date_dash,
        "zt": zt, "zb": zb, "dt": dt,
        "ths": ths_map,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    with open(cp, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)
    print(f"涨停池已缓存: 涨停{len(zt)} 炸板{len(zb)} 跌停{len(dt)} 同花顺{len(ths)}", file=sys.stderr)
    return result


# ---------- 概念拆词 ----------
# 涨停原因形如 "L3自动驾驶+线控转向+智能转向+转向系统" / "半导体激光器芯片+电商直销+回购"
# 用 + 拆分，得到多个概念标签；再做同义词归并，统计共振概念。

STOP_TOKENS = {"回购", "增持", "拟收购", "股权转让", "的分析", "涨停", "受益", "消息面"}

# 同义词簇：把同一主线的拆词归并为一个规范概念，避免「数据安全/AI安全/网络安全/智能体安全/抗量子密码」
# 被拆成 5 个零散概念、每个只有 1~2 只涨停而埋没主线。
CONCEPT_CANON = {
    "网络安全/数据安全": ["数据安全", "AI安全", "网络安全", "智能体安全", "抗量子密码", "信息安全", "网安", "数据加密", "密码", "防火墙", "攻防", "安全治理"],
    "人工智能/AI": ["人工智能", "AIGC", "大模型", "AI智能体", "智能体", "AI应用", "AI算力"],
    "半导体/芯片": ["半导体", "集成电路", "存储芯片", "芯片", "晶圆", "光刻", "先进封装"],
    "稀土/资源": ["稀土永磁", "稀土", "小金属", "有色金属", "稀缺资源"],
    "光伏/储能": ["光伏", "储能", "锂电", "固态电池", "锂电池"],
}

# 按别名长度降序，优先匹配长词
_CANON_PAIRS = sorted(
    [(alias, canon) for canon, aliases in CONCEPT_CANON.items() for alias in aliases],
    key=lambda x: -len(x[0]),
)


def canon_concept(tok):
    """把同义概念归一到规范主线名；未命中的词原样返回。"""
    t = str(tok or "").strip()
    for alias, canon in _CANON_PAIRS:
        if alias in t:
            return canon
    return t


def _split_concepts(reason):
    if not reason:
        return []
    parts = re.split(r"[+＋、,，/]", str(reason))
    out, seen = [], set()
    for p in parts:
        p = p.strip()
        if not p or p in STOP_TOKENS:
            continue
        # 超长原因不再直接丢弃：裁掉修饰后缀，仍过长则截断保留核心词
        if len(p) > 20:
            p = re.split(r"与|及|等|相关|概念|板块", p)[0].strip()[:20]
        p = canon_concept(p)
        if not p or p in STOP_TOKENS or p in seen:
            continue
        seen.add(p)
        out.append(p)
    return out


def _fbt_to_hm(fbt):
    """东财封板时间 92500 -> '09:25'。"""
    try:
        s = str(int(fbt)).zfill(6)
        return f"{s[:2]}:{s[2:4]}"
    except Exception:
        return "--:--"


def _strength_label(streak, seal_time, fund, zbc):
    """龙头/中军/跟风判定。基于连板高度、封板时间、封单、炸板。"""
    score = 0
    score += min(streak, 5) * 2          # 连板越高越强
    st = str(seal_time).zfill(6)
    if st <= "100000":
        score += 3                        # 10点前封板
    elif st <= "113000":
        score += 2
    elif st <= "140000":
        score += 1
    if fund and fund >= 1e8:
        score += 2                        # 封单过亿
    elif fund and fund >= 5e7:
        score += 1
    if zbc == 0:
        score += 1                        # 未炸板
    if streak >= 3 or score >= 10:
        return "龙头", score
    if streak >= 2 or score >= 7:
        return "中军", score
    return "跟风", score


# 东财涨停池 hybk 字段为 4 字简称，补全为行业全称
INDUSTRY_FULL = {
    "房地产开": "房地产开发", "家电零部": "家电零部件", "旅游及景": "旅游及景区",
    "汽车零部": "汽车零部件", "自动化设": "自动化设备", "IT服务Ⅱ": "IT服务",
    "计算机设": "计算机设备", "化学制药": "化学制药", "专用设备": "专用设备",
    "通用设备": "通用设备", "通信设备": "通信设备", "消费电子": "消费电子",
    "照明设备": "照明设备", "休闲食品": "休闲食品", "农化制品": "农化制品",
    "铁路公路": "铁路公路", "装修装饰": "装修装饰", "物流": "物流",
}


def full_industry(name):
    return INDUSTRY_FULL.get(name, name or "—")


def analyze(pool):
    """对聚合池做分析，返回看板所需结构。"""
    pool = _as_dict(pool)
    zt = _dict_rows(pool.get("zt"))
    zb = _dict_rows(pool.get("zb"))
    dt = _dict_rows(pool.get("dt"))
    ths_map = _as_dict(pool.get("ths"))

    # 1) 涨停明细：合并东财(行业/连板/封板) + 同花顺(涨停原因/概念)
    details = []
    for x in zt:
        code = str(x.get("c", ""))
        ths = _as_dict(ths_map.get(code))
        reason = ths.get("reason_type", "") or ""
        zttj = _as_dict(x.get("zttj"))
        streak = x.get("lbc", 1) or 1
        fbt = x.get("fbt", 0)
        fund = x.get("fund", 0) or 0
        zbc = x.get("zbc", 0) or 0
        label, score = _strength_label(streak, fbt, fund, zbc)
        concepts = _split_concepts(reason)
        details.append({
            "code": code,
            "name": (x.get("n", "") or "").replace(" ", ""),
            "industry": full_industry(x.get("hybk", "")),
            "reason": reason or "—",
            "concepts": concepts,
            "streak": streak,
            "streak_label": f"{streak}连板" if streak >= 2 else "首板",
            "seal_time": _fbt_to_hm(fbt),
            "fund": round(fund / 1e8, 2),          # 封单额(亿)
            "bomb": zbc,                            # 炸板次数
            "amount": round((x.get("amount", 0) or 0) / 1e8, 2),  # 成交额(亿)
            "float_mv": round((x.get("ltsz", 0) or 0) / 1e8, 1),  # 流通市值(亿)
            "zt_days": zttj.get("days", 0),          # 统计周期天数
            "zt_ct": zttj.get("ct", 0),              # 期间涨停次数
            "role": label,                          # 龙头/中军/跟风
            "score": score,                         # 带动性得分
        })

    # 按 连板 → 封板时间 → 封单 排序
    details.sort(key=lambda d: (d["streak"], -d["fund"], d["seal_time"]), reverse=True)

    # 2) 行业涨停榜
    ind_count = Counter(d["industry"] for d in details)
    ind_detail = defaultdict(list)
    for d in details:
        ind_detail[d["industry"]].append(d)
    industry_board = []
    for ind, cnt in ind_count.most_common():
        grp = ind_detail[ind]
        max_streak = max(g["streak"] for g in grp)
        leader = max(grp, key=lambda g: (g["streak"], g["fund"]))
        industry_board.append({
            "industry": ind, "count": cnt, "max_streak": max_streak,
            "leader": leader["name"], "leader_code": leader["code"],
            "stocks": [g["name"] for g in grp],
        })

    # 3) 概念题材榜(涨停原因拆词聚类)
    concept_count = Counter()
    concept_detail = defaultdict(list)
    for d in details:
        for c in d["concepts"]:
            concept_count[c] += 1
            concept_detail[c].append(d)
    concept_board = []
    for c, cnt in concept_count.most_common():
        if cnt < 2:      # 至少2只共振才算题材
            continue
        grp = concept_detail[c]
        max_streak = max(g["streak"] for g in grp)
        leader = max(grp, key=lambda g: (g["streak"], g["fund"]))
        concept_board.append({
            "concept": c, "count": cnt, "max_streak": max_streak,
            "leader": leader["name"], "leader_code": leader["code"],
            "stocks": [g["name"] for g in grp],
        })
    concept_board.sort(key=lambda x: (x["count"], x["max_streak"]), reverse=True)

    # 4) 带动性龙头榜(score 排序，取兼有连板/概念共振的)
    leaders = sorted(details, key=lambda d: d["score"], reverse=True)[:10]

    # 5) 大盘情绪
    zt_n, zb_n, dt_n = len(zt), len(zb), len(dt)
    seal_ratio = zt_n / max(1, zt_n + zb_n) * 100
    max_streak = max((d["streak"] for d in details), default=0)
    # 情绪分档
    if seal_ratio >= 80 and zt_n >= 50:
        mood, mood_cls = "亢奋", "hot"
    elif seal_ratio >= 65 and zt_n >= 30:
        mood, mood_cls = "偏强", "warm"
    elif seal_ratio >= 45:
        mood, mood_cls = "中性", "neutral"
    else:
        mood, mood_cls = "偏弱", "cold"
    # 跌停股明细（东财真实跌停池，避免用日K估算的跌停列表）
    down_list = [{"name": (x.get("n", "") or "").replace(" ", ""), "code": str(x.get("c", "")),
                  "pct": round(float(x.get("zdp", 0) or 0), 2),
                  "industry": full_industry(x.get("hybk", ""))} for x in dt[:20]]

    # 板块分布：从涨停明细按代码反查板块，与 count 严格一致（不混用日K估算）
    import astock_analyze as _az
    board_cnt = Counter(_az.board_of("sh" + d["code"] if d["code"].startswith("6")
                        else ("sz" + d["code"] if d["code"][0] in "03" else "bj" + d["code"]))
                        for d in details)
    board_dist = dict(board_cnt)

    sentiment = {
        "zt": zt_n, "zb": zb_n, "dt": dt_n,
        "seal_ratio": round(seal_ratio, 1),
        "max_streak": max_streak,
        "mood": mood, "mood_cls": mood_cls,
        "down_list": down_list,
        "board_dist": board_dist,
    }

    return {
        "date": pool.get("date", ""),
        "details": details,
        "industry_board": industry_board,
        "concept_board": concept_board,
        "leaders": leaders,
        "sentiment": sentiment,
    }


if __name__ == "__main__":
    date = sys.argv[1] if len(sys.argv) > 1 else time.strftime("%Y-%m-%d")
    force = "--refresh" in sys.argv
    pool = load_pool(date, force=force)
    res = analyze(pool)
    print(f"\n=== {date} 涨停梯队分析 ===", file=sys.stderr)
    s = res["sentiment"]
    print(f"涨停{s['zt']} 炸板{s['zb']} 跌停{s['dt']} 封板率{s['seal_ratio']}% "
          f"最高{s['max_streak']}连板 情绪[{s['mood']}]", file=sys.stderr)
    print("\n概念题材榜Top8:", file=sys.stderr)
    for c in res["concept_board"][:8]:
        print(f"  {c['concept']}: {c['count']}只 龙头{c['leader']}({c['max_streak']}板)", file=sys.stderr)
    print("\n行业涨停榜Top8:", file=sys.stderr)
    for i in res["industry_board"][:8]:
        print(f"  {i['industry']}: {i['count']}只 龙头{i['leader']}", file=sys.stderr)
