from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.api.account import require_login, require_quota
from app.application import knowledge_tasks
from app.application.estimate import EstimateBook, estimate_summary_tokens
from app.application.exporters import export_document, export_document_file, export_summary
from app.application.knowledge_agent import (
    ask as ask_knowledge,
)
from app.application.knowledge_agent import (
    build_knowledge_base,
    estimate_knowledge_tokens,
)
from app.application.knowledge_agent import (
    build_provider as build_knowledge_provider,
)
from app.application.memory import (
    confirm_memory as confirm_agent_memory,
)
from app.application.memory import (
    delete_memory as delete_agent_memory,
)
from app.application.memory import (
    list_memories as list_agent_memories,
)
from app.application.pagination import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    InvalidCursor,
    fetch_page,
)
from app.application.pdf_export import PdfExportError
from app.application.services import (
    DEFAULT_AUTHOR_PAGE,
    DEFAULT_DOCUMENT_SORT,
    DOCUMENT_SORTS,
    MAX_AUTHOR_PAGE,
    TERMINAL_JOB_STATUSES,
    DocumentExportError,
    DocumentInUseError,
    JobBatchControlError,
    JobBatchIdempotencyConflict,
    JobBatchValidationError,
    JobRetryError,
    SummaryDigest,
    SummaryTargetError,
    apply_body_text,
    auto_format_segments,
    cancel_job_batch,
    create_job,
    create_job_batch,
    delete_document,
    delete_job_record,
    effective_deepseek_api_key,
    effective_summary_base_url,
    effective_summary_model,
    export_documents_bundle,
    find_document_media,
    get_document,
    get_job_batch,
    list_document_authors,
    list_document_summaries,
    list_document_titles,
    list_documents,
    list_job_batches,
    list_jobs,
    pause_job_batch,
    polish_document,
    preflight_job_batch,
    read_settings,
    read_summary_provider,
    replace_segments,
    restore_line_segments,
    resume_job_batch,
    retry_batch_summary,
    retry_failed_job_batch,
    retry_job,
    serialize_job_batch,
    summary_digests,
    summary_endpoint_missing_message,
    summary_key_missing_message,
    summary_model_missing_message,
    summary_provider_label,
    update_settings,
    verify_summary_api_key,
)
from app.application.summary_text import html_to_markdown
from app.application.sync_service import record_deletion
from app.config import settings
from app.domain import EngineUnavailableError, JobStage, JobStatus, ModelNotFoundError
from app.domain.summary_options import options_catalog
from app.infrastructure.cover_store import cover_path
from app.infrastructure.credential_store import all_status
from app.infrastructure.database import get_session, workspace_key
from app.infrastructure.deepseek import DeepSeekError
from app.infrastructure.media import tools_ready
from app.infrastructure.model_catalog import require_spec
from app.infrastructure.models import (
    Document,
    Job,
    JobBatch,
    KnowledgeAskTask,
    SummaryDocument,
    SummarySource,
)
from app.infrastructure.provider_catalog import DEFAULT_PROVIDER_ID, get_provider, list_providers
from app.schemas import (
    ApiKeyCheckRead,
    AuthorPage,
    BodyWrite,
    DocumentDetail,
    DocumentRead,
    DocumentSummaryDigest,
    DocumentSummaryVersion,
    DocumentTitleRead,
    DocumentUpdate,
    JobBatchCreate,
    JobBatchDetailRead,
    JobBatchPreflightRead,
    JobBatchPreflightRequest,
    JobBatchRead,
    JobCreate,
    JobRead,
    KnowledgeAnswerRead,
    KnowledgeAskRequest,
    KnowledgeCitationRead,
    KnowledgePreflightRead,
    KnowledgeSourceRead,
    KnowledgeStepRead,
    KnowledgeTaskRead,
    MemoryItemRead,
    Page,
    PolishRead,
    SegmentsReplace,
    SettingPatch,
    SummaryContentWrite,
    SummaryDetail,
    SummaryOptionsPayload,
    SummaryProviderCatalogRead,
    SummaryProviderRead,
    SummaryRead,
    SummaryRegenerateRequest,
    SummarySourceRead,
    SummaryStatusRead,
    SummaryTitleWrite,
)

router = APIRouter(prefix="/api")
SessionDep = Annotated[Session, Depends(get_session)]
logger = logging.getLogger(__name__)

# 任务结束后不需要再报「还要等多久」
ACTIVE_JOB_STATUSES = {JobStatus.QUEUED.value, JobStatus.RUNNING.value}


def ensure_summary_ready(session: Session) -> None:
    """没配总结用的 Key 就不让提交：总结是必做步骤，提交了也只会白跑一趟。"""

    if not effective_deepseek_api_key(session).strip():
        raise HTTPException(status_code=400, detail=summary_key_missing_message(session))
    if not effective_summary_base_url(session).strip():
        # 选了自定义服务商却没填地址：说清楚，别等任务跑起来才失败
        raise HTTPException(status_code=400, detail=summary_endpoint_missing_message())
    if not effective_summary_model(session).strip():
        raise HTTPException(status_code=400, detail=summary_model_missing_message())


def validated_model_id(model_id: str | None) -> str | None:
    """校验首页传来的模型 id，避免把未知模型写进任务。"""

    if not model_id:
        return None
    try:
        require_spec(model_id)
    except ModelNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return model_id


ALLOWED_MEDIA_SUFFIXES = {
    ".mp3",
    ".m4a",
    ".aac",
    ".wav",
    ".flac",
    ".ogg",
    ".opus",
    ".mp4",
    ".mkv",
    ".mov",
    ".webm",
    ".avi",
}


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "name": settings.app_name, "version": settings.app_version}


def _document_seconds(document: Document | None) -> float:
    """付费门里的预计时长：能拿到视频时长就用它，拿不到就按 0 只查账号状态。"""

    if document is None:
        return 0.0
    return float(document.duration_seconds or 0.0)


def _failed_batch_seconds(batch: JobBatch) -> float:
    """重跑一个批次的失败项：只把将要重跑的那几条时长加起来。"""

    return sum(
        _document_seconds(job.document)
        for job in batch.jobs
        if job.status == "failed"
    )


