# 微信对话也走本地 LM Studio

## 原理

cc-connect 的 `claudecode` Agent 类型会调用 `claude` CLI。但真正的 Claude Code CLI 启动时必须连 Anthropic 服务器认证，在国内网络直接卡死。

解决办法：项目 `scripts/claude` 是一个轻量 Python 包装脚本，接口与 Claude CLI 的 `-p` 模式兼容，但内部直接调 LM Studio 的 `/v1/chat/completions`，无需任何外网连接。

通过在 cc-connect 配置里把 `PATH` 设为 `scripts/` 优先，cc-connect 找到的就是我们的包装脚本而非 `/opt/homebrew/bin/claude`。

## 前置条件

1. **LM Studio** 已加载 `minicpm5-1b-mlx`：

```bash
lms ls                                  # 看到 ✓ LOADED 就行
lms load minicpm5-1b-mlx --gpu max -y   # 仅当未加载时执行
```

2. **Python 3**（macOS 自带）。

3. **不需要** `brew install claude-code`、`agent login` 或任何云端认证。

## 测试本地链路

```bash
/Users/ryan_zhu/Code/Daily-Source-Digest/scripts/claude \
  -p "你好，用一句话介绍你自己" --model minicpm5-1b-mlx
```

秒级返回 → 链路正常。

## cc-connect 配置

`~/.cc-connect/config.toml` 关键部分：

```toml
[projects.agent]
type = "claudecode"

[projects.agent.options]
work_dir = "/Users/ryan_zhu/Code/Daily-Source-Digest"
model = "minicpm5-1b-mlx"

[projects.agent.options.env]
PATH = "/Users/ryan_zhu/Code/Daily-Source-Digest/scripts:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
LM_STUDIO_URL = "http://127.0.0.1:1234"
LM_STUDIO_MODEL = "minicpm5-1b-mlx"
NO_PROXY = "127.0.0.1,localhost"
```

项目内模板：`config/cc-connect.digest.toml`。

## 启动 cc-connect

```bash
pkill cc-connect 2>/dev/null
rm -f ~/.cc-connect/.config.toml.lock
cc-connect
```

在微信里发一条消息测试。

## 架构总览

| 场景 | 模型 | 走外网？ |
|------|------|----------|
| `run_daily.py` 生成日报 | LM Studio MiniCPM5 | 否 |
| 微信聊天（cc-connect） | LM Studio MiniCPM5（经 `scripts/claude`） | 否 |
| `run_daily.py --push` 推送 | 无模型，只发文件 | 微信 ilink |

## 注意

- 1B 模型适合简短问答，不支持代码修改等 Agent 工具调用。
- 如果 LM Studio 未运行，微信发消息会报错 `cannot reach LM Studio`。
- 包装脚本位于 `scripts/claude`，可按需修改 `max_tokens`、`temperature` 等参数。
