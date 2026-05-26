# Daily Source Digest

聚合你关注的 **B站、知乎、YouTube** 博主更新，抓取后供 Cursor Agent 生成日报，并通过 [cc-connect](https://github.com/chenhg5/cc-connect) 推送到**飞书**。

## 架构

```
config/feeds.toml  →  fetch_feeds.py  →  data/latest.json
                                              ↓
                                    Cursor Agent（日报提炼）
                                              ↓
                                    cc-connect → 飞书机器人
```

## 功能

- 多平台订阅：B站 / 知乎 / YouTube（可扩展 `custom` RSS）
- 24 小时内更新优先；无更新时回退为**该博主最新一条**
- B站限流自动重试 + 可配置更长请求间隔
- 可选国内 HTTP 代理（`china_proxy`，待实现时见 Issue）

## 快速开始

### 1. 环境

```bash
cd Daily-Source-Digest
uv venv && uv pip install -r requirements.txt
cp config/feeds.example.toml config/feeds.toml
# 编辑 config/feeds.toml：填入博主列表与 Cookie
```

### 2. 抓取

```bash
.venv/bin/python fetch_feeds.py
# 输出：data/latest.json、data/latest.md
```

### 3. 日报（Cursor Agent + 飞书）

- 安装 [Cursor Agent CLI](https://cursor.com/docs/cli) 并 `agent login`
- 配置 [cc-connect](https://github.com/chenhg5/cc-connect) 飞书通道
- 在飞书对机器人发送定时任务，例如：

```
/cron add 0 8 * * * 请运行项目目录下的 fetch_feeds.py，读取 data/latest.json，按 config/daily_report_prompt.md 生成日报并回复给我。
```

## 配置说明

| 文件 | 说明 |
|------|------|
| `config/feeds.toml` | 订阅源与 Cookie（**已 gitignore，勿提交**） |
| `config/feeds.example.toml` | 配置模板 |
| `config/daily_report_prompt.md` | Agent 日报输出格式 |

### B站 / 知乎 Cookie

海外服务器直连常被限流，建议：

1. 浏览器登录对应站点后复制**完整** Cookie 到 `feeds.toml`
2. B站需包含 `SESSDATA`、`bili_jct`、`DedeUserID`
3. 知乎需包含 `z_c0`
4. 仍失败时可配置国内 VPS HTTP 代理（见文档讨论）

### YouTube

使用官方 RSS，填写 `channel_id`（`@handle` 也可只填 `user_id`，脚本会自动解析）。

## 项目结构

```
.
├── fetch_feeds.py          # 抓取主脚本
├── requirements.txt
├── config/
│   ├── feeds.example.toml
│   ├── feeds.toml          # 本地配置（不入库）
│   └── daily_report_prompt.md
└── data/                   # 抓取结果（不入库）
```

## License

MIT
