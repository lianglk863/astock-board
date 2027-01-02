#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
market_fallback.py - 全市场行情多源冗余（东财 clist 备用 + 腾讯交叉抽检）。

逆向契约（实测 2027-01-02）：
  东财 push2.eastmoney.com/api/qt/clist/get：
    fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048
    fields=f2(现价),f3(涨幅%),f4(涨跌额),f5(成交量·手),f6(成交额·元),
           f8(换手%),f12(代码),f14(名称),f18(昨收),f20(总市值·元),f21(流通市值·元)
    总数约 5941，按 f12 升序分页可避免翻页漂移重复。
  输出映射为新浪 Market_Center.getHQNodeData 的同构字段，下游零改动。
"""
import re
import sys
import time

import requests

import source_health as sh

EM_URL = "https://push2.eastmoney.com/api/qt/clist/get"
EM_FS = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"
EM_FIELDS = "f2,f3,f4,f5,f6,f8,f12,f14,f18,f20,f21"
EM_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
              "Referer": "https://quote.eastmoney.com/"}
TX_URL = "https://qt.gtimg.cn/q="
TX_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}
MIN_MARKET_ROWS = 5000


def _num(v, default=0.0):
    try:
        x = float(v)
        return x if x == x and abs(x) != float("inf") else default
    except (TypeError, ValueError):
        return default


def symbol_of_code(code):
    code = str(code or "")
    if not re.match(r"^\d{6}$", code):
        return ""
    if code[0] == "6" or code.startswith("9"):
        return "sh" + code
    if code[0] in "03" or code.startswith("2"):
        return "sz" + code
    return "bj" + code


def em_row_to_sina(r):
    code = str(r.get("f12") or "")
    sym = symbol_of_code(code)
    if not sym:
        return None
    prev = _num(r.get("f18"))
    high = _num(r.get("f2")) * (1 + abs(_num(r.get("f3"))) / 100)  # 东财 clist 无 high/low，用现价+涨幅近似振幅上沿
    return {
        "symbol": sym, "code": code,
        "name": str(r.get("f14") or "").replace(" ", ""),
        "trade": _num(r.get("f2")),
        "pricechange": _num(r.get("f4")),
        "changepercent": _num(r.get("f3")),
        "open": prev,
        "high": high,
        "low": prev,
        "settlement": prev,
        "amount": _num(r.get("f6")),
        "volume": _num(r.get("f5")) * 100,      # 手 → 股
        "turnoverratio": _num(r.get("f8")),
        "per": 0.0, "pb": 0.0,
        "mktcap": _num(r.get("f20")) / 1e4,     # 元 → 万元（与新浪一致）
        "nmc": _num(r.get("f21")) / 1e4,
        "ticktime": "",
        "_source": "eastmoney_clist",
    }


def fetch_eastmoney_market(min_rows=MIN_MARKET_ROWS, max_pages=35, page_size=200, retries=3):
    """拉东财全市场行情，返回新浪同构行；失败或契约不通过返回 []。

    页级重试 + 200/页降低请求数与代理抖动影响；连续 3 页失败即中止，不拉长卡顿。
    """
    with sh.timed("eastmoney_market", min_rows, positive_field="trade") as h:
        out = []
        seen = set()
        sess = requests.Session()
        empty_streak = 0
        for pn in range(1, max_pages + 1):
            params = {"pn": pn, "pz": page_size, "po": 0, "np": 1, "fltt": 2, "invt": 2,
                      "fid": "f12", "fs": EM_FS, "fields": EM_FIELDS}
            diff = []
            last_err = ""
            for attempt in range(retries):
                try:
                    r = sess.get(EM_URL, headers=EM_HEADERS, params=params, timeout=(5, 12))
                    d = r.json()
                    got = ((d.get("data") or {}).get("diff") if isinstance(d, dict) else None) or []
                    if isinstance(got, list) and got:
                        diff = got
                        break
                    last_err = "空 diff"
                except Exception as e:
                    last_err = f"{type(e).__name__}: {e}"
                time.sleep(0.4 * (attempt + 1))
            if not diff:
                empty_streak += 1
                print(f"[警告] 东财备用源第 {pn} 页失败({last_err})", file=sys.stderr)
                if empty_streak >= 3:
                    break
                continue
            empty_streak = 0
            for item in diff:
                if not isinstance(item, dict):
                    continue
                row = em_row_to_sina(item)
                if row and row["symbol"] not in seen:
                    seen.add(row["symbol"])
                    out.append(row)
            time.sleep(0.08)
        h.rows = out
        print(f"[备用源] 东财全市场行情 {len(out)} 行", file=sys.stderr)
        return out if len(out) >= min_rows else []


def cross_check_tencent(rows, sample=20):
    """腾讯行情批量交叉抽检：对比价格偏差，>2% 写入健康度异常。"""
    if not rows or sample <= 0:
        return {"checked": 0, "mismatch": 0}
    picks = [r for r in rows if r.get("symbol", "").startswith(("sh", "sz"))][:sample]
    syms = ",".join(r["symbol"] for r in picks)
    if not syms:
        return {"checked": 0, "mismatch": 0}
    t0 = time.monotonic()
    mism, checked = 0, 0
    try:
        r = requests.get(TX_URL + syms, headers=TX_HEADERS, timeout=(5, 10))
        text = r.content.decode("gbk", errors="replace")
        quotes = {}
        for ln in text.split(";"):
            m = re.match(r'\s*v_(\w+)="(.*)"', ln)
            if m:
                f = m.group(2).split("~")
                if len(f) > 3:
                    quotes[m.group(1)] = _num(f[3])
        for row in picks:
            tx = quotes.get(row["symbol"])
            p = _num(row.get("trade"))
            if tx and p and p > 0:
                checked += 1
                if abs(tx / p - 1) > 0.02:
                    mism += 1
        ok = checked > 0 and mism == 0
        sh.HEALTH.record("tencent_crosscheck", ok, round((time.monotonic() - t0) * 1000), checked,
                         f"抽检 {checked} 只，偏差>2% 共 {mism} 只" if mism or not checked else "",
                         f"checked={checked} mismatch={mism}")
        return {"checked": checked, "mismatch": mism, "ok": ok}
    except Exception as e:
        sh.HEALTH.record("tencent_crosscheck", False, round((time.monotonic() - t0) * 1000), 0,
                         f"{type(e).__name__}: {e}")
        return {"checked": 0, "mismatch": 0, "ok": False}
