#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
astock_alert.py - 服务端自选股预警规则评估（DATA.alerts 快照数据源）。

此前 dashboard_data.py 导入 astock_alert 但仓库中无此文件，导致 DATA.alerts 恒为空。
本模块提供规则持久化与评估：
  - 规则文件：.astock_cache/alert_rules.json，结构 { "600519": {"above": 1500, ...} }
  - 浏览器端预警仍保存在 localStorage；如需在服务端看板快照中展示触发状态，
    将规则同步写入上述文件即可（下次刷新生效）。
  - 字段：above / below（价格）、pct_up / pct_down（涨跌幅%）、turnover（换手率%）、
          note（备注）、added（添加日期）。

用法:
    python3 astock_alert.py              # 打印当前规则
    python3 astock_alert.py 600519 1500  # 设置一条 above=1500 的规则
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(ROOT, ".astock_cache", "alert_rules.json")


def load_config():
    """加载规则配置；不存在或损坏时返回空 dict（不抛异常，不阻断看板构建）。"""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def save_config(cfg):
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def _num(v):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def evaluate(quote, rule):
    """评估一条规则，返回 [(类型, 描述, 阈值)]。"""
    q = quote or {}
    out = []
    price = _num(q.get("price"))
    pct = _num(q.get("pct"))
    turn = _num(q.get("turnover"))

    above = _num(rule.get("above"))
    below = _num(rule.get("below"))
    pct_up = _num(rule.get("pct_up"))
    pct_down = _num(rule.get("pct_down"))
    turn_min = _num(rule.get("turnover"))

    if price is not None and above is not None and price >= above:
        out.append(("price_up", f"价格达到 {price:.2f} ≥ 上限 {above:.2f}", above))
    if price is not None and below is not None and price <= below:
        out.append(("price_down", f"价格跌至 {price:.2f} ≤ 下限 {below:.2f}", below))
    if pct is not None and pct_up is not None and pct >= pct_up:
        out.append(("pct_up", f"涨幅 {pct:+.2f}% ≥ {pct_up:+.2f}%", pct_up))
    if pct is not None and pct_down is not None and pct <= pct_down:
        out.append(("pct_down", f"跌幅 {pct:+.2f}% ≤ {pct_down:+.2f}%", pct_down))
    if turn is not None and turn_min is not None and turn >= turn_min:
        out.append(("turnover", f"换手率 {turn:.2f}% ≥ {turn_min:.2f}%", turn_min))
    return out


def rule_summary(rule):
    parts = []
    r = rule or {}
    if _num(r.get("above")) is not None:
        parts.append(f"价≥{_num(r['above']):g}")
    if _num(r.get("below")) is not None:
        parts.append(f"价≤{_num(r['below']):g}")
    if _num(r.get("pct_up")) is not None:
        parts.append(f"涨≥{_num(r['pct_up']):g}%")
    if _num(r.get("pct_down")) is not None:
        parts.append(f"跌≤{_num(r['pct_down']):g}%")
    if _num(r.get("turnover")) is not None:
        parts.append(f"换手≥{_num(r['turnover']):g}%")
    return " / ".join(parts) or "未设置阈值"


if __name__ == "__main__":
    cfg = load_config()
    if len(sys.argv) == 2:
        print(json.dumps(cfg, ensure_ascii=False, indent=2))
    elif len(sys.argv) >= 4:
        code = sys.argv[1].strip()
        cfg[code] = {"above": _num(sys.argv[2]), "note": "CLI 设置"}
        save_config(cfg)
        print(f"已设置 {code}: {rule_summary(cfg[code])}")
    else:
        print(f"规则文件: {CONFIG_PATH} | 当前 {len(cfg)} 条规则")
