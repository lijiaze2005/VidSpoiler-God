import hashlib
import json
import logging
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.application.exporters import documents_as_zip
from app.application.pagination import encode_cursor, fetch_page
from app.application.platforms import detect_platform, extract_source_url
from app.application.polishing import PolishedTranscript, looks_punctuated, polish_lines
from app.application.sync_service import record_deletion
from app.application.text_formatting import join_paragraph, reflow_segments
from app.config import settings
from app.domain import EngineUnavailableError, JobStage, JobStatus, ModelEngine
from app.infrastructure import punctuation
from app.infrastructure.cover_store import delete_cover
from app.infrastructure.credential_store import CredentialError, protect_secret, reveal_secret
from app.infrastructure.model_catalog import get_spec
from app.infrastructure.models import (
    AppSetting,
    Document,
    Job,
    JobBatch,
    SummaryDocument,
    SummarySource,
    TranscriptSegment,
    new_id,
)
from app.infrastructure.provider_catalog import (
    DEFAULT_PROVIDER_ID,
    get_provider,
    is_official_deepseek,
    provider_label,
)
from app.schemas import (
    AuthorSummary,
    JobBatchCreate,
    JobBatchDetailRead,
    JobBatchPreflightItem,
    JobBatchPreflightRead,
    JobBatchRead,
    JobCreate,
    JobRead,
    SegmentWrite,
    SettingPatch,
    SummaryOptionsPayload,
)

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from app.infrastructure.deepseek import ApiKeyProbe

# 段落之间的空行（含只有空白字符的行）
_BLANK_LINE_RE = re.compile(r"\n[ \t]*\n")

DEFAULT_SETTINGS = {
    "theme": "system",
    "default_model": "sensevoice-small",
    # 平台字幕（尤其 B站 AI 字幕）整段没有标点，读起来远不如识别结果；
    # 默认走识别，需要时可以在设置里开回来，届时文案按字幕原样一行一句展示。
    "prefer_subtitle": "false",
    "keep_media": "false",
    "storage_path": "",
    # 兜底解析接口的 API Key：加密后存在同一张设置表里，读取时只回传「是否已配置」
    "fallback_api_key": "",
    # 启动时自动查一次新版本（受 update_check_interval_hours 节流）
    "auto_check_update": "true",
    # 用户点过「跳过此版本」的版本号；只影响提示，不影响检查结果本身
    "ignored_version": "",
}

# 兜底解析（第三方聚合接口）的 Key 设置项：只写不读，明文不出后端
FALLBACK_API_KEY_SETTING = "fallback_api_key"
# DeepSeek（AI 总结）的 Key：用户在前端填写，DPAPI 加密存本机；优先级高于 .env.local
DEEPSEEK_API_KEY_SETTING = "deepseek_api_key"
# 总结用的服务商与地址：空字符串表示「跟随预设 / 环境变量」，落库的才是用户手填的
SUMMARY_PROVIDER_SETTING = "summary_provider"
SUMMARY_BASE_URL_SETTING = "summary_base_url"
SUMMARY_MODEL_SETTING = "summary_model"

# 旧版本存的是 auto / fast / accurate，读取时映射到具体模型，避免升级后设置失效。
LEGACY_MODE_MODELS = {
    "auto": "sensevoice-small",
    "fast": "sensevoice-small",
    "accurate": "faster-whisper-small",
}


def _build_job(
    payload: JobCreate,
    *,
    batch_position: int | None = None,
) -> Job:
    # 用户经常把整段分享文案贴进来，先取出其中的链接再判定平台
    source = (
        extract_source_url(payload.source)
        if payload.source_type == "url"
        else payload.source
    )
    platform = detect_platform(payload.source_type, source)
    mode = payload.mode
    if payload.model_id:
        spec = get_spec(payload.model_id)
        if spec is not None:
            # mode 是给旧逻辑和列表展示用的，按所选模型的引擎推导，保证含义一致
            mode = "accurate" if spec.engine == ModelEngine.FASTER_WHISPER else "fast"
    # 队列里的名字用任务 ID 的前 8 位：链接和整段分享文案又长又乱，从内容推导的名字
    # 也不可靠（同平台同域名的链接会重名）。短 ID 唯一、稳定，能和日志、批次详情对上，
    # 识别出文案标题后界面会换成真正的标题。
    # 本地文件例外：磁盘路径带随机前缀，界面上按文件名显示更可读，没必要换成 ID。
    job_id = new_id()
    return Job(
        id=job_id,
        batch_position=batch_position,
        display_name=job_id[:8] if payload.source_type == "url" else None,
        platform=platform.value,
        source_type=payload.source_type,
        source_value=source,
        mode=mode,
        requested_model_id=payload.model_id,
        prefer_subtitle=payload.prefer_subtitle,
        status=JobStatus.QUEUED.value,
        stage=JobStage.WAITING.value,
        progress=0,
        message="已加入本地任务队列",
        # 选项在这里定稿成快照：以后选项目录改了，历史任务仍能还原当时的要求
        summary_options=json.dumps(
            payload.summary_options.to_options().as_dict(), ensure_ascii=False
        ),
        summary_title=payload.summary_title,
        summary_target_id=payload.summary_target_id,
        summary_output=payload.summary_output,
        summary_agent_mode=payload.summary_agent_mode,
    )


def create_job(session: Session, payload: JobCreate) -> Job:
    if payload.summary_target_id:
        require_summary_target(session, payload.summary_target_id)
    job = _build_job(payload)
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


class JobBatchValidationError(Exception):
    """批次里有重复、空白或不支持的平台链接。"""


class JobBatchIdempotencyConflict(Exception):
    """相同幂等键被用于另一份批次内容。"""


class JobBatchControlError(Exception):
    """批次当前状态不允许执行请求的控制动作。"""


class SummaryTargetError(Exception):
    """要并入的总结稿不存在、还没生成完成，或与当前总结方式冲突。"""


def require_summary_target(session: Session, summary_id: str) -> SummaryDocument:
    """要并入的总结必须存在：宁可提交前 422，也不要跑完提取才发现没处可并。"""

    summary = session.get(SummaryDocument, summary_id)
    if summary is None:
        raise SummaryTargetError("要并入的总结稿不存在或已被删除，请重新选择")
    if summary.status != "ready":
        raise SummaryTargetError("要并入的总结稿还没生成完成，请换一份或稍后再试")
    return summary


