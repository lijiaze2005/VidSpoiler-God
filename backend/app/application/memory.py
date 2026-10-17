"""Agent 记忆工具：候选、确认、检索、使用与删除。"""

from __future__ import annotations

import re
from collections import Counter
from itertools import pairwise

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.infrastructure.models import MemoryItem, utcnow

_TOKEN = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]")


def _tokens(text: str) -> list[str]:
    raw = _TOKEN.findall((text or "").lower())
    result = list(raw)
    for left, right in pairwise(raw):
        if len(left) == 1 and len(right) == 1:
            result.append(left + right)
    return result


def propose_memory(
    session: Session,
    *,
    content: str,
    kind: str = "preference",
    scope: str = "global",
    scope_ref: str | None = None,
    source_document_id: str | None = None,
    confidence: float = 0.7,
) -> MemoryItem | None:
    """提议一条记忆；完全相同的候选/已生效记忆不会重复添加。"""

    text = (content or "").strip()
    if not text:
        return None
    existing = session.scalar(
        select(MemoryItem).where(
            MemoryItem.content == text,
            MemoryItem.kind == kind,
            MemoryItem.scope == scope,
            MemoryItem.scope_ref == scope_ref,
        )
    )
    if existing is not None:
        return existing
    item = MemoryItem(
        kind=kind,
        scope=scope,
        scope_ref=scope_ref,
        content=text,
        source_document_id=source_document_id,
        confidence=max(0.0, min(1.0, confidence)),
        status="candidate",
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def confirm_memory(session: Session, memory_id: str) -> MemoryItem | None:
    item = session.get(MemoryItem, memory_id)
    if item is None:
        return None
    item.status = "active"
    item.updated_at = utcnow()
    session.commit()
    session.refresh(item)
    return item


def delete_memory(session: Session, memory_id: str) -> bool:
    item = session.get(MemoryItem, memory_id)
    if item is None:
        return False
    session.delete(item)
    session.commit()
    return True


def list_memories(
    session: Session,
    *,
    status: str | None = None,
    document_id: str | None = None,
    limit: int = 100,
) -> list[MemoryItem]:
    statement = select(MemoryItem)
    if status:
        statement = statement.where(MemoryItem.status == status)
    if document_id:
        statement = statement.where(
            or_(
                MemoryItem.scope == "global",
                MemoryItem.scope_ref == document_id,
                MemoryItem.source_document_id == document_id,
            )
        )
    statement = statement.order_by(MemoryItem.created_at.desc()).limit(max(1, limit))
    return list(session.scalars(statement).all())


def search_memories(
    session: Session,
    query: str,
    *,
    document_id: str | None = None,
    limit: int = 6,
) -> list[MemoryItem]:
    """只搜已确认的记忆；单视频记忆按来源/作用域过滤。"""

    statement = select(MemoryItem).where(MemoryItem.status == "active")
    if document_id:
        statement = statement.where(
            or_(
                MemoryItem.scope == "global",
                MemoryItem.scope_ref == document_id,
                MemoryItem.source_document_id == document_id,
            )
        )
    rows = list(session.scalars(statement).all())
    query_tokens = Counter(_tokens(query))
    scored: list[tuple[float, MemoryItem]] = []
    for item in rows:
        if not query_tokens:
            scored.append((item.use_count / 100.0, item))
            continue
        tokens = Counter(_tokens(item.content))
        overlap = sum(min(count, tokens.get(token, 0)) for token, count in query_tokens.items())
        if overlap:
            scored.append((overlap / max(1, sum(query_tokens.values())), item))
    scored.sort(key=lambda pair: (-pair[0], -pair[1].use_count))
    return [item for _, item in scored[: max(1, limit)]]


def memory_context(session: Session, *, document_id: str | None = None, limit: int = 6) -> str:
    """给写稿/问答使用的记忆摘要；只包含已确认记忆。"""

    rows = list_memories(session, status="active", document_id=document_id, limit=limit)
    if not rows:
        return ""
    return "\n".join(f"- [{row.kind}] {row.content}" for row in rows)


def mark_memories_used(session: Session, items: list[MemoryItem]) -> None:
    if not items:
        return
    now = utcnow()
    for item in items:
        item.use_count = (item.use_count or 0) + 1
        item.last_used_at = now
    session.commit()


def propose_preference_memory(session: Session, document_id: str, options) -> MemoryItem | None:
    """从本次总结选项里提炼一条可确认的写作偏好。"""

    labels = {
        "brief": "一页速览",
        "standard": "标准详略",
        "deep": "逐段详尽",
    }
    content = (
        f"总结偏好：{labels.get(options.detail, options.detail)}；"
        f"语气 {options.tone}；语言 {options.language}；"
        f"时间戳 {options.timestamps}"
    )
    return propose_memory(
        session,
        content=content,
        kind="preference",
        scope="global",
        source_document_id=document_id,
        confidence=0.65,
    )


def propose_risk_memory(session: Session, document_id: str, review_note: str) -> MemoryItem | None:
    note = (review_note or "").strip()
    if not note or ("问题" not in note and "待确认" not in note and "没审成" not in note):
        return None
    return propose_memory(
        session,
        content=f"待确认：{note}",
        kind="risk",
        scope="document",
        scope_ref=document_id,
        source_document_id=document_id,
        confidence=0.75,
    )
