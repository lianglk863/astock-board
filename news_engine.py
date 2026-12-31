#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
news_engine.py - 「消息 × 盘面共振」引擎

把财联社电报（消息面）与市场看板（盘面：涨停池/概念行业/自选股）连接起来。

核心能力：
  1. fetch_telegraph()  抓取财联社电报（带 sharecode），按交易日缓存。
  2. 统一题材词表：把电报题材词与看板概念/行业名对齐（半导体≈芯片、AI应用≈人工智能…）。
  3. 个股名 -> 代码映射：借助看板 screen 数据把电报中提到的个股名归一为代码。
  4. build_resonance()  输出四类结果：
     - 共振主线：消息提及多 + 涨停多 + 板块强 + 有龙头
     - 消息待验证：消息很热但盘面没涨停
     - 盘面背离：盘面很强但几乎没有消息
     - 风险提醒：自选股/关注池个股出现偏空电报

用法：
    python3 news_engine.py            # 单独测试，打印四类结果摘要
"""

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, ".astock_cache")
DATA_JSON = os.path.join(ROOT, "dashboard", "data.json")

# 财联社电报数据源（复刻镜像站，环境变量配置；未配置则禁用相关栏目）
import cls_content as _cc
ENABLED = _cc.ENABLED
MIRROR_ENABLED = _cc.MIRROR_ENABLED
CLS_API = (_cc.CLS_SITE + "/api/telegraph") if MIRROR_ENABLED else _cc.OFFICIAL_API
CLS_SHARECODE = _cc.SHARECODE
CLS_SITE = (_cc.CLS_SITE + "/") if MIRROR_ENABLED else (_cc.OFFICIAL_SITE + "/")

# ---------------------------------------------------------------------------
# 统一题材词表：canonical 题材 -> 别名集合（同时覆盖"消息用语"与"看板概念/行业名"）
# 这样电报里的「芯片」和涨停池里的「半导体」会归到同一主线。
# ---------------------------------------------------------------------------
THEMES = [
    {"name": "半导体/芯片", "aliases": ["半导体", "芯片", "集成电路", "存储芯片", "DRAM", "SRAM", "晶圆", "光刻", "台积电", "芯片代工", "半导体设备", "海力士"]},
    {"name": "人工智能/AI", "aliases": ["人工智能", "AI", "AIGC", "大模型", "算力", "英伟达", "GPU", "SuperSONIC", "深度学习", "AI应用", "AI for All", "AI补贴", "生成式", "ChatGPT", "Anthropic", "软银"]},
    {"name": "机器人", "aliases": ["机器人", "人形机器人", "减速器", "伺服", "灵巧手", "具身智能", "泛化能力"]},
    {"name": "6G/卫星通信", "aliases": ["6G", "卫星通信", "空天地一体化", "卫星互联网", "全域泛在", "卫星发射", "低轨卫星"]},
    {"name": "汽车/车市", "aliases": ["汽车", "车市", "新能源车", "智能驾驶", "东风", "乘用车", "车企", "造车", "蔚来", "小鹏", "比亚迪"]},
    {"name": "医药/创新药", "aliases": ["医药", "创新药", "生物医药", "临床", "制药", "疫苗", "免疫球蛋白", "歌礼", "药监", "药品", "医疗", "CXO", "ADC"]},
    {"name": "军工/国防", "aliases": ["军工", "国防", "导弹", "军贸", "实弹射击", "武器", "军演", "军售", "武装", "军舰", "航母", "三菱重工", "川崎重工"]},
    {"name": "石油/航运", "aliases": ["油轮", "霍尔木兹", "原油", "石油", "航运", "油运", "散货船", "海上贸易", "UKMTO", "油价"]},
    {"name": "海南自贸港", "aliases": ["海南", "自贸港", "自贸区", "海南自贸"]},
    {"name": "电力/电网", "aliases": ["电力", "电网", "核电", "水电", "火电", "热电", "虚拟电厂"]},
    {"name": "房地产", "aliases": ["房地产", "地产", "楼市", "房价", "万科", "保交楼"]},
    {"name": "量子科技", "aliases": ["量子", "量子计算", "量子通信", "量子科技"]},
    {"name": "稀土/资源", "aliases": ["稀土", "锂", "钴", "铜", "黄金", "贵金属", "钯", "有色金属", "矿产"]},
    {"name": "消费电子/苹果", "aliases": ["消费电子", "苹果", "果链", "折叠屏", "手机", "MR", "Vision Pro", "AirPods"]},
    {"name": "低空经济", "aliases": ["低空", "eVTOL", "飞行汽车", "无人机", "通航"]},
    {"name": "光伏/储能", "aliases": ["光伏", "储能", "锂电", "电池", "风电", "新能源"]},
    {"name": "大飞机/航空", "aliases": ["大飞机", "C919", "国产飞机", "商飞", "航空", "东航", "客机"]},
    {"name": "国企改革/央企", "aliases": ["国企改革", "央企", "国资", "国企", "混合所有制", "无偿划转"]},
    {"name": "证券/金融", "aliases": ["券商", "证券公司", "证券股", "融资余额", "两融", "IPO", "指数调整", "证券板块", "券商股"]},
    # 宏观流动性：央行票据/逆回购/MLF 属货币政策，不对应板块涨停逻辑，标记 macro 跳过涨停四分类
    {"name": "宏观/流动性", "aliases": ["央行票据", "逆回购", "MLF", "降准", "降息", "LPR", "公开市场操作", "流动性", "央行", "利率", "货币政策", "基础货币"], "macro": True},
    {"name": "影视传媒", "aliases": ["票房", "电影", "影视", "复仇者联盟", "传媒", "短剧", "游戏"]},
    {"name": "食品饮料/消费", "aliases": ["白酒", "食品饮料", "乳制品", "啤酒", "茅台", "五粮液", "免税店", "预制菜"]},
    {"name": "冷链/物流", "aliases": ["物流", "快递", "冷链", "邮政", "海外直邮"]},
    {"name": "算力/数据中心", "aliases": ["数据中心", "IDC", "服务器", "算力租赁", "超算", "云计算"]},
    {"name": "网络安全/数据安全", "aliases": ["网络安全", "数据安全", "信息安全", "AI安全", "智能体安全", "抗量子密码", "网安", "密码", "数据加密", "防火墙", "网络攻防", "安全治理", "数据要素安全"]},
]

# 偏空信号词（用于风险提醒）：按确定性分级，避免泛词造成大面积误报
STRONG_BEARISH = [
    "立案", "调查", "被查", "处罚", "警示函", "警示", "违规", "违纪", "退市",
    "亏损", "业绩预亏", "商誉减值", "减持", "诉讼", "冻结", "质押", "解禁",
    "破发", "降级", "停牌", "暴跌", "问询函", "监管函", "开除",
]
WEAK_BEARISH = ["跌", "下调", "下滑", "下降", "减少", "风险"]
BEARISH = STRONG_BEARISH + WEAK_BEARISH

# 反向词：这些词里的"跌"多为客观描述（如"跌幅收窄"），命中则降低风险判定权重
BENIGN_HINTS = ["跌幅收窄", "止跌", "企稳", "反弹", "涨跌", "跌多涨少"]

# 汇总/行情复盘类电报：正文横跨多只股票，不能作为个股风险事件来源
SUMMARY_HINTS = [
    "涨停分析", "午间涨停", "涨停复盘", "涨停原因", "涨停梯队", "连板分析",
    "收评", "午评", "早盘", "复盘", "公告汇总", "龙虎榜", "涨幅榜", "跌幅榜",
    "盘前公告", "投资日历", "大事提醒", "大事一览", "盘后汇总", "机构调研汇总",
]
# 免责/说明模板短语：其中「退市股」「警示」等不是个股风险信号
DISCLAIMER_PATTERNS = [
    r"[（(][^）)]*(?:不含|不包括)[^）)]*(?:ST|退市)[^）)]*[）)]",
    r"不构成投资建议[。！!]?",
    r"仅供参考[。！!]?",
    r"风险提示[：:]?[^。；;]{0,40}",
    r"以上(?:内容|信息|数据)不构成[^。]{0,30}",
]
_SENT_SPLIT = re.compile(r"[①②③④⑤⑥⑦⑧⑨⑩\n。；;！!？?]+")


def _norm(s):
    return re.sub(r"\s+", "", (s or "")).lower()


def trade_date():
    p = os.path.join(CACHE, ".last_refresh_date")
    if os.path.exists(p):
        try:
            return open(p, encoding="utf-8").read().strip()
        except Exception:
            pass
    return time.strftime("%Y-%m-%d")


def fetch_telegraph(max_age_sec=120):
    """抓取财联社电报，按交易日缓存；失败回退最近缓存。"""
    os.makedirs(CACHE, exist_ok=True)
    cache_file = os.path.join(CACHE, "telegraph_%s.json" % trade_date())
    # 缓存有效期内直接读
    if os.path.exists(cache_file):
        age = time.time() - os.path.getmtime(cache_file)
        if age < max_age_sec:
            try:
                return json.load(open(cache_file, encoding="utf-8"))
            except Exception:
                pass
    url = ("%s?t=%d&sharecode=%s" % (CLS_API, int(time.time() * 1000), CLS_SHARECODE)) if MIRROR_ENABLED else ("%s?rn=100&name=telegraph" % CLS_API)
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
            "Referer": CLS_SITE,
        })
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read().decode("utf-8")
        obj = json.loads(raw)
        items = None
        if MIRROR_ENABLED and obj.get("ok") and isinstance(obj.get("items"), list):
            items = obj["items"]
        elif isinstance(obj.get("data"), dict) and isinstance(obj["data"].get("roll_data"), list):
            # 财联社官方公开接口：roll_data → 镜像站同构 items
            items = []
            for x in obj["data"]["roll_data"]:
                ctime = x.get("ctime")
                items.append({
                    "id": x.get("id"),
                    "title": x.get("title") or "",
                    "content": x.get("content") or x.get("brief") or "",
                    "brief": x.get("brief") or "",
                    "time": time.strftime("%Y-%m-%d %H:%M", time.localtime(ctime)) if ctime else "",
                    "ctime": ctime,
                    "reading": x.get("reading_num", 0),
                    "level": x.get("level", ""),
                })
        if items:
            out = {"ok": True, "count": len(items), "items": items,
                   "_fetched": time.strftime("%Y-%m-%d %H:%M:%S")}
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False)
            return out
    except Exception as e:
        print("[news] 抓取失败：%s" % e, file=sys.stderr)
    # 回退：任意最近缓存
    if os.path.exists(cache_file):
        try:
            return json.load(open(cache_file, encoding="utf-8"))
        except Exception:
            pass
    for fn in sorted(os.listdir(CACHE), reverse=True):
        if fn.startswith("telegraph_") and fn.endswith(".json"):
            try:
                return json.load(open(os.path.join(CACHE, fn), encoding="utf-8"))
            except Exception:
                pass
    return {"ok": False, "count": 0, "items": []}


def _name_code_map(screen):
    """个股名 -> 代码（来自全市场 screen），用于把电报提到的个股名归一为代码。"""
    m = {}
    for s in screen:
        n = _norm(s.get("name"))
        c = s.get("code")
        if not n or not c:
            continue
        # 过滤过于宽泛的短名（2字以下）避免误匹配（保留常见2字名由调用方控制）
        if len(n) < 2:
            continue
        m.setdefault(n, c)
    return m


def _build_alias_index():
    """全局别名索引（长度降序）：包含别名与 canonical 主题名各分段。

    最长优先 + 字符区间互斥，避免短别名「AI」把「AI安全」「AI-WorkForce」
    同时归到「人工智能/AI」，造成 AI 主线重复计入网络安全/数据安全股。
    """
    items = set()
    for t in THEMES:
        for a in list(t["aliases"]) + t["name"].split("/"):
            an = _norm(a)
            if an:
                items.add((an, t["name"]))
    return sorted(items, key=lambda x: (-len(x[0]), x[0]))


ALIAS_INDEX = _build_alias_index()


def _match_themes(text_norm):
    """对一段文本做全局最长优先、区间互斥的题材匹配，返回 {主题名: [命中别名]}。"""
    tn = text_norm or ""
    occupied = []
    hits = {}
    for an, tname in ALIAS_INDEX:
        # 超短英文别名（如 AI）要求词边界：避免命中 "AI-WorkForce" 这类专名，
        # 仍允许 "AI算力" / "AI 安全" 等中英混排（右侧非 ASCII 字母数字连字符）。
        word_boundary = len(an) <= 2 and an.isascii() and an.isalpha()
        start = 0
        while True:
            pos = tn.find(an, start)
            if pos < 0:
                break
            end = pos + len(an)
            if word_boundary:
                left = tn[pos - 1] if pos > 0 else ""
                right = tn[end] if end < len(tn) else ""
                if (left and (left.isascii() and (left.isalnum() or left == "-"))) or \
                   (right and (right.isascii() and (right.isalnum() or right == "-"))):
                    start = pos + 1
                    continue
            if not any(pos < e and s < end for s, e in occupied):
                occupied.append((pos, end))
                hits.setdefault(tname, []).append(an)
                break
            start = pos + 1
    return hits


def _theme_aliases_match(text_norm, theme):
    return _match_themes(text_norm).get(theme["name"], [])


def _is_digest_news(it):
    """判断是否为「综合长电报」（隔夜要闻/早报/汇总/多条目一览）。
    这类电报正文横跨十几个领域，用全文做题材子串匹配会污染所有题材行，
    只用标题匹配；专题电报仍用全文。"""
    title = (it.get("title") or "")
    content = (it.get("content") or "")
    if any(k in title for k in ("隔夜", "早报", "要闻", "汇总", "一览", "盘前", "晚间", "综述", "投资日历", "大事提醒", "大事一览", "资本市场大事")):
        return True
    # 正文很长且含多编号条目（如 1、2、3、），视为综合汇总
    if len(content) > 600 and content.count("\n") >= 4:
        return True
    return False


def fetch_live_quotes():
    """读取当日实时行情快照（code -> {name,pct}），用于消息待验证的实时盘面复核。
    快照由 dashboard_data.py 抓取时落盘，盘前/开盘后均为当日数据；失败返回空。"""
    p = os.path.join(CACHE, "market_snapshot.json")
    if not os.path.exists(p):
        return {}
    try:
        rows = json.load(open(p, encoding="utf-8"))
        out = {}
        for r in rows:
            c = r.get("code")
            if not c:
                continue
            pct = float(r.get("changepercent") or 0)
            if float(r.get("trade") or 0) <= 0:  # 未开盘/停牌无价
                continue
            out[c] = {"name": r.get("name", ""), "pct": pct}
        return out
    except Exception as e:
        print("[news] 实时行情快照读取失败：%s" % e, file=sys.stderr)
        return {}


def _stock_kw(theme):
    """题材 -> 用于匹配个股名称的成分股关键词（比题材别名更聚焦到股票名）。"""
    return {
        "证券/金融": ["证券", "券商", "银行", "保险", "金融", "信托", "期货", "东方财富", "同花顺"],
        "半导体/芯片": ["半导体", "芯片", "集成电路", "晶圆", "存储", "光刻"],
        "人工智能/AI": ["智能", "算力", "人工智能", "科大讯飞", "海光", "寒武纪", "浪潮", "数据港"],
        "机器人": ["机器人", "减速器", "伺服", "灵巧手", "具身"],
        "军工/国防": ["军工", "国防", "航空", "航天", "船舶", "导弹"],
        "医药/创新药": ["医药", "生物", "制药", "创新药", "药", "医疗", "疫苗"],
        "房地产": ["地产", "置业", "城建", "万科", "保利"],
        "电力/电网": ["电力", "电网", "核电", "水电", "火电", "热电"],
        "消费电子/苹果": ["消费电子", "苹果", "果链", "立讯", "歌尔", "蓝思"],
        "光伏/储能": ["光伏", "储能", "锂电", "电池", "风电", "阳光电源", "宁德时代"],
        "食品饮料/消费": ["白酒", "食品", "饮料", "茅台", "五粮液", "免税", "乳业"],
        "汽车/车市": ["汽车", "车", "比亚迪", "长城", "长安", "蔚来"],
        "稀土/资源": ["稀土", "锂", "钴", "有色", "黄金", "矿业", "铜"],
        "石油/航运": ["石油", "油", "航运", "海运", "油运"],
        "影视传媒": ["影视", "传媒", "电影", "游戏", "文化", "短剧"],
        "冷链/物流": ["物流", "快递", "冷链", "邮政", "航运"],
        "量子科技": ["量子"],
        "低空经济": ["低空", "无人机", "飞行汽车", "通航"],
        "6G/卫星通信": ["通信", "卫星", "6G", "光模块", "中兴", "烽火"],
        "海南自贸港": ["海南"],
        "国企改革/央企": ["国资", "国企", "中字头", "央企"],
        "算力/数据中心": ["数据中心", "IDC", "服务器", "算力", "云计算", "光环"],
        "大飞机/航空": ["航空", "飞机", "东航", "南航", "商飞"],
        "网络安全/数据安全": ["安全", "网安", "密码", "数据", "信创", "加密", "防务"],
    }.get(theme["name"], [])


def live_board_check(theme, live_quotes):
    """用当日实时行情复核题材盘面：成分股平均涨幅、上涨家数占比。
    返回 dict(avg_pct, up_ratio, n, strong) 或 None（无有效成分股）。"""
    if not live_quotes:
        return None
    kws = _stock_kw(theme)
    if not kws:
        return None
    pcts = []
    for code, q in live_quotes.items():
        nm = q.get("name", "")
        if any(k in nm for k in kws):
            pcts.append(q["pct"])
    if not pcts:
        return None
    avg = sum(pcts) / len(pcts)
    up_ratio = sum(1 for p in pcts if p > 0) / len(pcts)
    return {
        "n": len(pcts),
        "avg_pct": round(avg, 2),
        "up_ratio": round(up_ratio, 3),
        "strong": (up_ratio >= 0.6 and avg >= 0.3),  # 多数成分股上涨且整体明显飘红视为已跟随
    }


def _is_summary_news(it):
    """汇总/复盘/涨停分析类电报不作为个股风险提醒来源。"""
    head = (it.get("title") or "") + " " + (it.get("content") or "")[:80]
    return any(k in head for k in SUMMARY_HINTS)


def _clean_risk_sentence(text):
    """剔除免责声明与模板括号（如「不含 ST 股、退市股」），避免误命中风险词。"""
    t = text or ""
    for pat in DISCLAIMER_PATTERNS:
        t = re.sub(pat, " ", t)
    return t


def _risk_sentences(text):
    """按编号 ①②③ / 换行 / 句末标点拆句，避免整篇电报关键词互相连带。"""
    parts = _SENT_SPLIT.split(text or "")
    return [p.strip() for p in parts if len(p.strip()) >= 6]


def _bearish_score(text):
    """返回偏空信号强度（0 表示非偏空）：明确风险事件 2 分、泛词 1 分。"""
    t = _clean_risk_sentence(text)
    score = 0
    for b in STRONG_BEARISH:
        if b and b in t:
            score += 2
    for b in WEAK_BEARISH:
        if b and b in t:
            score += 1
    for g in BENIGN_HINTS:
        if g in t:
            score -= 1
    return max(score, 0)


def build_resonance(data=None, cls=None):
    """基于看板 data.json 构建共振结果（含研报印证三维交叉）。"""
    if data is None:
        data = json.load(open(DATA_JSON, encoding="utf-8"))
    if cls is None:
        try:
            import cls_content as cc
            cls = cc.build_all()
        except Exception as e:
            print("[news] 财联社全内容抓取失败（研报印证留空）：%s" % e, file=sys.stderr)
            cls = {}

    news = fetch_telegraph()
    items = news.get("items", []) or []
    screen = data.get("screen", []) or []
    alerts = data.get("alerts", []) or []
    lu = data.get("limitup", {}) or {}
    # 题材聚合用全量涨停明细，保证「涨停数」与「龙头」口径一致（避免前20截断漏掉科创/创业板涨停）
    leaders = lu.get("all_details") or lu.get("leaders", []) or []
    concept_board = lu.get("concept_board", []) or []
    industry_board = lu.get("industry_board", []) or []

    # 当日实时行情（用于消息待验证的盘面复核，避免用昨日涨停池误判）
    live_quotes = fetch_live_quotes()

    name2code = _name_code_map(screen)
    # 代码 -> 名称（供风险提醒展示）
    code2name = {}
    for s in screen:
        if s.get("code"):
            code2name.setdefault(s["code"], s.get("name", ""))

    # ---- 逐条电报抽取题材 + 个股 ----
    theme_news = {t["name"]: [] for t in THEMES}
    for it in items:
        # 综合长电报（隔夜要闻/早报/汇总等）正文横跨十几个领域，若用全文做
        # 题材子串匹配会同时命中几乎所有题材行，造成「电报错配」。这类只用标题匹配。
        digest = _is_digest_news(it)
        txt = (it.get("title", "") or "") if digest else ((it.get("title", "") or "") + " " + (it.get("content", "") or ""))
        tn = _norm(txt)
        mentioned_stocks = []
        for nm, code in name2code.items():
            if len(nm) >= 2 and nm in tn:
                mentioned_stocks.append({"name": screen_name(code, code2name, nm, name2code), "code": code})
        hits = _match_themes(tn)
        for t in THEMES:
            if t["name"] in hits:
                theme_news[t["name"]].append({
                    "id": it.get("id"),
                    "time": it.get("time"),
                    "title": it.get("title", "") or (it.get("content", "") or "")[:40],
                    "content": it.get("content", ""),
                    "reading": it.get("reading", 0),
                    "stocks": _dedup_stocks(mentioned_stocks)[:6],
                })

    # ---- 涨停池按题材聚合（龙头/涨停数/最高连板/板块归属） ----
    theme_board = {t["name"]: {"stocks": [], "concepts": [], "industries": []} for t in THEMES}
    for ld in leaders:
        ln = _norm(" ".join([ld.get("name", ""), ld.get("reason", ""), " ".join(ld.get("concepts", []) or []), ld.get("industry", "")]))
        hits = _match_themes(ln)
        for t in THEMES:
            if t["name"] in hits:
                theme_board[t["name"]]["stocks"].append(ld)
    for cb in concept_board:
        cn = _norm(cb.get("concept", ""))
        hits = _match_themes(cn)
        for t in THEMES:
            if t["name"] in hits:
                theme_board[t["name"]]["concepts"].append({"concept": cb.get("concept"), "count": cb.get("count", 0), "max_streak": cb.get("max_streak", 0), "leader": cb.get("leader"), "leader_code": cb.get("leader_code")})
    for ib in industry_board:
        inn = _norm(ib.get("industry", ""))
        hits = _match_themes(inn)
        for t in THEMES:
            if t["name"] in hits:
                theme_board[t["name"]]["industries"].append({"industry": ib.get("industry"), "count": ib.get("count", 0), "max_streak": ib.get("max_streak", 0), "leader": ib.get("leader"), "leader_code": ib.get("leader_code")})

    # ---- VIP 研报专栏按题材聚合（机构关注信号） ----
    theme_vip = {t["name"]: [] for t in THEMES}
    vip_articles = (cls or {}).get("vip_articles", []) or []
    for a in vip_articles:
        at = _norm(" ".join([a.get("title", ""), a.get("body", ""), a.get("column", "")]))
        hits = _match_themes(at)
        for t in THEMES:
            if t["name"] in hits:
                theme_vip[t["name"]].append(a)

    # ---- 归类 ----
    mainline, pending, divergence, research, confirmed = [], [], [], [], []
    for t in THEMES:
        name = t["name"]
        # 宏观流动性题材：消息会展示在头条，但不参与基于涨停的题材共振四分类
        if t.get("macro"):
            continue
        ns = theme_news[name]
        bd = theme_board[name]
        lds = bd["stocks"]
        limitup_count = len(_dedup_stocks([{"code": ld.get("code"), "name": ld.get("name")} for ld in lds]))
        max_streak = max([ld.get("streak", 0) or 0 for ld in lds] or [0])
        # 龙头：优先 score 最高的涨停股，其次板块 leader
        leader = None
        if lds:
            top = sorted(lds, key=lambda x: (x.get("score", 0) or 0), reverse=True)[0]
            leader = {"name": top.get("name"), "code": top.get("code"), "streak": top.get("streak", 0), "label": top.get("streak_label", "")}
        elif bd["concepts"]:
            leader = {"name": bd["concepts"][0].get("leader"), "code": bd["concepts"][0].get("leader_code"), "streak": bd["concepts"][0].get("max_streak", 0), "label": ""}
        elif bd["industries"]:
            leader = {"name": bd["industries"][0].get("leader"), "code": bd["industries"][0].get("leader_code"), "streak": bd["industries"][0].get("max_streak", 0), "label": ""}

        board_strength = max([c.get("count", 0) for c in bd["concepts"]] + [i.get("count", 0) for i in bd["industries"]] or [0])
        # 消息热度：电报阅读量加权（万为单位）
        news_heat = sum(int(n.get("reading", 0) or 0) for n in ns)
        hottest = max([int(n.get("reading", 0) or 0) for n in ns] or [0])
        latest = sorted(ns, key=lambda x: x.get("id") or 0, reverse=True)
        vps = theme_vip[name]
        # 当日实时盘面复核（消息待验证专用）：用实时成分股涨跌判断板块是否已跟随
        live = live_board_check(t, live_quotes)
        row = {
            "theme": name,
            "live": live,
            "news_count": len(ns),
            "news_heat": news_heat,
            "hottest_reading": hottest,
            "limitup_count": limitup_count,
            "board_strength": board_strength,
            "max_streak": max_streak,
            "leader": leader,
            "concepts": [c["concept"] for c in bd["concepts"]][:5],
            "industries": [i["industry"] for i in bd["industries"]][:5],
            "news": latest[:8],
            "vip_count": len(vps),
            "vip": [{
                "time": a.get("time", ""), "column": a.get("column", ""),
                "title": a.get("title", ""), "body": a.get("body", ""),
                "reads": a.get("reads", 0),
            } for a in vps[:6]],
        }
        n_news = len(ns)
        n_lu = limitup_count + board_strength  # 盘面强度综合
        n_vip = len(vps)
        # 三维印证：研报 + 电报 + 盘面，至少两维成立且有研报
        if n_vip >= 1 and ((n_news >= 1 and n_lu >= 1) or n_vip >= 2):
            dims = []
            if n_vip: dims.append("研报")
            if n_news: dims.append("电报")
            if n_lu: dims.append("盘面")
            row["dims"] = dims
            row["score"] = n_vip * 8 + n_news * 6 + n_lu * 3 + max_streak + news_heat / 10000
            research.append(row)
        if n_news >= 2 and n_lu >= 2 and leader:
            row2 = dict(row)
            row2["score"] = n_news * 10 + n_lu * 3 + max_streak + news_heat / 10000
            mainline.append(row2)
        elif n_news >= 1 and n_lu >= 3 and leader:
            # 1 条消息 + 强盘面（如「网络安全/数据安全」20 家涨停）此前落入空分类，
            # 既不在 mainline 也不在 pending/divergence，现纳入主线（消息与盘面同向印证）。
            row2 = dict(row)
            row2["score"] = n_news * 10 + n_lu * 3 + max_streak + news_heat / 10000
            mainline.append(row2)
        elif n_news >= 2 and n_lu == 0:
            # 静态涨停池无涨停 ≠ 盘面未跟随：涨停池是上一交易日收盘数据，
            # 而电报是当日实时。用当日实时成分股涨跌复核，板块普涨则不列入待验证。
            if live and live.get("strong"):
                # 盘面已跟随（实时普涨）：此类消息属噪音或已兑现，不列入待验证，
                # 也不强行塞进主线（涨停池当日无涨停，塞进主线会误导）。
                row2 = dict(row)
                row2["score"] = n_news * 10 + news_heat / 10000
                row2["live_confirmed"] = True
                row2["verdict"] = "实时盘面已普涨跟随，未列入待验证"
                confirmed.append(row2)
            else:
                row2 = dict(row)
                row2["score"] = n_news * 10 + news_heat / 10000
                pending.append(row2)
        elif n_lu >= 3 and n_news == 0:
            row2 = dict(row)
            row2["score"] = n_lu * 5 + max_streak
            divergence.append(row2)

    for k in (mainline, pending, divergence, research, confirmed):
        k.sort(key=lambda x: x.get("score", 0), reverse=True)

    # ---- 风险提醒：自选股/关注池 出现偏空电报 ----
    # 关注池分层：自选股(alerts) > 多共振/涨停龙头/创新高 > 全市场提及个股
    watch = {}   # code -> name（自选股）
    for a in alerts:
        code = a.get("code", "")
        c6 = re.sub(r"^(sh|sz|bj)", "", code)
        nm = clean_name(a.get("name") or code2name.get(c6, ""))
        if c6:
            watch[c6] = nm
    focus = {}   # code -> name（看板关注池：多共振 / 涨停龙头 / 创新高）
    for r in (data.get("multi_resonance", []) or [])[:60]:
        if isinstance(r, dict) and r.get("code"):
            focus.setdefault(str(r["code"]), clean_name(r.get("name", "")))
    for ld in leaders[:40]:
        if ld.get("code"):
            focus.setdefault(str(ld["code"]), clean_name(ld.get("name", "")))
    for nh in (data.get("newhigh", []) or [])[:60]:
        if isinstance(nh, dict) and nh.get("code"):
            focus.setdefault(str(nh["code"]), clean_name(nh.get("name", "")))

    risk = []
    for it in items:
        # 跳过「午间涨停分析/收评/复盘/公告汇总」等汇总稿：这类稿件不是个股风险事件
        if _is_summary_news(it):
            continue
        txt = (it.get("title", "") or "") + " " + (it.get("content", "") or "")
        # 按 ①②③ / 换行 / 分句逐句判定，杜绝全文关键词计数导致的连带误报
        for sent in _risk_sentences(txt):
            clean = _clean_risk_sentence(sent)
            if _bearish_score(clean) <= 0:
                continue
            tn = _norm(clean)
            mentioned = [(code, nm) for nm, code in name2code.items()
                         if len(nm) >= 3 and nm in tn]
            for code, nm in _dedup_named(mentioned):
                # 个股局部窗口（名称前后各30字）内再做情绪判断：
                # 同句中 A 涨停、B 收到警示函时，A 的窗口不含偏空词，不会被连带标记
                nn = _norm(nm)
                pos = tn.find(nn)
                window = tn[max(0, pos - 30): pos + len(nn) + 30]
                wbs = _bearish_score(window)
                if wbs <= 0:
                    continue
                pool = "自选股" if code in watch else ("关注池" if code in focus else "全市场")
                # 全市场仅在明确风险事件（强词2分）时收录；仅「跌/下降」等泛词不进全市场
                if pool == "全市场" and wbs < 2:
                    continue
                risk.append({
                    "code": code,
                    "name": nm if nm else code2name.get(code, code),
                    "pool": pool,
                    "signal": wbs,
                    "id": it.get("id"),
                    "time": it.get("time"),
                    "title": it.get("title", "") or (it.get("content", "") or "")[:40],
                    "content": sent,
                })
    # 去重 (code, id)，保留池优先级最高的
    pool_rank = {"自选股": 0, "关注池": 1, "全市场": 2}
    best = {}
    for r in risk:
        k = (r["code"], r["id"])
        if k not in best or pool_rank[r["pool"]] < pool_rank[best[k]["pool"]]:
            best[k] = r
    risk2 = list(best.values())
    risk2.sort(key=lambda x: (pool_rank.get(x["pool"], 9), -x["signal"], -(x.get("id") or 0)))

    return {
        "source": "财联社电报 × 东财涨停池 × VIP研报",
        "cls_site": CLS_SITE,
        "news_updated": news.get("_fetched") or news.get("updated") or "",
        "news_count": len(items),
        "quote_date": data.get("quote_date", ""),
        "live_note": ("当日实时行情快照 %d 只，用于消息待验证的盘面复核" % len(live_quotes)) if live_quotes else "无当日实时行情，待验证沿用静态涨停池",
        "mainline": mainline,
        "pending": pending,
        "divergence": divergence,
        "research": research,
        "confirmed": confirmed,  # 实时盘面已跟随、从待验证剔除的记录（透明化）
        "risk": risk2[:20],
        # 财联社全内容（实时头条/快讯/研报/风口主线/话题）
        "cls": {
            "site": (cls or {}).get("site", CLS_SITE),
            "ext_mode": (cls or {}).get("ext_mode", "official"),
            "vip_enabled": (cls or {}).get("vip_enabled", False),
            "home_updated": (cls or {}).get("home_updated", ""),
            "headline": (cls or {}).get("headline", {}),
            "flash": (cls or {}).get("flash", {}),
            "bullets": (cls or {}).get("bullets", []),
            "live_telegraph": (cls or {}).get("live_telegraph", []),
            "hot_lines": (cls or {}).get("hot_lines", []),
            "topics": (cls or {}).get("topics", []),
            "vip_articles": (cls or {}).get("vip_articles", []),
            "vip_site": (cls or {}).get("vip_site", ""),
            "topic_site": (cls or {}).get("topic_site", ""),
        },
        "summary": {
            "mainline": len(mainline),
            "pending": len(pending),
            "divergence": len(divergence),
            "research": len(research),
            "confirmed": len(confirmed),
            "risk": len(risk2),
        },
    }


def clean_name(nm):
    """去掉 XD/ST/* 等前缀与空格，返回可用于匹配的核心名称。"""
    nm = re.sub(r"^(XD|XR|DR|\*)", "", nm or "")
    return nm.strip()


def screen_name(code, code2name, nm, name2code):
    return code2name.get(code, nm)


def _dedup_stocks(arr):
    seen = set()
    out = []
    for s in arr:
        c = s.get("code")
        if c and c in seen:
            continue
        if c:
            seen.add(c)
        out.append(s)
    return out


def _dedup_named(pairs):
    """[(code,name)] 去重，同名取较长的一个。"""
    best = {}
    for code, nm in pairs:
        if code not in best or len(nm) > len(best[code]):
            best[code] = (code, nm)
    return list(best.values())


if __name__ == "__main__":
    data = json.load(open(DATA_JSON, encoding="utf-8"))
    r = build_resonance(data)
    print("消息数：", r["news_count"], " 更新时间：", r["news_updated"])
    print("分类统计：", r["summary"])
    print("实时头条：", r["cls"]["headline"].get("title", "")[:50])
    print("风口主线：", [x["name"] for x in r["cls"]["hot_lines"]])
    for key in ("research", "mainline", "pending", "divergence", "risk"):
        print("\n=== %s ===" % key)
        for row in r[key][:8]:
            if key == "risk":
                print("  %s(%s) 偏空%d  %s" % (row["name"], row["code"], row["signal"], row["title"][:40]))
            else:
                print("  %s  消息%d 涨停%d 板块%d 连板%d 龙头=%s" % (
                    row["theme"], row["news_count"], row["limitup_count"],
                    row["board_strength"], row["max_streak"],
                    (row["leader"] or {}).get("name") if row["leader"] else "-"))
