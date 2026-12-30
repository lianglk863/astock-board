#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cls_content.py - 财联社站点全内容抓取模块

深入利用财联社复刻站的全部能力，除电报外再抓取：
  1. /api/home       实时头条 headline + 快讯 flash + 8条 bullets（含阅读量）
  2. VIP 研报专栏     栏目/标题/正文/相关公司/阅读数（机构关注信号）
  3. VIP 风口主线     智能机器人/医药生物/旅游 + 催化描述 + 关注度
  4. 话题广场        话题关注数（热度信号）

各来源按交易日缓存，任一失败不影响其它来源，也不影响看板主流程。

用法：
    python3 cls_content.py     # 单独测试，打印各来源摘要
"""

import json
import os
import re
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, ".astock_cache")

# 财联社数据源：默认直连财联社官方公开电报接口（无需分享码，栏目默认启用）
# 可选配置 CLS_SITE + CLS_SHARECODE 切换到自建复刻镜像站，解锁 VIP研报/话题广场等扩展栏目
import os as _os
CLS_SITE = _os.environ.get("CLS_SITE", "").rstrip("/")
SHARECODE = _os.environ.get("CLS_SHARECODE", "")
OFFICIAL_SITE = "https://www.cls.cn"
OFFICIAL_API = OFFICIAL_SITE + "/api/cache"
MIRROR_ENABLED = bool(CLS_SITE and SHARECODE)
ENABLED = True  # 官方公开电报接口常开，未配镜像站也可启用财联社栏目
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
      "Referer": OFFICIAL_SITE + "/telegraph"}


def _get(url, timeout=12):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def _cache_path(name):
    return os.path.join(CACHE, "cls_%s.json" % name)


def _load_cache(name, max_age_sec=None):
    p = _cache_path(name)
    if not os.path.exists(p):
        return None
    if max_age_sec is not None and time.time() - os.path.getmtime(p) > max_age_sec:
        return None
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return None


def _today_cache(name):
    """当天抓取过的日级缓存（按 _fetched 日期判断，非滚动24小时）。"""
    d = _load_cache(name)
    if not d:
        return None
    fetched = d.get("_fetched", "")
    if fetched[:10] == time.strftime("%Y-%m-%d"):
        return d
    return None


def _save_cache(name, obj):
    os.makedirs(CACHE, exist_ok=True)
    with open(_cache_path(name), "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


def _ts():
    return int(time.time() * 1000)


# ---------------------------------------------------------------------------
# 1. 实时首页 API：headline / flash / bullets / telegraph
# ---------------------------------------------------------------------------
def _fmt_items(roll):
    """官方 roll_data → 镜像站同构 items。"""
    out = []
    for x in roll or []:
        ctime = x.get("ctime")
        out.append({
            "id": x.get("id"),
            "title": x.get("title") or "",
            "content": x.get("content") or x.get("brief") or "",
            "brief": x.get("brief") or "",
            "time": time.strftime("%H:%M", time.localtime(ctime)) if ctime else "",
            "ctime": ctime,
            "reading": x.get("reading_num", 0),
            "level": x.get("level", ""),
        })
    return out


def _fmt_follows(n):
    return ("%.1fW" % (n / 10000)) if n >= 10000 else str(n)


def _official_ext(roll):
    """从官方电报 subjects 聚合题材热度，免镜像站也能填充风口/话题扩展栏目。"""
    agg = {}
    for x in roll or []:
        ctime = x.get("ctime")
        for s in x.get("subjects") or []:
            name = (s.get("subject_name") or "").strip()
            if not name:
                continue
            att = int(s.get("attention_num") or 0)
            a = agg.setdefault(name, {"name": name, "count": 0, "attention": 0})
            a["count"] += 1
            a["attention"] = max(a["attention"], att)
    hot_lines = [{
        "name": a["name"],
        "age": "今日",
        "desc": "官方电报提及 %d 次 · 关注 %s" % (a["count"], _fmt_follows(a["attention"])),
    } for a in sorted(agg.values(), key=lambda a: (-a["count"], -a["attention"]))[:10]]
    topics = [{
        "name": a["name"],
        "follows": _fmt_follows(a["attention"]),
        "desc": "今日财联社电报提及 %d 次" % a["count"],
    } for a in sorted(agg.values(), key=lambda a: -a["attention"])[:12]]
    return hot_lines, topics


def fetch_official(max_age_sec=120):
    """财联社官方公开电报接口（无需分享码），映射为首页栏目结构。"""
    cached = _load_cache("official_home", max_age_sec)
    if cached is not None:
        cached.setdefault("hot_lines", [])
        cached.setdefault("topics", [])
        cached.setdefault("ext_mode", "official")
        cached.setdefault("vip_enabled", False)
        return cached
    try:
        obj = json.loads(_get("%s?rn=60&name=telegraph" % OFFICIAL_API, timeout=15))
        data = obj.get("data") if isinstance(obj.get("data"), dict) else {}
        roll = data.get("roll_data") if isinstance(data.get("roll_data"), list) else []
        if obj.get("errno") == 0 and roll:
            items = _fmt_items(roll)
            first = items[0]
            hot_lines, topics = _official_ext(roll)
            out = {
                "ok": True,
                "_fetched": time.strftime("%Y-%m-%d %H:%M:%S"),
                "items": items,
                "telegraph": items[:6],
                "headline": {"title": (first["title"] or first["content"])[:80], "time": first["time"]},
                "flash": {"text": first["content"][:160], "time": first["time"]},
                "bullets": [{"time": it["time"], "title": (it["title"] or it["content"])[:80], "reading": it["reading"]} for it in items[:8]],
                "hot_lines": hot_lines,
                "topics": topics,
                "ext_mode": "official",
                "vip_enabled": False,
                "site": OFFICIAL_SITE + "/telegraph",
            }
            _save_cache("official_home", out)
            return out
    except Exception as e:
        print("[cls] 官方电报抓取失败：%s" % e, file=sys.stderr)
    return _load_cache("official_home") or {"ok": False, "items": [], "telegraph": [], "headline": {}, "flash": {}, "bullets": [], "hot_lines": [], "topics": []}


def fetch_home(max_age_sec=120):
    if not MIRROR_ENABLED:
        return fetch_official(max_age_sec)
    cached = _load_cache("home", max_age_sec)
    if cached is not None:
        return cached
    try:
        obj = json.loads(_get("%s/api/home?t=%d&sharecode=%s" % (CLS_SITE, _ts(), SHARECODE)))
        if obj.get("ok"):
            obj["_fetched"] = time.strftime("%Y-%m-%d %H:%M:%S")
            _save_cache("home", obj)
            return obj
    except Exception as e:
        print("[cls] home 抓取失败：%s" % e, file=sys.stderr)
    return _load_cache("home") or fetch_official(max_age_sec)


# ---------------------------------------------------------------------------
# 2. VIP 研报专栏：解析 vip.html 的 .vart 列表
# ---------------------------------------------------------------------------
COL_RE = re.compile(r"所属专栏：\s*([^　<\s]+)")
READ_RE = re.compile(r"(\d+)人已读")
COMPANY_RE = re.compile(r"相关公司：\s*([^　<]+?)(?:\s|$)")


def _strip_tags(s):
    s = re.sub(r"<[^>]+>", "", s or "")
    return re.sub(r"\s+", " ", s).strip()


def parse_vip(html):
    """从 VIP 页 HTML 解析研报专栏文章列表。"""
    out = []
    # 每个 .vart 块：tm 时间 / ttl 标题 / bd 正文 / meta 栏目与阅读
    for m in re.finditer(r'<div class="vart"><div class="tm">(.*?)</div>.*?<a[^>]*class="ttl"[^>]*>(.*?)</a>\s*<div class="bd">(.*?)</div>\s*<div class="meta">(.*?)</div>', html, re.S):
        tm, ttl, bd, meta = m.groups()
        col = COL_RE.search(meta)
        read = READ_RE.search(meta)
        out.append({
            "time": _strip_tags(tm),
            "title": _strip_tags(ttl),
            "body": _strip_tags(bd)[:300],
            "column": col.group(1) if col else "",
            "reads": int(read.group(1)) if read else 0,
        })
    return out


def parse_hot_lines(html):
    """解析 VIP 页「焦点看盘 / 风口主线」：主线的催化描述与关注度。"""
    # 结构：风口主线1智能机器人2医药生物3旅游#<主线名><时间>前<催化描述>。关注度：
    text = _strip_tags(html)
    lines = []
    # 抓取 "#名称X天前/Y天前 描述。关注度：" 结构
    for m in re.finditer(r"#([^#]{1,12}?)(\d+\s*天前|今天|昨日)(.{0,220}?)。关注度：", text):
        name, age, desc = m.groups()
        name = name.strip()
        if len(name) < 2 or len(name) > 12:
            continue
        lines.append({"name": name, "age": age.strip(), "desc": desc.strip()[:200]})
    # 去重保序
    seen = set()
    uniq = []
    for x in lines:
        if x["name"] in seen:
            continue
        seen.add(x["name"])
        uniq.append(x)
    return uniq[:10]


def fetch_vip(max_age_sec=86400, force=False):
    """VIP研报/风口主线：仅镜像站模式可用，按当天交易日缓存。"""
    if not MIRROR_ENABLED:
        return {"articles": [], "hot_lines": [], "site": ""}
    if not force:
        cached = _today_cache("vip")
        if cached is not None:
            return cached
    try:
        html = _get("%s/vip.html?sharecode=%s" % (CLS_SITE, SHARECODE))
        obj = {
            "articles": parse_vip(html),
            "hot_lines": parse_hot_lines(html),
            "site": CLS_SITE + "/vip.html?sharecode=" + SHARECODE,
            "_fetched": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        _save_cache("vip", obj)
        return obj
    except Exception as e:
        print("[cls] vip 抓取失败：%s" % e, file=sys.stderr)
    return _load_cache("vip") or {"articles": [], "hot_lines": [], "site": ""}


# ---------------------------------------------------------------------------
# 3. 话题广场：话题关注数
# ---------------------------------------------------------------------------
def parse_topics(html):
    out = []
    # 热门话题推荐 .sj 块：话题名 + 关注数 + 描述
    for m in re.finditer(r'<div class="sj"><div class="sjh"><a[^>]*>(.*?)</a><span class="muted">([\d.]+W?)关注</span>.*?</div>\s*<p>(.*?)</p>', html, re.S):
        name, follows, desc = m.groups()
        out.append({
            "name": _strip_tags(name),
            "follows": _strip_tags(follows),
            "desc": _strip_tags(desc)[:200],
        })
    # 关注数排序：24.41W > 17.7W > 7.33W
    def w(s):
        mm = re.match(r"([\d.]+)W?", s or "")
        if not mm:
            return 0
        v = float(mm.group(1))
        return v * (10000 if "W" in (s or "") else 1)
    out.sort(key=lambda x: -w(x["follows"]))
    return out


def fetch_topics(max_age_sec=86400, force=False):
    """话题广场：仅镜像站模式可用，按当天交易日缓存。"""
    if not MIRROR_ENABLED:
        return {"topics": [], "site": ""}
    if not force:
        cached = _today_cache("topics")
        if cached is not None:
            return cached
    try:
        html = _get("%s/subject.html?sharecode=%s" % (CLS_SITE, SHARECODE))
        obj = {
            "topics": parse_topics(html),
            "site": CLS_SITE + "/subject.html?sharecode=" + SHARECODE,
            "_fetched": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        _save_cache("topics", obj)
        return obj
    except Exception as e:
        print("[cls] topics 抓取失败：%s" % e, file=sys.stderr)
    return _load_cache("topics") or {"topics": [], "site": ""}


def build_all(force_static=False):
    """汇总全部来源，输出给看板使用的结构。force_static=True 强制重抓日级栏目。"""
    home = fetch_home()
    vip = fetch_vip(force=force_static)
    topics = fetch_topics(force=force_static)
    return {
        "site": (CLS_SITE + "/?sharecode=" + SHARECODE) if MIRROR_ENABLED else (OFFICIAL_SITE + "/telegraph"),
        "sharecode": SHARECODE,
        "ext_mode": "mirror" if MIRROR_ENABLED else "official",
        "vip_enabled": MIRROR_ENABLED,
        "home_updated": home.get("_fetched", ""),
        "headline": home.get("headline", {}),
        "flash": home.get("flash", {}),
        "bullets": home.get("bullets", [])[:8],
        "live_telegraph": home.get("telegraph", [])[:6],
        "vip_articles": vip.get("articles", [])[:20],
        "hot_lines": (vip.get("hot_lines") or home.get("hot_lines") or [])[:10],
        "topics": (topics.get("topics") or home.get("topics") or [])[:12],
        "vip_site": vip.get("site", ""),
        "topic_site": topics.get("site", ""),
    }


if __name__ == "__main__":
    d = build_all()
    print("首页更新：", d["home_updated"])
    print("头条：", d["headline"].get("title", "")[:60])
    print("快讯：", d["flash"].get("text", "")[:60])
    print("bullets：", len(d["bullets"]), "条")
    for b in d["bullets"][:3]:
        print("   ", b.get("time"), b.get("title", "")[:40], "阅", b.get("reading"))
    print("研报专栏：", len(d["vip_articles"]), "篇")
    for a in d["vip_articles"][:5]:
        print("   ", a["time"], "[" + a["column"] + "]", a["title"][:36], a["reads"])
    print("风口主线：", [x["name"] for x in d["hot_lines"]])
    print("话题：", [(x["name"], x["follows"]) for x in d["topics"][:6]])
