# 用 cc-connect 把日报推到微信

本项目通过 [cc-connect](https://github.com/chenhg5/cc-connect) 把 `data/daily_report.html` 和文字摘要发到**你已绑定的微信会话**（个人微信 / 企业微信等，取决于你在 cc-connect 里配置的平台）。

## 1. 安装 cc-connect

```bash
brew install cc-connect
# 或: npm install -g cc-connect
```

命令名是 **`cc-connect`**（两个 c），不是 `c-connect`。

## 2. 初始化配置（首次必做）

若报错 `config file not found at ~/.cc-connect/config.toml`，先执行：

```bash
cc-connect init
```

会在 `~/.cc-connect/config.toml` 生成默认配置。也可用 Web 向导：

```bash
cc-connect web
```

## 3. 绑定个人微信（推荐）

```bash
cc-connect weixin setup --project daily-digest
```

终端会显示二维码，用微信扫码登录。详细说明见官方文档：[docs/weixin.md](https://github.com/chenhg5/cc-connect/blob/main/docs/weixin.md)。

绑定后，**在微信里给该助手发任意一条消息**，以便 cc-connect 缓存 `context_token`（只需一次）。

## 4. 本地模型（推荐：微信对话也用 MiniCPM5）

若希望**微信里聊天也走 LM Studio**，不要用 `cursor` Agent（会走 Cursor 云端、需 `agent login`）。请改：

- Agent 类型：`claudecode`
- 环境变量：`ANTHROPIC_BASE_URL=http://127.0.0.1:1234`、`ANTHROPIC_AUTH_TOKEN=lmstudio`
- 安装 Claude Code CLI：`brew install claude-code`

完整步骤见 **[cc-connect-local-llm.md](cc-connect-local-llm.md)**。项目模板：`config/cc-connect.digest.toml`。

若启动报错 `failed to create agent` 且提到 `my-project`，删掉默认示例项目，只保留 `daily-digest`。

## 5. 启动 cc-connect 守护进程

另开一个终端，保持运行：

```bash
cc-connect
```

正常时应看到 weixin 平台连接成功，而**不是** `claude CLI not found`。

## 6. 配置 Daily-Source-Digest（推送）

在 `config/feeds.toml` 中：

```toml
[settings.cc_connect]
enabled = true
project = "daily-digest"   # 与 weixin setup 时一致
send_html = true           # 同时发送 daily_report.html 附件
```

## 7. 运行并推送

```bash
cd Daily-Source-Digest
lms server start && lms load minicpm5-1b-mlx --gpu max -y
.venv/bin/python run_daily.py --push
```

预览（不真正发送）：

```bash
.venv/bin/python push_cc_connect.py --dry-run
```

## 定时任务（可选）

**方式 A — macOS cron / launchd**：每天 8:00 执行 `run_daily.py --push`（需 `cc-connect` 已在后台运行）。

**方式 B — 在已连接的微信里对 cc-connect 说**：

```text
/cron add 0 8 * * * 请执行 /Users/ryan_zhu/Code/Daily-Source-Digest 下的 .venv/bin/python run_daily.py --push
```

（若使用 Cursor Agent 作为 cc-connect 的后端 agent，可由 agent 执行脚本；否则建议用系统 cron + `run_daily.py`。）

## 常见问题

| 现象 | 处理 |
|------|------|
| `no active session` | 先运行 `cc-connect`，并在微信里发一条消息 |
| `claude CLI not found` | `brew install claude-code`，见 cc-connect-local-llm.md |
| 仍走云端 / 认证错误 | 确认 agent 为 `claudecode` 且已配置 `ANTHROPIC_BASE_URL` |
| 收不到 HTML | 个人微信对文件类型可能有限制，文字摘要仍会发送 |
| 想改用企业微信 | 使用 `cc-connect` 配置 `wecom` 平台，见 [docs/wecom.md](https://github.com/chenhg5/cc-connect/blob/main/docs/wecom.md) |
