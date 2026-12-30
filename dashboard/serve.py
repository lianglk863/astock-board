#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""看板本地 HTTP 服务。

用法:
    python3 serve.py            # 启动服务(端口 8899)
    python3 serve.py --port 9000
    python3 serve.py --build     # 启动前重新生成数据
"""
import argparse
import http.server
import os
import subprocess
import sys

DIR = os.path.dirname(os.path.abspath(__file__))


def main():
    ap = argparse.ArgumentParser(description="A股看板本地服务")
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--build", action="store_true", help="启动前重新生成数据")
    ap.add_argument("--refresh", action="store_true", help="重新生成并强制刷新历史")
    args = ap.parse_args()

    if args.build or args.refresh or not os.path.exists(os.path.join(DIR, "dashboard.html")):
        cmd = [sys.executable, os.path.join(DIR, "build.py")]
        if args.refresh:
            cmd.append("--refresh")
        subprocess.run(cmd, check=True)

    os.chdir(DIR)
    handler = http.server.SimpleHTTPRequestHandler
    with http.server.ThreadingHTTPServer(("0.0.0.0", args.port), handler) as httpd:
        print(f"看板已启动: http://localhost:{args.port}/dashboard.html", flush=True)
        print("Ctrl+C 停止", flush=True)
        httpd.serve_forever()


if __name__ == "__main__":
    main()