@router.post("/jobs", response_model=JobRead, status_code=status.HTTP_201_CREATED)
def enqueue_job(payload: JobCreate, session: SessionDep) -> Job:
    if payload.source_type == "file":
        raise HTTPException(status_code=400, detail="本地文件必须通过文件选择器导入")
    require_quota()
    ensure_summary_ready(session)
    payload.model_id = validated_model_id(payload.model_id)
    try:
        return create_job(session, payload)
    except SummaryTargetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/job-batches/preflight", response_model=JobBatchPreflightRead)
def preflight_batch(payload: JobBatchPreflightRequest, session: SessionDep) -> JobBatchPreflightRead:
    result = preflight_job_batch(payload.sources)
    book = EstimateBook.from_session(session)
    options = payload.summary_options.to_options()
    valid = [item for item in result.items if item.status == "valid"]
    estimates = [book.for_link(item.platform) for item in valid]
    result.estimate = {
        "total_seconds": round(sum(item.total for item in estimates), 1),
        "total_high_seconds": round(sum(item.total * 1.4 for item in estimates), 1),
    }
    # 提交时还读不到真实时长与字数，按「短视频约 4000 字」估一个量级
    result.estimated_tokens = len(valid) * estimate_summary_tokens("字" * 4000, options)
    if not effective_deepseek_api_key(session).strip():
        result.can_submit = False
        result.summary_ready = False
        result.summary_error = summary_key_missing_message(session)
    if payload.summary_target_id:
        if payload.summary_mode != "merge":
            result.can_submit = False
            result.summary_error = "要并入已有总结时，请把总结方式选为「合并成一篇」"
        else:
            target = session.get(SummaryDocument, payload.summary_target_id)
            if target is None:
                result.can_submit = False
                result.summary_error = "要并入的总结稿不存在或已被删除，请重新选择"
            elif target.status != "ready":
                result.can_submit = False
                result.summary_error = "要并入的总结稿还没生成完成，请换一份或稍后再试"
    return result


@router.post(
    "/job-batches",
    response_model=JobBatchDetailRead,
    status_code=status.HTTP_201_CREATED,
)
def enqueue_job_batch(payload: JobBatchCreate, session: SessionDep) -> JobBatchDetailRead:
    require_quota()
    ensure_summary_ready(session)
    payload.model_id = validated_model_id(payload.model_id)
    try:
        batch = create_job_batch(session, payload)
    except JobBatchValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SummaryTargetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except JobBatchIdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return serialize_job_batch(batch, include_jobs=True)


@router.get("/job-batches", response_model=Page[JobBatchRead])
def get_job_batches(
    session: SessionDep,
    status: Annotated[list[str] | None, Query(max_length=10)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
) -> Page[JobBatchRead]:
    try:
        batches, next_cursor = list_job_batches(
            session,
            statuses=status,
            limit=limit,
            cursor=cursor,
        )
    except InvalidCursor as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Page(
        items=[serialize_job_batch(batch) for batch in batches],
        next_cursor=next_cursor,
    )


def _job_batch_or_404(session: Session, batch_id: str) -> JobBatch:
    batch = get_job_batch(session, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="批次不存在")
    return batch


@router.get("/job-batches/{batch_id}", response_model=JobBatchDetailRead)
def job_batch_detail(batch_id: str, session: SessionDep) -> JobBatchDetailRead:
    return serialize_job_batch(_job_batch_or_404(session, batch_id), include_jobs=True)


@router.post("/job-batches/{batch_id}/pause", response_model=JobBatchDetailRead)
def pause_batch(batch_id: str, session: SessionDep) -> JobBatchDetailRead:
    try:
        batch = pause_job_batch(session, _job_batch_or_404(session, batch_id))
    except JobBatchControlError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return serialize_job_batch(batch, include_jobs=True)


@router.post("/job-batches/{batch_id}/resume", response_model=JobBatchDetailRead)
def resume_batch(batch_id: str, session: SessionDep) -> JobBatchDetailRead:
    require_quota()
    try:
        batch = resume_job_batch(session, _job_batch_or_404(session, batch_id))
    except JobBatchControlError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return serialize_job_batch(batch, include_jobs=True)


@router.post("/job-batches/{batch_id}/cancel", response_model=JobBatchDetailRead)
def cancel_batch(batch_id: str, session: SessionDep) -> JobBatchDetailRead:
    try:
        batch = cancel_job_batch(session, _job_batch_or_404(session, batch_id))
    except JobBatchControlError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return serialize_job_batch(batch, include_jobs=True)


@router.post(
    "/job-batches/{batch_id}/retry-failed",
    response_model=JobBatchDetailRead,
    status_code=status.HTTP_201_CREATED,
)
def retry_failed_batch(batch_id: str, session: SessionDep) -> JobBatchDetailRead:
    # 重跑也是一次消耗：登录门 + 额度门都得过（这条以前漏了登录门）
    batch = _job_batch_or_404(session, batch_id)
    require_quota(_failed_batch_seconds(batch))
    try:
        batch = retry_failed_job_batch(session, batch)
    except JobBatchControlError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return serialize_job_batch(batch, include_jobs=True)


@router.post(
    "/job-batches/{batch_id}/retry-summary",
    response_model=JobBatchDetailRead,
    status_code=status.HTTP_201_CREATED,
)
def retry_batch_summary_endpoint(batch_id: str, session: SessionDep) -> JobBatchDetailRead:
    """合并总结失败后只重跑这一步：文案都已经在库里，不会再下载识别一遍。"""

    require_quota()
    batch = _job_batch_or_404(session, batch_id)
    try:
        batch = retry_batch_summary(session, batch)
    except JobBatchControlError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return serialize_job_batch(batch, include_jobs=True)


@router.post("/jobs/upload", response_model=JobRead, status_code=status.HTTP_201_CREATED)
async def upload_job(
    session: SessionDep,
    file: Annotated[UploadFile, File()],
    mode: Annotated[str, Form()] = "auto",
    model_id: Annotated[str | None, Form()] = None,
    prefer_subtitle: Annotated[bool, Form()] = True,
    summary_options: Annotated[str | None, Form()] = None,
    summary_title: Annotated[str | None, Form()] = None,
    summary_target_id: Annotated[str | None, Form()] = None,
    summary_output: Annotated[str, Form()] = "new",
    summary_agent_mode: Annotated[str, Form()] = "standard",
) -> Job:
    original_name = file.filename or "media"
    require_quota()
    ensure_summary_ready(session)
    try:
        options_payload = (
            SummaryOptionsPayload.model_validate_json(summary_options)
            if summary_options
            else SummaryOptionsPayload()
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"总结选项不合法：{exc}") from exc
    suffix = Path(original_name).suffix.lower()
    if suffix not in ALLOWED_MEDIA_SUFFIXES:
        raise HTTPException(status_code=400, detail="不支持此文件格式")
    if mode not in {"auto", "fast", "accurate"}:
        raise HTTPException(status_code=400, detail="不支持此提取模式")
    if summary_output not in {"new", "overwrite"}:
        raise HTTPException(status_code=422, detail="不支持的总结输出方式")
    if summary_agent_mode not in {"standard", "smart"}:
        raise HTTPException(status_code=422, detail="不支持的总结生成方式")

    settings.inbox_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(original_name).name).strip()
    safe_name = safe_name[-180:] or f"media{suffix}"
    destination = settings.inbox_dir / f"{uuid4()}__{safe_name}"
    total = 0
    limit = settings.upload_max_mb * 1024 * 1024
    try:
        with destination.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > limit:
                    raise HTTPException(status_code=413, detail=f"文件不能超过 {settings.upload_max_mb} MB")
                output.write(chunk)
        if total == 0:
            raise HTTPException(status_code=400, detail="文件为空")
        return create_job(
            session,
            JobCreate(
                source_type="file",
                source=str(destination),
                mode=mode,
                model_id=validated_model_id(model_id),
                prefer_subtitle=prefer_subtitle,
                summary_options=options_payload,
                summary_title=summary_title,
                summary_target_id=summary_target_id,
                summary_output=summary_output,
                summary_agent_mode=summary_agent_mode,
            ),
        )
    except SummaryTargetError as exc:
        destination.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    finally:
        await file.close()