def preflight_job_batch(sources: list[str]) -> JobBatchPreflightRead:
    """逐行规范化批量链接，并明确标出重复项与不支持项。"""

    items: list[JobBatchPreflightItem] = []
    seen: set[str] = set()
    for position, raw_source in enumerate(sources, start=1):
        raw = raw_source.strip()
        normalized = extract_source_url(raw) if raw else ""
        platform = detect_platform("url", normalized)
        if not raw or len(raw) > 4000 or platform.value == "unknown":
            message = "链接为空或不是当前支持的平台"
            if len(raw) > 4000:
                message = "单条分享文案不能超过 4000 个字符"
            items.append(
                JobBatchPreflightItem(
                    position=position,
                    raw_source=raw,
                    normalized_source=normalized or None,
                    platform=platform.value,
                    status="unsupported",
                    message=message,
                )
            )
            continue
        if normalized in seen:
            items.append(
                JobBatchPreflightItem(
                    position=position,
                    raw_source=raw,
                    normalized_source=normalized,
                    platform=platform.value,
                    status="duplicate",
                    message="与批次中的前一条链接重复",
                )
            )
            continue
        seen.add(normalized)
        items.append(
            JobBatchPreflightItem(
                position=position,
                raw_source=raw,
                normalized_source=normalized,
                platform=platform.value,
                status="valid",
                message="可以加入批次",
            )
        )

    valid_count = sum(item.status == "valid" for item in items)
    duplicate_count = sum(item.status == "duplicate" for item in items)
    unsupported_count = sum(item.status == "unsupported" for item in items)
    return JobBatchPreflightRead(
        total_count=len(items),
        valid_count=valid_count,
        duplicate_count=duplicate_count,
        unsupported_count=unsupported_count,
        can_submit=valid_count == len(items),
        items=items,
    )


