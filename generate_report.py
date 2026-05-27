#!/usr/bin/env python3
"""Generate HTML daily digest via local OpenAI-compatible API (e.g. LM Studio)."""

from __future__ import annotations

import html
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import tomli

from summarize import summarize_item

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config" / "feeds.toml"
LATEST_JSON = ROOT / "data" / "latest.json"
REPORT_HTML = ROOT / "data" / "daily_report.html"
REPORT_MD = ROOT / "data" / "daily_report.md"

PLATFORM_COLORS = {
    "小红书": "#ff2442",
    "知乎": "#0066ff",
    "B站": "#fb7299",
    "YouTube": "#ff0000",
}


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        print(f"配置文件不存在: {CONFIG_PATH}", file=sys.stderr)
        sys.exit(1)
    with CONFIG_PATH.open("rb") as f:
        return tomli.load(f)


def load_fetch_payload() -> dict[str, Any]:
    if not LATEST_JSON.exists():
        print(f"抓取结果不存在: {LATEST_JSON}，请先运行 fetch_feeds.py", file=sys.stderr)
        sys.exit(1)
    with LATEST_JSON.open(encoding="utf-8") as f:
        return json.load(f)


def extract_message_content(message: dict[str, Any]) -> str:
    content = message.get("content") or ""
    if content:
        return str(content).strip()
    reasoning = message.get("reasoning_content")
    if reasoning:
        return str(reasoning).strip()
    return ""


def call_llm(
    *,
    base_url: str,
    model: str,
    messages: list[dict[str, str]],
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
        response = client.post(url, json=body)
        response.raise_for_status()
        data = response.json()
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"LLM 返回无 choices: {data}")
    text = extract_message_content(choices[0].get("message") or {})
    if not text:
        raise RuntimeError("LLM 返回空内容")
    return text


