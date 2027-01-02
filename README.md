# A股全市场实时看板（A股工作台）

零服务器成本的全市场 A 股看板：**交易时段快照每 5 分钟、深度每 10 分钟分层刷新**，覆盖涨停梯队、形态选股、个股 K 线/分时、情绪研判，以及「消息 × 盘面共振」对照。数据由 GitHub Actions 定时抓取并发布到 GitHub Pages，打开即用、无需部署服务器。

> ⚠️ **免责声明**：本项目所有数据来自公开网站的免费接口，仅供个人学习与研究，**不构成任何投资建议**。请勿用于商业再分发；数据的准确性与时效性不作保证。

## 功能

- **全市场行情**：沪/深/北 5500+ 只个股实时快照，交易时段约每 5 分钟刷新（快照档）
- **涨停/跌停/连板梯队**：东财口径涨停池，带行业/概念/涨停原因/封板率/情绪综合研判
- **新高榜/成交量榜**：前 100 名完整榜单
- **形态选股**：N 字反包、低位放量 N 字反包等形态引擎，盘中用实时价叠加当日 bar
- **个股详情**：日 K / 成交量 / 分时图（5 分钟线），交互式高级图表
- **消息 × 盘面共振**：财联社电报标题与涨停池行业/概念互相印证，产出共振主线/待验证/背离
- **PWA / 移动端**：Service Worker 离线缓存、版本徽章自动更新、防旧缓存自检
- **主线龙头工作台**：申万一级行业主线榜、行业内量价龙头、6/9/12 股日 K 矩阵、归一化相对强弱、当日/5日/10日/20日涨幅排行、关注池与共振纪律检查

## 主线龙头工作台

入口：`/leader.html`，原市场首页也提供直达按钮。页面不替代原看板，新增功能均复用现有 `data.json` 与 `detail.json`。

- **行业映射**：`industry_data.py` 从新浪获取申万一级行业目录及成分股，按代码写入 `screen.industry_key / industry`。映射默认缓存 7 天，失败回退旧缓存；5 分钟快照档直接继承上一版字段，不增加行业接口请求。
- **龙头排序**：行业内按当日 30% + 5日 25% + 10日 20% + 成交额 15% + 换手率 10% 的分位排名计算 0–100 量价强度分。它不是收益预测，也不是买入信号。
- **板块强度**：跨行业比较中位当日/5日/10日涨幅、上涨家数占比和成交额，点击行业即可同轴对比其领先股。
- **K 线对比**：默认同时显示 6 只，支持 9/12 只；含 MA5/10/20、成交量、20 日平台突破与量比。相对强弱模式把区间首个有效收盘归一为 100，便于观察谁持续领涨。
- **多周期排行**：当日、5日、10日、20日，支持全市场/当前行业/关注池、股票搜索、ST 与上市不足 20 日过滤。关注池只保存在本机浏览器。
- **纪律检查**：把板块动量、市场广度、龙头多周期动量、成交活跃和 20 日突破放在同一面板；不连接券商、不自动下单。

完整档首次刷新会生成行业字段；如果线上 `data.json` 仍由旧版本生成，页面会明确提示先运行完整刷新，而不会伪造行业分组。

本地生成独立预览（嵌入行情和每个行业强度前 12 只的日 K）：

```bash
python tools/build_leader_preview.py --download   # 下载当前 Pages 快照并生成
python tools/build_leader_preview.py              # 使用本地 data/detail 构建
python dashboard/serve.py --port 8899             # 打开 /leader.html
```

离线回归测试：

```bash
python tools/test_leader_workbench.py
```

## 架构

```
新浪行情 ──┐
东财涨停池 ──┼─→ snapshot_data.py（每5分钟·快照档）：行情+涨停池+共振，复用深度字段 → Pages
财联社电报 ──┘
新浪分时/K线 ─┐
东财涨停池   ─┼─→ refresh_dashboard.py（每10分钟·深度档）：分时重抓+实时bar叠加+形态+共振 → Pages
财联社电报   ─┤
申万行业成分 ─┘                industry_data.py：行业映射缓存7天，供龙头工作台分组
盘前 08:30 / 盘后 15:30 deep_refresh.py：全市场深度K线重抓 → Actions Cache
```

三个定时任务（`北京时间`，源码见 `.github/workflows/`）：

| 任务 | 时间 | 作用 |
|---|---|---|
| `snapshot` | 交易日 09:00–15:55 每 5 分钟 | 快照档：只抓全市场行情 + 涨停池 + 财联社共振，深度字段复用上一版（约 60 秒构建，不恢复 113MB 深度缓存） |
| `refresh` | 交易日 09:00–15:55 每 10 分钟 | 深度档：分时重抓 + 详情生成 + 实时 bar 叠加 + 形态识别 + 共振（实测约 4–5 分钟） |
| `deep-refresh` | 交易日 08:30、15:30 | 全市场完整日K/历史K线/分时重抓（约 10 分钟，结果缓存供盘中复用） |

