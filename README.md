# Daily Source Digest

聚合你关注的 **B站、知乎、小红书、YouTube** 博主更新，在 Mac 本地抓取后由 **MiniCPM5（LM Studio）** 生成日报，并通过 [cc-connect](https://github.com/chenhg5/cc-connect) 推送到**微信**。

## 架构

```
config/feeds.toml  →  fetch_feeds.py  →  data/latest.json
                                              ↓
                              generate_report.py（本地 LM Studio）
                                              ↓
                                    data/daily_report.html
                                              ↓
                              push_cc_connect.py → 微信（cc-connect）
```

一键执行：`python run_daily.py`（抓取 + 生成日报 + 可选推送微信）

## 功能

- 多平台订阅：B站 / 知乎 / 小红书（RSSHub）/ YouTube / 自定义 RSS
- 24 小时内更新优先；无更新时回退为**该博主最新一条**
- B站限流自动重试 + 可配置更长请求间隔
- Mac 本地直连 B站/知乎（浏览器 Cookie），无需海外代理
- 本地 OpenAI 兼容 API 生成中文日报（默认 `http://127.0.0.1:1234`）

## 快速开始（Mac + LM Studio）

### 1. 准备本地大模型

确保 LM Studio 已启动并加载模型：

```bash
lms server start
lms load minicpm5-1b-mlx --gpu max -y
lms ps   # 确认 minicpm5-1b-mlx 为 active
```

### 2. Python 环境

```bash
cd Daily-Source-Digest
uv venv && uv pip install -r requirements.txt
cp config/feeds.example.toml config/feeds.toml
# 编辑 config/feeds.toml：填入博主 user_id 与 Cookie
```

### 3. 抓取 + 日报

```bash
.venv/bin/python run_daily.py
# 或分步：
.venv/bin/python fetch_feeds.py      # → data/latest.json
.venv/bin/python generate_report.py # → data/daily_report.html
```

### 4. 推送到微信（cc-connect）

使用 [cc-connect](https://github.com/chenhg5/cc-connect) 桥接到**个人微信**（或企业微信），无需公网 IP。

```bash
brew install cc-connect
cc-connect init                                   # 首次：生成 ~/.cc-connect/config.toml
cc-connect weixin setup --project daily-digest   # 扫码绑定微信
brew install claude-code                          # 微信对话走本地模型时需要
cc-connect                                        # 另开终端保持运行
.venv/bin/python run_daily.py --push
```

完整步骤见 **[docs/cc-connect-wechat.md](docs/cc-connect-wechat.md)**。若微信聊天也要用本地 MiniCPM5，见 **[docs/cc-connect-local-llm.md](docs/cc-connect-local-llm.md)**。

`config/feeds.toml` 中配置：

```toml
[settings.cc_connect]
enabled = true
project = "daily-digest"
send_html = true
```

## 配置说明

| 文件 | 说明 |
|------|------|
| `config/feeds.toml` | 订阅源、Cookie、LLM 地址（**已 gitignore**） |
| `config/feeds.example.toml` | 配置模板 |
| `config/daily_report_prompt.md` | 日报输出格式 |

### B站 / 知乎 Cookie

在 Mac 浏览器登录对应站点后，复制**完整** Cookie 到 `feeds.toml`：

1. B站需包含 `SESSDATA`、`bili_jct`、`DedeUserID`
2. 知乎需包含 `z_c0`

### 小红书

`platform = "xiaohongshu"`，`user_id` 填主页 URL 中 `profile/` 后的 ID，例如  
`https://www.xiaohongshu.com/user/profile/65816ac90000000019013874` → `65816ac90000000019013874`。

Mac 上默认**直连解析**主页 SSR 数据；若被风控，可在 `settings` 配置 `xiaohongshu_cookie`，或自建 RSSHub 并设置 `rsshub_base`。

### 本地 LLM

```toml
[settings.llm]
base_url = "http://127.0.0.1:1234/v1"
model = "minicpm5-1b-mlx"
```

## 项目结构

```
.
├── fetch_feeds.py          # 抓取主脚本
├── generate_report.py      # 本地模型生成日报
├── run_daily.py            # 一键：抓取 + 日报 + 微信
├── push_cc_connect.py        # 通过 cc-connect 推送到微信
├── docs/cc-connect-wechat.md
├── requirements.txt
├── config/
│   ├── feeds.example.toml
│   ├── feeds.toml          # 本地配置（不入库）
│   └── daily_report_prompt.md
└── data/                   # 抓取与日报产物（不入库）
```

## License

MIT