@router.get("/jobs", response_model=Page[JobRead])
def get_jobs(
    session: SessionDep,
    standalone: Annotated[bool, Query()] = False,
    status: Annotated[list[str] | None, Query(max_length=10)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
) -> Page[JobRead]:
    try:
        jobs, next_cursor = list_jobs(
            session,
            standalone=standalone,
            statuses=status,
            limit=limit,
            cursor=cursor,
        )
    except InvalidCursor as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Page(items=_jobs_with_remaining(session, jobs), next_cursor=next_cursor)


@router.post(
    "/jobs/{job_id}/retry",
    response_model=JobRead,
    status_code=status.HTTP_201_CREATED,
)
def retry_failed_job(job_id: str, session: SessionDep) -> Job:
    """按原参数重新排队一次；失败后重试不必回到工作台重新粘贴链接。"""

    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    if job.batch_id:
        raise HTTPException(status_code=400, detail="批次子任务请在所属批次中统一重试")
    if job.status not in TERMINAL_JOB_STATUSES:
        raise HTTPException(status_code=400, detail="任务还在进行中，不需要重试")
    # 重跑等于再消耗一次：这条以前没挂登录门，现在连额度门一起补上
    require_quota(_document_seconds(job.document))
    try:
        return retry_job(session, job)
    except JobRetryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/cancel", response_model=JobRead)
def cancel_job(job_id: str, session: SessionDep) -> Job:
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    if job.batch_id:
        raise HTTPException(status_code=400, detail="批次子任务请在所属批次中统一取消")
    if job.status not in {"completed", "failed", "cancelled"}:
        job.status = "cancelled"
        job.message = "已取消"
        session.commit()
    return job


@router.delete("/jobs/{job_id}")
def remove_job(job_id: str, session: SessionDep) -> dict[str, str | bool]:
    """删除一条已经结束的任务记录；进行中的任务要先取消。"""

    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    if job.batch_id:
        raise HTTPException(status_code=400, detail="批次子任务会随批次保留，不能单独删除")
    if job.status not in TERMINAL_JOB_STATUSES:
        raise HTTPException(status_code=400, detail="任务还在进行中，请先取消再删除")
    delete_job_record(session, job)
    return {"id": job_id, "removed": True}


@router.get("/documents", response_model=Page[DocumentRead])
def documents(
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    platform: Annotated[str | None, Query(max_length=32)] = None,
    uploader: Annotated[str | None, Query(max_length=200)] = None,
    sort: Annotated[str, Query(max_length=16)] = DEFAULT_DOCUMENT_SORT,
    only_with_summary: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
) -> Page[DocumentRead]:
    if sort not in DOCUMENT_SORTS:
        raise HTTPException(status_code=400, detail="不支持的排序方式")
    try:
        items, next_cursor = list_documents(
            session,
            query=q,
            platform=platform,
            uploader=uploader,
            sort=sort,
            only_with_summary=only_with_summary,
            limit=limit,
            cursor=cursor,
        )
    except InvalidCursor as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    digests = summary_digests(session, [item.id for item in items])
    return Page(
        items=[_document_read(item, digests.get(item.id)) for item in items],
        next_cursor=next_cursor,
    )


@router.get("/documents/authors", response_model=AuthorPage)
def document_authors(
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_AUTHOR_PAGE)] = DEFAULT_AUTHOR_PAGE,
) -> AuthorPage:
    """按作者浏览文案库：每位作者一条聚合，供文案库的「按作者浏览」用。

    注意这条必须声明在 `/documents/{document_id}` 之前，否则会被当成一个文档 id。
    """

    items, total = list_document_authors(session, query=q, limit=limit)
    return AuthorPage(items=items, total=total)


@router.get("/documents/titles", response_model=list[DocumentTitleRead])
def document_titles(
    session: SessionDep,
    ids: Annotated[list[str] | None, Query(max_length=100)] = None,
) -> list[Document]:
    """只回 id 与标题：任务行、批次行要显示文案标题，不必为此把整个文案库拉回前端。

    注意这条必须声明在 `/documents/{document_id}` 之前，否则会被当成一个文档 id。
    """

    return list_document_titles(session, ids or [])


