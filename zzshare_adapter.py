#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
zzshare_adapter.py - 可选盘后增强适配层（默认关闭）

设计边界：
  - 新浪/东财/财联社主链路不变；5 分钟快照档不导入、不安装、不调用本模块。
  - 仅在盘后深度档（北京时间 15:20 后）且 ZZSHARE_ENABLE 开启时采集三类盘后字段：
    1) 涨停原因长文本（补齐东财 reason='—'）
    2) 估值与财务（finance_valuation / finance_latest）
    3) 龙虎榜（lhb_list）
  - 采集结果写入 .astock_cache/zzshare_enhance_<交易日>.json，随深度缓存复用；
    仅在 ZZSHARE_ALLOW_PUBLISH 同时开启时由深度档并入 data.json。
  - 任何失败均写 warnings，绝不阻断主流程；Token 只从环境变量读取，不落盘、不进日志。

合规边界：
  MIT 仅覆盖 zzshare 的 SDK 代码，不覆盖其加工数据。自在量化《用户协议》第四条
  禁止「批量抓取、转售、对外提供数据」。因此默认关闭，公开 Pages 站点未取得
  数据再分发授权前不得开启 ZZSHARE_ALLOW_PUBLISH。
"""
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone

BJ_TZ = timezone(timedelta(hours=8))
ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, ".astock_cache")
MAX_REASON = 1200
POSTCLOSE_MINUTE = 15 * 60 + 20


def flag(name):
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def enabled():
    return flag("ZZSHARE_ENABLE")


def publish_allowed():
    return flag("ZZSHARE_ALLOW_PUBLISH")


def postclose_ok():
    """盘后门禁：仅 15:20 之后允许采集；ZZSHARE_FORCE=1 仅供隔离测试目录空跑。"""
    if flag("ZZSHARE_FORCE"):
        return True
    now = datetime.now(BJ_TZ)
    return now.hour * 60 + now.minute >= POSTCLOSE_MINUTE


def cache_path(date_dash):
    return os.path.join(CACHE, "zzshare_enhance_%s.json" % date_dash)


def _clean(v):
    if isinstance(v, float):
        return None if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(v, dict):
        return {str(k): _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    return v


def _rows(df):
    if df is None:
        return []
    if hasattr(df, "to_dict"):
        try:
            return _clean(df.to_dict("records"))
        except Exception:
            pass
    return _clean(list(df))


def _code6(v):
    s = str(v or "").strip().upper()
    for suf in (".SZ", ".SH", ".BJ"):
        if s.endswith(suf):
            s = s[: -len(suf)]
    return s if s.isdigit() and 1 <= len(s) <= 6 else ""


def collect(trade_date=None, warnings=None):
    """盘后采集三类增强字段并写缓存；所有异常降级为 warnings。"""
    ws = warnings if warnings is not None else []
    date_dash = (trade_date or datetime.now(BJ_TZ).strftime("%Y-%m-%d")).replace("/", "-")[:10]
    date_compact = date_dash.replace("-", "")
    result = {
        "source": "zzshare",
        "date": date_dash,
        "generated": datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "ok": False,
        "warnings": ws,
        "reason_patch": {},
        "reason_rows": 0,
        "valuation": {},
        "financial": {},
        "lhb": [],
    }
    if not enabled():
        ws.append("zzshare 盘后增强未启用（ZZSHARE_ENABLE 未开启）")
        return result
    if not postclose_ok():
        ws.append("zzshare 盘后增强仅在 15:20 后运行，本次跳过")
        return result
    try:
        import zzshare
    except Exception as e:
        ws.append(f"zzshare 未安装或导入失败（{type(e).__name__}: {e}），跳过盘后增强")
        return result

    token = os.environ.get("ZZSHARE_TOKEN", "").strip()
    orig_token_env = os.environ.get("ZZSHARE_TOKEN")

    def make_api(tok):
        return zzshare.pro_api(token=tok, timeout=(5, 20), max_retries=1, total_timeout=90)

    def close_api(obj):
        close = getattr(obj, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

    try:
        api = make_api(token)
    except Exception as e:
        ws.append(f"zzshare 客户端初始化失败（{type(e).__name__}: {e}），跳过盘后增强")
        return result

    def call(label, fn):
        nonlocal api, token
        for attempt in (0, 1):
            try:
                rows = _rows(fn())
                print(f"[zzshare] {label}: {len(rows)} 行", flush=True)
                return rows
            except Exception as e:
                is_auth = any(k in str(e) for k in ("Invalid sdk-key", "401", "ApiAuthError")) or type(e).__name__ == "ApiAuthError"
                if attempt == 0 and token and is_auth:
                    # Token 配错不应让整个增强失效：自动降级为匿名调用并显式告警
                    ws.append(f"zzshare Token 鉴权失败（{type(e).__name__}: {e}），已降级为匿名调用")
                    close_api(api)
                    token = ""
                    # pro_api('') 仍会读取 ZZSHARE_TOKEN 环境变量，降级时必须临时清空
                    os.environ["ZZSHARE_TOKEN"] = ""
                    try:
                        api = make_api("")
                        continue
                    except Exception as e2:
                        ws.append(f"zzshare 匿名降级初始化失败（{type(e2).__name__}: {e2}）")
                        return None
                msg = f"zzshare {label} 失败（{type(e).__name__}: {e}）"
                print("[zzshare] " + msg, file=sys.stderr, flush=True)
                ws.append(msg)
                return None
        return None

    try:
        # 1. 涨停原因长文本：补齐东财口径缺失（reason='—'）
        rows = call("涨停原因复盘 review_uplimit_reason_open",
                    lambda: api.review_uplimit_reason_open(date1=date_compact))
        if rows is not None:
            # 同一只涨停股在复盘接口中可能重复出现多条相同原因，按股票代码去重
            result["reason_rows"] = len(rows)
            patch = {}
            for r in rows:
                code = _code6(r.get("stock_code"))
                txt = str(r.get("reason") or "").strip()
                if code and txt and code not in patch:
                    patch[code] = txt[:MAX_REASON]
            result["reason_patch"] = patch
            if not patch:
                ws.append("zzshare 涨停原因复盘返回 0 条有效原因")

        # 2. 估值与财务
        val_rows = call("估值 finance_valuation",
                        lambda: api.finance_valuation(date_value=date_dash))
        if val_rows is not None:
            keep = ("code", "trade_date", "market_cap", "circulating_market_cap",
                    "pe_ratio", "pe_ratio_lyr", "pb_ratio", "ps_ratio", "pcf_ratio", "turnover_ratio")
            result["valuation"] = {
                _code6(r.get("code")): {k: r.get(k) for k in keep}
                for r in val_rows if _code6(r.get("code"))
            }
            if not result["valuation"]:
                ws.append("zzshare 估值接口返回 0 行")

        fin_rows = call("财务指标 finance_latest",
                        lambda: api.finance_latest(table="indicator"))
        if fin_rows is not None:
            keep = ("code", "statDate", "pubDate", "roe", "eps", "net_profit_margin",
                    "gross_profit_margin", "inc_revenue_year_on_year",
                    "inc_net_profit_year_on_year", "operating_profit", "adjusted_profit")
            result["financial"] = {
                _code6(r.get("code")): {k: r.get(k) for k in keep}
                for r in fin_rows if _code6(r.get("code"))
            }
            if not result["financial"]:
                ws.append("zzshare 财务指标接口返回 0 行")

        # 3. 龙虎榜
        lhb_rows = call("龙虎榜 lhb_list", lambda: api.lhb_list(date1=date_dash))
        if lhb_rows is not None:
            keep = ("stock_code", "stock_name", "quote_change", "buy_in", "turnover",
                    "turnover_ratio", "circ_price", "amplitude", "concepts", "up_reason",
                    "t_type", "buy_group_icons", "sell_group_icons")
            result["lhb"] = [{k: r.get(k) for k in keep} for r in lhb_rows]
            if not result["lhb"]:
                ws.append("zzshare 龙虎榜返回 0 行（当日可能无上榜数据或尚未更新）")
    finally:
        close_api(api)
        if orig_token_env is None:
            os.environ.pop("ZZSHARE_TOKEN", None)
        else:
            os.environ["ZZSHARE_TOKEN"] = orig_token_env

    result["ok"] = (bool(result["reason_patch"]) and bool(result["valuation"])
                    and bool(result["financial"]) and not any("失败" in w for w in ws))
    try:
        os.makedirs(CACHE, exist_ok=True)
        with open(cache_path(date_dash), "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, separators=(",", ":"))
        print(f"[zzshare] 盘后增强缓存已写入: {cache_path(date_dash)}", flush=True)
    except Exception as e:
        ws.append(f"zzshare 增强缓存写入失败（{type(e).__name__}: {e}）")
    return result


def merge(data):
    """深度档把盘后缓存并入 data.json；禁用或异常均降级为 warnings。"""
    if not enabled() or not publish_allowed():
        return data
    ws = data.setdefault("warnings", [])
    date_dash = str(data.get("quote_date") or "")[:10]
    path = cache_path(date_dash)
    if not os.path.exists(path):
        ws.append("zzshare 盘后增强缓存缺失或跨日，本次未并入")
        return data
    try:
        with open(path, encoding="utf-8") as f:
            cache = json.load(f)
    except Exception as e:
        ws.append(f"zzshare 盘后增强缓存读取失败（{type(e).__name__}: {e}），本次未并入")
        return data
    if cache.get("date") != date_dash:
        ws.append(f"zzshare 盘后增强缓存日期不匹配（{cache.get('date')} != {date_dash}），本次未并入")
        return data
    for w in (cache.get("warnings") or []):
        if w not in ws:
            ws.append(w)
    patch = cache.get("reason_patch") or {}
    lu = data.get("limitup") or {}
    patched = 0
    for key in ("all_details", "leaders", "top_leaders"):
        for row in (lu.get(key) or []):
            if not isinstance(row, dict):
                continue
            if str(row.get("reason") or "").strip() not in ("—", "-", ""):
                continue
            code = _code6(row.get("code"))
            if code and patch.get(code):
                row["reason"] = patch[code]
                patched += 1
    data["enhance"] = {
        "source": "zzshare",
        "date": date_dash,
        "ok": bool(cache.get("ok")),
        "patched_reasons": patched,
        "valuation_count": len(cache.get("valuation") or {}),
        "financial_count": len(cache.get("financial") or {}),
        "lhb_count": len(cache.get("lhb") or []),
        "valuation": cache.get("valuation") or {},
        "financial": cache.get("financial") or {},
        "lhb": cache.get("lhb") or [],
    }
    return data
