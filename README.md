# A股全市场实时看板（A股工作台）

零服务器成本的全市场 A 股看板：**交易时段约每 10–15 分钟刷新全市场行情**，覆盖涨停梯队、形态选股、个股 K 线/分时、情绪研判，以及「消息 × 盘面共振」对照。数据由 GitHub Actions 定时抓取并发布到 GitHub Pages，打开即用、无需部署服务器。

> ⚠️ **免责声明**：本项目所有数据来自公开网站的免费接口，仅供个人学习与研究，**不构成任何投资建议**。请勿用于商业再分发；数据的准确性与时效性不作保证。

## 功能

- **全市场行情**：沪/深/北 5500+ 只个股实时快照，交易时段约每 10–15 分钟刷新
- **涨停/跌停/连板梯队**：东财口径涨停池，带行业/概念/涨停原因/封板率/情绪综合研判
- **新高榜/成交量榜**：前 100 名完整榜单
- **形态选股**：N 字反包、低位放量 N 字反包等形态引擎，盘中用实时价叠加当日 bar
- **个股详情**：日 K / 成交量 / 分时图（5 分钟线），交互式高级图表
- **消息 × 盘面共振**：财联社电报标题与涨停池行业/概念互相印证，产出共振主线/待验证/背离
- **PWA / 移动端**：Service Worker 离线缓存、版本徽章自动更新、防旧缓存自检

## 架构

```
新浪行情/分时 ──┐
东财涨停池   ──┼─→ refresh_dashboard.py（每10分钟，GitHub Actions）
财联社电报   ──┘        │
                        ├─ 实时 bar 叠加（当日价格写进所有日K/形态）
                        ├─ 共振引擎（电报标题 × 涨停池行业/概念）
                        └─ 构建静态站 → GitHub Pages
盘前 08:30 / 盘后 15:30 deep_refresh.py：全市场深度K线重抓 → Actions Cache
```

两个定时任务（`北京时间`，源码见 `.github/workflows/`）：

| 任务 | 时间 | 作用 |
|---|---|---|
| `refresh` | 交易日 09:00–15:55 每 10 分钟 | 轻量刷新 + 构建发布（约 3–6 分钟/次；受 Actions 排队影响实际约 10–15 分钟一次，`cancel-in-progress: false` 避免中途掐断） |
| `deep-refresh` | 交易日 08:30、15:30 | 全市场完整日K/历史K线/分时重抓（约 10 分钟，结果缓存供盘中复用） |

关键设计：**盘中口径一致性**。所有日 K / 形态功能在盘中用实时快照构造"当天未收盘 bar"叠加到缓存K线上，避免整页停在昨收；发布前有口径门槛校验，防止盘前旧口径覆盖线上数据。**深度缓存键固定为上一完整交易日**（盘中/盘前不随新浪日K切换而失效），盘中任务不承担全市场冷抓，收盘后由 15:30 `deep-refresh` 单独重建缓存。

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
python refresh_dashboard.py             # 约10–15分钟轻量刷新
```

## 数据源与致谢

- 行情/K线/分时：[新浪财经](https://finance.sina.com.cn)、[腾讯行情](https://gu.qq.com)（免费公开接口）
- 涨停池/行业概念：[东方财富](https://www.eastmoney.com)
- 电报/快讯：财联社官方公开接口（可选配镜像站 Secrets，额外获得 VIP 研报/话题广场）
- 图表库：[ECharts](https://echarts.apache.org)（Apache-2.0）、[HQChart](https://github.com/jones2000/HQChart)（Apache-2.0，仅学习使用）、[jQuery](https://jquery.com)（MIT）

## 许可证

[MIT](./LICENSE)（仅覆盖源码；所抓取数据的权利归原站所有，商用请自行取得授权）