`snapshot` 与 `refresh` 共享 `concurrency.group: astock-pages`，两档串行发布，杜绝旧深度覆盖新快照；`cancel-in-progress: false` 保证排队等待而非中途掐断。由于 Actions 每次都是干净 checkout 且不追踪 `data.json`/`detail.json`，深度档会把这两个文件保存为约 8MB 的 `snapbase` 轻量缓存，快照档恢复后只重抓行情/涨停池/共振；两档在部署前均有产物完整性门禁，基线缺失或跨交易日跳过时绝不上传空壳站点。个股详情发布为明文 `detail.json`（Pages 自动 gzip 传输，浏览器无需 `DecompressionStream`），兼容旧版手机浏览器。

关键设计：**盘中口径一致性**。所有日 K / 形态功能在盘中用实时快照构造"当天未收盘 bar"叠加到缓存K线上，避免整页停在昨收；发布前有口径门槛校验（含 `total >= 5000` 与交易日口径），跨交易日首轮快照主动让位给深度档。**深度缓存键固定为上一完整交易日**（盘中/盘前不随新浪日K切换而失效），盘中任务不承担全市场冷抓，收盘后由 15:30 `deep-refresh` 单独重建缓存。

## 线上地址

- 仓库：https://github.com/lianglk863/astock-board
- Pages：https://lianglk863.github.io/astock-board/

## 自己部署

1. Fork / 新建仓库，把代码推上去
2. 仓库 **Settings → Pages → Source 选 GitHub Actions**（`deep-refresh.yml` 已声明 `actions: write`，保证 Actions Cache 可保存全市场 K 线，盘中任务不会冷启动超时）
3. 财联社栏目默认启用：直连财联社官方公开电报接口，无需任何 Secrets；「官方题材热度」与「话题」由电报 `subjects` 聚合生成，VIP 研报维度自动隐藏。
   如另有自建复刻镜像站，可选配两个仓库 Secrets 切换数据源，额外解锁 VIP 研报 / 风口主线 / 话题广场：
   - `CLS_SITE`：镜像站地址（不带末尾斜杠）
   - `CLS_SHARECODE`：镜像站分享码
4. 若 GitHub Actions 海外运行器无法直连国内行情接口，可选配代理 Secrets（未配置时走直连）：
   - `HTTP_PROXY` / `HTTPS_PROXY`：国内代理地址，如 `http://host:port`
5. 手动触发一次 `deep-refresh` 和 `refresh`（Actions 页面 → Run workflow），之后按 cron 自动运行

本地运行（数据生成到 `dashboard/`，`python dashboard/serve.py` 起本地预览）：

```bash
pip install requests
export CLS_SITE=... CLS_SHARECODE=...   # 可选，镜像站扩展栏目
python deep_refresh.py                  # 盘前深度重抓
python refresh_dashboard.py --snapshot  # 60秒档轻量快照
python refresh_dashboard.py             # 深度档完整刷新
```

## 可选盘后增强（zzshare，默认关闭）

`zzshare_adapter.py` 是可选增强层，**默认完全关闭**：新浪/东财/财联社主链路不变，5 分钟快照档（`snapshot.yml`）不导入、不安装、不调用任何 zzshare 代码。

- 仅当北京时间 15:20 后的 `deep-refresh` 任务启用时，采集三类盘后字段并写入 `.astock_cache/zzshare_enhance_<交易日>.json`：涨停原因长文本（补齐东财 `reason='—'`）、估值与财务（`finance_valuation` / `finance_latest`）、龙虎榜（`lhb_list`）。
- 盘中 10 分钟深度档仅在同时开启 `ZZSHARE_ALLOW_PUBLISH` 时读取该缓存并入 `data.json`；采集或合并失败一律写入 `data.warnings`，不阻断发布。
- Secrets：`ZZSHARE_ENABLE`（总开关）、`ZZSHARE_TOKEN`（可选，提高频率上限）、`ZZSHARE_ALLOW_PUBLISH`（允许并入公开产物）。Token 不落盘、不进日志。
- **合规边界**：zzshare 的 MIT 协议仅覆盖 SDK 代码，不覆盖其加工数据。运营方《用户协议》第四条禁止「批量抓取、转售、对外提供数据」。公开 Pages 站点在未取得数据再分发授权前，不得开启 `ZZSHARE_ALLOW_PUBLISH`；仅可本地私有使用或在获得书面授权后启用。

## 方法验证与局限（诚实披露）

仓库提供 `backtest.py` 可复现的历史回放与参数敏感性框架，不再让「形态/评分/情绪阈值是否有效」停留在主观判断：

```bash
python backtest.py --max-stocks 0 --out backtest_report.json   # 全市场，耗时约 2m40s
python -m unittest discover -s tools -p "test_*.py"            # 含无未来函数与指标单测
```

