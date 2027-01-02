#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
refresh_dashboard.py - 供定时任务每10分钟调用：刷新看板数据并重新发布到云端。

限流保护策略（关键）：
  1. 实时价格 / 涨停池：每次抓（轻量，约60个批量请求，带限速与退避）。
  2. K线 / 形态 / 分时：缓存按交易日命名。
     - 同一交易日内：命中缓存，0 深度请求（避免限流）。
     - 进入新交易日：缓存文件名变化自动失效，重抓一次（每个交易日仅一次）。
  3. 只有检测到"新交易日"时，才强制 --refresh 重抓深度数据。

用法:
    python3 refresh_dashboard.py            # 智能刷新（推荐，定时任务用）
    python3 refresh_dashboard.py --force     # 强制重抓所有深度数据
    python3 refresh_dashboard.py --snapshot  # 60秒档轻量快照（深度字段复用上一版）
"""
import argparse
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
DASH = os.path.join(ROOT, "dashboard")
CACHE = os.path.join(ROOT, ".astock_cache")
# 发布脚本路径由部署方可选注入，不再耦合特定平台目录（Actions 模式由 workflow 部署 Pages）
SKILL_PUBLISH = os.environ.get("PUBLISH_JS") or os.path.join(ROOT, "publish.js")
STATE = os.path.join(CACHE, ".last_refresh_date")


def latest_trade_date():
    """深度K线缓存交易日：盘中/盘前锁定上一完整交易日，收盘后切到当天。"""
    sys.path.insert(0, ROOT)
    try:
        import astock_analyze as az
        return az.deep_cache_date()
    except Exception:
        return time.strftime("%Y-%m-%d")


def deep_cache_ready(date):
    """两套全市场日K缓存是否齐备（历史K线 + 完整K线）。"""
    return (os.path.exists(os.path.join(CACHE, f"kline_{date}.json.gz")) and
            os.path.exists(os.path.join(CACHE, f"kline_full_{date}.json.gz")))


def live_trade_date():
    """实时交易日（盘中即当天），用于分时数据缓存键。"""
    sys.path.insert(0, ROOT)
    try:
        import astock_analyze as az
        return az.live_trade_date()
    except Exception:
        return time.strftime("%Y-%m-%d")


def run(cmd, desc):
    print(f"\n===== {desc} =====", flush=True)
    r = subprocess.run(cmd, cwd=ROOT)
    if r.returncode != 0:
        print(f"[警告] {desc} 失败 (code={r.returncode})", flush=True)
    return r.returncode == 0


def build_quality_ok():
    """发布前口径校验：交易时段（含午休）内禁止发布"昨日口径"版本。

    背景（2026-12-24 教训）：盘前 09:00 前实时快照仍是昨收，构建出的版本
    quote_date=昨日 / kline_live=False / 涨停0-0，一旦被发布且后续定时刷新
    漏跑，用户盘中就会整天看到昨日K线。宁可不发布保留云端上一版完整数据。
    """
    try:
        import astock_analyze as az
        import json
        d = json.load(open(os.path.join(DASH, "data.json"), encoding="utf-8"))
        # 全市场股票数下限：脏分页被跳过时会静默少股，宁可保留云端旧版
        min_total = 5000
        total = d.get("total") or 0
        if total < min_total:
            return False, (f"全市场快照仅 {total} 只（< {min_total} 只门槛），"
                           f"疑似脏分页漏股，保留云端旧版")
        if not az.is_trade_session():
            return True, ""
        qd, ld = d.get("quote_date", ""), d.get("live_date", "")
        kl = d.get("kline_live", False)
        if qd != ld or not kl:
            return False, (f"交易时段但口径落后: quote_date={qd} != live_date={ld} "
                           f"kline_live={kl}（快照可能仍是昨收）")
        return True, ""
    except Exception as e:
        # 异常时 fail-closed：宁可保留旧版，也不能把口径不明的快照发布上线
        return False, f"校验异常拦截: {e}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="强制重抓所有深度数据")
    ap.add_argument("--snapshot", action="store_true", help="轻量快照档：只刷新行情/涨停池/共振，复用上一版深度")
    args = ap.parse_args()

    if args.snapshot:
        # 快照档不恢复113MB深度缓存、不重抓分时/K线，目标 60 秒内发布一次新鲜行情
        py = sys.executable
        print("===== 轻量快照档 =====", flush=True)
        r = subprocess.run([py, os.path.join(ROOT, "snapshot_data.py")], cwd=ROOT)
        if r.returncode == 2:
            print("[跳过] 暂无可用上一版或跨交易日，等完整档重建（不视为失败）", flush=True)
            return 0
        if r.returncode != 0:
            print("[中止] 轻量快照数据生成失败，保留云端旧版", flush=True)
            return 1
        if not run([py, os.path.join(DASH, "build.py"), "--snapshot"], "注入快照看板模板"):
            print("[中止] 模板注入失败，保留云端旧版", flush=True)
            return 1
        pub_ok, why = build_quality_ok()
        if not pub_ok:
            print(f"[拦截] 本次不发布，保留云端旧版: {why}", flush=True)
            return 1
        if os.environ.get("PUBLISH_MODE") == "actions":
            print("[Actions] 快照数据生成完毕，Pages 部署交给 workflow", flush=True)
        elif os.path.exists(SKILL_PUBLISH):
            run(["node", SKILL_PUBLISH, "--dir", DASH, "--port", "3000"], "发布到云端")
        print(f"===== 快照档完成 {time.strftime('%Y-%m-%d %H:%M:%S')} =====", flush=True)
        return 0

    kline_date = latest_trade_date()     # 深度缓存锁定交易日
    live_date = live_trade_date()        # 实时交易日（盘中即当天）
    print(f"深度缓存日: {kline_date} | 实时交易日: {live_date} | 缓存就绪: {deep_cache_ready(kline_date)}", flush=True)

    # 盘中禁止冷启动抓全市场两套日K（5500只约8-10分钟，必然超时或断更）
    if not args.force and not deep_cache_ready(kline_date):
        try:
            import astock_analyze as az
            in_session = az.is_trade_session()
        except Exception:
            in_session = False
        if in_session:
            print(f"[中止] 盘中深度缓存缺失 ({kline_date})，跳过全市场冷抓，等待 deep-refresh 重建", flush=True)
            return 1
        print(f"[提示] 非盘中且深度缓存缺失 ({kline_date})，本次允许重建", flush=True)

    # 深度K线：日K交易日变化才重抓（每日一次，收盘后）
    last_kline = ""
    if os.path.exists(STATE):
        try:
            last_kline = open(STATE, encoding="utf-8").read().strip()
        except Exception:
            pass
    # 2026-12-23：跨日全市场深度重抓（完整K线+历史+分时，约8分钟）已剥离到独立的
    # 盘前预处理任务 deep_refresh.py，绝不在5分钟主流程里触发，否则必超时被杀、
    # 导致整天停在昨日数据。主流程只做轻量刷新：实时快照+涨停池+叠加实时bar+构建发布。
    # 若盘前任务未跑，主流程会用上一交易日深度缓存+当日实时bar叠加，仍为当日实时口径（优雅降级）。
    force_kline = args.force
    if force_kline:
        print(f"强制重抓深度K线 (上次={last_kline or '无'})", flush=True)
    else:
        print(f"轻量刷新 -> K线/形态走缓存 (深度缓存日={last_kline or '无'}, 目标={kline_date})", flush=True)

    # 分时：盘中按新鲜度定时重抓（TTL 180s），非盘中复用当天缓存；具体判断在 detail_data.py。
    trading = False
    try:
        import astock_analyze as az
        trading = az.is_trading_now()
    except Exception:
        pass
    minute_cache = os.path.join(CACHE, f"minute_{live_date}.json")
    if os.path.exists(minute_cache):
        age = int(time.time() - os.path.getmtime(minute_cache))
        if trading:
            print(f"盘中时段 -> 分时缓存年龄{age}s，≥180s 本次将重抓新分钟线，否则复用", flush=True)
        else:
            print(f"非盘中时段 -> 分时复用当天缓存 (年龄{age}s)", flush=True)
    else:
        print(f"分时缓存不存在 ({live_date}) -> 本次抓取当天分时（约数分钟）", flush=True)

    py = sys.executable

    # 1. 详情数据：K线走 force_kline，分时按实时交易日缓存自动判断
    detail_cmd = [py, os.path.join(ROOT, "detail_data.py")]
    if force_kline:
        detail_cmd.append("--refresh")
    if not run(detail_cmd, "生成个股详情数据"):
        print("[中止] 个股详情数据生成失败，跳过发布（避免带旧详情上线）", flush=True)
        return 1

    # 2. 看板数据 + 注入模板（build 内部会调用 dashboard_data.py）
    build_cmd = [py, os.path.join(DASH, "build.py")]
    if force_kline:
        build_cmd.append("--refresh")
    ok = run(build_cmd, "生成看板数据并注入模板")

    if not ok:
        print("[中止] 看板数据生成失败，跳过发布", flush=True)
        return 1

    # 2.5 发布门槛：口径校验不通过则不发布，保留云端上一版
    pub_ok, why = build_quality_ok()
    if not pub_ok:
        print(f"[拦截] 本次不发布，保留云端旧版: {why}", flush=True)
        return 1

    # 3. 重新发布到云端
    # GitHub Actions 模式（PUBLISH_MODE=actions）：由 workflow 部署 Pages，本脚本只负责生成数据
    if os.environ.get("PUBLISH_MODE") == "actions":
        print("[Actions] 数据生成完毕，Pages 部署交给 workflow", flush=True)
    elif os.path.exists(SKILL_PUBLISH):
        pub = ["node", SKILL_PUBLISH, "--dir", DASH, "--port", "3000"]
        run(pub, "发布到云端")
    else:
        print("[警告] 未找到 publish.js，跳过发布", flush=True)

    # 4. 记录日K交易日（深度K线缓存键）
    os.makedirs(CACHE, exist_ok=True)
    with open(STATE, "w", encoding="utf-8") as f:
        f.write(kline_date)

    print(f"\n===== 刷新完成 {time.strftime('%Y-%m-%d %H:%M:%S')} =====", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
