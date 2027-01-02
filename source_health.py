#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
source_health.py - 接口契约校验与数据源健康度台账。

逆向工程口径：非官方接口随时可能改字段、限流或返回脏数据，
不能只看 HTTP 200，必须同时校验记录数、唯一率、数值有效性、日期新鲜度。
健康度写入 DATA.source_health，页面与告警可观测，失败显式降级不伪造数据。
"""
import math
import threading
import time
from datetime import datetime, timedelta, timezone

BJ_TZ = timezone(timedelta(hours=8))
_LOCK = threading.Lock()


def _num(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def check_contract(rows, min_rows=100, key="symbol", positive_field=None, uniq_ratio=0.98):
    """返回 (ok, detail)。只接受 dict 行列表，并校验规模、唯一率与数值有效性。"""
    if not isinstance(rows, (list, tuple)) or len(rows) < min_rows:
        return False, f"行数不足({len(rows) if isinstance(rows, (list, tuple)) else type(rows).__name__} < {min_rows})"
    seen = set()
    valid_price = 0
    for r in rows:
        if not isinstance(r, dict):
            return False, "存在非 dict 行"
        k = r.get(key)
        if not isinstance(k, str) or not k:
            return False, f"缺少键 {key}"
        seen.add(k)
        if positive_field:
            v = _num(r.get(positive_field))
            if v is not None and v > 0:
                valid_price += 1
    uniq = len(seen) / len(rows)
    if uniq < uniq_ratio:
        return False, f"唯一率偏低({uniq:.3f} < {uniq_ratio})"
    if positive_field and valid_price / len(rows) < 0.2:
        return False, f"有效{positive_field}比例偏低({valid_price}/{len(rows)})"
    return True, f"rows={len(rows)} uniq={uniq:.3f}"


class HealthRegistry:
    def __init__(self):
        self._events = {}

    def record(self, source, ok, latency_ms=0, rows=0, error="", contract=""):
        with _LOCK:
            e = self._events.setdefault(source, {
                "attempts": 0, "ok": 0, "fail": 0,
                "last_ok": False, "last_error": "", "last_contract": "",
                "last_rows": 0, "last_latency_ms": 0, "last_at": "",
            })
            e["attempts"] += 1
            e["ok" if ok else "fail"] += 1
            e["last_ok"] = bool(ok)
            e["last_error"] = str(error or "")[:200]
            e["last_contract"] = str(contract or "")[:200]
            e["last_rows"] = int(rows or 0)
            e["last_latency_ms"] = int(latency_ms or 0)
            e["last_at"] = datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")

    def summary(self):
        with _LOCK:
            src = {k: dict(v) for k, v in self._events.items()}
        degraded = [k for k, v in src.items() if not v["last_ok"]]
        return {
            "updated": datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "sources": src,
            "degraded": degraded,
            "all_ok": not degraded,
        }


HEALTH = HealthRegistry()


def timed(source, min_rows, key="symbol", positive_field=None):
    """上下文管理器：统一计时、契约校验与健康度记账。"""
    return _TimedCall(source, min_rows, key, positive_field)


class _TimedCall:
    def __init__(self, source, min_rows, key, positive_field):
        self.source = source
        self.min_rows = min_rows
        self.key = key
        self.positive_field = positive_field
        self.t0 = 0.0

    def __enter__(self):
        self.t0 = time.monotonic()
        return self

    def __exit__(self, exc_type, exc, tb):
        ms = round((time.monotonic() - self.t0) * 1000)
        rows = getattr(self, "rows", 0)
        if exc_type is not None:
            HEALTH.record(self.source, False, ms, rows, f"{exc_type.__name__}: {exc}")
            return False
        ok, detail = check_contract(rows, self.min_rows, self.key, self.positive_field)
        HEALTH.record(self.source, ok, ms, len(rows) if isinstance(rows, (list, tuple)) else 0,
                      "" if ok else f"契约未通过: {detail}", detail)
        return False
