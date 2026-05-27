#!/usr/bin/env python3
"""Feishu (Lark) bot with LM Studio backend and memo storage.

Usage:
    .venv/bin/python feishu_bot.py

Requires config/feishu.toml with app_id and app_secret.
See config/feishu.example.toml for the template.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

import httpx
import tomli
import lark_oapi as lark
from lark_oapi.api.im.v1 import (
    CreateMessageRequest,
    CreateMessageRequestBody,
    P2ImMessageReceiveV1,
)

from feishu_report_card import build_report_card, card_content_json, parse_daily_report_html
from memo_store import MemoStore

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config" / "feishu.toml"

store = MemoStore()


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        print(f"配置不存在: {CONFIG_PATH}", file=sys.stderr)
        print("请复制 config/feishu.example.toml → config/feishu.toml 并填入飞书 App 凭据", file=sys.stderr)
        sys.exit(1)
    with CONFIG_PATH.open("rb") as f:
        return tomli.load(f)


def _extract_assistant_text(message: dict[str, Any]) -> str:
    """LM Studio / reasoning models may put text in content or reasoning_content."""
    content = (message.get("content") or "").strip()
    if content:
        return content
    reasoning = (message.get("reasoning_content") or "").strip()
    if reasoning:
        return reasoning
    return ""


def call_lm_studio(
    messages: list[dict[str, str]],
    *,
    base_url: str,
    model: str,
    temperature: float,
    max_tokens: int,
    timeout: float,
) -> str:
    url = f"{base_url.rstrip('/')}/chat/completions"
    body = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(url, json=body)
        resp.raise_for_status()
        data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        return "LM Studio 返回为空，请确认模型已加载。"
    text = _extract_assistant_text(choices[0].get("message") or {})
    if not text:
        return (
            f"LM Studio 未返回正文（模型: {model}）。"
            "请打开 LM Studio 确认该模型已 Load，并重试。"
        )
    return text


MEMO_SAVE_PATTERNS = re.compile(
    r"^(记录|记住|帮我记|笔记|备忘|memo|note|save)\s*[:：]?\s*", re.IGNORECASE
)
MEMO_LIST_PATTERNS = re.compile(
    r"^(查看笔记|我的笔记|笔记列表|所有笔记|list\s*memo|show\s*notes?)", re.IGNORECASE
)
MEMO_SEARCH_PATTERNS = re.compile(
    r"^(搜索笔记|查找笔记|search\s*memo)\s*[:：]?\s*", re.IGNORECASE
)
DIGEST_PATTERNS = re.compile(
    r"^(生成日报|请生成日报|帮我生成日报|来个日报|出日报|日报|daily\s*report|digest)\s*$",
    re.IGNORECASE,
)


def is_digest_request(text: str) -> bool:
    t = text.strip()
    if DIGEST_PATTERNS.match(t):
        return True
    # 短句里明确要生成日报，例如「帮我生成日报」
    if len(t) <= 24 and re.search(r"生成\s*日报", t):
        return True
    return False

CATEGORY_HINTS = {
    "论文": "paper",
    "paper": "paper",
    "idea": "idea",
    "想法": "idea",
    "todo": "todo",
    "待办": "todo",
}


def detect_category(text: str) -> tuple[str, str]:
    """Extract an optional category tag from the beginning of memo content."""
    for keyword, cat in CATEGORY_HINTS.items():
        if text.lower().startswith(f"[{keyword}]"):
            return cat, text[len(keyword) + 2 :].strip()
        if text.lower().startswith(f"#{keyword}"):
            return cat, text[len(keyword) + 1 :].strip()
    return "general", text


def handle_memo_save(text: str, user_id: str) -> str:
    content = MEMO_SAVE_PATTERNS.sub("", text).strip()
    if not content:
        return "请在「记录」后面写上要记的内容。\n例如: 记录 [论文] Attention Is All You Need 值得精读"
    category, clean_content = detect_category(content)
    memo_id = store.add(clean_content, category=category, user_id=user_id)
    tag = f"[{category}]" if category != "general" else ""
    return f"已记录 #{memo_id} {tag}\n{clean_content[:100]}"


def handle_memo_list(text: str) -> str:
    cat_match = re.search(r"(paper|idea|todo|论文|想法|待办)", text, re.IGNORECASE)
    category = None
    if cat_match:
        category = CATEGORY_HINTS.get(cat_match.group(1).lower(), cat_match.group(1).lower())
    memos = store.list_recent(limit=15, category=category)
    header = f"最近笔记" + (f"（{category}）" if category else "") + f"（共 {store.count()} 条）"
    return f"{header}\n\n{store.format_memos(memos)}"


def handle_memo_search(text: str) -> str:
    keyword = MEMO_SEARCH_PATTERNS.sub("", text).strip()
    if not keyword:
        return "请输入搜索关键词。例如: 搜索笔记 attention"
    memos = store.search(keyword)
    return f"搜索「{keyword}」结果:\n\n{store.format_memos(memos)}"


FETCH_SCRIPT = ROOT / "fetch_feeds.py"
REPORT_SCRIPT = ROOT / "generate_report.py"
REPORT_HTML = ROOT / "data" / "daily_report.html"

_FETCH_PROGRESS = re.compile(r"^\[(\d+)/(\d+)\]\s*抓取")
_REPORT_PROGRESS = re.compile(r"^\s*\[(\d+)/(\d+)\]\s+")


class ChatProgress:
    """Send throttled progress updates to a Feishu chat."""

    def __init__(self, api_client: lark.Client, chat_id: str, *, min_interval: float = 2.0):
        self._api = api_client
        self._chat_id = chat_id
        self._min_interval = min_interval
        self._last_sent = 0.0

    def send(self, text: str, *, force: bool = False) -> None:
        text = text.strip()
        if not text:
            return
        now = time.monotonic()
        if not force and now - self._last_sent < self._min_interval:
            return
        send_reply(self._api, self._chat_id, text)
        self._last_sent = now


def _python_exe() -> str:
    venv_py = ROOT / ".venv" / "bin" / "python"
    return str(venv_py) if venv_py.exists() else sys.executable


def _run_script_streaming(
    script: Path,
    extra_args: list[str],
    on_line: Callable[[str], None],
    *,
    timeout: float = 600,
) -> tuple[int, list[str]]:
    """Run a script and invoke on_line for each stdout/stderr line (unbuffered)."""
    lines: list[str] = []
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    proc = subprocess.Popen(
        [_python_exe(), str(script), *extra_args],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
    )
    assert proc.stdout is not None
    deadline = time.monotonic() + timeout
    try:
        for line in proc.stdout:
            if time.monotonic() > deadline:
                proc.kill()
                raise subprocess.TimeoutExpired(cmd=script, timeout=timeout)
            line = line.rstrip("\n")
            lines.append(line)
            on_line(line)
        proc.wait(timeout=max(1, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        proc.kill()
        raise
    return proc.returncode, lines


def _digest_on_fetch_line(line: str, progress: ChatProgress) -> None:
    m = _FETCH_PROGRESS.match(line)
    if m:
        progress.send(f"📥 抓取进度 {m.group(1)}/{m.group(2)}")
        return
    if line.startswith("完成:"):
        progress.send(f"📥 {line}", force=True)
    elif "拉取全文" in line:
        progress.send(f"📥 {line.strip()}")


def _digest_on_report_line(line: str, progress: ChatProgress) -> None:
    m = _REPORT_PROGRESS.match(line)
    if m:
        progress.send(f"🤖 摘要进度 {m.group(1)}/{m.group(2)}")
        return
    if line.startswith("生成摘要"):
        progress.send(f"🤖 {line}", force=True)
    elif line.startswith("HTML 日报:"):
        progress.send(f"✅ {line}", force=True)


def run_digest_with_progress(
    api_client: lark.Client,
    chat_id: str,
    config: dict[str, Any],
    *,
    skip_intro: bool = False,
) -> None:
    """Run daily pipeline with live progress messages in Feishu."""
    bot_cfg = config.get("bot", {})
    fetch_timeout = float(bot_cfg.get("digest_fetch_timeout_seconds", 1800))
    report_timeout = float(bot_cfg.get("digest_report_timeout_seconds", 3600))

    progress = ChatProgress(api_client, chat_id)
    if not skip_intro:
        progress.send(
            "⏳ 开始生成日报\n"
            f"抓取限时 {int(fetch_timeout // 60)} 分钟，摘要限时 {int(report_timeout // 60)} 分钟；"
            "博主多或拉全文时会较慢，请留意进度。",
            force=True,
        )

    phase = "fetch"
    try:
        progress.send("📥 1/2 正在抓取博主更新…", force=True)
        fetch_code, fetch_lines = _run_script_streaming(
            FETCH_SCRIPT,
            [],
            lambda ln: _digest_on_fetch_line(ln, progress),
            timeout=fetch_timeout,
        )
        if fetch_code != 0:
            tail = "\n".join(fetch_lines[-5:])
            progress.send(f"⚠️ 抓取阶段有错误 (code {fetch_code})\n{tail}", force=True)

        phase = "report"
        progress.send("🤖 2/2 本地模型生成摘要与 HTML…", force=True)
        report_code, report_lines = _run_script_streaming(
            REPORT_SCRIPT,
            [],
            lambda ln: _digest_on_report_line(ln, progress),
            timeout=report_timeout,
        )
        if report_code != 0:
            tail = "\n".join(report_lines[-5:])
            progress.send(
                f"❌ 摘要/日报失败 (code {report_code})\n"
                f"{tail}\n\n请确认 LM Studio 已加载模型。",
                force=True,
            )
            return

        if REPORT_HTML.exists():
            if send_daily_report_card(api_client, chat_id):
                progress.send(
                    f"✅ 日报已生成，上方卡片为 HTML 报告内容摘要\n"
                    f"Mac 本地完整版:\n{REPORT_HTML}",
                    force=True,
                )
            else:
                progress.send(
                    f"✅ 日报已生成（卡片发送失败，请打开 HTML）\n{REPORT_HTML}",
                    force=True,
                )
        else:
            progress.send("⚠️ 流程结束但未找到 daily_report.html", force=True)

    except subprocess.TimeoutExpired as e:
        if phase == "fetch":
            progress.send(
                f"❌ 抓取超时（已等待 {int(fetch_timeout // 60)} 分钟，停在未完成处）。\n"
                "博主较多或「拉取全文」较慢；可在 config/feishu.toml 调大 "
                "digest_fetch_timeout_seconds，或减少 feeds.toml 中的源。",
                force=True,
            )
        else:
            progress.send(
                f"❌ 摘要生成超时（已等待 {int(report_timeout // 60)} 分钟）。\n"
                "请确认 LM Studio 已加载且未卡住，或调大 digest_report_timeout_seconds。",
                force=True,
            )
        print(f"[ERROR] digest timeout phase={phase} cmd={e.cmd}", flush=True)
    except Exception as e:
        progress.send(f"❌ 日报生成异常: {e}", force=True)


def process_message(text: str, user_id: str, config: dict[str, Any]) -> str:
    text = text.strip()
    if not text:
        return "收到空消息"

    if MEMO_SAVE_PATTERNS.match(text):
        return handle_memo_save(text, user_id)

    if MEMO_LIST_PATTERNS.match(text):
        return handle_memo_list(text)

    if MEMO_SEARCH_PATTERNS.match(text):
        return handle_memo_search(text)

    llm_cfg = config.get("llm", {})
    bot_cfg = config.get("bot", {})
    system_prompt = bot_cfg.get("system_prompt", "你是一个有帮助的助手，用中文简洁回复。")

    recent_memos = store.list_recent(limit=5)
    context = ""
    if recent_memos:
        memo_text = "\n".join(
            f"- [{m['category']}] {m['content'][:60]}" for m in recent_memos
        )
        context = f"\n\n用户最近的笔记（供参考）:\n{memo_text}"

    messages = [
        {"role": "system", "content": system_prompt + context},
        {"role": "user", "content": text},
    ]

    try:
        return call_lm_studio(
            messages,
            base_url=llm_cfg.get("base_url", "http://127.0.0.1:1234/v1"),
            model=llm_cfg.get("model", "minicpm5-1b-mlx"),
            temperature=float(llm_cfg.get("temperature", 0.7)),
            max_tokens=int(llm_cfg.get("max_tokens", 1024)),
            timeout=float(llm_cfg.get("timeout_seconds", 120)),
        )
    except httpx.ConnectError:
        return "无法连接 LM Studio，请确认已启动: lms server start"
    except Exception as e:
        return f"LM Studio 调用出错: {e}"


def send_reply(api_client: lark.Client, chat_id: str, text: str) -> bool:
    req = CreateMessageRequest.builder() \
        .receive_id_type("chat_id") \
        .request_body(
            CreateMessageRequestBody.builder()
            .receive_id(chat_id)
            .msg_type("text")
            .content(json.dumps({"text": text}))
            .build()
        ).build()
    resp = api_client.im.v1.message.create(req)
    if not resp.success():
        print(f"发送失败: {resp.code} {resp.msg}", file=sys.stderr, flush=True)
        return False
    return True


def send_interactive_card(api_client: lark.Client, chat_id: str, card: dict[str, Any]) -> bool:
    """Send a Feishu interactive (message card) message."""
    req = CreateMessageRequest.builder() \
        .receive_id_type("chat_id") \
        .request_body(
            CreateMessageRequestBody.builder()
            .receive_id(chat_id)
            .msg_type("interactive")
            .content(card_content_json(card))
            .build()
        ).build()
    resp = api_client.im.v1.message.create(req)
    if not resp.success():
        print(f"卡片发送失败: {resp.code} {resp.msg}", file=sys.stderr, flush=True)
        return False
    return True


def send_daily_report_card(api_client: lark.Client, chat_id: str) -> bool:
    """Parse daily_report.html and push as an interactive card."""
    if not REPORT_HTML.exists():
        return False
    try:
        report = parse_daily_report_html(REPORT_HTML)
        card = build_report_card(report, html_path=REPORT_HTML)
        return send_interactive_card(api_client, chat_id, card)
    except Exception as e:
        print(f"构建日报卡片失败: {e}", file=sys.stderr, flush=True)
        return False


def make_message_handler(config: dict[str, Any], api_client: lark.Client):
    def on_message(data: P2ImMessageReceiveV1) -> None:
        try:
            print(f"[DEBUG] 收到事件回调, data type: {type(data)}", flush=True)
            event = data.event
            if not event or not event.message:
                print(f"[DEBUG] 事件为空: event={event}", flush=True)
                return

            msg = event.message
            msg_type = msg.message_type
            print(f"[DEBUG] 消息类型: {msg_type}, chat_id: {msg.chat_id}, content: {msg.content}", flush=True)

            if msg_type != "text":
                chat_id = msg.chat_id
                if chat_id:
                    send_reply(api_client, chat_id, "暂时只支持文本消息哦")
                return

            content = json.loads(msg.content or "{}").get("text", "")
            chat_id = msg.chat_id
            sender = event.sender
            user_id = sender.sender_id.open_id if sender and sender.sender_id else ""

            content = re.sub(r"@_user_\d+\s*", "", content).strip()
            print(f"[DEBUG] 解析后: user={user_id}, text='{content}', chat_id={chat_id}", flush=True)

            digest = is_digest_request(content)
            if digest and chat_id:
                send_reply(
                    api_client,
                    chat_id,
                    "✅ 已收到「生成日报」，正在启动（约 2–5 分钟），请稍候…",
                )

            def _do_reply():
                try:
                    print(f"[DEBUG] 开始处理消息... digest={digest}", flush=True)
                    if digest:
                        if chat_id:
                            run_digest_with_progress(
                                api_client, chat_id, config, skip_intro=True
                            )
                        return
                    reply = process_message(content, user_id, config)
                    print(f"[DEBUG] LM Studio 回复: {reply[:100]}", flush=True)
                    if chat_id:
                        print(f"[DEBUG] 发送回复到 chat_id={chat_id}", flush=True)
                        send_reply(api_client, chat_id, reply)
                        print(f"[DEBUG] 回复发送完成", flush=True)
                except Exception as e:
                    print(f"[ERROR] 处理消息异常: {e}", flush=True)
                    import traceback
                    traceback.print_exc()
                    if chat_id:
                        send_reply(api_client, chat_id, f"处理失败: {e}")

            threading.Thread(target=_do_reply, daemon=True).start()
        except Exception as e:
            print(f"[ERROR] on_message 顶层异常: {e}", flush=True)
            import traceback
            traceback.print_exc()

    return on_message


def main() -> int:
    config = load_config()
    feishu_cfg = config.get("feishu", {})
    app_id = feishu_cfg.get("app_id", "")
    app_secret = feishu_cfg.get("app_secret", "")

    if not app_id or not app_secret:
        print("请在 config/feishu.toml 中配置 app_id 和 app_secret", file=sys.stderr)
        return 1

    api_client = lark.Client.builder() \
        .app_id(app_id) \
        .app_secret(app_secret) \
        .log_level(lark.LogLevel.INFO) \
        .build()

    handler = lark.EventDispatcherHandler.builder("", "") \
        .register_p2_im_message_receive_v1(make_message_handler(config, api_client)) \
        .build()

    ws_client = lark.ws.Client(
        app_id,
        app_secret,
        event_handler=handler,
        log_level=lark.LogLevel.DEBUG,
    )

    print("飞书 Bot 启动中... (Ctrl+C 退出)")
    print(f"LM Studio: {config.get('llm', {}).get('base_url', 'http://127.0.0.1:1234/v1')}")
    print(f"模型: {config.get('llm', {}).get('model', 'minicpm5-1b-mlx')}")
    print(f"笔记数据库: {store.db_path}")

    try:
        ws_client.start()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        store.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
