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

## 架构

```
新浪行情 ──┐
东财涨停池 ──┼─→ snapshot_data.py（每5分钟·快照档）：行情+涨停池+共振，复用深度字段 → Pages
财联社电报 ──┘
新浪分时/K线 ─┐
东财涨停池   ─┼─→ refresh_dashboard.py（每10分钟·深度档）：分时重抓+实时bar叠加+形态+共振 → Pages
财联社电报   ─┘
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

## 数据源与致谢

- 行情/K线/分时：[新浪财经](https://finance.sina.com.cn)、[腾讯行情](https://gu.qq.com)（免费公开接口）
- 涨停池/行业概念：[东方财富](https://www.eastmoney.com)
- 电报/快讯：财联社官方公开接口（可选配镜像站 Secrets，额外获得 VIP 研报/话题广场）
- 图表库：[ECharts](https://echarts.apache.org)（Apache-2.0）、[HQChart](https://github.com/jones2000/HQChart)（Apache-2.0，仅学习使用）、[jQuery](https://jquery.com)（MIT）

## 许可证

[MIT](./LICENSE)（仅覆盖源码；所抓取数据的权利归原站所有，商用请自行取得授权）