@router.get("/documents/export")
def export_documents(
    session: SessionDep,
    ids: Annotated[list[str] | None, Query(max_length=64)] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    platform: Annotated[str | None, Query(max_length=32)] = None,
    uploader: Annotated[str | None, Query(max_length=200)] = None,
    sort: Annotated[str, Query(max_length=16)] = DEFAULT_DOCUMENT_SORT,
    only_with_summary: Annotated[bool, Query()] = False,
    file_format: Annotated[str, Query(alias="format")] = "txt",
) -> Response:
    """把文案打成一个 zip：每篇一个文件，内容与单篇导出同源。

    给了 `ids`（重复参数）就只导勾选的那些，其余筛选项忽略；没给就导当前筛选下的全部。

    注意这条必须声明在 `/documents/{document_id}` 之前，否则会被当成一个文档 id。
    """

    if sort not in DOCUMENT_SORTS:
        raise HTTPException(status_code=400, detail="不支持的排序方式")
    try:
        payload = export_documents_bundle(
            session,
            document_ids=ids,
            query=q,
            platform=platform,
            uploader=uploader,
            sort=sort,
            file_format=file_format,
            only_with_summary=only_with_summary,
        )
    except (DocumentExportError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    filename = quote(f"文案导出-{datetime.now().strftime('%Y%m%d-%H%M')}.zip")
    return Response(
        content=payload,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


def _document_read(document: Document, digest: SummaryDigest | None) -> DocumentRead:
    """文案行：附上「最新那份总结稿」的信息，栏目里的两个入口都靠它。"""

    payload = DocumentRead.model_validate(document)
    if digest is not None:
        payload.summary = DocumentSummaryDigest(
            id=digest.id, title=digest.title, count=digest.count
        )
    return payload


def _document_detail(session: Session, document: Document) -> DocumentDetail:
    """文档详情：附带来源作品元信息与「原始音轨是否还在本机」。

    前端据此决定要不要渲染播放器；正文形态由 paragraph_body 决定。
    """

    digest = summary_digests(session, [document.id]).get(document.id)
    payload = DocumentDetail.model_validate(document)
    if digest is not None:
        payload.summary = DocumentSummaryDigest(
            id=digest.id, title=digest.title, count=digest.count
        )
    payload.media_available = find_document_media(session, document.id) is not None
    return payload


@router.get("/documents/{document_id}/summaries", response_model=list[DocumentSummaryVersion])
def document_summaries(
    document_id: str,
    session: SessionDep,
) -> list[SummaryDocument]:
    """同一条文案的全部成稿，新的在前；重新生成会产出多份，编辑页据此切换。"""

    if get_document(session, document_id) is None:
        raise HTTPException(status_code=404, detail="文案不存在")
    return list_document_summaries(session, document_id)


@router.get("/documents/{document_id}", response_model=DocumentDetail)
def document_detail(
    document_id: str,
    session: SessionDep,
) -> DocumentDetail:
    document = get_document(session, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="文案不存在")
    return _document_detail(session, document)


@router.patch("/documents/{document_id}", response_model=DocumentRead)
def edit_document(
    document_id: str,
    payload: DocumentUpdate,
    session: SessionDep,
) -> Document:
    document = session.get(Document, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="文案不存在")
    for key, value in payload.model_dump(exclude_none=True).items():
        setattr(document, key, value)
    session.commit()
    return document


@router.delete("/documents/{document_id}")
def remove_document(document_id: str, session: SessionDep) -> dict[str, str | bool]:
    """删除文案：分段、封面、关联任务记录与工作目录一并清掉，不可恢复。"""

    document = session.get(Document, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="文案不存在")
    try:
        delete_document(session, document)
    except DocumentInUseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"id": document_id, "removed": True}


@router.put("/documents/{document_id}/segments", response_model=DocumentDetail)
def save_segments(
    document_id: str,
    payload: SegmentsReplace,
    session: SessionDep,
) -> DocumentDetail:
    document = get_document(session, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="文案不存在")
    return _document_detail(session, replace_segments(session, document, payload.segments))


@router.put("/documents/{document_id}/body", response_model=DocumentDetail)
def save_body(
    document_id: str,
    payload: BodyWrite,
    session: SessionDep,
) -> DocumentDetail:
    """整篇正文保存：一行一条分段，行数变了就按行重建（时间按字数比例分摊）。

    编辑页整篇框与「智能分句」都走这一条；行数没变时就地改字，时间码完全不动。
    """

    document = get_document(session, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="文案不存在")
    try:
        updated = apply_body_text(session, document, payload.text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _document_detail(session, updated)


@router.post("/documents/{document_id}/auto-format", response_model=DocumentDetail)
def auto_format(document_id: str, session: SessionDep) -> DocumentDetail:
    """把段落/长句文本重排为句级分段，便于逐句校对。"""

    document = get_document(session, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="文案不存在")
    if not document.segments:
        raise HTTPException(status_code=400, detail="文案还没有可整理的内容")
    return _document_detail(session, auto_format_segments(session, document))


@router.post("/documents/{document_id}/polish", response_model=PolishRead)
def polish(document_id: str, session: SessionDep) -> PolishRead:
    """智能分句：把文案整理成带标点的自然段，并直接把结果写回分段。

    一次请求即生效——切句、合并滚动重复、按需补标点，然后一段一条落库，
    返回新文案给前端替换。正文没有标点又没装标点模型时给一条可读的提示。
    """

    document = get_document(session, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="文案不存在")
    if not document.segments:
        raise HTTPException(status_code=400, detail="文案还没有可整理的内容")
    try:
        result = polish_document(session, document)
        # 整理结果一定是段落形态，即便只有一段
        updated = apply_body_text(session, document, result.text, paragraphs=True)
    except EngineUnavailableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return PolishRead(
        text=result.text,
        paragraphs=len(updated.segments),
        sentences=result.sentences,
        merged=result.merged,
        punctuated=result.punctuated,
        document=_document_detail(session, updated),
    )


@router.post("/documents/{document_id}/restore-lines", response_model=DocumentDetail)
def restore_lines(document_id: str, session: SessionDep) -> DocumentDetail:
    """恢复原始字幕行：从识别原文重建「一行一句」的分段（撤销智能分句的结构改动）。"""

    document = get_document(session, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="文案不存在")
    try:
        updated = restore_line_segments(session, document)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _document_detail(session, updated)


@router.get("/documents/{document_id}/media")
def document_media(document_id: str, session: SessionDep) -> FileResponse:
    """播放文档的原始音视频；未开启「保留原始音视频」时文件已在任务结束时清理。"""

    document = session.get(Document, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="文案不存在")
    media = find_document_media(session, document_id)
    if media is None:
        raise HTTPException(
            status_code=404,
            detail="原始音视频已清理，可在「设置」里开启「保留原始音视频」后重新提取",
        )
    return FileResponse(media, media_type="audio/wav")


@router.get("/documents/{document_id}/cover")
def document_cover(document_id: str, session: SessionDep) -> FileResponse:
    """文档的封面图；本地文件或封面下载失败时返回 404，前端据此不渲染图片。"""

    document = session.get(Document, document_id)
    if document is None or not document.cover_file:
        raise HTTPException(status_code=404, detail="这条文案没有封面图")
    path = cover_path(document.cover_file)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="封面图已不存在")
    return FileResponse(path)


@router.get("/documents/{document_id}/export")
def download_export(
    document_id: str,
    session: SessionDep,
    file_format: Annotated[str, Query(alias="format")] = "txt",
    inline: Annotated[bool, Query()] = False,
) -> Response:
    document = get_document(session, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="文案不存在")
    if file_format.lower() in {"docx", "pdf"}:
        # Word / PDF 走另一条管线（HTML 子集 → docx，或本机浏览器打印）
        try:
            content, media_type, extension = export_document_file(
                document, file_format, paragraphs=document.paragraph_body
            )
        except PdfExportError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return _attachment(content, media_type, f"{document.title}.{extension}", inline=inline)
    # 与编辑页、预览同一份正文规则（一行一句；整理过的段落之间空行）
    try:
        content, media_type, extension = export_document(
            document,
            file_format,
            paragraphs=document.paragraph_body,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    data = (
        content.encode("utf-8-sig")
        if extension in {"txt", "srt"}
        else content.encode("utf-8")
    )
    return _attachment(data, media_type, f"{document.title}.{extension}")


@router.get("/connectors")
def connectors(session: SessionDep) -> list[dict[str, str]]:
    ffmpeg_ready = tools_ready()
    ytdlp_ready = find_spec("yt_dlp") is not None
    credentials = {item.platform: item for item in all_status()}
    # 视频号没有本机解析方案，依赖兜底解析接口的 Key
    fallback_ready = read_settings(session)["fallback_api_key_set"]

    def link_connector(platform_id: str, name: str, *, supports_subtitle: bool) -> dict[str, str]:
        """链接类平台：运行组件就绪即算可用；凭据必需的平台还要求先配置 Cookie。

        B站的凭据是可选的（公开视频不登录也能解析），配置后能读会员与登录可见内容。
        """

        if not ytdlp_ready:
            return {
                "id": platform_id,
                "name": name,
                "status": "needs_setup",
                "detail": "缺少 yt-dlp 运行组件",
            }
        credential = credentials.get(platform_id)
        if credential is not None and credential.required and not credential.configured:
            return {
                "id": platform_id,
                "name": name,
                "status": "needs_setup",
                "detail": "需要导入 Cookie 才能解析",
            }
        if credential is not None and credential.configured:
            return {
                "id": platform_id,
                "name": name,
                "status": "ready",
                "detail": "已配置访问凭据，可读取会员与登录可见内容"
                if supports_subtitle
                else "已配置 Cookie，支持公开作品链接",
            }
        return {
            "id": platform_id,
            "name": name,
            "status": "ready",
            "detail": "支持公开链接：字幕优先，音轨转写回退"
            + ("；配置访问凭据可读取会员内容" if supports_subtitle else ""),
        }

    def wechat_connector() -> dict[str, str]:
        """视频号只能通过兜底解析接口处理：先要有 Key，其次要有 FFmpeg。"""

        if not fallback_ready:
            return {
                "id": "wechat",
                "name": "视频号",
                "status": "needs_setup",
                "detail": "需要在「设置」页配置兜底解析接口的 API Key",
            }
        return {
            "id": "wechat",
            "name": "视频号",
            "status": "ready" if ffmpeg_ready else "needs_setup",
            "detail": "粘贴视频号分享链接即可提取" if ffmpeg_ready else "需要安装或配置 FFmpeg",
        }

    # 识别模型的状态由 /api/models 单独提供，这里只列内容来源。
    return [
        {
            "id": "local",
            "name": "本地文件",
            "status": "ready" if ffmpeg_ready else "needs_setup",
            "detail": "FFmpeg 已就绪" if ffmpeg_ready else "需要安装或配置 FFmpeg",
        },
        link_connector("bilibili", "B站", supports_subtitle=True),
        link_connector("douyin", "抖音", supports_subtitle=False),
        # 快手、小红书都自己读移动端分享页：游客就能解析，不需要 yt-dlp 和登录态
        {
            "id": "kuaishou",
            "name": "快手",
            "status": "ready" if ffmpeg_ready else "needs_setup",
            "detail": "支持公开分享链接：直接读取视频音轨"
            if ffmpeg_ready
            else "需要安装或配置 FFmpeg",
        },
        {
            "id": "xiaohongshu",
            "name": "小红书",
            "status": "ready" if ffmpeg_ready else "needs_setup",
            "detail": "公开视频无需登录，粘贴链接即可提取"
            if ffmpeg_ready
            else "需要安装或配置 FFmpeg",
        },
        wechat_connector(),
    ]


@router.get("/settings")
def get_settings(session: SessionDep) -> dict[str, object]:
    return read_settings(session)


@router.get("/summary-providers", response_model=SummaryProviderCatalogRead)
def summary_providers() -> SummaryProviderCatalogRead:
    """总结用的服务商预设：界面拿它渲染下拉，选中后自动带出接口地址与默认模型。"""

    return SummaryProviderCatalogRead(
        default=DEFAULT_PROVIDER_ID,
        providers=[
            SummaryProviderRead(
                id=spec.id,
                label=spec.label,
                base_url=spec.base_url,
                model=spec.model,
                key_url=spec.key_url,
                hint=spec.hint,
            )
            for spec in list_providers()
        ],
    )


@router.patch("/settings")
def patch_settings(
    payload: SettingPatch,
    session: SessionDep,
) -> dict[str, object]:
    """保存设置。填了新的总结 Key 时顺手校验一次，把结果一起回给前端。"""

    updated = update_settings(session, payload)
    if payload.deepseek_api_key:
        logger.info("收到总结 Key：长度 %s", len(payload.deepseek_api_key.strip()))
        probe = verify_summary_api_key(session, payload.deepseek_api_key.strip())
        updated["summary_key_check"] = {
            "ok": probe.ok,
            "message": probe.message,
            "models": list(probe.models),
        }
    elif payload.deepseek_api_key == "":
        logger.info("收到清除总结 Key 的请求")
    return updated


@router.post("/settings/verify-summary", response_model=ApiKeyCheckRead)
def verify_summary(session: SessionDep) -> ApiKeyCheckRead:
    """校验当前生效的总结 Key，并顺带把接口报回来的模型清单给前端。"""

    key = effective_deepseek_api_key(session).strip()
    if not key:
        return ApiKeyCheckRead(
            ok=False,
            message=f"还没有配置 {summary_provider_label(session)} API Key",
        )
    probe = verify_summary_api_key(session, key)
    return ApiKeyCheckRead(ok=probe.ok, message=probe.message, models=list(probe.models))


def _jobs_with_remaining(session: Session, jobs: list[Job]) -> list[JobRead]:
    """给列表里的活动任务补一个「还要等多久」的粗估；算不出来或已结束的留空。"""

    book = EstimateBook.from_session(session)
    now = datetime.now(UTC)
    payloads: list[JobRead] = []
    for job in jobs:
        payload = JobRead.model_validate(job)
        if job.status in ACTIVE_JOB_STATUSES:
            estimate = book.for_link(job.platform, model_id=job.requested_model_id)
            elapsed = (now - job.created_at).total_seconds()
            payload.remaining_seconds = max(0.0, round(estimate.total - elapsed, 1))
        payloads.append(payload)
    return payloads


@router.get("/summary-options")
def summary_options() -> dict[str, object]:
    """选项目录：文档类型、章节积木、详细程度、时间戳、语气风格、输出语言、附加产出。"""

    return options_catalog()


@router.get("/summary-status", response_model=SummaryStatusRead)
def summary_status(session: SessionDep) -> SummaryStatusRead:
    """前端据此提示用户「Key 配了没」，没配时给出引导。"""

    ready = bool(effective_deepseek_api_key(session).strip())
    provider_id = read_summary_provider(session)
    spec = get_provider(provider_id) or get_provider(DEFAULT_PROVIDER_ID)
    label = spec.label if spec else DEFAULT_PROVIDER_ID
    return SummaryStatusRead(
        ready=ready,
        model=effective_summary_model(session),
        env_file=str(settings.env_file_path),
        message=(
            f"已配置 {label}，提交后会自动生成总结文档"
            if ready
            else summary_key_missing_message(session)
        ),
        provider=provider_id,
        provider_label=label,
        base_url=effective_summary_base_url(session),
        key_url=spec.key_url if spec else None,
    )


@router.post("/jobs/{job_id}/retry-summary", response_model=JobRead)
def retry_summary(job_id: str, session: SessionDep) -> Job:
    """只重跑总结阶段：文案已经在库里，不重新下载、也不重新识别。"""

    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    # 先把要处理的那条找出来，才能按它的时长过额度门
    require_quota(_document_seconds(job.document))
    ensure_summary_ready(session)
    if not job.document_id:
        raise HTTPException(status_code=400, detail="这条任务还没有文案，无法只重试总结")
    job.status = JobStatus.QUEUED.value
    job.stage = JobStage.SUMMARIZING.value
    job.progress = 90
    job.message = "等待重新生成总结"
    job.error_code = None
    job.error_message = None
    session.commit()
    session.refresh(job)
    return job


def _knowledge_task_read(task: KnowledgeAskTask) -> KnowledgeTaskRead:
    steps = [
        KnowledgeStepRead.model_validate(item)
        for item in json.loads(task.steps_json or "[]")
    ]
    result = (
        KnowledgeAnswerRead.model_validate(json.loads(task.result_json))
        if task.result_json
        else None
    )
    return KnowledgeTaskRead(
        id=task.id,
        status=task.status,
        progress=task.progress,
        message=task.message,
        prompt_tokens=task.prompt_tokens or 0,
        completion_tokens=task.completion_tokens or 0,
        steps=steps,
        result=result,
        error_message=task.error_message,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


@router.post("/knowledge/preflight", response_model=KnowledgePreflightRead)
def knowledge_preflight(
    payload: KnowledgeAskRequest, session: SessionDep
) -> KnowledgePreflightRead:
    """提问前给一个 token 量级；不调用模型，也不消耗额度。"""

    require_login()
    if not payload.summary_ids and not payload.links:
        raise HTTPException(
            status_code=400, detail="请至少选择一篇总结稿，或输入一条视频链接"
        )
    deep = payload.agent_mode == "deep"
    knowledge_base, missing = build_knowledge_base(
        session,
        payload.summary_ids,
        payload.links,
        include_visual=deep,
        include_memory=deep,
    )
    if missing:
        preview = "、".join(item[:80] for item in missing[:5])
        raise HTTPException(
            status_code=422,
            detail=(
                f"这些链接还没有提取文案：{preview}。"
                "请先在工作台提取，或改用已经生成的总结稿"
            ),
        )
    if not knowledge_base.sources or not knowledge_base.chunks:
        raise HTTPException(status_code=400, detail="选中的素材里没有可检索的内容")
    estimate = estimate_knowledge_tokens(
        payload.question,
        knowledge_base,
        agent_mode=payload.agent_mode,
    )
    return KnowledgePreflightRead(
        estimated_prompt_tokens=estimate.prompt_tokens,
        estimated_completion_tokens=estimate.completion_tokens,
        estimated_low_tokens=estimate.low_tokens,
        estimated_high_tokens=estimate.high_tokens,
        estimated_total_tokens=estimate.total_tokens,
        source_count=len(knowledge_base.sources),
        word_count=sum(len(chunk.text) for chunk in knowledge_base.chunks),
    )


@router.post(
    "/knowledge/tasks",
    response_model=KnowledgeTaskRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_knowledge_ask_task(
    payload: KnowledgeAskRequest, session: SessionDep
) -> KnowledgeTaskRead:
    """创建一条知识提问任务；前端轮询进度，不等待长请求。"""

    require_quota()
    ensure_summary_ready(session)
    if not payload.summary_ids and not payload.links:
        raise HTTPException(
            status_code=400, detail="请至少选择一篇总结稿，或输入一条视频链接"
        )
    deep = payload.agent_mode == "deep"
    knowledge_base, missing = build_knowledge_base(
        session,
        payload.summary_ids,
        payload.links,
        include_visual=deep,
        include_memory=deep,
    )
    if missing:
        preview = "、".join(item[:80] for item in missing[:5])
        raise HTTPException(
            status_code=422,
            detail=(
                f"这些链接还没有提取文案：{preview}。"
                "请先在工作台提取，或改用已经生成的总结稿"
            ),
        )
    if not knowledge_base.sources or not knowledge_base.chunks:
        raise HTTPException(status_code=400, detail="选中的素材里没有可检索的内容")

    task = knowledge_tasks.create_knowledge_task(
        session,
        question=payload.question,
        summary_ids=payload.summary_ids,
        links=payload.links,
        agent_mode=payload.agent_mode,
    )
    knowledge_tasks.start_knowledge_task(task.id, workspace_key())
    return _knowledge_task_read(task)


@router.get("/knowledge/tasks/{task_id}", response_model=KnowledgeTaskRead)
def get_knowledge_ask_task(task_id: str, session: SessionDep) -> KnowledgeTaskRead:
    task = session.get(KnowledgeAskTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="提问任务不存在")
    return _knowledge_task_read(task)


@router.post("/knowledge/ask", response_model=KnowledgeAnswerRead)
def knowledge_ask(payload: KnowledgeAskRequest, session: SessionDep) -> KnowledgeAnswerRead:
    """知识询问：只允许在用户选定的总结稿 / 视频文案里检索与作答。"""

    require_quota()
    ensure_summary_ready(session)
    if not payload.summary_ids and not payload.links:
        raise HTTPException(
            status_code=400, detail="请至少选择一篇总结稿，或输入一条视频链接"
        )
    deep = payload.agent_mode == "deep"
    knowledge_base, missing = build_knowledge_base(
        session,
        payload.summary_ids,
        payload.links,
        include_visual=deep,
        include_memory=deep,
    )
    if missing:
        preview = "、".join(item[:80] for item in missing[:5])
        raise HTTPException(
            status_code=422,
            detail=(
                f"这些链接还没有提取文案：{preview}。"
                "请先在工作台提取，或改用已经生成的总结稿"
            ),
        )
    if not knowledge_base.sources or not knowledge_base.chunks:
        raise HTTPException(status_code=400, detail="选中的素材里没有可检索的内容")
    try:
        result = ask_knowledge(
            build_knowledge_provider(session),
            payload.question,
            knowledge_base,
            agent_mode=payload.agent_mode,
        )
    except DeepSeekError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return KnowledgeAnswerRead(
        answer=result.answer,
        answer_html=result.answer_html,
        sources=[
            KnowledgeSourceRead(
                id=source.id,
                kind=source.kind,
                title=source.title,
                ref=source.ref,
                platform=source.platform,
                source_count=source.source_count,
                word_count=source.word_count,
            )
            for source in result.sources
        ],
        citations=[
            KnowledgeCitationRead(
                source_id=item.source_id,
                title=item.title,
                kind=item.kind,
                timecode=item.timecode,
            )
            for item in result.citations
        ],
        conflicts=result.conflicts,
        review_note=result.review_note,
        steps=[
            KnowledgeStepRead(label=step.label, detail=step.detail)
            for step in result.steps
        ],
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        duration_seconds=result.duration_seconds,
        rounds=result.rounds,
        agent_mode=result.agent_mode,
        evidence=result.evidence,
        memory_used=result.memory_used,
        fallback_notes=result.fallback_notes,
    )


def _summary_or_404(session: Session, summary_id: str) -> SummaryDocument:
    summary = session.get(SummaryDocument, summary_id)
    if summary is None:
        raise HTTPException(status_code=404, detail="总结文档不存在")
    return summary


def _summary_payload(session: Session, summary: SummaryDocument) -> SummaryDetail:
    document = session.get(Document, summary.document_id)
    try:
        options = json.loads(summary.options or "{}")
    except ValueError:
        options = {}
    try:
        agent_trace = json.loads(summary.agent_trace or "[]")
    except ValueError:
        agent_trace = []
    try:
        quality_report = json.loads(summary.quality_report or "{}")
    except ValueError:
        quality_report = {}
    sources: list[SummarySourceRead] = []
    for link in sorted(summary.sources, key=lambda item: item.position):
        source = session.get(Document, link.document_id)
        if source is None:
            continue
        sources.append(
            SummarySourceRead(
                document_id=source.id,
                title=source.title,
                platform=source.platform,
                duration_seconds=source.duration_seconds,
                word_count=source.word_count,
            )
        )
    if not sources and document is not None:
        sources.append(
            SummarySourceRead(
                document_id=document.id,
                title=document.title,
                platform=document.platform,
                duration_seconds=document.duration_seconds,
                word_count=document.word_count,
            )
        )
    payload = SummaryRead.model_validate(summary).model_dump()
    payload.update(
        {
            "content_html": summary.content_html,
            "content_markdown": summary.content_markdown,
            "options": options,
            "document_title": document.title if document else "",
            "source_title": document.title if document else "",
            "platform": document.platform if document else "unknown",
            "sources": sources,
            "has_previous_version": bool(summary.revisions),
            "agent_trace": agent_trace if isinstance(agent_trace, list) else [],
            "quality_report": quality_report if isinstance(quality_report, dict) else {},
        }
    )
    return SummaryDetail(**payload)


@router.get("/summaries", response_model=Page[SummaryRead])
def list_summaries(
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    doc_type: Annotated[str | None, Query(max_length=64)] = None,
    merged: Annotated[bool | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
) -> Page[SummaryRead]:
    """总结文档列表：按生成时间倒序，可按文档类型筛选、按标题与正文搜索。"""

    statement = select(SummaryDocument)
    if doc_type:
        statement = statement.where(SummaryDocument.doc_type == doc_type)
    if merged is not None:
        merged_ids = (
            select(SummarySource.summary_id)
            .group_by(SummarySource.summary_id)
            .having(func.count(SummarySource.id) > 1)
        )
        statement = statement.where(
            SummaryDocument.id.in_(merged_ids)
            if merged
            else SummaryDocument.id.not_in(merged_ids)
        )
    if q:
        pattern = f"%{q}%"
        statement = statement.where(
            or_(
                SummaryDocument.title.like(pattern),
                SummaryDocument.content_markdown.like(pattern),
            )
        )
    try:
        rows, next_cursor = fetch_page(
            session,
            statement,
            SummaryDocument.created_at,
            SummaryDocument.id,
            limit=limit,
            cursor=cursor,
        )
    except InvalidCursor as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 行是「总结稿」，但列表还要说清它来自哪条视频：一次把涉及的文案查出来，
    # 不要每行再补一次查询。
    document_ids = {row.document_id for row in rows}
    documents = (
        {
            document.id: document
            for document in session.scalars(
                select(Document).where(Document.id.in_(document_ids))
            )
        }
        if document_ids
        else {}
    )
    items = []
    for row in rows:
        document = documents.get(row.document_id)
        items.append(
            SummaryRead.model_validate(row).model_copy(
                update={
                    "source_title": document.title if document else "",
                    "platform": document.platform if document else "unknown",
                }
            )
        )
    return Page(items=items, next_cursor=next_cursor)


@router.get("/summaries/{summary_id}", response_model=SummaryDetail)
def summary_detail(summary_id: str, session: SessionDep) -> SummaryDetail:
    return _summary_payload(session, _summary_or_404(session, summary_id))


@router.put("/summaries/{summary_id}/content", response_model=SummaryDetail)
def update_summary_content(
    summary_id: str, payload: SummaryContentWrite, session: SessionDep
) -> SummaryDetail:
    """保存富文本正文；Markdown 同步重算，导出与搜索都照它走。"""

    summary = _summary_or_404(session, summary_id)
    summary.content_html = payload.html
    summary.content_markdown = html_to_markdown(payload.html)
    session.commit()
    return _summary_payload(session, summary)


@router.put("/summaries/{summary_id}", response_model=SummaryDetail)
def update_summary_title(
    summary_id: str, payload: SummaryTitleWrite, session: SessionDep
) -> SummaryDetail:
    summary = _summary_or_404(session, summary_id)
    summary.title = payload.title
    session.commit()
    return _summary_payload(session, summary)


@router.post("/summaries/{summary_id}/restore", response_model=SummaryDetail)
def restore_summary_version(summary_id: str, session: SessionDep) -> SummaryDetail:
    """恢复覆盖式合并前自动留下的那一版。"""

    summary = _summary_or_404(session, summary_id)
    if not summary.revisions:
        raise HTTPException(status_code=400, detail="没有可恢复的上一版")
    revision = summary.revisions[-1]
    if not revision.content_html.strip() and not revision.content_markdown.strip():
        raise HTTPException(status_code=400, detail="上一版是空的，无法恢复")
    summary.title = revision.title or summary.title
    summary.content_html = revision.content_html
    summary.content_markdown = revision.content_markdown
    session.delete(revision)
    session.commit()
    return _summary_payload(session, summary)


@router.delete("/summaries/{summary_id}")
def remove_summary(summary_id: str, session: SessionDep) -> dict[str, str | bool]:
    summary = _summary_or_404(session, summary_id)
    record_deletion(session, kind="summary", remote_key=summary.id)
    # 任务上的引用一并清掉，免得留下指向已删文档的悬空 id
    session.execute(
        update(Job).where(Job.summary_document_id == summary_id).values(summary_document_id=None)
    )
    session.delete(summary)
    session.commit()
    return {"id": summary_id, "removed": True}


@router.post(
    "/summaries/{summary_id}/regenerate",
    response_model=JobRead,
    status_code=status.HTTP_201_CREATED,
)
def regenerate_summary(
    summary_id: str, payload: SummaryRegenerateRequest, session: SessionDep
) -> Job:
    """换一套选项重新生成：产出新文档，旧稿保留，便于对照。"""

    summary = _summary_or_404(session, summary_id)
    document = session.get(Document, summary.document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="来源文案不存在")
    # 重新生成也是一次消耗：按这条视频的时长过额度门
    require_quota(_document_seconds(document))
    ensure_summary_ready(session)
    source_ids = [
        link.document_id
        for link in sorted(summary.sources, key=lambda item: item.position)
    ]
    merged = len(source_ids) > 1
    job = Job(
        document_id=document.id,
        platform=document.platform,
        source_type=document.source_type,
        source_value=document.source_value,
        status=JobStatus.QUEUED.value,
        # 文案已经在库里，worker 会跳过提取与识别，直接进总结阶段
        stage=JobStage.SUMMARIZING.value,
        progress=90,
        message="等待重新生成总结",
        summary_options=json.dumps(payload.summary_options.to_options().as_dict(), ensure_ascii=False),
        # 合并稿重新生成：把这批素材原样再合成一篇，不会退化成只读第一条视频
        summary_title=summary.title if merged else None,
        summary_source_ids=json.dumps(source_ids, ensure_ascii=False) if merged else None,
        summary_agent_mode=payload.summary_agent_mode,
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


@router.get("/memories", response_model=list[MemoryItemRead])
def get_agent_memories(
    session: SessionDep,
    status: Annotated[str | None, Query(max_length=16)] = None,
    document_id: Annotated[str | None, Query(max_length=36)] = None,
) -> list[MemoryItemRead]:
    return [
        MemoryItemRead.model_validate(item)
        for item in list_agent_memories(
            session, status=status, document_id=document_id, limit=200
        )
    ]


@router.post("/memories/{memory_id}/confirm", response_model=MemoryItemRead)
def confirm_agent_memory_endpoint(memory_id: str, session: SessionDep) -> MemoryItemRead:
    item = confirm_agent_memory(session, memory_id)
    if item is None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    return MemoryItemRead.model_validate(item)


@router.delete("/memories/{memory_id}")
def delete_agent_memory_endpoint(memory_id: str, session: SessionDep) -> dict[str, object]:
    if not delete_agent_memory(session, memory_id):
        raise HTTPException(status_code=404, detail="记忆不存在")
    return {"id": memory_id, "removed": True}


def _attachment(
    content: bytes,
    media_type: str,
    filename: str,
    *,
    inline: bool = False,
) -> Response:
    """带中文文件名的下载响应：文件名按 RFC 5987 编码，浏览器才不会乱码。

    `inline=True` 时给预览用：PDF 会在浏览器里直接渲染出真实页面（A4、页边距、分页），
    这样「预览」就是「导出文件」本身，而不是另画一个像它的界面。
    """

    disposition = "inline" if inline else "attachment"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/summaries/{summary_id}/export")
def download_summary_export(
    summary_id: str,
    session: SessionDep,
    file_format: Annotated[str, Query(alias="format")] = "docx",
    inline: Annotated[bool, Query()] = False,
) -> Response:
    """导出总结稿：Word 或 PDF，随点随生成，不长期落盘。"""

    summary = _summary_or_404(session, summary_id)
    document = session.get(Document, summary.document_id)
    try:
        content, media_type, extension = export_summary(
            summary,
            document_title=document.title if document else "未命名文案",
            platform=document.platform if document else "unknown",
            file_format=file_format,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except PdfExportError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return _attachment(content, media_type, f"{summary.title}.{extension}", inline=inline)
