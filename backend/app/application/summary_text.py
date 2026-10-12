from __future__ import annotations

import re
from collections.abc import Sequence

import markdown as markdown_lib

from app.domain.summary_options import SECTION_LABELS

CHUNK_TOKEN_LIMIT = 6_000
MAX_CHUNKS = 12
PREFILL_TOKEN_LIMIT = 24_000
CJK_RATIO = 0.7
LATIN_RATIO = 0.3


def estimate_tokens(text: str) -> int:
    """粗略估算 token：中文按 0.7 token/字，其余按 0.3 token/字符。"""

    if not text:
        return 0
    cjk = sum(1 for char in text if "\u3000" <= char <= "\u9fff")
    return int(cjk * CJK_RATIO + (len(text) - cjk) * LATIN_RATIO)


def format_clock(milliseconds: int | None) -> str:
    if milliseconds is None:
        return "--:--"
    total = max(0, milliseconds) // 1000
    return f"{total // 60:02d}:{total % 60:02d}"


def transcript_with_timecodes(segments: Sequence[tuple[int | None, str]]) -> str:
    lines: list[str] = []
    for start_ms, text in segments:
        body = text.strip()
        if not body:
            continue
        lines.append(f"[{format_clock(start_ms)}] {body}" if start_ms is not None else body)
    return "\n".join(lines)


def split_transcript(
    text: str, *, limit: int = CHUNK_TOKEN_LIMIT, max_chunks: int = MAX_CHUNKS
) -> list[str]:
    """按行聚合切块：不切断任何一行；单行超限时整行成一块。"""

    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return []
    chunks: list[list[str]] = [[]]
    sizes: list[int] = [0]
    for line in lines:
        cost = max(estimate_tokens(line), 1)
        if chunks[-1] and sizes[-1] + cost > limit:
            chunks.append([])
            sizes.append(0)
        chunks[-1].append(line)
        sizes[-1] += cost
    while len(chunks) > max_chunks:
        index = min(range(len(sizes)), key=lambda item: sizes[item])
        merged = chunks.pop(index)
        sizes.pop(index)
        if index == 0:
            chunks[0] = merged + chunks[0]
        else:
            chunks[index - 1] = chunks[index - 1] + merged
    return ["\n".join(chunk) for chunk in chunks]


_FENCE = re.compile(r"^\s*```[a-zA-Z]*\s*\n(.*?)\n\s*```\s*$", re.DOTALL)
_HEADING = re.compile(r"^\s{0,3}#{2,4}\s+(.+?)\s*#*\s*$", re.MULTILINE)


def strip_code_fence(text: str) -> str:
    stripped = text.strip()
    match = _FENCE.match(stripped)
    return match.group(1).strip() if match else stripped


def _normalize_heading(value: str) -> str:
    return re.sub(r"[\s：:·、（）()【】\[\]]+", "", value)


def missing_sections(markdown: str, sections: Sequence[str]) -> list[str]:
    present = {_normalize_heading(item) for item in _HEADING.findall(markdown)}
    missing: list[str] = []
    for section in sections:
        label = _normalize_heading(SECTION_LABELS[section])
        if not any(label in item for item in present):
            missing.append(section)
    return missing


def is_too_short(markdown: str, *, minimum: int = 200) -> bool:
    body = re.sub(r"^\s{0,3}#{1,6}\s+.*$", "", markdown, flags=re.MULTILINE)
    return len(re.sub(r"\s+", "", body)) < minimum


def markdown_to_html(markdown: str) -> str:
    return markdown_lib.markdown(markdown, extensions=["tables", "sane_lists", "nl2br"])


def html_to_markdown(html: str) -> str:
    """把编辑器保存的 HTML 反写成 Markdown：只求信息不丢，不追求排版还原。"""

    text = re.sub(
        r"<(h[1-6])[^>]*>(.*?)</\1>", r"\n\2\n", html, flags=re.DOTALL | re.IGNORECASE
    )
    text = re.sub(r"<li[^>]*>(.*?)</li>", r"- \1\n", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"</(p|div|ul|ol|table|tr|blockquote)>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = (
        text.replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
    )
    return re.sub(r"\n{3,}", "\n\n", text).strip()
