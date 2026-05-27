#!/usr/bin/env python3
"""Push daily digest to WeChat via chenhg5/cc-connect (active session required)."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import tomli

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config" / "feeds.toml"
REPORT_MD = ROOT / "data" / "daily_report.md"
REPORT_HTML = ROOT / "data" / "daily_report.html"
LATEST_JSON = ROOT / "data" / "latest.json"

MESSAGE_LIMIT = 3500


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        print(f"配置文件不存在: {CONFIG_PATH}", file=sys.stderr)
        sys.exit(1)
    with CONFIG_PATH.open("rb") as f:
        return tomli.load(f)


def load_summaries_from_md(md_text: str) -> dict[str, str]:
    summaries: dict[str, str] = {}
    current_key = ""
    for line in md_text.splitlines():
        if line.startswith("## ["):
            match = re.match(r"## \[([^\]]+)\] (.+)", line)
            if match:
                current_key = f"{match.group(1)}-{match.group(2)}"
        elif line.startswith("- 摘要: ") and current_key:
            summaries[current_key] = line.removeprefix("- 摘要: ").strip()
    return summaries


def build_push_message(payload: dict[str, Any], summaries: dict[str, str]) -> str:
    try:
        day = datetime.fromisoformat(payload.get("fetched_at", "")).strftime("%Y-%m-%d")
    except ValueError:
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    lines = [
        f"📅 每日博主动态日报 {day}",
        f"共 {payload.get('item_count', 0)} 条",
        "",
    ]
    for item in payload.get("items", []):
        platform = item.get("platform_label", "")
        author = item.get("author", "")
        title = item.get("title", "（无标题）")
        link = item.get("link", "")
        key = f"{platform}-{author}"
        summary = summaries.get(key) or item.get("summary") or ""

        tag = "🆕" if not item.get("is_fallback") else "📌最新"
        lines.append(f"{tag} [{platform}] {author}")
        lines.append(title)
        if link:
            lines.append(link)
        if summary:
            lines.append(summary)
        lines.append("")

    errors = payload.get("errors") or []
    if errors:
        lines.append("—— 抓取异常 ——")
        for err in errors:
            lines.append(f"• {err.get('source')}: {err.get('error')}")

    return "\n".join(lines).strip()[:MESSAGE_LIMIT]


def resolve_cc_connect_bin(settings: dict[str, Any]) -> str:
    custom = (settings.get("cc_connect_bin") or "").strip()
    if custom:
        return custom
    found = shutil.which("cc-connect")
    if not found:
        raise RuntimeError(
            "未找到 cc-connect。请安装: brew install cc-connect\n"
            "文档: https://github.com/chenhg5/cc-connect"
        )
    return found


def push_via_cc_connect(
    cc: dict[str, Any],
    *,
    message: str,
    dry_run: bool = False,
) -> None:
    project = (cc.get("project") or "daily-digest").strip()
    bin_path = resolve_cc_connect_bin(cc)
    data_dir = (cc.get("data_dir") or "").strip()

    cmd: list[str] = [bin_path, "send", "-p", project]
    if data_dir:
        cmd.extend(["--data-dir", data_dir])

    if cc.get("send_html", True) and REPORT_HTML.exists():
        cmd.extend(["--file", str(REPORT_HTML.resolve())])

    if dry_run:
        print(f"[dry-run] {' '.join(cmd)}")
        print(f"[dry-run] message ({len(message)} chars):\n{message[:600]}…")
        return

    # Long/special chars: stdin is safer than argv
    cmd.append("--stdin")
    proc = subprocess.run(
        cmd,
        input=message,
        text=True,
        capture_output=True,
    )
    if proc.returncode != 0:
        stderr = (proc.stderr or proc.stdout or "").strip()
        hint = ""
        if "session" in stderr.lower() or "active" in stderr.lower():
            hint = (
                "\n提示: cc-connect 需要活跃会话。请先运行 `cc-connect`，"
                "并在微信里给机器人发一条消息后重试。"
            )
        raise RuntimeError(f"cc-connect send 失败: {stderr}{hint}")


def push_digest(cc: dict[str, Any], *, dry_run: bool = False) -> None:
    if not cc.get("enabled", True):
        print("cc-connect 推送已关闭（settings.cc_connect.enabled = false）")
        return

    if not LATEST_JSON.exists():
        raise RuntimeError("请先运行 run_daily.py 生成日报")

    with LATEST_JSON.open(encoding="utf-8") as f:
        payload = json.load(f)

    md_text = REPORT_MD.read_text(encoding="utf-8") if REPORT_MD.exists() else ""
    summaries = load_summaries_from_md(md_text)
    message = build_push_message(payload, summaries)

    if not message:
        raise RuntimeError("日报内容为空，跳过推送")

    push_via_cc_connect(cc, message=message, dry_run=dry_run)
    if not dry_run:
        print(f"已通过 cc-connect 推送到项目「{cc.get('project', 'daily-digest')}」的活跃微信会话")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="通过 cc-connect 将日报推送到微信（需 cc-connect 守护进程运行中）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只打印将要发送的内容")
    args = parser.parse_args(argv)

    config = load_config()
    cc = config.get("settings", {}).get("cc_connect", {})

    try:
        push_digest(cc, dry_run=args.dry_run)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
