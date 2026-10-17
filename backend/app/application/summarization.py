from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy.orm import Session

from app.application.summary_text import (
    CHUNK_TOKEN_LIMIT,
    PREFILL_TOKEN_LIMIT,
    estimate_tokens,
    extract_doc_type,
    is_too_short,
    markdown_to_html,
    missing_sections,
    split_transcript,
    strip_code_fence,
    strip_type_marker,
)
from app.domain.summary_options import DOC_TYPE_LABELS, SummaryOptions
from app.domain.summary_prompt import (
    build_digest_prompt,
    build_merge_prompt,
    build_repair_prompt,
    build_sources_prompt,
    build_summary_prompt,
)
from app.infrastructure.deepseek import Completion, DeepSeekError
from app.infrastructure.models import (
    Document,
    Job,
    SummaryDocument,
    SummaryRevision,
    SummarySource,
)

ProgressCallback = Callable[[int, int, str], None]


class Provider(Protocol):
    """大模型调用方：DeepSeek 客户端与测试里的假 provider 都满足这个形状。"""

    def complete(
        self, system: str, user: str, *, max_tokens: int, temperature: float = 0.3
    ) -> Completion: ...


@dataclass(frozen=True, slots=True)
class SummaryRequest:
    options: SummaryOptions
    transcript: str
    title: str
    document_id: str
    memory_context: str = ""


@dataclass(frozen=True, slots=True)
class SourceMaterial:
    """合并稿的一条素材：标题 + 该视频的转写稿。"""

    title: str
    transcript: str


@dataclass(frozen=True, slots=True)
class MergedSummaryRequest:
    options: SummaryOptions
    sources: tuple[SourceMaterial, ...]
    title: str
    # 要并入的旧稿正文（用户当前保存的那一版）；为空表示从头合成
    existing_markdown: str = ""
    memory_context: str = ""


@dataclass(frozen=True, slots=True)
class SummaryResult:
    markdown: str
    html: str
    # 模型自己判断的文档类型：只做归档（列表归类、标题后缀、导出抬头）
    doc_type: str
    chunk_count: int
    prompt_tokens: int
    completion_tokens: int
    duration_seconds: float
    # 写这篇稿子时喂给模型的素材（短稿是转写稿，长稿是分段要点）：
    # 审稿那一步要拿同一份素材对照，才谈得上「有没有漏」
    material: str = ""
    # 质量门的一句话结论；没审或没启用时为空
    review_note: str = ""
    # Agent 是否真的走完了“核对”这一步；标准链路为 False
    agent_verified: bool = False
    # Agent 的决策轨迹；标准链路为空
    agent_trace: tuple[dict, ...] = ()
    # 给前端展示的质量报告：证据数、是否回退、审出的问题等
    quality_report: dict = field(default_factory=dict)
    evidence_count: int = 0
    memory_used: tuple[str, ...] = ()


def _digest_transcript(
    provider: Provider, transcript: str
) -> tuple[str, int, int]:
    """把一条视频的转写稿压成分段要点，返回 (要点, 输入 token, 输出 token)。"""

    text = transcript.strip()
    chunks = [text] if estimate_tokens(text) <= CHUNK_TOKEN_LIMIT else split_transcript(
        text, limit=CHUNK_TOKEN_LIMIT
    )
    prompt_tokens = 0
    completion_tokens = 0
    digests: list[str] = []
    for index, chunk in enumerate(chunks, start=1):
        system, user = build_digest_prompt(index, len(chunks), chunk)
        completion = provider.complete(system, user, max_tokens=1200)
        prompt_tokens += completion.prompt_tokens
        completion_tokens += completion.completion_tokens
        digests.append(strip_code_fence(completion.text))
    return "\n".join(digests), prompt_tokens, completion_tokens


