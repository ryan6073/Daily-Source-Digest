"""Fetch full text for feed items before LLM summarization."""

from __future__ import annotations

import re
from typing import Any

import httpx

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
MAC_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", text).strip()

ZH_INITIAL_STATE_RE = re.compile(
    r"window\.__INITIAL_STATE__\s*=\s*(\{.+?\})\s*</script>",
    re.DOTALL,
)


def _truncate(text: str, max_chars: int) -> str:
    text = text.strip()
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1] + "…"


def _zhihu_headers(settings: dict[str, Any], user_id: str = "") -> dict[str, str]:
    headers = {"User-Agent": BROWSER_UA}
    if user_id:
        headers["Referer"] = f"https://www.zhihu.com/people/{user_id}"
    cookie = settings.get("zhihu_cookie", "")
    if cookie:
        headers["Cookie"] = cookie
    return headers


def _fetch_zhihu_fulltext(
    client: httpx.Client,
    item: dict[str, Any],
    settings: dict[str, Any],
    max_chars: int,
) -> str:
    content_type = item.get("content_type")
    content_id = item.get("content_id")
    if not content_id:
        return _truncate(item.get("summary") or item.get("title") or "", max_chars)

    headers = _zhihu_headers(settings)
    if content_type == "answer":
        response = client.get(
            f"https://www.zhihu.com/api/v4/answers/{content_id}?include=content",
            headers=headers,
        )
        response.raise_for_status()
        text = strip_html(response.json().get("content") or "")
    elif content_type == "article":
        response = client.get(
            f"https://zhuanlan.zhihu.com/api/articles/{content_id}",
            headers=headers,
        )
        response.raise_for_status()
        text = strip_html(response.json().get("content") or "")
    else:
        text = item.get("summary") or ""

    if not text:
        text = item.get("summary") or item.get("title") or ""
    return _truncate(text, max_chars)


def _fetch_xiaohongshu_fulltext(
    client: httpx.Client,
    item: dict[str, Any],
    settings: dict[str, Any],
    max_chars: int,
) -> str:
    note_id = item.get("content_id") or ""
    token = item.get("xsec_token") or ""
    cookie = settings.get("xiaohongshu_cookie", "")
    parts: list[str] = []

    if note_id and cookie:
        headers = {
            "User-Agent": MAC_UA,
            "Referer": f"https://www.xiaohongshu.com/explore/{note_id}",
            "Cookie": cookie,
        }
        try:
            response = client.get(
                "https://edith.xiaohongshu.com/api/sns/web/v1/feed",
                params={"source_note_id": note_id},
                headers=headers,
            )
            if response.status_code == 200:
                payload = response.json()
                items = payload.get("data", {}).get("items") or []
                if items:
                    note = (items[0].get("note_card") or items[0].get("noteCard") or {})
                    desc = note.get("desc") or note.get("description") or ""
                    title = note.get("title") or note.get("display_title") or ""
                    if title:
                        parts.append(title)
                    if desc:
                        parts.append(strip_html(desc))
        except httpx.HTTPError:
            pass

        if not parts and note_id:
            try:
                link = f"https://www.xiaohongshu.com/explore/{note_id}"
                if token:
                    link += f"?xsec_token={token}&xsec_source=pc_user"
                page = client.get(link, headers=headers)
                if page.status_code == 200:
                    match = ZH_INITIAL_STATE_RE.search(page.text)
                    if match:
                        import json

                        state = json.loads(match.group(1).replace("undefined", "null"))
                        detail = (state.get("note") or {}).get("noteDetailMap") or {}
                        block = detail.get(note_id) or detail.get(str(note_id)) or {}
                        note = block.get("note") or block
                        desc = note.get("desc") or note.get("description") or ""
                        if desc:
                            parts.append(strip_html(desc))
            except httpx.HTTPError:
                pass

    if not parts:
        title = item.get("title") or ""
        summary = item.get("summary") or ""
        if title:
            parts.append(title)
        if summary:
            parts.append(summary)
        if not cookie:
            parts.append(
                "（提示：在 feeds.toml 配置 xiaohongshu_cookie 后可拉取笔记正文）"
            )

    return _truncate("\n\n".join(parts), max_chars)


def enrich_item_fulltext(
    client: httpx.Client,
    item: dict[str, Any],
    settings: dict[str, Any],
) -> None:
    max_chars = int(settings.get("fulltext_max_chars", 6000))
    platform = item.get("platform", "")

    if platform == "zhihu":
        item["full_text"] = _fetch_zhihu_fulltext(client, item, settings, max_chars)
    elif platform == "xiaohongshu":
        item["full_text"] = _fetch_xiaohongshu_fulltext(client, item, settings, max_chars)
    elif platform == "bilibili":
        text = strip_html(item.get("summary") or "")
        if not text:
            text = item.get("title") or ""
        item["full_text"] = _truncate(text, max_chars)
    else:
        text = strip_html(item.get("summary") or "") or item.get("title") or ""
        item["full_text"] = _truncate(text, max_chars)
