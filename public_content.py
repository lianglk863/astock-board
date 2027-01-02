#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
public_content.py - 公开产物的第三方内容版权收敛。

财联社电报作者声明「仅供个人学习研究」，原实现把标题与正文全文聚合后发布到
公开 Pages，存在全文再发布风险。本模块在写出公开 data.json 前把过长正文
收敛为短摘要（<=60 字）并附原文来源链接；标题与关键词保留，共振计算不受影响。
"""
CLS_ORIGIN = "https://www.cls.cn/telegraph"
TEXT_KEYS = {"content", "body", "brief", "sent", "text"}
LIMIT = 60
SUFFIX = "…（摘要，原文见财联社）"


def clip_text(value, limit=LIMIT):
    if not isinstance(value, str) or len(value) <= limit:
        return value, False
    return value[:limit].rstrip() + SUFFIX, True


def sanitize_public(obj, limit=LIMIT):
    """原地递归裁剪公开产物中的第三方长文本；返回同一对象。"""
    def walk(x):
        if isinstance(x, dict):
            clipped = False
            for k, v in list(x.items()):
                if k in TEXT_KEYS and isinstance(v, str):
                    nv, c = clip_text(v, limit)
                    if c:
                        x[k] = nv
                        clipped = True
                else:
                    walk(v)
            if clipped:
                x["summary_only"] = True
                x.setdefault("source_url", CLS_ORIGIN)
        elif isinstance(x, list):
            for item in x:
                walk(item)
    walk(obj)
    return obj