def render_html_report(
    payload: dict[str, Any],
    summaries: dict[str, str],
) -> str:
    fetched = payload.get("fetched_at", "")
    try:
        day = datetime.fromisoformat(fetched).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except ValueError:
        day = fetched

    cards: list[str] = []
    for item in payload.get("items", []):
        item_id = str(item.get("id", ""))
        platform = html.escape(str(item.get("platform_label", "")))
        author = html.escape(str(item.get("author", "")))
        title = html.escape(str(item.get("title", "（无标题）")))
        link = html.escape(str(item.get("link", "")))
        summary = html.escape(summaries.get(item_id, ""))
        color = PLATFORM_COLORS.get(item.get("platform_label", ""), "#6366f1")
        fallback = item.get("is_fallback")
        badge = (
            '<span class="badge fallback">最新一篇（24h 内无更新）</span>'
            if fallback
            else '<span class="badge fresh">24h 内更新</span>'
        )
        link_html = (
            f'<a class="title-link" href="{link}" target="_blank" rel="noopener">{title}</a>'
            if link
            else f"<span>{title}</span>"
        )
        cards.append(
            f"""
        <article class="card" style="--accent:{color}">
          <header>
            <span class="platform">{platform}</span>
            {badge}
          </header>
          <h2 class="author">{author}</h2>
          <h3 class="title">{link_html}</h3>
          <p class="summary">{summary}</p>
          {"<p class='meta'><a href='" + link + "' target='_blank' rel='noopener'>查看原文 →</a></p>" if link else ""}
        </article>
        """
        )

    errors = payload.get("errors") or []
    error_block = ""
    if errors:
        lines = "".join(
            f"<li>{html.escape(e.get('source', ''))}: {html.escape(e.get('error', ''))}</li>"
            for e in errors
        )
        error_block = f'<section class="errors"><h2>抓取异常</h2><ul>{lines}</ul></section>'

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>每日博主动态日报 — {html.escape(day)}</title>
  <style>
    :root {{
      --bg: #0f1419;
      --card: #1a2332;
      --text: #e7ecf3;
      --muted: #8b9cb3;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: "PingFang SC", "Hiragino Sans GB", "Segoe UI", sans-serif;
      background: linear-gradient(160deg, #0f1419 0%, #1a1f35 100%);
      color: var(--text);
      line-height: 1.65;
      padding: 2rem 1rem 3rem;
    }}
    .wrap {{ max-width: 720px; margin: 0 auto; }}
    h1 {{
      font-size: 1.5rem;
      font-weight: 700;
      margin: 0 0 0.25rem;
    }}
    .sub {{ color: var(--muted); font-size: 0.9rem; margin-bottom: 2rem; }}
    .card {{
      background: var(--card);
      border-radius: 14px;
      padding: 1.25rem 1.35rem;
      margin-bottom: 1rem;
      border-left: 4px solid var(--accent);
      box-shadow: 0 8px 24px rgba(0,0,0,0.25);
    }}
    .card header {{
      display: flex;
      align-items: center;
      gap: 0.5rem;
      flex-wrap: wrap;
      margin-bottom: 0.5rem;
    }}
    .platform {{
      font-size: 0.75rem;
      font-weight: 600;
      letter-spacing: 0.06em;
      color: var(--accent);
    }}
    .badge {{
      font-size: 0.7rem;
      padding: 0.15rem 0.5rem;
      border-radius: 999px;
    }}
    .badge.fresh {{ background: rgba(34,197,94,0.2); color: #86efac; }}
    .badge.fallback {{ background: rgba(251,191,36,0.15); color: #fcd34d; }}
    .author {{ font-size: 0.95rem; color: var(--muted); margin: 0 0 0.35rem; font-weight: 500; }}
    .title {{ font-size: 1.1rem; margin: 0 0 0.75rem; line-height: 1.4; }}
    .title-link {{ color: var(--text); text-decoration: none; }}
    .title-link:hover {{ color: var(--accent); text-decoration: underline; }}
    .summary {{ margin: 0 0 0.75rem; color: #c5d0de; }}
    .meta a {{ color: var(--accent); font-size: 0.9rem; text-decoration: none; }}
    .meta a:hover {{ text-decoration: underline; }}
    .errors {{
      margin-top: 2rem;
      padding: 1rem;
      background: rgba(239,68,68,0.1);
      border-radius: 10px;
      border: 1px solid rgba(239,68,68,0.3);
    }}
    .errors h2 {{ font-size: 1rem; margin: 0 0 0.5rem; color: #fca5a5; }}
    .errors ul {{ margin: 0; padding-left: 1.2rem; color: #fecaca; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>📅 每日博主动态日报</h1>
    <p class="sub">生成于 {html.escape(day)} · 共 {len(payload.get("items", []))} 条</p>
    {"".join(cards) if cards else "<p>今日无抓取内容。</p>"}
    {error_block}
  </div>
</body>
</html>
"""


def render_markdown_fallback(
    payload: dict[str, Any],
    summaries: dict[str, str],
) -> str:
    lines = ["# 每日博主动态日报\n", f"共 {payload.get('item_count', 0)} 条\n"]
    for item in payload.get("items", []):
        item_id = str(item.get("id", ""))
        lines.append(f"## [{item.get('platform_label')}] {item.get('author')}")
        if item.get("is_fallback"):
            lines.append("- _（24h 内无更新，展示最新一篇）_")
        lines.append(f"- **{item.get('title')}**")
        if item.get("link"):
            lines.append(f"- 链接: {item['link']}")
        lines.append(f"- 摘要: {summaries.get(item_id, '')}\n")
    return "\n".join(lines)


def main() -> int:
    config = load_config()
    settings = config.get("settings", {})
    llm = settings.get("llm", {})

    payload = load_fetch_payload()
    items = payload.get("items") or []
    if not items:
        print("无抓取内容，跳过日报生成。", file=sys.stderr)
        return 0

    model = llm.get("model", "minicpm5-1b-mlx")
    summaries: dict[str, str] = {}
    print(f"生成摘要（模型 {model}，短文自动用抽取式）…")
    try:
        for i, item in enumerate(items, 1):
            title = (item.get("title") or "")[:36]
            print(f"  [{i}/{len(items)}] {title} …")
            item_id = str(item.get("id", ""))
            summaries[item_id] = summarize_item(
                item,
                settings,
                llm,
                call_llm=call_llm,
            )
    except httpx.ConnectError:
        print(
            "无法连接本地 LLM。请执行: lms server start && lms load minicpm5-1b-mlx --gpu max -y",
            file=sys.stderr,
        )
        return 1

    html_doc = render_html_report(payload, summaries)
    md_doc = render_markdown_fallback(payload, summaries)

    REPORT_HTML.parent.mkdir(parents=True, exist_ok=True)
    REPORT_HTML.write_text(html_doc, encoding="utf-8")
    REPORT_MD.write_text(md_doc, encoding="utf-8")

    print(f"HTML 日报: {REPORT_HTML}")
    print(f"Markdown 备份: {REPORT_MD}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
