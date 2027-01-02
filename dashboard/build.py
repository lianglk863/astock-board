#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成看板数据并把数据注入模板，产出最终 dashboard.html。

用法:
    python3 build.py            # 用缓存数据生成
    python3 build.py --refresh  # 强制刷新历史数据后生成
    python3 build.py --snapshot # 只注入 snapshot_data.py 产出的轻量快照，不重算深度数据
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

# GitHub Actions runner 为 UTC，版本戳显式按北京时间（UTC+8）输出
BJ_TZ = timezone(timedelta(hours=8))

DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(DIR)


def main():
    ap = argparse.ArgumentParser(description="构建看板")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--snapshot", action="store_true", help="只注入已生成的轻量快照 data.json")
    args = ap.parse_args()

    if not args.snapshot:
        cmd = [sys.executable, os.path.join(ROOT, "dashboard_data.py")]
        if args.refresh:
            cmd.append("--refresh")
        subprocess.run(cmd, check=True)

    template = os.path.join(DIR, "dashboard_template.html")
    app_js = os.path.join(DIR, "app.js")
    data_file = os.path.join(DIR, "data.json")
    out = os.path.join(DIR, "dashboard.html")
    if not os.path.exists(app_js) or os.path.getsize(app_js) < 1000:
        raise RuntimeError(f"缺少前端脚本 {app_js}，拒绝发布空壳页面")
    html = open(template, encoding="utf-8").read()
    data = open(data_file, encoding="utf-8").read()
    dobj = json.loads(data)

    # 构建版本戳：每次构建唯一，写入 version.json 供页面比对旧缓存
    build_id = datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")
    ver = {
        "tier": dobj.get("tier", "full"),
        "build_id": build_id,
        "generated": dobj.get("generated", ""),
        "generated_ts": dobj.get("generated_ts") or int(time.time()),
        "quote_date": dobj.get("quote_date", ""),
        "live_date": dobj.get("live_date", ""),
        "limit_up": (dobj.get("overview") or {}).get("limit_up"),
        "limit_down": (dobj.get("overview") or {}).get("limit_down"),
    }
    with open(os.path.join(DIR, "version.json"), "w", encoding="utf-8") as f:
        json.dump(ver, f, ensure_ascii=False, separators=(",", ":"))

    # 安全注入：外部财联社电报/题材文本可能含 </script>、<!--、U+2028/2029，
    # 直接拼进 <script>const DATA = __DATA__;</script> 会截断脚本或破坏 HTML 解析。
    # JSON 文本里 < > & 只可能出现在字符串值内，转成 \uXXXX 转义不改变 JSON 语义与页面展示。
    safe_data = (data.replace("&", "\\u0026")
                     .replace("<", "\\u003c")
                     .replace(">", "\\u003e")
                     .replace("\u2028", "\\u2028")
                     .replace("\u2029", "\\u2029"))
    # 先替换版本戳，再注入数据（避免数据内容意外命中占位符）
    html = html.replace("__BUILD_ID__", build_id).replace("__DATA__", safe_data)
    open(out, "w", encoding="utf-8").write(html)
    # 同步到 index.html：发布服务以 index.html 为首页，必须保持一致，
    # 否则定时刷新只更新 dashboard.html 而线上仍是旧首页。
    import shutil
    shutil.copyfile(out, os.path.join(DIR, "index.html"))
    print(f"看板已生成: {out} ({len(html)//1024} KB)，版本 {build_id}，已同步 index.html", flush=True)


if __name__ == "__main__":
    main()
