"""本机数据 → 云端的同步：收集待上传内容、推送、记录状态。

只搬文字与元信息：文案正文、总结稿正文、标题、平台、时长、字数、用量。
音视频、Cookie、封面图、导出文件一律不上传。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.infrastructure import sync_client
from app.infrastructure.account_store import read_token
from app.infrastructure.models import Document, SummaryDocument, SyncDeletion, SyncMeta
from app.infrastructure.sync_client import SyncError

# 单次上报的条数上限（服务端也是 50，这里留余量，避免请求体过大）
BATCH_LIMIT = 10
META_LAST_PUSH = "last_push_at"
META_LAST_ERROR = "last_error"


def collect_pending(
    session: Session,
) -> tuple[list[Document], list[SummaryDocument], list[SyncDeletion]]:
    """待同步 = 没上传过，或本机改过之后没再上传；删除走单独的墓碑表。"""

    documents = list(
        session.scalars(
            select(Document)
            .where((Document.synced_at.is_(None)) | (Document.updated_at > Document.synced_at))
            .order_by(Document.updated_at.asc())
            .limit(BATCH_LIMIT)
        )
    )
    summaries = list(
        session.scalars(
            select(SummaryDocument)
            .where(
                (SummaryDocument.synced_at.is_(None))
                | (SummaryDocument.updated_at > SummaryDocument.synced_at)
            )
            .order_by(SummaryDocument.updated_at.asc())
            .limit(BATCH_LIMIT)
        )
    )
    deletions = list(
        session.scalars(
            select(SyncDeletion)
            .where(SyncDeletion.synced_at.is_(None))
            .order_by(SyncDeletion.id.asc())
            .limit(BATCH_LIMIT)
        )
    )
    return documents, summaries, deletions


def pending_counts(session: Session) -> dict[str, int]:
    documents, summaries, deletions = collect_pending(session)
    return {
        "documents": len(documents),
        "summaries": len(summaries),
        "deletions": len(deletions),
    }


def build_payload(
    documents: list[Document],
    summaries: list[SummaryDocument],
    deletions: list[SyncDeletion],
) -> dict[str, Any]:
    """组装上报体。

    服务端要求总结稿的文案先存在，所以：
    - 文案在本批里 → 一起带上（服务端先处理文案再处理总结稿）；
    - 文案不在本批、但它已经同步过（`synced_at` 有值）→ 云端已经有这条文案了，照样能收。
    """

    document_ids = {document.id for document in documents}
    return {
        "documents": [_document_payload(item) for item in documents],
        "summaries": [
            _summary_payload(item)
            for item in summaries
            if item.document_id in document_ids
            or (item.document is not None and item.document.synced_at is not None)
        ],
        "deletions": [{"kind": item.kind, "remote_key": item.remote_key} for item in deletions],
    }


def push_once(session: Session, *, token: str | None = None) -> dict[str, Any]:
    """推送一批；没有待同步内容时返回 pushed=0。"""

    token = token or read_token()
    if not token:
        raise SyncError("UNAUTHORIZED", "请先登录账号后再同步")
    documents, summaries, deletions = collect_pending(session)
    if not documents and not summaries and not deletions:
        return {"pushed": 0, "pending": {"documents": 0, "summaries": 0, "deletions": 0}}

    payload = build_payload(documents, summaries, deletions)
    if not payload["documents"] and not payload["summaries"] and not payload["deletions"]:
        return {"pushed": 0, "pending": pending_counts(session)}

    try:
        result = sync_client.push(payload, token=token)
    except SyncError as exc:
        _write_meta(session, META_LAST_ERROR, str(exc))
        session.commit()
        raise

    now = datetime.now(UTC)
    # 标记已同步。
    #
    # 注意这里必须走批量 UPDATE 并把 updated_at 显式写回原值：模型上的 onupdate
    # 会在任何 UPDATE 时把 updated_at 顶到当前时间，那样 synced_at 永远比它旧，
    # 于是每条数据每轮都被判定为「待同步」，反复重推。
    if documents:
        session.execute(
            update(Document)
            .where(Document.id.in_([item.id for item in documents]))
            .values(synced_at=now, updated_at=Document.updated_at)
        )
    if summaries:
        session.execute(
            update(SummaryDocument)
            .where(SummaryDocument.id.in_([item.id for item in summaries]))
            .values(synced_at=now, updated_at=SummaryDocument.updated_at)
        )
    for deletion in deletions:
        deletion.synced_at = now
    _write_meta(session, META_LAST_PUSH, now.isoformat())
    _write_meta(session, META_LAST_ERROR, "")
    session.commit()
    return {
        "pushed": len(documents) + len(summaries) + len(deletions),
        "accepted": result.get("accepted", {}),
        "skipped": len(result.get("skipped", [])),
        "pending": pending_counts(session),
    }


def record_deletion(session: Session, *, kind: str, remote_key: str) -> None:
    """本机删除时留一条墓碑，等下一轮同步告诉云端。"""

    existing = session.scalar(
        select(SyncDeletion).where(
            SyncDeletion.kind == kind,
            SyncDeletion.remote_key == remote_key,
            SyncDeletion.synced_at.is_(None),
        )
    )
    if existing is not None:
        return
    session.add(SyncDeletion(kind=kind, remote_key=remote_key))


def read_state(session: Session) -> dict[str, str]:
    rows = session.scalars(select(SyncMeta)).all()
    return {row.key: row.value for row in rows}


def _write_meta(session: Session, key: str, value: str) -> None:
    row = session.get(SyncMeta, key)
    if row is None:
        session.add(SyncMeta(key=key, value=value))
    else:
        row.value = value


def _document_payload(document: Document) -> dict[str, Any]:
    return {
        "remote_key": document.id,
        "title": document.title,
        "platform": document.platform,
        "source_type": document.source_type,
        "source_value": document.source_value,
        "uploader": document.uploader or "",
        "duration_seconds": document.duration_seconds,
        "word_count": document.word_count,
        "has_cover": document.has_cover,
        "body_text": document_body_text(document),
        "created_at": document.created_at.isoformat(),
        "updated_at": document.updated_at.isoformat(),
    }


def _summary_payload(summary: SummaryDocument) -> dict[str, Any]:
    return {
        "remote_key": summary.id,
        "document_key": summary.document_id,
        "title": summary.title,
        "doc_type": summary.doc_type,
        "options": _parse_options(summary.options),
        "content_html": summary.content_html or "",
        "content_markdown": summary.content_markdown or "",
        "model": summary.model or "",
        "prompt_tokens": summary.prompt_tokens,
        "completion_tokens": summary.completion_tokens,
        "duration_seconds": summary.duration_seconds,
        "created_at": summary.created_at.isoformat(),
        "updated_at": summary.updated_at.isoformat(),
    }


def document_body_text(document: Document) -> str:
    """文案正文：一条分段一行，与编辑页看到的是同一份内容。"""

    segments = sorted(document.segments, key=lambda item: item.position)
    return "\n".join(segment.text.strip() for segment in segments if segment.text.strip())


def _parse_options(raw: str | None) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}
