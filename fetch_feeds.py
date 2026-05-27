#!/usr/bin/env python3
"""Fetch recent creator updates from YouTube / Bilibili / Zhihu / Xiaohongshu."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import feedparser
import httpx
import tomli

from content_enrich import enrich_item_fulltext

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config" / "feeds.toml"
DATA_DIR = ROOT / "data"
STATE_PATH = DATA_DIR / "state.json"

PLATFORM_LABELS = {
    "xiaohongshu": "小红书",
    "zhihu": "知乎",
    "bilibili": "B站",
    "youtube": "YouTube",
    "custom": "自定义",
}

CHINA_PLATFORMS = frozenset({"bilibili", "zhihu", "xiaohongshu"})


def http_get(
    client: httpx.Client,
    url: str,
    *,
    proxy: str | None = None,
    **kwargs: Any,
) -> httpx.Response:
    if proxy:
        return client.get(url, proxy=proxy, **kwargs)
    return client.get(url, **kwargs)


BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

MAC_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

XHS_INITIAL_STATE_RE = re.compile(
    r"window\.__INITIAL_STATE__\s*=\s*(\{.+?\})\s*</script>",
    re.DOTALL,
)


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        print(f"配置文件不存在: {CONFIG_PATH}", file=sys.stderr)
        sys.exit(1)
    with CONFIG_PATH.open("rb") as f:
        return tomli.load(f)


def parse_entry_time(entry: dict[str, Any]) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key)
        if parsed:
            try:
                return datetime(*parsed[:6], tzinfo=timezone.utc)
            except (TypeError, ValueError):
                pass

    for key in ("published", "updated", "published_at"):
        raw = entry.get(key)
        if not raw:
            continue
        if isinstance(raw, datetime):
            dt = raw
        else:
            try:
                dt = parsedate_to_datetime(str(raw))
            except (TypeError, ValueError):
                try:
                    dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                except ValueError:
                    continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    return None


def strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", text).strip()


def load_state() -> dict[str, Any]:
    if not STATE_PATH.exists():
        return {"seen_ids": []}
    with STATE_PATH.open(encoding="utf-8") as f:
        return json.load(f)


def save_state(state: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    seen = state.get("seen_ids", [])
    state["seen_ids"] = seen[-5000:]
    with STATE_PATH.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def make_item(
    *,
    source: dict[str, Any],
    item_id: str,
    title: str,
    link: str,
    summary: str,
    published_at: datetime | None,
    feed_url: str,
) -> dict[str, Any]:
    platform = source.get("platform", "custom").lower()
    return {
        "id": item_id,
        "title": title.strip(),
        "link": link,
        "summary": strip_html(summary),
        "published_at": published_at.isoformat() if published_at else None,
        "author": source.get("name", ""),
        "platform": platform,
        "platform_label": PLATFORM_LABELS.get(platform, platform),
        "feed_url": feed_url,
    }


def resolve_youtube_channel_id(
    client: httpx.Client,
    handle: str,
    *,
    proxy: str | None = None,
) -> str:
    handle = handle.lstrip("@")
    if handle.startswith("UC") and len(handle) >= 24:
        return handle

    response = http_get(client, f"https://www.youtube.com/@{handle}", proxy=proxy)
    response.raise_for_status()
    match = re.search(r'"browseId":"(UC[^"]+)"', response.text)
    if not match:
        raise RuntimeError(f"无法解析 YouTube 频道 ID: @{handle}")
    return match.group(1)


def fetch_youtube(
    client: httpx.Client,
    source: dict[str, Any],
    settings: dict[str, Any],
    *,
    proxy: str | None = None,
) -> list[dict[str, Any]]:
    channel_id = source.get("channel_id")
    if not channel_id:
        handle = source.get("user_id") or source.get("handle")
        if not handle:
            raise RuntimeError("YouTube 源需配置 channel_id 或 user_id")
        channel_id = resolve_youtube_channel_id(client, str(handle), proxy=proxy)

    feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    response = http_get(client, feed_url, proxy=proxy)
    response.raise_for_status()
    parsed = feedparser.parse(response.content)

    items: list[dict[str, Any]] = []
    for entry in parsed.entries:
        items.append(
            make_item(
                source=source,
                item_id=entry.get("id") or entry.get("link") or entry.get("title", ""),
                title=entry.get("title", ""),
                link=entry.get("link", ""),
                summary=entry.get("summary") or entry.get("description") or "",
                published_at=parse_entry_time(entry),
                feed_url=feed_url,
            )
        )
    return items


def _parse_bilibili_response(
    payload: dict[str, Any],
    source: dict[str, Any],
    feed_url: str,
) -> list[dict[str, Any]]:
    code = payload.get("code")
    if code != 0:
        if code == -799:
            raise RuntimeError(f"B站 API 限流 {code}: {payload.get('message', '')}")
        raise RuntimeError(f"B站 API 错误 {code}: {payload.get('message', '')}")

    videos = payload.get("data", {}).get("list", {}).get("vlist", [])
    items: list[dict[str, Any]] = []
    for video in videos:
        bvid = video.get("bvid", "")
        link = f"https://www.bilibili.com/video/{bvid}" if bvid else ""
        created = video.get("created")
        published_at = (
            datetime.fromtimestamp(created, tz=timezone.utc) if created else None
        )
        items.append(
            make_item(
                source=source,
                item_id=bvid or link or video.get("title", ""),
                title=video.get("title", ""),
                link=link,
                summary=video.get("description") or "",
                published_at=published_at,
                feed_url=feed_url,
            )
        )
    return items


def _bilibili_retryable(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in {412, 429, 503}
    message = str(exc)
    return "-799" in message or "限流" in message or "412" in message


def fetch_bilibili(
    client: httpx.Client,
    source: dict[str, Any],
    settings: dict[str, Any],
    *,
    proxy: str | None = None,
) -> list[dict[str, Any]]:
    uid = source.get("user_id")
    if not uid:
        raise RuntimeError("B站源需配置 user_id")

    cookie = settings.get("bilibili_cookie", "")
    feed_url = f"https://api.bilibili.com/x/space/arc/search?mid={uid}&ps=30&pn=1&order=pubdate"
    headers = {
        "User-Agent": BROWSER_UA,
        "Referer": f"https://space.bilibili.com/{uid}/video",
    }
    if cookie:
        headers["Cookie"] = cookie

    max_retries = int(settings.get("bilibili_retry_max", 3))
    base_wait = float(settings.get("bilibili_retry_base_seconds", 15))
    last_error: Exception | None = None

    for attempt in range(max_retries + 1):
        try:
            response = http_get(client, feed_url, proxy=proxy, headers=headers)
            if response.status_code in {412, 429, 503}:
                raise httpx.HTTPStatusError(
                    f"B站 HTTP {response.status_code}",
                    request=response.request,
                    response=response,
                )
            response.raise_for_status()
            return _parse_bilibili_response(response.json(), source, feed_url)
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt >= max_retries or not _bilibili_retryable(exc):
                break
            wait = base_wait * (2**attempt)
            print(f"  B站限流/失败，{wait:.0f}s 后重试 ({attempt + 1}/{max_retries}) …")
            time.sleep(wait)

    assert last_error is not None
    raise last_error


def _zhihu_headers(
    settings: dict[str, Any],
    user_id: str,
) -> dict[str, str]:
    headers = {
        "User-Agent": BROWSER_UA,
        "Referer": f"https://www.zhihu.com/people/{user_id}",
    }
    cookie = settings.get("zhihu_cookie", "")
    if cookie:
        headers["Cookie"] = cookie
    return headers


def _zhihu_answer_link(answer: dict[str, Any]) -> str:
    question = answer.get("question") or {}
    qid = question.get("id")
    aid = answer.get("id")
    if qid and aid:
        return f"https://www.zhihu.com/question/{qid}/answer/{aid}"
    return ""


def _zhihu_fetch_list(
    client: httpx.Client,
    user_id: str,
    kind: str,
    settings: dict[str, Any],
    *,
    proxy: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    url = f"https://www.zhihu.com/api/v4/members/{user_id}/{kind}?offset=0&limit={limit}"
    response = http_get(client, url, proxy=proxy, headers=_zhihu_headers(settings, user_id))
    response.raise_for_status()
    return response.json().get("data") or []


def fetch_zhihu(
    client: httpx.Client,
    source: dict[str, Any],
    settings: dict[str, Any],
    *,
    proxy: str | None = None,
) -> list[dict[str, Any]]:
    user_id = source.get("user_id")
    if not user_id:
        raise RuntimeError("知乎源需配置 user_id")

    cookie = settings.get("zhihu_cookie", "")
    feed_url = f"https://www.zhihu.com/people/{user_id}"
    if not cookie:
        raise RuntimeError(
            "知乎需要登录 Cookie。请在 config/feeds.toml 的 settings 中配置 zhihu_cookie"
        )

    items: list[dict[str, Any]] = []

    for answer in _zhihu_fetch_list(client, user_id, "answers", settings, proxy=proxy):
        question = answer.get("question") or {}
        title = question.get("title") or "回答"
        link = _zhihu_answer_link(answer)
        excerpt = strip_html(answer.get("excerpt") or "")
        created = answer.get("created_time") or answer.get("updated_time")
        published_at = (
            datetime.fromtimestamp(created, tz=timezone.utc) if created else None
        )
        item = make_item(
            source=source,
            item_id=f"answer-{answer.get('id')}",
            title=title,
            link=link,
            summary=excerpt,
            published_at=published_at,
            feed_url=feed_url,
        )
        item["content_type"] = "answer"
        item["content_id"] = str(answer.get("id") or "")
        items.append(item)

    for article in _zhihu_fetch_list(client, user_id, "articles", settings, proxy=proxy):
        title = article.get("title") or "文章"
        link = article.get("url") or f"https://zhuanlan.zhihu.com/p/{article.get('id')}"
        excerpt = strip_html(article.get("excerpt") or "")
        created = article.get("created") or article.get("updated")
        published_at = (
            datetime.fromtimestamp(created, tz=timezone.utc) if created else None
        )
        item = make_item(
            source=source,
            item_id=f"article-{article.get('id')}",
            title=title,
            link=link,
            summary=excerpt,
            published_at=published_at,
            feed_url=feed_url,
        )
        item["content_type"] = "article"
        item["content_id"] = str(article.get("id") or "")
        items.append(item)

    if not items:
        raise RuntimeError("知乎未返回回答或文章，请检查 user_id 或更新 zhihu_cookie")

    items.sort(
        key=lambda x: item_published_at(x) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    return items


def _parse_xiaohongshu_initial_state(html: str) -> dict[str, Any]:
    match = XHS_INITIAL_STATE_RE.search(html)
    if not match:
        raise RuntimeError("小红书页面未包含 __INITIAL_STATE__，可能被风控或需登录 Cookie")
    return json.loads(match.group(1).replace("undefined", "null"))


def _flatten_xiaohongshu_notes(notes_raw: Any) -> list[dict[str, Any]]:
    flat: list[dict[str, Any]] = []
    if not isinstance(notes_raw, list):
        return flat
    for chunk in notes_raw:
        if isinstance(chunk, list):
            flat.extend(item for item in chunk if isinstance(item, dict))
        elif isinstance(chunk, dict):
            flat.append(chunk)
    return flat


def _xiaohongshu_note_link(
    user_id: str,
    note_id: str,
    xsec_token: str,
) -> str:
    if note_id:
        link = f"https://www.xiaohongshu.com/explore/{note_id}"
        if xsec_token:
            link += f"?xsec_token={xsec_token}&xsec_source=pc_user"
        return link
    return f"https://www.xiaohongshu.com/user/profile/{user_id}"


def fetch_xiaohongshu(
    client: httpx.Client,
    source: dict[str, Any],
    settings: dict[str, Any],
    *,
    proxy: str | None = None,
) -> list[dict[str, Any]]:
    user_id = source.get("user_id")
    if not user_id:
        raise RuntimeError("小红书源需配置 user_id（主页 URL 中 profile/ 后的 ID）")

    profile_url = f"https://www.xiaohongshu.com/user/profile/{user_id}"
    cookie = settings.get("xiaohongshu_cookie", "")
    headers = {
        "User-Agent": MAC_UA,
        "Referer": "https://www.xiaohongshu.com/",
    }
    if cookie:
        headers["Cookie"] = cookie

    response = http_get(client, profile_url, proxy=proxy, headers=headers)
    response.raise_for_status()

    state = _parse_xiaohongshu_initial_state(response.text)
    user_block = state.get("user") or {}
    notes_raw = user_block.get("notes")
    entries = _flatten_xiaohongshu_notes(notes_raw)
    if not entries:
        raise RuntimeError(
            "小红书未解析到笔记列表。"
            "可在 settings 中配置 xiaohongshu_cookie（浏览器登录后复制）后重试"
        )

    items: list[dict[str, Any]] = []
    for entry in entries:
        note_card = entry.get("noteCard") or {}
        title = (note_card.get("displayTitle") or "").strip()
        if not title:
            continue

        note_id = (note_card.get("noteId") or entry.get("id") or "").strip()
        xsec_token = (entry.get("xsecToken") or note_card.get("xsecToken") or "").strip()
        interact = note_card.get("interactInfo") or {}
        liked = interact.get("likedCount")
        note_type = note_card.get("type") or "note"
        summary_parts = [f"类型: {note_type}"]
        if liked:
            summary_parts.append(f"点赞 {liked}")

        if not note_id:
            digest = hashlib.sha256(f"{user_id}:{title}".encode()).hexdigest()[:16]
            item_id = f"xhs-{digest}"
        else:
            item_id = note_id

        item = make_item(
            source=source,
            item_id=item_id,
            title=title,
            link=_xiaohongshu_note_link(user_id, note_id, xsec_token),
            summary="，".join(summary_parts),
            published_at=None,
            feed_url=profile_url,
        )
        item["content_type"] = "note"
        item["content_id"] = note_id
        item["xsec_token"] = xsec_token
        items.append(item)
    return items


def fetch_rss(
    client: httpx.Client,
    source: dict[str, Any],
    feed_url: str,
    *,
    proxy: str | None = None,
) -> list[dict[str, Any]]:
    response = http_get(client, feed_url, proxy=proxy)
    response.raise_for_status()
    parsed = feedparser.parse(response.content)
    if parsed.bozo and not parsed.entries:
        raise RuntimeError(getattr(parsed, "bozo_exception", "RSS 解析失败"))

    items: list[dict[str, Any]] = []
    for entry in parsed.entries:
        items.append(
            make_item(
                source=source,
                item_id=entry.get("id") or entry.get("link") or entry.get("title", ""),
                title=entry.get("title", ""),
                link=entry.get("link", ""),
                summary=entry.get("summary") or entry.get("description") or "",
                published_at=parse_entry_time(entry),
                feed_url=feed_url,
            )
        )
    return items


def fetch_source(
    client: httpx.Client,
    source: dict[str, Any],
    settings: dict[str, Any],
    *,
    proxy: str | None = None,
) -> list[dict[str, Any]]:
    platform = source.get("platform", "").lower()
    if platform == "youtube":
        return fetch_youtube(client, source, settings, proxy=proxy)
    if platform == "bilibili":
        return fetch_bilibili(client, source, settings, proxy=proxy)
    if platform == "zhihu":
        return fetch_zhihu(client, source, settings, proxy=proxy)
    if platform == "xiaohongshu":
        try:
            return fetch_xiaohongshu(client, source, settings, proxy=proxy)
        except Exception as exc:  # noqa: BLE001
            base = settings.get("rsshub_base")
            user_id = source.get("user_id")
            if not base or not user_id:
                raise
            print(f"  小红书直连失败 ({exc})，尝试 RSSHub …")
            return fetch_rss(
                client,
                source,
                f"{str(base).rstrip('/')}/xiaohongshu/user/{user_id}",
                proxy=proxy,
            )
    if platform == "custom":
        feed_url = source.get("feed_url")
        if not feed_url:
            raise RuntimeError("custom 平台需配置 feed_url")
        return fetch_rss(client, source, feed_url, proxy=proxy)

    base = settings.get("rsshub_base", "https://rsshub.app").rstrip("/")
    user_id = source.get("user_id")
    templates = {
        "zhihu": f"/zhihu/people/activities/{user_id}",
        "bilibili": f"/bilibili/user/video/{user_id}",
    }
    path = templates.get(platform)
    if not path or not user_id:
        raise RuntimeError(f"不支持的平台: {platform}")
    return fetch_rss(client, source, f"{base}{path}", proxy=proxy)


def item_published_at(item: dict[str, Any]) -> datetime | None:
    published_raw = item.get("published_at")
    if not published_raw:
        return None
    try:
        dt = datetime.fromisoformat(str(published_raw))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def select_source_items(
    raw_items: list[dict[str, Any]],
    cutoff: datetime,
    *,
    fallback_to_latest: bool,
) -> list[dict[str, Any]]:
    """Prefer updates within the time window; otherwise return the latest item."""
    if not raw_items:
        return []

    sorted_items = sorted(
        raw_items,
        key=lambda x: item_published_at(x) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )

    # 平台未提供发布时间（如小红书 SSR）时，只取最新一条，避免整页笔记全部入选
    if sorted_items and all(item_published_at(x) is None for x in sorted_items):
        if not fallback_to_latest:
            return []
        latest = dict(sorted_items[0])
        latest["is_fallback"] = True
        return [latest]

    in_window: list[dict[str, Any]] = []
    for item in sorted_items:
        published_at = item_published_at(item)
        if published_at is not None and published_at >= cutoff:
            in_window.append(item)

    if in_window:
        for item in in_window:
            item["is_fallback"] = False
        return in_window

    if not fallback_to_latest:
        return []

    latest = dict(sorted_items[0])
    latest["is_fallback"] = True
    return [latest]


def platform_delay_seconds(platform: str, settings: dict[str, Any]) -> float:
    if platform == "bilibili":
        return float(settings.get("bilibili_delay_seconds", 10))
    return float(settings.get("request_delay_seconds", 3))


def request_proxy(platform: str, settings: dict[str, Any]) -> str | None:
    proxy = settings.get("china_proxy")
    if proxy and platform in CHINA_PLATFORMS:
        return str(proxy)
    return None


def parse_platform_filter(raw: str | None) -> set[str] | None:
    if not raw:
        return None
    platforms = {p.strip().lower() for p in raw.split(",") if p.strip()}
    return platforms or None


def filter_sources(
    sources: list[dict[str, Any]],
    platforms: set[str] | None,
) -> list[dict[str, Any]]:
    if not platforms:
        return sources
    return [s for s in sources if s.get("platform", "").lower() in platforms]


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="抓取博主更新")
    parser.add_argument(
        "--platform",
        "-p",
        metavar="NAME",
        help="仅抓取指定平台，逗号分隔，如: zhihu,xiaohongshu",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    platform_filter = parse_platform_filter(args.platform)

    config = load_config()
    settings = config.get("settings", {})
    hours = int(settings.get("hours", 24))
    timeout = float(settings.get("timeout_seconds", 30))
    fallback_to_latest = bool(settings.get("fallback_to_latest", True))
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

    sources = [s for s in config.get("sources", []) if s.get("enabled", True)]
    sources = filter_sources(sources, platform_filter)
    if platform_filter:
        labels = ", ".join(sorted(platform_filter))
        print(f"平台筛选: {labels}（共 {len(sources)} 个源）")
    if not sources:
        print("未配置任何博主。请编辑 config/feeds.toml 添加 [[sources]] 条目。")
        return 0

    state = load_state()
    seen_ids: set[str] = set(state.get("seen_ids", []))
    new_seen: list[str] = []
    all_items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    fallback_count = 0

    headers = {"User-Agent": BROWSER_UA}

    with httpx.Client(timeout=timeout, headers=headers, follow_redirects=True) as client:
        for i, source in enumerate(sources):
            name = source.get("name", "未命名")
            platform = source.get("platform", "").lower()
            print(f"[{i + 1}/{len(sources)}] 抓取 {name} …")
            try:
                proxy = request_proxy(platform, settings)
                raw_items = fetch_source(client, source, settings, proxy=proxy)
                selected = select_source_items(
                    raw_items,
                    cutoff,
                    fallback_to_latest=fallback_to_latest,
                )
                for item in selected:
                    try:
                        print(f"  拉取全文: {item.get('title', '')[:40]} …")
                        enrich_item_fulltext(client, item, settings)
                    except Exception as exc:  # noqa: BLE001
                        item["full_text"] = item.get("summary") or item.get("title") or ""
                        item["fulltext_error"] = str(exc)
                    item_id = item.get("id")
                    if item_id and item_id not in seen_ids:
                        new_seen.append(item_id)
                    if item.get("is_fallback"):
                        fallback_count += 1
                    all_items.append(item)
            except Exception as exc:  # noqa: BLE001
                errors.append({"source": name, "error": str(exc)})

            if i < len(sources) - 1:
                delay = platform_delay_seconds(platform, settings)
                if delay > 0:
                    time.sleep(delay)

    all_items.sort(key=lambda x: x.get("published_at") or "", reverse=True)
    now = datetime.now(timezone.utc)
    payload = {
        "fetched_at": now.isoformat(),
        "window_hours": hours,
        "fallback_to_latest": fallback_to_latest,
        "platforms": sorted(platform_filter) if platform_filter else None,
        "item_count": len(all_items),
        "fallback_count": fallback_count,
        "items": all_items,
        "errors": errors,
    }

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y-%m-%d_%H%M%S")
    dated_path = DATA_DIR / f"{stamp}.json"
    latest_path = DATA_DIR / "latest.json"
    latest_md_path = DATA_DIR / "latest.md"

    with dated_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    with latest_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    md_lines = [
        f"# 博主动态抓取 {now.strftime('%Y-%m-%d %H:%M UTC')}",
        f"共 {len(all_items)} 条（24h 内更新 + 无更新时回退最新一条）\n",
    ]
    for item in all_items:
        label = item.get("platform_label", "")
        author = item.get("author", "")
        title = item.get("title", "（无标题）")
        link = item.get("link", "")
        summary = item.get("summary", "")
        md_lines.append(f"## [{label}] {author}")
        if item.get("is_fallback"):
            md_lines.append("- _（24h 内无更新，展示最新一条）_")
        md_lines.append(f"- **{title}**")
        if link:
            md_lines.append(f"- 链接: {link}")
        if summary:
            md_lines.append(f"- 摘要: {summary[:300]}{'…' if len(summary) > 300 else ''}")
        full_text = item.get("full_text") or ""
        if full_text:
            preview = full_text[:200] + ("…" if len(full_text) > 200 else "")
            md_lines.append(f"- 全文预览: {preview}")
        md_lines.append("")

    if errors:
        md_lines.append("## 抓取错误")
        for err in errors:
            md_lines.append(f"- {err.get('source')}: {err.get('error')}")

    latest_md_path.write_text("\n".join(md_lines), encoding="utf-8")

    if new_seen:
        state["seen_ids"] = list(seen_ids | set(new_seen))
        save_state(state)

    print(f"完成: {len(all_items)} 条（其中 {fallback_count} 条为回退最新）, {len(errors)} 个错误")
    print(f"输出: {latest_path}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
