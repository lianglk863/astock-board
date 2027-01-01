#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
deep_refresh.py - 跨日全市场深度数据重抓（盘前一次性任务，允许耗时 8-10 分钟）。

从 5 分钟主流程 refresh_dashboard.py 剥离出来，避免 8 分钟重抓卡死定时窗口。
做四件事：
  1. 强制刷新财联社日级栏目（VIP研报/风口主线/话题广场），每天 08:30 一次
  2. 重抓全市场完整日K (kline_full_<最新交易日>.json.gz)
  3. 重抓全市场历史日K (kline_<最新交易日>.json.gz)
  4. 重抓当天分时 (minute_<实时交易日>.json)
带文件锁防并发；仅在工作日调用。通常由盘前自动化任务（如 08:30）触发一次。

用法:
    python3 deep_refresh.py            # 跨日重抓（缓存已是最新则跳过）
    python3 deep_refresh.py --force    # 强制重抓
"""
import argparse
import os
import subprocess
import sys
import time

try:
    import fcntl
except ImportError:  # Windows 本地试跑无 fcntl，跳过文件锁（Linux Actions 正常加锁）
    fcntl = None

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, ".astock_cache")
LOCK = os.path.join(CACHE, ".deep_refresh.lock")
STATE = os.path.join(CACHE, ".last_deep_date")
sys.path.insert(0, ROOT)


def run(cmd, desc):
    print(f"\n===== {desc} =====", flush=True)
    r = subprocess.run(cmd, cwd=ROOT)
    print(f"[结果] {desc}: code={r.returncode}", flush=True)
    return r.returncode == 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    os.makedirs(CACHE, exist_ok=True)

    # 文件锁防并发
    lf = open(LOCK, "w")
    if fcntl is not None:
        try:
            fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("[跳过] 另一个深度重抓正在运行", flush=True)
            return 0

    try:
        import astock_analyze as az
        kline_date = az.deep_cache_date()
        live_date = az.live_trade_date()
        print(f"深度缓存目标日: {kline_date} | 实时交易日: {live_date}", flush=True)

        # 0. 每天 08:30 强制刷新财联社日级栏目（VIP研报/风口主线/话题广场）
        #    放在"深度缓存已是最新则跳过"之前，确保每个交易日都强制重抓一次。
        try:
            import cls_content as cc
            cc.build_all(force_static=True)
            print("[完成] 财联社日级栏目(VIP研报/风口主线/话题广场)已强制刷新", flush=True)
        except Exception as e:
            print(f"[警告] 财联社日级栏目刷新失败：{e}", flush=True)

        last = ""
        if os.path.exists(STATE):
            last = open(STATE, encoding="utf-8").read().strip()
        if not args.force and last == kline_date:
            print(f"[跳过] 深度缓存已是最新 ({kline_date})", flush=True)
            return 0

        py = sys.executable
        # 1. 完整K线 + 分时（detail_data.py --refresh 会同时重抓 full_kline 与 minute）
        ok1 = run([py, os.path.join(ROOT, "detail_data.py"), "--refresh"], "重抓完整K线与分时")
        # 2. 历史K线（dashboard_data.py --refresh 会强制重抓 hist）
        ok2 = run([py, os.path.join(ROOT, "dashboard_data.py"), "--refresh"], "重抓历史K线与看板数据")

        if ok1 and ok2:
            with open(STATE, "w", encoding="utf-8") as f:
                f.write(kline_date)
            # 可选盘后 zzshare 增强（默认关闭，仅 15:20 后；失败只写警告不阻断深度重抓）
            try:
                import zzshare_adapter as za
                if za.enabled() and za.postclose_ok():
                    ws = []
                    za.collect(kline_date, warnings=ws)
                    for w in ws:
                        print(f"[警告] {w}", flush=True)
            except Exception as e:
                print(f"[警告] zzshare 盘后增强异常（不阻断）: {type(e).__name__}: {e}", flush=True)
            print(f"\n===== 深度重抓完成 {time.strftime('%Y-%m-%d %H:%M:%S')} =====", flush=True)
            return 0
        print("[警告] 部分深度重抓失败，下次盘前将重试", flush=True)
        return 1
    finally:
        if fcntl is not None:
            fcntl.flock(lf, fcntl.LOCK_UN)
        lf.close()


if __name__ == "__main__":
    sys.exit(main())
