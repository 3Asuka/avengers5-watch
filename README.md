# 复联5（Avengers: Doomsday）预售监控 & 上海 30km 影院雷达（V1 + V2 + Stream Bot）

> **归档状态**：《复仇者联盟5：毁灭之日》已于 `2026-12-04` 开启中国大陆正式预售（定档 `2026-12-16 09:00` 上映），本机 `launchd` 监控任务已关闭归档。本仓库保留完整代码、测试与配置模板，后续监控其他电影仅需修改 `config/movie.toml` 即可一键复用。

零第三方依赖主链路（纯 Python 3 标准库监控后端 + 纯静态前端 H5，仅双向 `@机器人` Stream 模式依赖 `dingtalk-stream`）、面向本机 Mac + 钉钉机器人的预售监测与上海 30km 影院定位工具：

- **V1 多源预售监控 & 零点场专项追踪**：以猫眼电影（主判定 + `asgard` 兜底）与豆瓣电影 Rexxar（交叉校验）判断是否在中国大陆定档 / 开启预售 / 正式上映；同时实时轮询**上海首映前夜（12月15日）及次日 `00:xx` 零点场开售影院名单与最低票价**（首次开售或有 IMAX/杜比/CINITY 特效厅放出零点场时立刻 `@所有人` 提醒，普通影院增量静默推送）；并抓取 Google News 中文资讯作为动态摘要，内置防误报正则（自动排除北美预售、早鸟套票、网传消息）。
- **V1 异常显式告警**：任一核心数据源遇风控、限流或结构变更时，绝不伪装成“未开预售”，而是直接在钉钉高亮告警并附上猫眼 / 淘票票 / 豆瓣一键核对链接。
- **V2 手机端 30km 影院雷达（GitHub Pages 托管）**：
  - 在线入口：`https://3asuka.github.io/avengers5-watch/`（已集成进每次钉钉推送消息）。
  - 支持手机端 **GPS 定位**（自动 WGS-84 → GCJ-02 纠偏）、上海常用地标快捷切换或自由搜索位置；
  - 内置 **28 家上海旗舰特效厅知识库**（激光 IMAX、亚洲唯一千座杜比剧场、杜比影院、CINITY LED/激光、数字 IMAX），参考 [高亮影厅指南](https://cinema.gaoliang.me/) 收录银幕尺寸、画幅与黄金选座；
  - 配置高德开放平台免费「**Web服务**」Key 后，自动解锁定位半径 5–30km 内**全部普通 + 特效影院（最多 200 家）**，并与旗舰特效厅库自动匹配，支持**综合推荐 / 距离最近 / 特效顶配**排序以及猫眼/淘票票/高德导航直达。

---

## 1. 30 秒创建钉钉自定义机器人

1. 打开你要接收提醒的**钉钉群** -> 右上角 **群设置** -> **智能群助手** -> **添加机器人** -> 选择 **自定义**。
2. 填写机器人名称（如：`复联5抢票哨兵`）。
3. 安全设置勾选 **加签**（必选，与本项目完美匹配），复制生成的 **`SEC...` 密钥** 和 **`Webhook` 地址**。

---

## 2. 本地配置与测试

```bash
cd /Users/zhujiajin/.gemini/antigravity/scratch/avengers5-watch

# 1) 复制环境变量模板并填入你的 Webhook 与加签 Secret
cp .env.example .env
# 编辑 .env，填入 DINGTALK_WEBHOOK 和 DINGTALK_SECRET

# 2) 先做离线/本地预览（不发钉钉、不写入状态）
python3 main.py --dry-run
python3 main.py --dry-run --full
python3 main.py --dry-run --midnight
python3 main.py --dry-run --simulate-status midnight_open
python3 main.py --dry-run --simulate-status presale_open
python3 main.py --dry-run --simulate-status error

# 3) 真实推一条完整预览到钉钉群验证连通性
python3 main.py --full
```

---

## 3. 配置 Mac 每日定时自动运行（launchd）

相比 `cron`，`launchd` 更适合 Mac 笔记本：如果到点时电脑刚好合盖休眠，**开盖唤醒后会自动补跑一次**。

```bash
# 1) 每日简报任务（默认每天 10:00 自动检查并推送到钉钉）
./scripts/install_launchd.sh
# 或者自定义时间（例如每天 09:30）
./scripts/install_launchd.sh --hour 9 --minute 30

# 2) 白天零点场静默轮询任务（默认 09:05–23:05 每 120 分钟单日探测一次，无变化不打扰，一开即 @所有人）
./scripts/install_midnight_watch.sh
# 支持自定义间隔（30 | 60 | 120 | 180 | 240 分钟），例如每 3 小时轮询一次：
./scripts/install_midnight_watch.sh --interval 180

# 查看定时任务状态与运行日志
launchctl list com.avengers5watch.daily
launchctl list com.avengers5watch.midnight
tail -n 50 logs/launchd.log
tail -n 50 logs/launchd_midnight.log

# 一键停止并卸载全部定时任务
./scripts/uninstall_launchd.sh
```

---

## 4. 配置 V2 高德地图「Web服务」Key（2 分钟免费解锁 30km 全城影院）

不配置 Key 时，V2 页面仍可对内置 28 家上海旗舰特效厅进行真实 GPS 测距与排序；如需覆盖 30km 内所有普通 + 特效影院：

1. 登录 [高德开放平台控制台](https://console.amap.com/) → **应用管理 → 我的应用 → 创建新应用**。
2. 点击 **添加 Key** → 服务平台**务必选择「Web服务」**（不要选 Web端 JS API），复制生成的 32 位 Key。
3. 两种方式任选其一即可生效：
   - **推荐（一劳永逸）**：填入本地 `.env` 文件中的 `AMAP_WEB_KEY=你的Key`。以后钉钉每天推送的雷达链接会自动通过 `#amap_key=...` 传给手机（浏览器立即存入 `localStorage` 并擦除 URL hash，源码库零泄露）。
   - **临时单机**：直接在手机打开 V2 页面右上角点击 `⚙️ 高德 Key` 粘贴保存即可。

---

## 5. 群内 `@机器人` 主动查询（钉钉 Stream 模式，免公网服务器）

> 注：钉钉“自定义群机器人（Webhook）”仅支持单向推送，无法接收群里 `@消息`；双向 `@机器人` 查询需在钉钉开放平台建一个免费企业内部应用机器人并开启 **Stream 模式**（WebSocket 反向连接，无需公网 IP）。

### 4 步开启流程

1. 打开 [钉钉开放平台](https://open-dev.dingtalk.com/) → 创建 **企业内部应用** → 在 **应用能力** 中添加 **机器人**。
2. 机器人配置里的 **消息接收模式** 选择 **Stream 模式**，保存并发布版本（或添加测试群体验）。
3. 复制应用的 **Client ID（AppKey）** 和 **Client Secret（AppSecret）**，填入本机 `.env`：
   ```ini
   DINGTALK_CLIENT_ID=你的AppKey
   DINGTALK_CLIENT_SECRET=你的AppSecret
   ```
4. 安装常驻监听服务（或本地直接测试指令）：
   ```bash
   # 先用模拟命令在终端测试回复效果（无需钉钉凭证）
   .venv/bin/python bot_server.py --simulate-cmd "预售"
   .venv/bin/python bot_server.py --simulate-cmd "零点场"
   .venv/bin/python bot_server.py --simulate-cmd "大融城"

   # 填好凭证后，安装 Mac 开机自启 + 断线保活监听服务
   ./scripts/install_stream_bot.sh
   ```

### 支持在群里 `@机器人` 发送的指令

- `帮助` / `菜单`：查看全部可用指令
- `预售` / `状态`：实时查猫眼/豆瓣预售状态与上海 12/16 已开售影院数
- `零点场` / `12-15`：实时查上海当前已开售零点场影院、最低票价与直达选座链接
- `大融城` / `上海影城` / `IMAX` / `杜比` / `首映`：实时查该影院/制式此刻放票情况 + 银幕硬件参数与黄金选座
- `攻略`：获取上海 7 家王牌特效厅完整攻略
- `雷达` / `30km`：获取手机定位 30km 影院雷达链接

### 机器人消息预览图

项目中已附带钉钉开放平台「机器人消息预览图」素材（PNG，`840 × 1520`，`< 2M`）：[`assets/bot_preview.png`](assets/bot_preview.png)。

---

## 6. 自定义影院或换下一部电影

- **增删/调整影厅**：V1 钉钉攻略可编辑 `config/cinemas.toml`；V2 雷达特效厅库可编辑 `docs/data/shanghai_halls.json`（改完推送 GitHub `main` 分支即可自动更新 Pages）。
- **以后监控其他电影**（如《复联6》）：修改 `config/movie.toml` 中的 `name`、`maoyan_id`、`douban_id`、`news_query` 与 `[links]`，再执行 `python3 main.py --reset-state` 即可复用。