def _batch_fingerprint(payload: JobBatchCreate, normalized_sources: list[str]) -> str:
    canonical = json.dumps(
        {
            "title": (payload.title or "").strip(),
            "sources": normalized_sources,
            "mode": payload.mode,
            "model_id": payload.model_id,
            "prefer_subtitle": payload.prefer_subtitle,
            "summary_mode": payload.summary_mode,
            "summary_title": payload.summary_title,
            "summary_target_id": payload.summary_target_id,
            "summary_output": payload.summary_output,
            "summary_agent_mode": payload.summary_agent_mode,
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def get_job_batch(session: Session, batch_id: str) -> JobBatch | None:
    stmt = (
        select(JobBatch)
        .options(selectinload(JobBatch.jobs))
        .where(JobBatch.id == batch_id)
    )
    return session.scalar(stmt)


def list_jobs(
    session: Session,
    *,
    standalone: bool = False,
    statuses: list[str] | None = None,
    limit: int,
    cursor: str | None,
) -> tuple[list[Job], str | None]:
    """任务列表：按创建时间倒序分页。

    筛选必须在服务端做，理由和文案库一样：分页之后前端只有一页数据，
    本地过滤就变成「只筛这一页」，用户会以为队列里只有这几条。

    - `standalone=True` 只回不属于任何批次的任务（队列页把它们与批次卡片分开展示）。
    - `statuses` 收状态白名单（界面上的「进行中 / 已完成 / 失败」）。
    """

    stmt = select(Job)
    if standalone:
        stmt = stmt.where(Job.batch_id.is_(None))
    if statuses:
        stmt = stmt.where(Job.status.in_(statuses))
    return fetch_page(session, stmt, Job.created_at, Job.id, limit=limit, cursor=cursor)


# 批次状态是「算出来」的：控制位（暂停 / 取消）在批次上，完成 / 失败在子任务上，
# 库里没有这一列。所以按状态筛选时条件下推不到 SQL，只能取出行逐条算（见下）。
#
# 一次扫多少行**原始**批次：不按 limit 走，因为 limit 是匹配结果的条数，
# 命中率低时要扫更多原始行才能凑够一页。
_BATCH_SCAN_CHUNK = 64
# 一轮筛选最多扫多少行：极端情况下（库里几千个批次、只有最早那条匹配）不能无限
# 往下翻，到上限就先把已凑到的返回，游标接着往下走，用户继续点「加载更多」。
_MAX_BATCH_SCAN = 1000


def _batch_counts(batch: JobBatch) -> dict[str, int]:
    return {
        status: sum(job.status == status for job in batch.jobs)
        for status in ("queued", "running", "completed", "failed", "cancelled")
    }


def _derive_batch_status(batch: JobBatch, counts: dict[str, int]) -> str:
    total = batch.expected_count
    terminal_count = counts["completed"] + counts["failed"] + counts["cancelled"]
    if batch.control_status == "cancelled":
        return "cancelled"
    if batch.control_status == "paused" and (counts["queued"] or counts["running"]):
        return "paused"
    if counts["running"]:
        return "running"
    if counts["queued"]:
        # 暂停过后又有子任务跑完，说明这个批次推进过，不该退回「等待中」
        return "running" if terminal_count else "queued"
    # 子任务都结束了，但整批合并总结还在跑：批次仍算「进行中」，
    # 否则前端会停止轮询，用户看到的是一张完成态卡片、却永远等不到那篇稿子
    if batch.summary_mode == "merge" and terminal_count == total:
        if batch.summary_status in {"pending", "running"}:
            return "running"
        if batch.summary_status == "failed":
            return "partial_failed" if counts["completed"] else "failed"
    if counts["completed"] == total:
        return "completed"
    if counts["completed"] and (counts["failed"] or counts["cancelled"]):
        return "partial_failed"
    if counts["failed"]:
        return "failed"
    return "cancelled"


def batch_status(batch: JobBatch) -> str:
    """批次对外的状态（派生值）。

    只留这一份推导：详情序列化与列表筛选都走它，否则「筛出来的批次」和
    「卡片上显示的状态」会变成两套口径。
    """
    return _derive_batch_status(batch, _batch_counts(batch))


def list_job_batches(
    session: Session,
    *,
    statuses: list[str] | None = None,
    limit: int,
    cursor: str | None,
) -> tuple[list[JobBatch], str | None]:
    """批次列表：按创建时间倒序分页，可先按状态筛选。

    子任务一并取出（selectinload）：队列页展开批次时要立刻显示每一条，
    一个批次最多 50 条，天然有界，不会把分页的意义抵消掉。

    不筛状态时就是普通游标分页，条件直接下推到 SQL（绝大多数请求走这条路径）。

    给了 statuses 时要绕一下：状态是算出来的（见 batch_status），SQL 里没有它，
    只能按游标顺序往下扫、逐条算、匹配的留下，凑够 limit 条就停。关键是**回传的
    游标指向「最后一条返回的批次」，而不是「最后扫过的那一行」**——同一个分片里
    匹配的比 limit 多时，多出来的会在下一页被重新扫到，不会漏；重复扫的只是这一轮
    跳过的行，代价可以忽略。反过来若按「扫过的位置」回传，那些多出来的匹配项就被
    直接跳过了。

    这样筛选和分页都不会把结果吃掉，代价是「命中率越低、一次扫描越多」。
    """

    stmt = select(JobBatch).options(selectinload(JobBatch.jobs))
    if not statuses:
        return fetch_page(
            session, stmt, JobBatch.created_at, JobBatch.id, limit=limit, cursor=cursor
        )

    wanted = set(statuses)
    matched: list[JobBatch] = []
    scan_cursor = cursor
    scanned = 0
    reached_end = False
    while len(matched) < limit and scanned < _MAX_BATCH_SCAN:
        rows, chunk_cursor = fetch_page(
            session,
            stmt,
            JobBatch.created_at,
            JobBatch.id,
            limit=_BATCH_SCAN_CHUNK,
            cursor=scan_cursor,
        )
        if not rows:
            reached_end = True
            break
        scanned += len(rows)
        for batch in rows:
            if batch_status(batch) in wanted:
                matched.append(batch)
                if len(matched) >= limit:
                    break
        if chunk_cursor is None:
            # 库里再没有原始行了；但只有「这个分片也整个看完了」才算真的到底
            reached_end = len(matched) < limit
            break
        scan_cursor = chunk_cursor

    page = matched[:limit]
    if not page:
        # 一条都没匹配上：要么已经到底，要么到了扫描上限，让调用方接着往下翻
        return [], None if reached_end else scan_cursor
    if reached_end:
        return page, None
    last = page[-1]
    return page, encode_cursor(last.created_at, last.id)


def create_job_batch(
    session: Session,
    payload: JobBatchCreate,
    *,
    parent_batch_id: str | None = None,
) -> JobBatch:
    """用一次数据库事务创建批次和全部子任务。"""

    preflight = preflight_job_batch(payload.sources)
    if not preflight.can_submit:
        problem_positions = [str(item.position) for item in preflight.items if item.status != "valid"]
        raise JobBatchValidationError(
            f"第 {', '.join(problem_positions)} 条链接重复、为空或暂不支持，请修正后重试"
        )
    if payload.summary_target_id:
        if payload.summary_mode != "merge":
            raise JobBatchValidationError(
                "要并入已有总结时，请把总结方式选为「合并成一篇」"
            )
        require_summary_target(session, payload.summary_target_id)
    normalized_sources = [item.normalized_source or "" for item in preflight.items]
    fingerprint = _batch_fingerprint(payload, normalized_sources)
    existing = session.scalar(
        select(JobBatch)
        .options(selectinload(JobBatch.jobs))
        .where(JobBatch.client_request_id == payload.client_request_id)
    )
    if existing is not None:
        if existing.request_fingerprint != fingerprint:
            raise JobBatchIdempotencyConflict("该提交标识已用于另一份批次，请刷新后重试")
        return existing

    batch_id = new_id()
    batch = JobBatch(
        id=batch_id,
        # 批次名同样用 ID 前缀，不和内容绑定：批次里的第一条只是先后顺序，代表不了整批。
        title=(payload.title or "").strip() or f"批次 {batch_id[:8]}",
        kind="url",
        control_status="active",
        expected_count=len(normalized_sources),
        client_request_id=payload.client_request_id,
        request_fingerprint=fingerprint,
        parent_batch_id=parent_batch_id,
        summary_mode=payload.summary_mode,
        summary_title=payload.summary_title,
        summary_target_id=payload.summary_target_id,
        summary_output=payload.summary_output,
        summary_agent_mode=payload.summary_agent_mode,
        summary_status="pending" if payload.summary_mode == "merge" else "none",
        summary_progress=0,
        summary_message="等待全部视频提取完成" if payload.summary_mode == "merge" else None,
    )
    for position, item in enumerate(preflight.items, start=1):
        batch.jobs.append(
            _build_job(
                JobCreate(
                    source_type="url",
                    source=item.normalized_source or "",
                    mode=payload.mode,
                    model_id=payload.model_id,
                    prefer_subtitle=payload.prefer_subtitle,
                    summary_options=payload.summary_options,
                    summary_agent_mode=payload.summary_agent_mode,
                ),
                batch_position=position,
            )
        )
    session.add(batch)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        existing = session.scalar(
            select(JobBatch)
            .options(selectinload(JobBatch.jobs))
            .where(JobBatch.client_request_id == payload.client_request_id)
        )
        if existing is None:
            raise
        if existing.request_fingerprint != fingerprint:
            raise JobBatchIdempotencyConflict("该提交标识已用于另一份批次，请刷新后重试")
        return existing
    session.refresh(batch)
    return batch


def serialize_job_batch(batch: JobBatch, *, include_jobs: bool = False) -> JobBatchRead:
    counts = _batch_counts(batch)
    total = batch.expected_count
    terminal_count = counts["completed"] + counts["failed"] + counts["cancelled"]
    progress_units = terminal_count + sum(
        job.progress / 100 for job in batch.jobs if job.status == "running"
    )
    progress = round(progress_units / total * 100) if total else 0
    if batch.summary_mode == "merge" and terminal_count == total:
        # 视频都跑完只是 95%，剩下 5% 留给「合并成一篇」
        if batch.summary_status in {"pending", "running"}:
            progress = min(progress, 95)
        elif batch.summary_status == "done":
            progress = 100
    # 状态推导只此一处：列表筛选用的是同一个函数，两边不会走偏
    derived_status = _derive_batch_status(batch, counts)

    updated_at = max([batch.updated_at, *(job.updated_at for job in batch.jobs)])
    summary = JobBatchRead(
        id=batch.id,
        title=batch.title,
        kind=batch.kind,
        control_status=batch.control_status,
        status=derived_status,
        progress=progress,
        total_count=total,
        queued_count=counts["queued"],
        running_count=counts["running"],
        completed_count=counts["completed"],
        failed_count=counts["failed"],
        cancelled_count=counts["cancelled"],
        parent_batch_id=batch.parent_batch_id,
        summary_mode=batch.summary_mode or "separate",
        summary_title=batch.summary_title,
        summary_status=batch.summary_status or "none",
        summary_progress=batch.summary_progress or 0,
        summary_message=batch.summary_message,
        summary_id=batch.summary_document_id,
        summary_prompt_tokens=batch.summary_prompt_tokens or 0,
        summary_completion_tokens=batch.summary_completion_tokens or 0,
        summary_target_id=batch.summary_target_id,
        summary_output=batch.summary_output or "new",
        summary_agent_mode=batch.summary_agent_mode or "standard",
        created_at=batch.created_at,
        updated_at=updated_at,
    )
    if not include_jobs:
        return summary
    return JobBatchDetailRead(
        **summary.model_dump(),
        jobs=[JobRead.model_validate(job) for job in batch.jobs],
    )


def pause_job_batch(session: Session, batch: JobBatch) -> JobBatch:
    summary = serialize_job_batch(batch)
    if summary.status in {"completed", "failed", "partial_failed", "cancelled"}:
        raise JobBatchControlError("已结束的批次不能暂停")
    batch.control_status = "paused"
    session.commit()
    return batch


def resume_job_batch(session: Session, batch: JobBatch) -> JobBatch:
    if batch.control_status == "cancelled":
        raise JobBatchControlError("已取消的批次不能恢复")
    if serialize_job_batch(batch).status in {"completed", "failed", "partial_failed"}:
        raise JobBatchControlError("已结束的批次不能恢复")
    batch.control_status = "active"
    session.commit()
    return batch


def retry_batch_summary(session: Session, batch: JobBatch) -> JobBatch:
    """合并总结失败后重跑：只重跑这一步，已经提取好的文案不会重新下载。"""

    if batch.summary_mode != "merge":
        raise JobBatchControlError("这个批次没有合并总结")
    if batch.summary_status != "failed":
        raise JobBatchControlError("只有失败的合并总结可以重试")
    batch.summary_status = "pending"
    batch.summary_progress = 0
    batch.summary_message = "等待重试合并总结"
    batch.summary_document_id = None
    session.commit()
    return batch


def cancel_job_batch(session: Session, batch: JobBatch) -> JobBatch:
    if batch.control_status != "cancelled" and serialize_job_batch(batch).status in {
        "completed",
        "failed",
        "partial_failed",
    }:
        raise JobBatchControlError("已结束的批次不能取消")
    batch.control_status = "cancelled"
    for job in batch.jobs:
        if job.status in {"queued", "running"}:
            job.status = "cancelled"
            job.message = "批次已取消"
    session.commit()
    return batch


def retry_failed_job_batch(session: Session, batch: JobBatch) -> JobBatch:
    if any(job.status in {"queued", "running"} for job in batch.jobs):
        raise JobBatchControlError("批次还在处理中，结束后再重试失败项")
    failed_jobs = [job for job in batch.jobs if job.status == "failed"]
    if not failed_jobs:
        raise JobBatchControlError("这个批次没有失败任务")
    first_job = failed_jobs[0]
    merge = (batch.summary_mode or "separate") == "merge"
    return create_job_batch(
        session,
        JobBatchCreate(
            title=f"{batch.title[:294]}（重试）",
            sources=[job.source_value for job in failed_jobs],
            mode=first_job.mode,
            model_id=first_job.requested_model_id,
            prefer_subtitle=first_job.prefer_subtitle,
            # 重试也是一次生成：把原来的总结要求与合并方式带上，别悄悄回落成默认值
            summary_options=SummaryOptionsPayload.model_validate(
                json.loads(first_job.summary_options or "{}")
            ),
            summary_mode="merge" if merge else "separate",
            # 重试批次只合并这次重跑成功的条目，不再并进之前那份稿子，避免重复叠加
            summary_title=(f"{batch.summary_title or batch.title}（重试）" if merge else None),
            summary_target_id=None,
            summary_output="new",
            client_request_id=f"retry-{uuid4()}",
        ),
        parent_batch_id=batch.id,
    )


class JobRetryError(Exception):
    """原任务无法重试（例如本地文件已被清理）。"""


def retry_job(session: Session, job: Job) -> Job:
    """按原任务的输入与选项重新排一次队，省去用户重新粘贴链接。

    本地文件在任务结束时已清理，没法重试；链接任务复制参数重建即可。
    """

    if job.source_type == "file":
        raise JobRetryError("本地文件在任务结束后已清理，请重新导入文件")
    return create_job(
        session,
        JobCreate(
            source_type="url",
            source=job.source_value,
            mode=job.mode,
            model_id=job.requested_model_id,
            prefer_subtitle=job.prefer_subtitle,
            summary_options=SummaryOptionsPayload.model_validate(
                json.loads(job.summary_options or "{}")
            ),
            summary_title=job.summary_title,
            summary_target_id=job.summary_target_id,
            summary_output=job.summary_output,
        ),
    )


# 文案列表的排序白名单：只认这几个名字，不把列名透给外部。
# 值就是排序列，游标里按它的类型存放排序键（见 pagination.fetch_page）。
DOCUMENT_SORTS = {
    "updated": Document.updated_at,
    "created": Document.created_at,
    "words": Document.word_count,
}
DEFAULT_DOCUMENT_SORT = "updated"

# 作者列表一次最多回多少位：这是「用户关注的创作者数量」量级，不是内容量级。
# 封顶既保证不无界拉取，也不必为它再设计一套游标；超出的用 q 按名字搜。
MAX_AUTHOR_PAGE = 200
DEFAULT_AUTHOR_PAGE = 100


def list_documents(
    session: Session,
    *,
    query: str | None = None,
    platform: str | None = None,
    uploader: str | None = None,
    sort: str = DEFAULT_DOCUMENT_SORT,
    only_with_summary: bool = False,
    limit: int,
    cursor: str | None,
) -> tuple[list[Document], str | None]:
    """文案列表；关键词同时匹配标题、正文、作者与作品介绍，方便按记得的一句话找回文案。

    筛选与排序都在服务端做：分页之后只拿到一页数据，前端再过滤就变成「只筛当前这一页」，
    用户会以为库里只有这几条；排序同理，按字数排全库和排当前页是两回事。

    `only_with_summary` 给「总结文档」栏目用：没出稿的文案不进那个列表。
    """

    return fetch_page(
        session,
        _document_query(
            query=query,
            platform=platform,
            uploader=uploader,
            only_with_summary=only_with_summary,
        ),
        DOCUMENT_SORTS.get(sort, DOCUMENT_SORTS[DEFAULT_DOCUMENT_SORT]),
        Document.id,
        limit=limit,
        cursor=cursor,
    )


def _document_query(
    *,
    query: str | None = None,
    platform: str | None = None,
    uploader: str | None = None,
    only_with_summary: bool = False,
):
    """文案的筛选条件。

    列表与批量导出共用这一份：两边各写一套的话，会出现「列表看着筛过了、
    导出来却是全部」这种对不上的情况。
    """

    stmt = select(Document)
    if platform:
        stmt = stmt.where(Document.platform == platform)
    if uploader:
        stmt = stmt.where(Document.uploader == uploader)
    if only_with_summary:
        # 有稿子才算「这个栏目里的内容」：只有文案、稿子还没生成或生成失败的不列
        # 合并稿不算：它属于「合并稿」栏目，不是这条视频自己的单篇稿
        merged_ids = (
            select(SummarySource.summary_id)
            .group_by(SummarySource.summary_id)
            .having(func.count(SummarySource.id) > 1)
        )
        stmt = stmt.where(
            select(SummaryDocument.id)
            .where(
                SummaryDocument.document_id == Document.id,
                SummaryDocument.status == SUMMARY_READY,
                SummaryDocument.id.not_in(merged_ids),
            )
            .exists()
        )
    keyword = (query or "").strip()
    if keyword:
        matched_by_text = select(TranscriptSegment.document_id).where(
            TranscriptSegment.text.contains(keyword)
        )
        stmt = stmt.where(
            Document.title.contains(keyword)
            | Document.uploader.contains(keyword)
            | Document.description.contains(keyword)
            | Document.id.in_(matched_by_text)
        )
    return stmt


class DocumentExportError(Exception):
    """批量导出无法进行（当前筛选下没有文案，或超过单次上限）。"""


# 一次最多打包多少篇：再多就请按作者或平台分几次导出。
# 宁可明确报错，也不静默截断——用户不会去数压缩包里少没少。
MAX_EXPORT_DOCUMENTS = 2000

# 勾选导出一次最多多少篇：id 走查询串，而请求行长度有限（常见上限 8KB），
# 36 字符的 uuid 摊下来 100 篇是安全值。要更多就直接用筛选导出，那条路没有这个限制。
MAX_EXPORT_SELECTION = 100


def export_documents_bundle(
    session: Session,
    *,
    document_ids: list[str] | None = None,
    query: str | None = None,
    platform: str | None = None,
    uploader: str | None = None,
    sort: str = DEFAULT_DOCUMENT_SORT,
    file_format: str = "txt",
    only_with_summary: bool = False,
) -> bytes:
    """把文案打包成一个 zip：顺序与列表一致，每篇一个文件。

    两种取法：给了 document_ids 就只导这些（勾选导出），此时**其他筛选项忽略**——
    id 已经是明确指定，再叠一层筛选只会让人猜「到底听谁的」；没给就导当前筛选下的全部。
    """

    if document_ids:
        # 去重：同一个 id 传了两次，压缩包里也不该出现两份
        wanted = list(dict.fromkeys(document_ids))
        if len(wanted) > MAX_EXPORT_SELECTION:
            raise DocumentExportError(
                f"一次最多勾选导出 {MAX_EXPORT_SELECTION} 篇，更多请改用筛选导出"
            )
        # 只按 id 取：**不再叠加其他筛选项**。勾选是明确指定，再叠一层筛选会让
        # 「我明明勾了它，怎么没导出来」变成需要解释的事。
        stmt = select(Document).where(Document.id.in_(wanted)).limit(MAX_EXPORT_SELECTION)
    else:
        stmt = _document_query(
            query=query,
            platform=platform,
            uploader=uploader,
            only_with_summary=only_with_summary,
        )
        # 多取一篇用来判断有没有超限，比再查一次 count 便宜
        stmt = stmt.limit(MAX_EXPORT_DOCUMENTS + 1)

    documents = list(
        session.scalars(
            stmt.options(selectinload(Document.segments)).order_by(
                DOCUMENT_SORTS.get(sort, DOCUMENT_SORTS[DEFAULT_DOCUMENT_SORT]).desc(),
                Document.id.desc(),
            )
        )
    )
    if not documents:
        raise DocumentExportError(
            "选中的文案都已不存在，请刷新列表后重试"
            if document_ids
            else "当前筛选下没有可导出的文案"
        )
    if len(documents) > MAX_EXPORT_DOCUMENTS:
        raise DocumentExportError(
            f"一次最多导出 {MAX_EXPORT_DOCUMENTS} 篇，请按作者或平台分几次导出"
        )
    return documents_as_zip(documents, file_format=file_format)


# 总结稿的可展示状态：正在生成和生成失败的都不算「出了稿」
SUMMARY_READY = "ready"


@dataclass(frozen=True, slots=True)
class SummaryDigest:
    """一条文案最新那份成稿 + 份数，给「总结文档」栏目的一行用。"""

    id: str
    title: str
    count: int


def summary_digests(session: Session, document_ids: list[str]) -> dict[str, SummaryDigest]:
    """一批文案各自的最新成稿。

    一次查完再分组：列表一页二十行，逐行去问一次总结稿就是 N+1 次查询。
    """

    if not document_ids:
        return {}
    # 合并稿不参与「这条视频自己那份稿」：它可能挂在第一条素材上，
    # 但那是整批产出的另一类文档，混进来会让视频列表的入口指错地方。
    merged_ids = (
        select(SummarySource.summary_id)
        .group_by(SummarySource.summary_id)
        .having(func.count(SummarySource.id) > 1)
    )
    rows = session.execute(
        select(SummaryDocument.document_id, SummaryDocument.id, SummaryDocument.title)
        .where(
            SummaryDocument.document_id.in_(document_ids),
            SummaryDocument.status == SUMMARY_READY,
            SummaryDocument.id.not_in(merged_ids),
        )
        .order_by(SummaryDocument.created_at.desc(), SummaryDocument.id.desc())
    ).all()
    counts: dict[str, int] = {}
    newest: dict[str, tuple[str, str]] = {}
    for document_id, summary_id, title in rows:
        counts[document_id] = counts.get(document_id, 0) + 1
        # 已经排过序：第一次遇到的就是最新那份
        newest.setdefault(document_id, (summary_id, title))
    return {
        document_id: SummaryDigest(id=summary_id, title=title, count=counts[document_id])
        for document_id, (summary_id, title) in newest.items()
    }


def list_document_summaries(session: Session, document_id: str) -> list[SummaryDocument]:
    """同一条文案的全部成稿，新的在前；编辑页据此切换版本。"""

    merged_ids = (
        select(SummarySource.summary_id)
        .group_by(SummarySource.summary_id)
        .having(func.count(SummarySource.id) > 1)
    )
    return list(
        session.scalars(
            select(SummaryDocument)
            .where(
                SummaryDocument.document_id == document_id,
                SummaryDocument.status == SUMMARY_READY,
                SummaryDocument.id.not_in(merged_ids),
            )
            .order_by(SummaryDocument.created_at.desc(), SummaryDocument.id.desc())
        )
    )


def list_document_authors(
    session: Session,
    *,
    query: str | None = None,
    limit: int = DEFAULT_AUTHOR_PAGE,
) -> tuple[list[AuthorSummary], int]:
    """按作者聚合文案库：每位作者一条，带篇数、总字数与时间跨度。

    只统计有作者名的文案：本地文件、以及少数解析不到作者的作品没有这一项，
    归进一个空名字的分组没有意义。排序按篇数倒序、再按名字，结果稳定可复现。
    """

    conditions = [Document.uploader.is_not(None), Document.uploader != ""]
    keyword = (query or "").strip()
    if keyword:
        conditions.append(Document.uploader.contains(keyword))
    grouped = (
        select(
            Document.uploader.label("name"),
            func.count(Document.id).label("count"),
            func.coalesce(func.sum(Document.word_count), 0).label("total_words"),
            func.min(Document.created_at).label("first_at"),
            func.max(Document.updated_at).label("latest_at"),
        )
        .where(*conditions)
        .group_by(Document.uploader)
    )
    # 总数用于界面说明「只显示了前 N 位」，比让前端猜准确
    total = session.scalar(select(func.count()).select_from(grouped.subquery())) or 0
    rows = session.execute(
        grouped.order_by(
            func.count(Document.id).desc(), Document.uploader.asc()
        ).limit(limit)
    ).all()
    return (
        [
            AuthorSummary(
                name=row.name,
                count=row.count,
                total_words=row.total_words,
                first_at=row.first_at,
                latest_at=row.latest_at,
            )
            for row in rows
        ],
        total,
    )


def list_document_titles(session: Session, ids: list[str]) -> list[Document]:
    """按 id 批量取文档（调用方只用其中的 id 与标题）。

    首页轮询要给任务行、批次行显示文案标题，为此把整个文案库拖回来是不必要的负担。
    """

    if not ids:
        return []
    return list(session.scalars(select(Document).where(Document.id.in_(ids))))


def get_document(session: Session, document_id: str) -> Document | None:
    stmt = (
        select(Document)
        .options(selectinload(Document.segments))
        .where(Document.id == document_id)
    )
    return session.scalar(stmt)


def find_document_media(session: Session, document_id: str) -> Path | None:
    """返回文档对应的音轨文件；没保留时说明已在任务结束时清理。

    任务工作目录默认在完成后删除，开启设置里的「保留原始音视频」后会留下转码后的
    `audio.wav`，浏览器可以直接播放，用于校对时对照收听。
    这里只给音轨：文案提取要的是声音，播放原始视频除了多加载几 MB 没有别的用处。
    """

    job = session.scalar(select(Job).where(Job.document_id == document_id))
    if job is None:
        return None
    audio = settings.work_dir / job.id / "audio.wav"
    return audio if audio.is_file() else None


TERMINAL_JOB_STATUSES = {"completed", "failed", "cancelled"}


class DocumentInUseError(Exception):
    """文案还挂着未结束的任务，不能删除。"""


def safe_unlink_upload(source_value: str) -> None:
    """删除本地导入的临时文件；只清收件箱里的，防止误删用户自己的源文件。"""

    source = Path(source_value).resolve()
    inbox = settings.inbox_dir.resolve()
    if source.parent == inbox:
        source.unlink(missing_ok=True)


def delete_job_record(session: Session, job: Job) -> None:
    """删除终态任务记录：工作目录与本地导入的临时文件一并清理。

    注意 completed 任务的工作目录里可能有「保留原始音视频」留下的音轨，
    删除记录意味着放弃对照收听，文案本身不受影响。
    """

    shutil.rmtree(settings.work_dir / job.id, ignore_errors=True)
    if job.source_type == "file":
        safe_unlink_upload(job.source_value)
    session.delete(job)
    session.commit()


def delete_document(session: Session, document: Document) -> None:
    """删除文案：分段、封面、关联任务记录与工作目录一并清掉，不可恢复。"""

    if any(job.status not in TERMINAL_JOB_STATUSES for job in document.jobs):
        raise DocumentInUseError("这条文案还有任务在处理中，等任务结束或取消后再删除")
    for job in document.jobs:
        shutil.rmtree(settings.work_dir / job.id, ignore_errors=True)
        if job.source_type == "file":
            safe_unlink_upload(job.source_value)
        # 批次子任务是批次进度的事实记录；删除文案时只断开引用，不能把它一并删掉。
        if job.batch_id:
            job.document_id = None
        else:
            session.delete(job)
    delete_cover(document.cover_file)
    # 合并稿牵连多条视频：删掉其中一条时不能把整篇稿子一起带走。
    # 先把这条素材从关系里摘掉，主文档换到剩下第一条；只剩自己一条时才随文案删除。
    kept_summary_ids: set[str] = set()
    for summary in list(document.summaries):
        remaining = [item for item in summary.sources if item.document_id != document.id]
        if summary.source_count <= 1 or not remaining:
            continue
        for link in [item for item in summary.sources if item.document_id == document.id]:
            summary.sources.remove(link)
        next_document = session.get(Document, remaining[0].document_id)
        if next_document is not None:
            summary.document = next_document
        kept_summary_ids.add(summary.id)
    # 云端要跟着标记删除，所以先留墓碑（记的是本机 id）
    for summary in list(document.summaries):
        if summary.id not in kept_summary_ids:
            record_deletion(session, kind="summary", remote_key=summary.id)
    record_deletion(session, kind="document", remote_key=document.id)
    session.delete(document)
    session.commit()


def replace_segments(
    session: Session,
    document: Document,
    items: list[SegmentWrite],
) -> Document:
    # 编辑后的 text 可以变化，但 raw_text 必须始终保存第一次识别的原文。
    # 前端会回传稳定的 segment id；position 仅作为兼容旧客户端的回退。
    previous_by_id = {item.id: item for item in document.segments}
    previous_by_position = {item.position: item for item in document.segments}

    def original_text(item: SegmentWrite) -> str:
        previous = previous_by_id.get(item.id) if item.id is not None else None
        previous = previous or previous_by_position.get(item.position)
        return previous.raw_text if previous is not None else item.text

    document.segments.clear()
    document.segments.extend(
        TranscriptSegment(
            position=item.position,
            start_ms=item.start_ms,
            end_ms=item.end_ms,
            raw_text=original_text(item),
            text=item.text,
        )
        for item in items
    )
    document.word_count = sum(len(item.text.strip()) for item in items)
    # 正文形态只由「智能分句」（整理成自然段）与「恢复原始分段」（退回一行一句）改，
    # 保存动作不动它——否则整理过的文案编辑一下就悄悄退回一行一句。
    session.commit()
    return get_document(session, document.id) or document


def auto_format_segments(session: Session, document: Document) -> Document:
    """智能分句：把段落/长句文本重排为句级分段并保存。"""

    ordered = sorted(document.segments, key=lambda item: item.position)
    raw_sources = [
        (segment.start_ms, segment.end_ms, segment.raw_text)
        for segment in ordered
    ]
    all_raw_text = "\n".join(dict.fromkeys(raw_text for _, _, raw_text in raw_sources))
    chunks = reflow_segments(
        [(segment.start_ms, segment.end_ms, segment.text) for segment in ordered]
    )
    document.segments.clear()
    def raw_text_for(start_ms: int | None, end_ms: int | None, fallback: str) -> str:
        overlaps: list[str] = []
        for source_start, source_end, raw_text in raw_sources:
            if start_ms is None or end_ms is None or source_start is None or source_end is None:
                continue
            if source_start < end_ms and source_end > start_ms and raw_text not in overlaps:
                overlaps.append(raw_text)
        return "\n".join(overlaps) or all_raw_text or fallback

    document.segments.extend(
        TranscriptSegment(
            position=index,
            start_ms=chunk.start_ms,
            end_ms=chunk.end_ms,
            raw_text=raw_text_for(chunk.start_ms, chunk.end_ms, chunk.text),
            text=chunk.text,
        )
        for index, chunk in enumerate(chunks)
    )
    document.word_count = sum(len(chunk.text.strip()) for chunk in chunks)
    # 重排成句级分段就是「一行一句」的形态
    document.paragraph_body = False
    session.commit()
    return get_document(session, document.id) or document


def polish_document(session: Session, document: Document) -> PolishedTranscript:
    """智能分句：把文案整理成带标点的自然段。

    不分字幕还是识别，规则一致：合并滚动重复、正文没标点时用本地标点模型补标点、
    切成句子再按句数/字数组织成自然段。返回的正文由调用方直接写成分段（一段一条）。
    标点模型没装、正文又没有标点时，给一条可读提示而不是把没标点的正文原样返回。
    """

    ordered = sorted(document.segments, key=lambda item: item.position)
    lines = [segment.text for segment in ordered]

    punctuate = punctuation.add_punctuation if punctuation.is_ready() else None
    if punctuate is None and lines and not looks_punctuated(join_paragraph(lines)):
        raise EngineUnavailableError(
            "智能分句需要先安装「中文标点恢复」模型（设置 → 模型管理）"
        )

    return polish_lines(lines, punctuate=punctuate)


def apply_body_text(
    session: Session,
    document: Document,
    text: str,
    *,
    paragraphs: bool | None = None,
) -> Document:
    """把整篇正文写回分段：一行一条，空行只用来表示段落之间空一行。

    行数没变（改错别字、调标点）时就地改字，分段 id、时间码与识别原文都不动；
    行数变了（合并、拆行、增删）就按行重建分段，时间按字数比例分摊到原时间范围。
    「智能分句」的整理结果也走这一条：它给出的正是整理后的整篇正文。

    paragraphs 显式给了就用它（整理结果一定是段落形态）；没给就按正文里的空行判断——
    有空行就是段落形态（空行是段落分隔符，段内的换行只作排版），没有空行就一行一句。
    """

    organized = _BLANK_LINE_RE.search(text) is not None if paragraphs is None else paragraphs
    if organized:
        # 空行是段落分隔符：一段一条，段内的换行只是排版、不进正文
        lines = [
            "".join(block.split("\n")).strip()
            for block in _BLANK_LINE_RE.split(text)
            if block.strip()
        ]
    else:
        lines = [line.strip() for line in text.split("\n") if line.strip()]
    if not lines:
        raise ValueError("正文是空的，没有可保存的内容")

    ordered = sorted(document.segments, key=lambda item: item.position)
    targets = [segment for segment in ordered if segment.text.strip()]
    if len(lines) == len(targets) and targets:
        for segment, line in zip(targets, lines, strict=True):
            segment.text = line
        session.commit()
        updated = document
    else:
        updated = _rebuild_segments(session, document, lines)

    updated.paragraph_body = organized
    updated.word_count = sum(len(line) for line in lines)
    session.commit()
    return get_document(session, updated.id) or updated


def restore_line_segments(session: Session, document: Document) -> Document:
    """从识别原文恢复「一行一句」的分段，撤销智能分句的结构改动。

    智能分句会把分段重建成自然段，原始字幕行只留在 raw_text 里（按时间重叠归并，
    可能重复收录同一行）。这里按原顺序收集、保序去重后逐行重建：正文回到字幕原样，
    一行一句；时间码按字数比例分摊到原来的时间范围——原始逐行时间已被覆盖，只能近似。
    """

    ordered = sorted(document.segments, key=lambda item: item.position)
    lines: list[str] = []
    seen: set[str] = set()
    for segment in ordered:
        for raw in (segment.raw_text or "").split("\n"):
            text = raw.strip()
            if text and text not in seen:
                seen.add(text)
                lines.append(text)
    if not lines:
        raise ValueError("这条文案没有留下识别原文，无法恢复逐行分段")

    updated = _rebuild_segments(session, document, lines)
    updated.paragraph_body = False
    session.commit()
    return updated


def _rebuild_segments(
    session: Session,
    document: Document,
    blocks: list[str],
) -> Document:
    """把正文块一条一块写成分段：时间按字数比例分摊，识别原文按重叠保留。"""

    ordered = sorted(document.segments, key=lambda item: item.position)
    raw_sources = [(item.start_ms, item.end_ms, item.raw_text) for item in ordered]
    all_raw = "\n".join(dict.fromkeys(raw for _, _, raw in raw_sources if raw))

    starts = [item.start_ms for item in ordered if item.start_ms is not None]
    ends = [item.end_ms for item in ordered if item.end_ms is not None]
    span_start = min(starts) if starts else None
    span_end = max(ends) if ends else None

    def raw_text_for(start_ms: int | None, end_ms: int | None, fallback: str) -> str:
        overlaps: list[str] = []
        for source_start, source_end, raw_text in raw_sources:
            if not raw_text:
                continue
            if None in (start_ms, end_ms, source_start, source_end):
                continue
            if source_start < end_ms and source_end > start_ms and raw_text not in overlaps:
                overlaps.append(raw_text)
        return "\n".join(overlaps) or all_raw or fallback

    timeline: list[tuple[int | None, int | None]] = []
    if span_start is None or span_end is None or span_end <= span_start:
        timeline = [(None, None)] * len(blocks)
    else:
        span = span_end - span_start
        weights = [max(len(block), 1) for block in blocks]
        total_weight = sum(weights)
        cursor = span_start
        for index, weight in enumerate(weights):
            if index == len(blocks) - 1:
                block_end = span_end
            else:
                block_end = cursor + int(span * weight / total_weight)
            timeline.append((cursor, block_end))
            cursor = block_end

    document.segments.clear()
    document.segments.extend(
        TranscriptSegment(
            position=index,
            start_ms=start_ms,
            end_ms=end_ms,
            raw_text=raw_text_for(start_ms, end_ms, block),
            text=block,
        )
        for index, (block, (start_ms, end_ms)) in enumerate(zip(blocks, timeline, strict=True))
    )
    document.word_count = sum(len(block) for block in blocks)
    session.commit()
    return get_document(session, document.id) or document


def read_settings(session: Session) -> dict[str, object]:
    stored = {item.key: item.value for item in session.scalars(select(AppSetting))}
    merged = DEFAULT_SETTINGS | stored
    default_model = stored.get("default_model") or LEGACY_MODE_MODELS.get(
        stored.get("default_mode", ""),
        DEFAULT_SETTINGS["default_model"],
    )
    fallback_key = read_fallback_api_key(session)
    deepseek_key = effective_deepseek_api_key(session).strip()
    return {
        "theme": merged["theme"],
        "default_model": default_model,
        "prefer_subtitle": merged["prefer_subtitle"] == "true",
        "keep_media": merged["keep_media"] == "true",
        "storage_path": merged["storage_path"],
        # Key 明文不回传，前端只知道配了没有、配了多少位（界面黑点占位用）
        "fallback_api_key_set": fallback_key is not None,
        "fallback_api_key_length": len(fallback_key) if fallback_key else 0,
        "deepseek_api_key_set": bool(deepseek_key),
        "deepseek_api_key_length": len(deepseek_key) if deepseek_key else 0,
        # 服务商只回选中的 id 与「当前生效」的地址、模型；界面据此预填输入框
        "summary_provider": read_summary_provider(session),
        "summary_base_url": effective_summary_base_url(session),
        "summary_model": effective_summary_model(session),
        "summary_base_url_custom": bool(stored_setting(session, SUMMARY_BASE_URL_SETTING)),
        "summary_model_custom": bool(stored_setting(session, SUMMARY_MODEL_SETTING)),
        "auto_check_update": merged["auto_check_update"] == "true",
        "ignored_version": merged["ignored_version"],
    }


def read_fallback_api_key(session: Session) -> str | None:
    """读取兜底解析接口的 API Key；这是唯一的解密入口，明文不出本模块。"""

    setting = session.get(AppSetting, FALLBACK_API_KEY_SETTING)
    if setting is None or not setting.value:
        return None
    try:
        return reveal_secret(setting.value)
    except (CredentialError, ValueError) as exc:
        # 换机器或凭据库损坏时解不出来：按未配置处理，让用户重新填写
        logger.warning("兜底解析 API Key 解密失败：%s", exc)
        return None


def write_fallback_api_key(session: Session, api_key: str) -> None:
    """写入或清除兜底解析 API Key（落库前加密，空串表示清除）。"""

    setting = session.get(AppSetting, FALLBACK_API_KEY_SETTING)
    if not api_key:
        if setting is not None:
            session.delete(setting)
        return
    stored = protect_secret(api_key)
    if setting is not None:
        setting.value = stored
        return
    session.add(AppSetting(key=FALLBACK_API_KEY_SETTING, value=stored))


def read_deepseek_api_key(session: Session) -> str | None:
    """读取用户在前端填写的 DeepSeek Key；这是唯一的解密入口，明文不出本模块。"""

    setting = session.get(AppSetting, DEEPSEEK_API_KEY_SETTING)
    if setting is None or not setting.value:
        return None
    try:
        return reveal_secret(setting.value)
    except (CredentialError, ValueError) as exc:
        logger.warning("DeepSeek API Key 解密失败：%s", exc)
        return None


def write_deepseek_api_key(session: Session, api_key: str) -> None:
    """写入或清除 DeepSeek API Key（落库前加密，空串表示清除）。"""

    setting = session.get(AppSetting, DEEPSEEK_API_KEY_SETTING)
    if not api_key:
        if setting is not None:
            session.delete(setting)
        return
    stored = protect_secret(api_key)
    if setting is not None:
        setting.value = stored
        return
    session.add(AppSetting(key=DEEPSEEK_API_KEY_SETTING, value=stored))


def effective_deepseek_api_key(session: Session) -> str:
    """实际用于调用 DeepSeek 的 Key：用户在前端填的优先，否则回退 .env.local。"""

    user_key = read_deepseek_api_key(session)
    if user_key:
        return user_key
    return settings.deepseek_api_key


def stored_setting(session: Session, key: str) -> str:
    """读一个明文入库的设置项；没配过就是空串。"""

    setting = session.get(AppSetting, key)
    return (setting.value or "").strip() if setting is not None else ""


def write_setting(session: Session, key: str, value: str) -> None:
    """写设置项；空串表示删掉这一条，回到预设 / 环境变量。"""

    setting = session.get(AppSetting, key)
    if not value:
        if setting is not None:
            session.delete(setting)
        return
    if setting is not None:
        setting.value = value
        return
    session.add(AppSetting(key=key, value=value))


def read_summary_provider(session: Session) -> str:
    """用户选的服务商 id；没选过、或存的值已经不认识时，回到默认的 DeepSeek。"""

    value = stored_setting(session, SUMMARY_PROVIDER_SETTING)
    return value if get_provider(value) else DEFAULT_PROVIDER_ID


def effective_summary_base_url(session: Session) -> str:
    """总结实际要用的接口地址：用户手填的优先。

    没手填时，默认服务商跟随 .env.local（网关部署改环境变量就行，不用碰界面），
    其它服务商用预设里那家官方的兼容地址。
    """

    stored = stored_setting(session, SUMMARY_BASE_URL_SETTING)
    if stored:
        return stored
    provider = read_summary_provider(session)
    if provider == DEFAULT_PROVIDER_ID:
        return settings.deepseek_base_url
    spec = get_provider(provider)
    # 自定义服务商没有预设地址：宁可留空让上层报「还没填地址」，
    # 也不要悄悄回落到 DeepSeek 官方——那会拿别家的 Key 去打官方接口。
    return spec.base_url if spec else ""


def effective_summary_model(session: Session) -> str:
    """总结实际要用的模型名：用户手填的 → 环境变量（默认服务商）→ 预设。"""

    stored = stored_setting(session, SUMMARY_MODEL_SETTING)
    if stored:
        return stored
    provider = read_summary_provider(session)
    if provider == DEFAULT_PROVIDER_ID:
        return settings.deepseek_model
    spec = get_provider(provider)
    # 自定义服务商没有预设模型：宁可留空让用户挑，也不要把 deepseek-chat
    # 发到一个别家的网关上（对方只会回一个看不懂的报错）。
    return spec.model if spec else ""


def summary_provider_label(session: Session) -> str:
    return provider_label(read_summary_provider(session))


def summary_key_missing_message(session: Session) -> str:
    """没配 Key 时的提示：说清是哪家的 Key、去哪儿填。"""

    return (
        f"尚未配置 {summary_provider_label(session)} API Key："
        "请在右上角设置里填写你的 Key（只保存在本机）"
    )


def summary_endpoint_missing_message() -> str:
    """选了自定义服务商却还没填地址时的提示。"""

    return "还没有填接口地址：请在右上角设置里选择服务商，或填上你用的网关地址"


def summary_model_missing_message() -> str:
    """选了自定义服务商却还没填模型名时的提示。"""

    return "还没有填模型名：请在右上角设置里点「校验」取回可用模型，或填上网关要求的模型名"


def verify_summary_api_key(session: Session, api_key: str) -> "ApiKeyProbe":
    """保存 Key 时顺手验一次：Key 对不对立刻知道，不用等任务失败。

    只在「地址就是 DeepSeek 官方」时先看格式——那时格式不对基本是复制漏了半截，
    早点说清比发一次请求回来一个 401 有用。换成别家或中转站后一律以接口回应为准，
    只调免费的鉴权端点，不产生任何生成费用。
    """

    from app.infrastructure.deepseek import ApiKeyProbe, probe_api_key

    key = (api_key or "").strip()
    base_url = effective_summary_base_url(session)
    official_shape = bool(re.fullmatch(r"sk-[0-9a-f]{32}", key))
    # 日志里只记形状，不记 Key 本身：回头排查时能看出「用户填的」和「我们收到的」是否一致
    logger.info(
        "校验总结 Key：长度 %s，符合 DeepSeek 官方格式 %s，接口地址 %s",
        len(key),
        official_shape,
        base_url,
    )
    if not base_url:
        return ApiKeyProbe(False, summary_endpoint_missing_message())
    if key and not official_shape and is_official_deepseek(base_url):
        return ApiKeyProbe(
            False,
            "这个 Key 的格式不像 DeepSeek 官方的：官方是 sk- 加 32 位十六进制（共 35 位），"
            f"你填的是 {len(key)} 位。如果用的是别家的 Key，请把服务商换成对应的一家"
            "（或「自定义 / 中转站」）再保存。",
        )
    return probe_api_key(key, base_url=base_url)


def update_settings(session: Session, patch: SettingPatch) -> dict[str, str | bool]:
    payload = patch.model_dump(exclude_none=True)
    # Key 要加密保存、且空串代表清除，不能走下面「原样入库」的通用分支
    api_key = payload.pop("fallback_api_key", None)
    if api_key is not None:
        write_fallback_api_key(session, api_key.strip())
    deepseek_key = payload.pop("deepseek_api_key", None)
    if deepseek_key is not None:
        write_deepseek_api_key(session, deepseek_key.strip())
    # 服务商与接口地址：空串代表「跟随预设 / 环境变量」，同样不能走通用分支原样入库
    provider = payload.pop("summary_provider", None)
    if provider is not None:
        write_setting(session, SUMMARY_PROVIDER_SETTING, provider.strip())
    base_url = payload.pop("summary_base_url", None)
    if base_url is not None:
        write_setting(session, SUMMARY_BASE_URL_SETTING, base_url)
    model = payload.pop("summary_model", None)
    if model is not None:
        write_setting(session, SUMMARY_MODEL_SETTING, model)
    for key, value in payload.items():
        stored_value = str(value).lower() if isinstance(value, bool) else str(value)
        setting = session.get(AppSetting, key)
        if setting:
            setting.value = stored_value
        else:
            session.add(AppSetting(key=key, value=stored_value))
    session.commit()
    return read_settings(session)
