"""Hybrid summarization: extractive fallback + optional local LLM."""

from __future__ import annotations

import re
from typing import Any

import httpx

META_PATTERNS = re.compile(
    r"用户要求|用户输入|用户提供的|规则是|首先，|回顾用户|我需要|"
    r"确保用中文|可能的回答|中文版本|输出要|不要标题|"
    r"抓取数据|xiaohongshu_cookie|24小时内无新发布|"
    r"摘要应该|标题是|内容里提到|但只选|涵盖这些"
)

SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?；;])\s*")


def extractive_summary(text: str, *, max_chars: int = 320, max_sentences: int = 3) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return ""
    parts = [p.strip() for p in SENTENCE_SPLIT.split(text) if p.strip()]
    if not parts:
        return _truncate(text, max_chars)
    picked: list[str] = []
    total = 0
    for sentence in parts:
        if len(picked) >= max_sentences:
            break
        if total + len(sentence) > max_chars and picked:
            break
        picked.append(sentence)
        total += len(sentence)
    summary = "".join(picked)
    return _truncate(summary, max_chars)


def _truncate(text: str, max_chars: int) -> str:
    text = text.strip()
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1] + "…"


def clean_article_body(text: str) -> str:
    """Drop Zhihu column '往期回顾' link blocks before the main article."""
    for marker in ("一、", "## ", "1、", "1."):
        idx = text.find(marker)
        if idx > 60:
            return text[idx:].strip()
    if text.startswith("往期回顾"):
        stripped = re.sub(r"^往期回顾\s*", "", text)
        if len(stripped) > 200:
            return stripped
    return text.strip()


def effective_body(item: dict[str, Any]) -> str:
    title = (item.get("title") or "").strip()
    full_text = (item.get("full_text") or "").strip()
    summary = (item.get("summary") or "").strip()

    body = full_text
    if summary and len(summary) > len(body):
        body = summary
    if not body or body == title:
        return title
    if item.get("content_type") == "article":
        body = clean_article_body(body)
    return body or title


def is_bad_llm_summary(text: str) -> bool:
    if not text or len(text) < 8:
        return True
    if META_PATTERNS.search(text):
        return True
    if text.count("用户") >= 2:
        return True
    if len(text) > 600:
        return True
    return False


def clean_llm_summary(raw: str) -> str:
    text = raw.strip()
    text = re.sub(r"^```(?:markdown|md|text)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    good: list[str] = []
    for line in lines:
        if META_PATTERNS.search(line):
            continue
        if line.startswith(("-", "•", "1.", "2.", "3.", "4.")):
            line = re.sub(r"^[-•\d.]+\s*", "", line)
        if len(line) >= 6:
            good.append(line)
    if good:
        text = " ".join(good[:3])
    text = re.sub(r"\s+", " ", text).strip()
    return extractive_summary(text, max_chars=360, max_sentences=4) or text[:360]


def fallback_summary(item: dict[str, Any]) -> str:
    title = (item.get("title") or "（无标题）").strip()
    body = effective_body(item)
    platform = item.get("platform_label", "")
    author = (item.get("author") or "").replace(f"{platform}-", "")

    if item.get("is_fallback"):
        prefix = f"【{platform}·{author}】24h 内无新更："
    else:
        prefix = f"【{platform}·{author}】"

    if not body or (body == title and len(body) < 50):
        return f"{prefix}《{title}》— 请点击原文查看。"

    if len(body) < 120:
        return f"{prefix}《{title}》— {body}"

    if body.startswith(title):
        body = body[len(title) :].strip(" ，,。.\n")

    core = extractive_summary(body, max_chars=300, max_sentences=3)
    return f"{prefix}《{title}》— {core}"


def build_llm_messages(item: dict[str, Any], body: str) -> list[dict[str, str]]:
    title = item.get("title", "")
    return [
        {
            "role": "system",
            "content": (
                "你是新闻摘要编辑。只写2到3句中文摘要，直接说内容要点。"
                "禁止：解释任务、提到「用户」、列步骤、输出 Markdown 或代码。"
            ),
        },
        {
            "role": "user",
            "content": f"标题：{title}\n\n正文：\n{body[:5000]}",
        },
    ]


def summarize_with_llm(
    item: dict[str, Any],
    *,
    base_url: str,
    model: str,
    temperature: float,
    max_tokens: int,
    timeout: float,
    call_llm,
) -> str:
    body = effective_body(item)
    messages = build_llm_messages(item, body)
    raw = call_llm(
        base_url=base_url,
        model=model,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
    )
    cleaned = clean_llm_summary(raw)
    if is_bad_llm_summary(cleaned):
        raise ValueError("LLM 摘要质量不佳")
    return cleaned


def summarize_item(
    item: dict[str, Any],
    settings: dict[str, Any],
    llm: dict[str, Any],
    call_llm,
) -> str:
    body = effective_body(item)
    llm_enabled = bool(llm.get("use_llm_summary", True))
    min_chars = int(llm.get("llm_min_chars", 180))

    if len(body) < min_chars:
        return fallback_summary(item)

    if not llm_enabled:
        return fallback_summary(item)

    try:
        return summarize_with_llm(
            item,
            base_url=llm.get("base_url", "http://127.0.0.1:1234/v1"),
            model=llm.get("model", "minicpm5-1b-mlx"),
            temperature=float(llm.get("temperature", 0.2)),
            max_tokens=int(llm.get("max_tokens", 180)),
            timeout=float(llm.get("timeout_seconds", 120)),
            call_llm=call_llm,
        )
    except (httpx.HTTPError, ValueError, RuntimeError):
        return fallback_summary(item)
