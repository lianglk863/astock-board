#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
A股看板 GitHub Actions schedule 兜底触发器 + gh HTTP/2 EOF 防护。

背景 1：GitHub Actions 官方 schedule 在高峰期存在 15 分钟~3 小时排队延迟，
workflow_dispatch 则即时排队。本脚本在交易时段按 15 分钟周期检查线上状态，
若最近 12 分钟没有成功的 refresh 运行且没有排队/运行中的 refresh，则 dispatch 一次。

背景 2：gh 2.90.0 为 Go 程序，默认启用 HTTP/2；本地代理 127.0.0.1:8574
对长连接/POST 偶发掐断，导致 `gh run watch` / `gh api` 报 unexpected EOF。
本脚本对所有 gh 子进程统一注入 GODEBUG=http2client=0（强制 HTTP/1.1），
并对瞬时代理错误自动重试，不修改系统全局环境变量。

用法：
  py -3.12 astock_dispatch_keeper.py --dry-run            # 只打印决策，不触发
  py -3.12 astock_dispatch_keeper.py                      # 正常执行（计划任务调用）
  py -3.12 astock_dispatch_keeper.py --watch <run_id>     # 安全版 gh run watch
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time

REPO = "lianglk863/astock-board"
WORKFLOW = "refresh"
BJ_TZ = dt.timezone(dt.timedelta(hours=8))
MIN_INTERVAL_MIN = 12          # 与 GitHub schedule 去重窗口（分钟）
START_HM = (9, 0)              # 北京时间 09:00
END_HM = (15, 55)              # 北京时间 15:55
LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
LOG_FILE = os.path.join(LOG_DIR, "dispatch.log")

# 仅对 gh 子进程生效，避免全局影响其它 Go 程序
GH_HTTP_ENV_OVERRIDE = {"GODEBUG": "http2client=0"}
# 代理掐断 / 超时等可重试错误（小写子串匹配）
TRANSIENT_HINTS = (
    "unexpected eof", "connection reset", "connection refused",
    "i/o timeout", "tls handshake timeout", "context deadline exceeded",
    "proxyconnect", "http2: frame too large", "server closed idle connection",
)


def log(msg):
    os.makedirs(LOG_DIR, exist_ok=True)
    line = f"[{dt.datetime.now(BJ_TZ).strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _gh_env():
    env = dict(os.environ)
    env.update(GH_HTTP_ENV_OVERRIDE)
    return env


def _is_transient(text):
    low = (text or "").lower()
    return any(h in low for h in TRANSIENT_HINTS)


def gh(*args, timeout=45, retries=3, quiet=False):
    """调用 gh，强制 HTTP/1.1 并对瞬时代理错误自动重试。"""
    cmd = ["gh"] + list(args)
    env = _gh_env()
    last = None
    for i in range(retries):
        try:
            r = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout,
                encoding="utf-8", errors="replace", env=env,
            )
        except subprocess.TimeoutExpired as e:
            last = f"timeout after {timeout}s"
            if not quiet:
                log(f"WARN: gh {' '.join(args[:3])} {last}，重试 {i + 1}/{retries - 1}")
            if i < retries - 1:
                time.sleep(1.5 * (i + 1))
                continue
            return subprocess.CompletedProcess(cmd, 124, "", last)
        if r.returncode == 0:
            return r
        detail = ((r.stderr or "") + "\n" + (r.stdout or "")).strip()
        last = detail[:300]
        if _is_transient(detail) and i < retries - 1:
            if not quiet:
                log(f"WARN: gh {' '.join(args[:3])} 代理瞬断(EOF/reset)，重试 {i + 1}/{retries - 1}")
            time.sleep(1.5 * (i + 1))
            continue
        return r
    return subprocess.CompletedProcess(cmd, 1, "", last or "retry exhausted")


def safe_watch(run_id, repo=REPO, interval=20, timeout=3600):
    """安全版 gh run watch：HTTP/1.1 + 瞬断自动重试，成功输出进度，失败如实报错。"""
    r = gh("run", "watch", str(run_id), "--repo", repo,
           "--exit-status", "--interval", str(interval),
           timeout=timeout, retries=4)
    if r.stdout:
        print(r.stdout, end="", flush=True)
    if r.stderr:
        print(r.stderr, end="", file=sys.stderr, flush=True)
    if r.returncode != 0:
        log(f"WATCH-FAIL: run={run_id} rc={r.returncode} {r.stderr.strip()[:300]}")
    else:
        log(f"WATCH-OK: run={run_id}")
    return r.returncode


def parse_utc(s):
    # 2026-12-31T01:29:18Z
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--watch", metavar="RUN_ID", help="安全等待指定 Actions run 完成")
    ap.add_argument("--interval", type=int, default=20, help="--watch 轮询间隔秒数")
    ap.add_argument("--repo", default=REPO, help="--watch 指定仓库")
    args = ap.parse_args()

    if args.watch:
        return safe_watch(args.watch, repo=args.repo, interval=args.interval)

    now = dt.datetime.now(BJ_TZ)
    hm = (now.hour, now.minute)
    if now.weekday() >= 5 or not (START_HM <= hm <= END_HM):
        log(f"SKIP: 非交易时段 {now.strftime('%Y-%m-%d %H:%M:%S %A')}")
        return 0

    r = gh("run", "list", "--repo", REPO, "--limit", "15",
           "--json", "databaseId,name,event,status,conclusion,createdAt")
    if r.returncode != 0:
        log(f"ERROR: 查询 run 失败 rc={r.returncode} stderr={r.stderr.strip()[:300]}")
        return 1
    try:
        runs = json.loads(r.stdout or "[]")
    except Exception as e:
        log(f"ERROR: 解析 run 列表失败 {e}")
        return 1

    mine = [x for x in runs if x.get("name") == WORKFLOW]
    in_flight = [x for x in mine if x.get("status") in ("queued", "in_progress", "waiting")]
    if in_flight:
        log(f"SKIP: 已有 {WORKFLOW} 在排队/运行: {in_flight[0].get('databaseId')}")
        return 0

    succeeded = [x for x in mine if x.get("conclusion") == "success" and x.get("createdAt")]
    if succeeded:
        latest = max(succeeded, key=lambda x: parse_utc(x["createdAt"]))
        age_min = (dt.datetime.now(dt.timezone.utc) - parse_utc(latest["createdAt"])).total_seconds() / 60.0
        if age_min < MIN_INTERVAL_MIN:
            log(f"SKIP: 最近成功运行距今 {age_min:.1f} 分钟 (< {MIN_INTERVAL_MIN} 分钟): {latest.get('databaseId')}")
            return 0
        log(f"INFO: 最近成功运行距今 {age_min:.1f} 分钟，需触发")

    if args.dry_run:
        log("DRY-RUN: 将执行 gh workflow run refresh (GODEBUG=http2client=0)")
        return 0

    r2 = gh("workflow", "run", WORKFLOW, "--repo", REPO)
    if r2.returncode != 0:
        log(f"ERROR: dispatch 失败 rc={r2.returncode} stderr={r2.stderr.strip()[:300]}")
        return 1
    log("DISPATCHED: gh workflow run refresh 已触发 (GODEBUG=http2client=0)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"FATAL: {type(e).__name__}: {e}")
        sys.exit(1)