口径：T 日收盘后生成信号（只访问 `[:T+1]` 历史）→ T+1 开盘等权买入 → T+1/T+3/T+5 收盘卖出；不计手续费、滑点、停牌与涨跌停不可成交。情绪阈值 80/65/45 由 `sentiment_config.py` 单点管理，与生产三处逻辑共用。

基于本地 5557 只 × 150 个交易日（2026-05-27 ~ 2026-12-31）的真实日K回测（34447 条形态信号）：

- 9 种形态的 T+1 胜率区间 **42.85%–47.13%**（高窄旗形 51.67% 仅 60 笔，不具统计意义）；平均单笔收益 **-0.187% ~ +0.141%**。
- 全形态组合 T+1 胜率 **45.06%**、平均 **-0.003%**、累计 **-1.33%**；持有 3/5 日分别为 **-51.63% / -80.09%**，追高信号在随后交易日回落明显。
- 默认情绪阈值（80/65/45）下仅 21 个交易日窗口开：评分 Top20 累计 **+0.12%**，Top50 **-4.64%**，Top100 **-2.60%**；放宽阈值（65/50/35）Top20 **+6.87%**，收紧阈值（90/75/55）Top20 **+2.95%** 但只有 2 个活跃日、40 笔样本。

**结论：当前规则在样本期内未证明稳定正收益，参数调整存在明显过拟合风险。** 回测另有三项已知偏差：情绪口径为日K代理封板率（非生产东财涨停+炸板池）、行业映射为当前快照回溯、样本仅约 7 个月且单一市场阶段。本项目选股器应作为客观条件过滤与复盘辅助，不应视为收益预测或交易信号。

## 多源冗余与接口健康度

针对非官方接口失效与海外 runner 直连波动：

- 全市场行情：新浪 `Market_Center.getHQNodeData` 为主源；低于 5000 只或异常时自动切换 `market_fallback.py` 的东财 `clist` 全市场接口（映射为新浪同构字段），并显式写入 `data.warnings` 与 `data.source_health`。东财备用源无真实高低价，启用时振幅/形态字段降级并在告警中标注。
- 指数日K：新浪日K失败自动切换腾讯 `web.ifzq.gtimg.cn`；指数新鲜度门禁剔除滞后超 5 天的陈旧源（如返回 2019 年数据的中证红利代码）。
- 涨停池：东财与同花顺双源；腾讯批量行情用于价格交叉抽检（偏差 >2% 记入健康度）。
- `source_health.py` 对所有源做契约校验（行数、唯一率、数值有效性）与健康度记账，拒绝以残缺数据静默覆盖上一版。

## 前端工程与测试

首页逻辑已从设计工具导出的单文件模板拆分为 `dashboard/app.js`（1302 行），模板只保留 HTML/CSS 与 `DATA`/`BUILD_ID` 注入点，并清除全部 `data-page-node-id` 与 `<!--pnid:-->` 导出痕迹；`dashboard/build.py` 增加 app.js 存在性门禁，`dashboard/sw.js` 预缓存清单同步纳入 app.js。`refresh_dashboard.py` 不再硬编码平台专属发布脚本路径，改由可选环境变量 `PUBLISH_JS` 指定。

```bash
node tools/test_frontend.js                                   # 前端语法、纯函数、XSS 转义与模板契约 15/15
python -m unittest discover -s tools -p "test_*.py"           # 后端/回测/多源/版权 20/20
```

## 内容版权与合规边界

财联社电报作者声明「仅供个人学习研究」。为降低公开再发布风险，`public_content.py` 在写出公开 `data.json` 前将第三方电报正文收敛为 **≤60 字摘要**并附原文来源链接，弹窗明确标注「仅显示摘要，原文请见财联社」；标题与题材关键词保留，消息×盘面共振计算不受影响。完整第三方数据不落公开产物，不用于商业再分发；如需公开或商用全文，请先取得原站书面授权。可选 `zzshare` 增强层同样默认关闭，公开 Pages 未在取得授权前不得开启 `ZZSHARE_ALLOW_PUBLISH`。

## 数据源与致谢

- 行情/K线/分时/申万一级行业成分：[新浪财经](https://finance.sina.com.cn)、[腾讯行情](https://gu.qq.com)（免费公开接口）
- 涨停池/行业概念：[东方财富](https://www.eastmoney.com)
- 电报/快讯：财联社官方公开接口（可选配镜像站 Secrets，额外获得 VIP 研报/话题广场）
- 图表库：[ECharts](https://echarts.apache.org)（Apache-2.0）、[HQChart](https://github.com/jones2000/HQChart)（Apache-2.0，仅学习使用）、[jQuery](https://jquery.com)（MIT）

## 许可证

[MIT](./LICENSE)（仅覆盖源码；所抓取数据的权利归原站所有，商用请自行取得授权）
