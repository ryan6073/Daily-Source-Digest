"""Build Feishu interactive cards from daily_report.html."""

from __future__ import annotations

import json
import re
from html import unescape
from pathlib import Path
from typing import Any

# Feishu card markdown / JSON size guardrails
MAX_SUMMARY_CHARS = 400
MAX_ITEMS = 20
MAX_CARD_CHARS = 24_000

_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(fragment: str) -> str:
    return unescape(_TAG_RE.sub("", fragment)).strip()


def parse_daily_report_html(path: Path) -> dict[str, Any]:
    """Extract structured items from generated daily_report.html."""
    raw = path.read_text(encoding="utf-8")
    sub_m = re.search(r'<p class="sub">(.*?)</p>', raw, re.DOTALL)
    subtitle = _strip_html(sub_m.group(1)) if sub_m else ""

    articles: list[dict[str, str]] = []
    for block in re.finditer(r'<article class="card"[^>]*>(.*?)</article>', raw, re.DOTALL):
        html = block.group(1)
        platform_m = re.search(r'<span class="platform">(.*?)</span>', html, re.DOTALL)
        badge_m = re.search(r'<span class="badge[^"]*">(.*?)</span>', html, re.DOTALL)
        author_m = re.search(r'<h2 class="author">(.*?)</h2>', html, re.DOTALL)
        title_m = re.search(
            r'<h3 class="title"><a[^>]*href="([^"]*)"[^>]*>(.*?)</a>',
            html,
            re.DOTALL,
        )
        summary_m = re.search(r'<p class="summary">(.*?)</p>', html, re.DOTALL)
        if not title_m:
            continue
        summary = _strip_html(summary_m.group(1)) if summary_m else ""
        if len(summary) > MAX_SUMMARY_CHARS:
            summary = summary[: MAX_SUMMARY_CHARS - 1] + "…"
        articles.append(
            {
                "platform": _strip_html(platform_m.group(1)) if platform_m else "",
                "badge": _strip_html(badge_m.group(1)) if badge_m else "",
                "author": _strip_html(author_m.group(1)) if author_m else "",
                "title": _strip_html(title_m.group(2)),
                "link": unescape(title_m.group(1)).strip(),
                "summary": summary,
            }
        )
        if len(articles) >= MAX_ITEMS:
            break

    return {"subtitle": subtitle, "articles": articles}


def _article_markdown(art: dict[str, str]) -> str:
    badge = f" · {art['badge']}" if art.get("badge") else ""
    lines = [
        f"**{art.get('platform', '')}**{badge}",
        f"*{art.get('author', '')}*",
        f"**[{art.get('title', '')}]({art.get('link', '')})**",
    ]
    if art.get("summary"):
        lines.append(art["summary"])
    return "\n".join(lines)


def build_report_card(
    report: dict[str, Any],
    *,
    html_path: Path | None = None,
) -> dict[str, Any]:
    """Feishu message card JSON (mirrors HTML report sections in markdown)."""
    elements: list[dict[str, Any]] = []
    if report.get("subtitle"):
        elements.append({"tag": "markdown", "content": report["subtitle"]})

    articles: list[dict[str, str]] = report.get("articles") or []
    if not articles:
        elements.append({"tag": "markdown", "content": "今日无抓取内容。"})
    else:
        for i, art in enumerate(articles):
            if i > 0:
                elements.append({"tag": "hr"})
            elements.append({"tag": "markdown", "content": _article_markdown(art)})
            link = art.get("link")
            if link:
                elements.append(
                    {
                        "tag": "action",
                        "actions": [
                            {
                                "tag": "button",
                                "text": {"tag": "plain_text", "content": "查看原文"},
                                "type": "primary",
                                "url": link,
                            }
                        ],
                    }
                )

    note = "卡片内容与本地 HTML 日报一致；完整排版请在 Mac 用浏览器打开 HTML 文件。"
    if html_path:
        note += f"\n路径: {html_path}"
    elements.append(
        {
            "tag": "note",
            "elements": [{"tag": "plain_text", "content": note}],
        }
    )

    card: dict[str, Any] = {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "blue",
            "title": {"tag": "plain_text", "content": "📅 每日博主动态日报"},
        },
        "elements": elements,
    }
    if len(json.dumps(card, ensure_ascii=False)) > MAX_CARD_CHARS:
        return build_report_card_compact(report, html_path=html_path)
    return card


def build_report_card_compact(
    report: dict[str, Any],
    *,
    html_path: Path | None = None,
) -> dict[str, Any]:
    """Smaller card when report is too large for Feishu limits."""
    lines = [report.get("subtitle") or "", ""]
    for art in (report.get("articles") or [])[:10]:
        lines.append(f"• [{art.get('platform')}] {art.get('title', '')[:40]}")
        if art.get("link"):
            lines.append(f"  {art['link']}")
    if len((report.get("articles") or [])) > 10:
        lines.append(f"\n… 另有 {len(report['articles']) - 10} 条，请打开 HTML 查看")
    if html_path:
        lines.append(f"\n{html_path}")
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "blue",
            "title": {"tag": "plain_text", "content": "📅 每日博主动态日报"},
        },
        "elements": [{"tag": "markdown", "content": "\n".join(lines)}],
    }


def card_content_json(card: dict[str, Any]) -> str:
    return json.dumps(card, ensure_ascii=False)