def generate_merged_summary(
    provider: Provider,
    request: MergedSummaryRequest,
    *,
    on_progress: ProgressCallback | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> SummaryResult:
    """把多条视频（和可能存在的旧稿）合成一篇。

    每条视频先各提炼一次要点，再把要点送进同一次成文调用：这样 50 条链接也不会
    把上下文撑爆，而且每条视频的细节在提炼那一步就保住了时间码与数字。
    """

    started = clock()
    options = request.options
    digest_rows: list[tuple[str, str]] = []
    material_parts: list[str] = []
    prompt_tokens = 0
    completion_tokens = 0
    total = max(1, len(request.sources))

    for index, source in enumerate(request.sources, start=1):
        if on_progress:
            on_progress(index, total + 1, f"正在提炼第 {index}/{total} 条视频（{source.title}）")
        digest, used_prompt, used_completion = _digest_transcript(provider, source.transcript)
        prompt_tokens += used_prompt
        completion_tokens += used_completion
        digest_rows.append((source.title, digest))
        material_parts.append(f"《{source.title}》\n{digest}")

    if on_progress:
        on_progress(total, total + 1, "正在把多条视频合成一篇")

    system, user = build_sources_prompt(
        options,
        digest_rows,
        existing_markdown=request.existing_markdown,
        title=request.title,
        memory_context=request.memory_context,
    )
    completion = provider.complete(system, user, max_tokens=options.max_output_tokens)
    prompt_tokens += completion.prompt_tokens
    completion_tokens += completion.completion_tokens
    markdown = strip_code_fence(completion.text)
    doc_type, markdown = extract_doc_type(markdown)

    if is_too_short(markdown):
        raise DeepSeekError(DeepSeekError.EMPTY, "生成结果为空，可点击重试")

    missing = missing_sections(markdown, options.sections)
    if missing:
        system, user = build_repair_prompt(options, markdown, missing)
        repair = provider.complete(system, user, max_tokens=options.max_output_tokens)
        prompt_tokens += repair.prompt_tokens
        completion_tokens += repair.completion_tokens
        markdown = strip_type_marker(
            f"{markdown.rstrip()}\n\n{strip_code_fence(repair.text)}"
        )

    material = "\n\n".join(material_parts)
    if request.existing_markdown.strip():
        material = f"已有总结：\n{request.existing_markdown.strip()}\n\n{material}"

    return SummaryResult(
        markdown=markdown,
        html=markdown_to_html(markdown),
        doc_type=doc_type,
        chunk_count=len(digest_rows),
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        duration_seconds=max(0.0, clock() - started),
        material=material,
    )


def generate_summary(
    provider: Provider,
    request: SummaryRequest,
    *,
    on_progress: ProgressCallback | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> SummaryResult:
    """短稿一次成文；长稿先分段提要、再汇总，保证「内容全面」不打折。"""

    started = clock()
    options = request.options
    transcript = request.transcript.strip()
    prompt_tokens = 0
    completion_tokens = 0
    completion: Completion

    if estimate_tokens(transcript) <= PREFILL_TOKEN_LIMIT:
        system, user = build_summary_prompt(
            options,
            transcript,
            title=request.title,
            memory_context=request.memory_context,
        )
        completion = provider.complete(system, user, max_tokens=options.max_output_tokens)
        markdown = strip_code_fence(completion.text)
        chunk_count = 1
        material = transcript
    else:
        chunks = split_transcript(transcript, limit=CHUNK_TOKEN_LIMIT)
        digests: list[str] = []
        for index, chunk in enumerate(chunks, start=1):
            if on_progress:
                on_progress(index, len(chunks), f"正在分段提炼要点（{index}/{len(chunks)}）")
            system, user = build_digest_prompt(index, len(chunks), chunk)
            completion = provider.complete(system, user, max_tokens=1200)
            prompt_tokens += completion.prompt_tokens
            completion_tokens += completion.completion_tokens
            digests.append(strip_code_fence(completion.text))
        if on_progress:
            on_progress(len(chunks), len(chunks), "正在汇总成文")
        system, user = build_merge_prompt(
            options,
            digests,
            title=request.title,
            memory_context=request.memory_context,
        )
        completion = provider.complete(system, user, max_tokens=options.max_output_tokens)
        markdown = strip_code_fence(completion.text)
        chunk_count = len(chunks)
        # 长稿的素材就是这份分段要点：它和转写稿一一对应，但短得多，
        # 审稿时不会因为上下文塞不下而只能抽查前面一段
        material = "\n\n".join(digests)

    prompt_tokens += completion.prompt_tokens
    completion_tokens += completion.completion_tokens

    # 归档用的类型标记：取出来之后就从正文里去掉，成稿里不出现这一行
    doc_type, markdown = extract_doc_type(markdown)

    # 先判空：结果本身就没内容时补章节毫无意义，直接报错让用户重试
    if is_too_short(markdown):
        raise DeepSeekError(DeepSeekError.EMPTY, "生成结果为空，可点击重试")

    missing = missing_sections(markdown, options.sections)
    if missing:
        # 缺章节就只补这一块，比整篇重来便宜得多
        system, user = build_repair_prompt(options, markdown, missing)
        repair = provider.complete(system, user, max_tokens=options.max_output_tokens)
        prompt_tokens += repair.prompt_tokens
        completion_tokens += repair.completion_tokens
        markdown = strip_type_marker(
            f"{markdown.rstrip()}\n\n{strip_code_fence(repair.text)}"
        )

    return SummaryResult(
        markdown=markdown,
        html=markdown_to_html(markdown),
        doc_type=doc_type,
        chunk_count=chunk_count,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        duration_seconds=max(0.0, clock() - started),
        material=material,
    )


def save_summary(
    session: Session,
    *,
    document: Document,
    job: Job | None,
    options: SummaryOptions,
    result: SummaryResult,
    model: str | None = None,
    status: str = "ready",
    title: str | None = None,
    sources: Sequence[Document] = (),
) -> SummaryDocument:
    summary = SummaryDocument(
        document_id=document.id,
        # 类型是模型自己判断的（读文档内容得出），这里只做归类展示
        title=title or f"{document.title} · {DOC_TYPE_LABELS[result.doc_type]}",
        doc_type=result.doc_type,
        options=json.dumps(options.as_dict(), ensure_ascii=False),
        status=status,
        content_html=result.html,
        content_markdown=result.markdown,
        model=model,
        chunk_count=result.chunk_count,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        duration_seconds=result.duration_seconds,
        review_note=result.review_note or None,
        agent_mode=str(result.quality_report.get("agent_mode") or "standard"),
        agent_trace=json.dumps(list(result.agent_trace), ensure_ascii=False),
        quality_report=json.dumps(result.quality_report, ensure_ascii=False),
        evidence_count=result.evidence_count,
    )
    session.add(summary)
    session.flush()
    for position, source_document in enumerate(sources or (document,), start=1):
        session.add(
            SummarySource(
                summary_id=summary.id,
                document_id=source_document.id,
                position=position,
            )
        )
    if job is not None:
        job.summary_document_id = summary.id
    session.commit()
    return summary


def overwrite_summary(
    session: Session,
    summary: SummaryDocument,
    *,
    result: SummaryResult,
    options: SummaryOptions,
    sources: Sequence[Document],
    model: str | None = None,
    title: str | None = None,
) -> SummaryDocument:
    """覆盖已有总结：先把现在的正文存成上一版，再写入新内容。

    覆盖是用户明确选的，但手写内容一旦没了就找不回来，所以这里固定留一版
    （只留最近一版，重复覆盖不会无限膨胀）。
    """

    for old in list(summary.revisions):
        session.delete(old)
    session.add(
        SummaryRevision(
            summary_id=summary.id,
            title=summary.title,
            content_html=summary.content_html or "",
            content_markdown=summary.content_markdown or "",
        )
    )

    summary.title = title or summary.title
    summary.doc_type = result.doc_type
    summary.options = json.dumps(options.as_dict(), ensure_ascii=False)
    summary.status = "ready"
    summary.content_html = result.html
    summary.content_markdown = result.markdown
    summary.model = model
    summary.chunk_count = result.chunk_count
    summary.prompt_tokens = result.prompt_tokens
    summary.completion_tokens = result.completion_tokens
    summary.duration_seconds = result.duration_seconds
    summary.review_note = result.review_note or None
    summary.agent_mode = str(result.quality_report.get("agent_mode") or "standard")
    summary.agent_trace = json.dumps(list(result.agent_trace), ensure_ascii=False)
    summary.quality_report = json.dumps(result.quality_report, ensure_ascii=False)
    summary.evidence_count = result.evidence_count
    summary.error_code = None
    summary.error_message = None

    # 素材关系按新顺序重排：旧稿原有的视频在前，这次新增的跟在后面
    summary.sources.clear()
    session.flush()
    for position, source_document in enumerate(sources, start=1):
        session.add(
            SummarySource(
                summary_id=summary.id,
                document_id=source_document.id,
                position=position,
            )
        )
    session.commit()
    return summary
