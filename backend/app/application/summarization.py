from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy.orm import Session

from app.application.summary_text import (
    CHUNK_TOKEN_LIMIT,
    PREFILL_TOKEN_LIMIT,
    estimate_tokens,
    is_too_short,
    markdown_to_html,
    missing_sections,
    split_transcript,
    strip_code_fence,
)
from app.domain.summary_options import DOC_TYPE_LABELS, SummaryOptions
from app.domain.summary_prompt import (
    build_digest_prompt,
    build_merge_prompt,
    build_repair_prompt,
    build_summary_prompt,
)
from app.infrastructure.deepseek import Completion, DeepSeekError
from app.infrastructure.models import Document, Job, SummaryDocument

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


@dataclass(frozen=True, slots=True)
class SummaryResult:
    markdown: str
    html: str
    chunk_count: int
    prompt_tokens: int
    completion_tokens: int
    duration_seconds: float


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
        system, user = build_summary_prompt(options, transcript, title=request.title)
        completion = provider.complete(system, user, max_tokens=options.max_output_tokens)
        markdown = strip_code_fence(completion.text)
        chunk_count = 1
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
        system, user = build_merge_prompt(options, digests, title=request.title)
        completion = provider.complete(system, user, max_tokens=options.max_output_tokens)
        markdown = strip_code_fence(completion.text)
        chunk_count = len(chunks)

    prompt_tokens += completion.prompt_tokens
    completion_tokens += completion.completion_tokens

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
        markdown = f"{markdown.rstrip()}\n\n{strip_code_fence(repair.text)}"

    return SummaryResult(
        markdown=markdown,
        html=markdown_to_html(markdown),
        chunk_count=chunk_count,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        duration_seconds=max(0.0, clock() - started),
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
) -> SummaryDocument:
    summary = SummaryDocument(
        document_id=document.id,
        title=f"{document.title} · {DOC_TYPE_LABELS[options.doc_type]}",
        doc_type=options.doc_type,
        options=json.dumps(options.as_dict(), ensure_ascii=False),
        status=status,
        content_html=result.html,
        content_markdown=result.markdown,
        model=model,
        chunk_count=result.chunk_count,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        duration_seconds=result.duration_seconds,
    )
    session.add(summary)
    session.flush()
    if job is not None:
        job.summary_document_id = summary.id
    session.commit()
    return summary
