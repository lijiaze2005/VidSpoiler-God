"""视频证据层：把转写和画面观察整理成同一套可检索片段。"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.infrastructure.models import Document, VideoEvidence

_TOKEN = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]")


def format_clock(milliseconds: int | None) -> str:
    if milliseconds is None:
        return ""
    total = max(0, milliseconds) // 1000
    return f"{total // 60:02d}:{total % 60:02d}"


def _tokens(text: str) -> list[str]:
    raw = _TOKEN.findall((text or "").lower())
    result = list(raw)
    # 中文单字粒度太碎，补上相邻二元词，检索“能量子”这类术语更稳
    for left, right in pairwise(raw):
        if len(left) == 1 and len(right) == 1:
            result.append(left + right)
    return result


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    id: str
    document_id: str
    kind: str
    title: str
    text: str
    start_ms: int | None = None
    end_ms: int | None = None
    confidence: float = 1.0
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def timecode(self) -> str:
        return format_clock(self.start_ms)

    @property
    def label(self) -> str:
        kind = {"frame_ocr": "画面文字", "transcript": "视频原话"}.get(
            self.kind, self.kind
        )
        return f"{kind} {self.timecode}".strip()

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "document_id": self.document_id,
            "kind": self.kind,
            "title": self.title,
            "text": self.text,
            "timecode": self.timecode or None,
            "confidence": self.confidence,
            "meta": self.meta,
        }


def build_document_evidence(
    session: Session,
    document: Document,
    *,
    include_visual: bool = True,
) -> list[EvidenceItem]:
    """把一条视频的转写和已落库的画面证据合并成列表。

    这里不现场抽帧；抽帧/OCR 是上游的可选工具。已经分析过的画面文字会留在
    VideoEvidence 里，所以原始视频清理后仍可被查询和引用。
    """

    items: list[EvidenceItem] = []
    for segment in sorted(document.segments, key=lambda item: item.position):
        text = (segment.text or segment.raw_text or "").strip()
        if not text:
            continue
        items.append(
            EvidenceItem(
                id=f"T{segment.id}",
                document_id=document.id,
                kind="transcript",
                title=document.title,
                text=text,
                start_ms=segment.start_ms,
                end_ms=segment.end_ms,
                confidence=1.0,
                meta={"position": segment.position},
            )
        )
    if include_visual:
        rows = session.scalars(
            select(VideoEvidence)
            .where(VideoEvidence.document_id == document.id)
            .order_by(VideoEvidence.start_ms.asc(), VideoEvidence.id.asc())
        ).all()
        for row in rows:
            text = (row.text or "").strip()
            if not text:
                continue
            try:
                meta = json.loads(row.meta or "{}")
            except ValueError:
                meta = {}
            items.append(
                EvidenceItem(
                    id=f"V{row.id}",
                    document_id=document.id,
                    kind=row.kind or "frame_ocr",
                    title=document.title,
                    text=text,
                    start_ms=row.start_ms,
                    end_ms=row.end_ms,
                    confidence=float(row.confidence or 1.0),
                    meta=meta if isinstance(meta, dict) else {},
                )
            )
    return items


def search_evidence(
    items: list[EvidenceItem],
    query: str,
    *,
    limit: int = 6,
    kinds: set[str] | None = None,
) -> list[EvidenceItem]:
    """轻量混合检索：精确短语优先，再按词元重合度排序。

    Agent 自己决定 query 和 kinds；这里只负责给出确定性的候选，不让模型凭空
    决定哪一段“看起来相关”。
    """

    query = (query or "").strip().lower()
    if not query:
        return []
    query_tokens = Counter(_tokens(query))
    scored: list[tuple[float, EvidenceItem]] = []
    for item in items:
        if kinds and item.kind not in kinds:
            continue
        text = item.text.lower()
        score = 0.0
        if query in text:
            score += 6.0
        tokens = Counter(_tokens(text))
        overlap = sum(min(count, tokens.get(token, 0)) for token, count in query_tokens.items())
        if overlap:
            score += overlap / max(1, sum(query_tokens.values())) * 4.0
        score += max(0.0, item.confidence) * 0.25
        if score > 0:
            scored.append((score, item))
    scored.sort(key=lambda pair: (-pair[0], pair[1].start_ms or 0))
    return [item for _, item in scored[: max(1, limit)]]


def format_evidence(items: list[EvidenceItem], *, max_chars: int = 500) -> str:
    lines: list[str] = []
    for item in items:
        head = f"[{item.id}] {item.title}"
        if item.timecode:
            head += f" · {item.timecode}"
        lines.append(f"{head}\n{item.text[:max_chars]}")
    return "\n\n".join(lines)


def visual_transcript(items: list[EvidenceItem]) -> str:
    """把画面 OCR 拼成带时间码的补充素材，交给总结模型。"""

    lines = []
    for item in items:
        if item.kind != "frame_ocr":
            continue
        timecode = item.timecode or "00:00"
        lines.append(f"[{timecode}] [画面] {item.text}")
    return "\n".join(lines)
