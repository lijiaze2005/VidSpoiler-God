"""总结稿生成 Agent：由模型在证据、记忆、写作和核对工具之间自主选择。

它不是“先检索再写作再审稿”的 workflow。Agent 可以：

- 直接写作，也可以先看画面、读转写或查历史偏好；
- 写完先核对，发现问题再修复；
- 证据工具不可用时降级为文本写作；
- 模型不给合法动作时回退到原来的标准总结。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy.orm import Session

from app.application.agent_runtime import AgentRuntime, AgentTool, ToolResult
from app.application.memory import mark_memories_used, search_memories
from app.application.review import keep_repaired, repair_summary, review_summary
from app.application.summarization import (
    MergedSummaryRequest,
    SourceMaterial,
    SummaryRequest,
    SummaryResult,
    generate_merged_summary,
    generate_summary,
)
from app.application.summary_text import markdown_to_html
from app.application.video_evidence import (
    EvidenceItem,
    build_document_evidence,
    format_evidence,
    search_evidence,
    visual_transcript,
)
from app.domain.summary_options import SummaryOptions
from app.infrastructure.models import Document, MemoryItem

Progress = Callable[[int, int, str], None]

_AGENT_SYSTEM = (
    "你是一名总结稿生成 Agent。你的目标不是按固定顺序执行流程，而是根据当前"
    "视频、用户约束和已观察到的证据，自主选择下一步工具，直到能交付一篇可信的"
    "总结稿。\n"
    "硬规则：\n"
    "1. 视频转写与画面文字是事实依据；长期记忆只影响写法，不能替代素材。\n"
    "2. 用户明确选择的章节、详略、语气、语言和时间戳要求必须遵守。\n"
    "3. 定稿前必须至少核对一次当前草稿；核对发现明显问题时，优先修复再定稿。\n"
    "4. 没有必要的工具不要调用；不要机械地按固定顺序把所有工具跑一遍。\n"
    "5. 证据工具失败时，可以降级为纯文本写作，但要在质量说明里留下痕迹。\n"
    "只输出一个 JSON 动作，不要输出 Markdown 或解释。"
)


@dataclass(slots=True)
class SummaryAgentContext:
    session: Session
    provider: Any
    document: Document
    documents: list[Document]
    options: SummaryOptions
    evidence: list[EvidenceItem]
    transcript: str
    visual_text: str
    title: str = ""
    existing_markdown: str = ""
    on_progress: Progress | None = None
    draft: SummaryResult | None = None
    review: Any | None = None
    review_note: str = ""
    used_memories: list[MemoryItem] | None = None
    notes: list[str] | None = None

    def __post_init__(self) -> None:
        if self.used_memories is None:
            self.used_memories = []
        if self.notes is None:
            self.notes = []

    def report(self, value: int, message: str) -> None:
        if self.on_progress is not None:
            self.on_progress(value, 100, message)

    @property
    def memory_context(self) -> str:
        rows = self.used_memories or []
        return "\n".join(f"- [{item.kind}] {item.content}" for item in rows)

    @property
    def augmented_transcript(self) -> str:
        return self.augmented_transcript_for(self.document)

    def augmented_transcript_for(self, document: Document) -> str:
        transcript = "\n".join(
            f"[{item.timecode or '00:00'}] {item.text}"
            for item in self.evidence
            if item.document_id == document.id and item.kind == "transcript"
        )
        visual = "\n".join(
            f"[{item.timecode or '00:00'}] [画面] {item.text}"
            for item in self.evidence
            if item.document_id == document.id and item.kind == "frame_ocr"
        )
        return f"{transcript}\n\n[画面文字]\n{visual}" if visual else transcript


def _find_evidence(ctx: SummaryAgentContext, evidence_id: str) -> EvidenceItem | None:
    return next((item for item in ctx.evidence if item.id == evidence_id), None)


def _agent_tools(ctx: SummaryAgentContext) -> list[AgentTool]:
    def inspect_video(_args: dict[str, Any]) -> ToolResult:
        kinds = {item.kind for item in ctx.evidence}
        rows = "；".join(
            f"《{item.title}》{item.duration_seconds or '未知'} 秒"
            for item in ctx.documents
        )
        observation = (
            f"素材：{rows}。转写 "
            f"{sum(1 for item in ctx.evidence if item.kind == 'transcript')} 段；"
            f"画面文字 {sum(1 for item in ctx.evidence if item.kind == 'frame_ocr')} 段；"
            f"证据类型：{'、'.join(sorted(kinds)) or '无'}。"
        )
        return ToolResult(
            observation=observation,
            data={"kinds": sorted(kinds)},
        )

    def read_transcript(args: dict[str, Any]) -> ToolResult:
        query = str(args.get("query") or "").strip()
        limit = int(args.get("limit") or 8)
        candidates = [item for item in ctx.evidence if item.kind == "transcript"]
        hits = (
            search_evidence(candidates, query, limit=limit, kinds={"transcript"})
            if query
            else candidates[: max(1, min(limit, 12))]
        )
        if not hits:
            return ToolResult(observation="没有找到匹配的转写片段")
        return ToolResult(
            observation=format_evidence(hits),
            data={"ids": [item.id for item in hits]},
        )

    def search(args: dict[str, Any]) -> ToolResult:
        query = str(args.get("query") or "").strip()
        if not query:
            return ToolResult(observation="检索词为空")
        raw_kinds = args.get("kinds")
        kinds = (
            {str(item) for item in raw_kinds}
            if isinstance(raw_kinds, list) and raw_kinds
            else None
        )
        limit = int(args.get("limit") or 6)
        hits = search_evidence(ctx.evidence, query, limit=limit, kinds=kinds)
        if not hits:
            ctx.notes.append(f"检索「{query}」没有命中")
            return ToolResult(observation=f"检索「{query}」没有命中新证据")
        return ToolResult(
            observation=format_evidence(hits),
            data={"ids": [item.id for item in hits]},
        )

    def read_evidence(args: dict[str, Any]) -> ToolResult:
        evidence_id = str(args.get("id") or "").strip()
        item = _find_evidence(ctx, evidence_id)
        if item is None:
            return ToolResult(observation=f"没有 {evidence_id} 这条证据")
        return ToolResult(
            observation=f"[{item.id}] {item.label}\n{item.text}",
            data={"id": item.id},
        )

    def memory_search(args: dict[str, Any]) -> ToolResult:
        query = str(args.get("query") or ctx.document.title).strip()
        rows = search_memories(
            ctx.session,
            query,
            document_id=ctx.document.id,
            limit=6,
        )
        if not rows:
            return ToolResult(observation="没有找到已确认的相关长期记忆")
        known = {item.id for item in (ctx.used_memories or [])}
        for item in rows:
            if item.id not in known:
                assert ctx.used_memories is not None
                ctx.used_memories.append(item)
        return ToolResult(
            observation="\n".join(f"- [{item.kind}] {item.content}" for item in rows),
            data={"ids": [item.id for item in rows]},
        )

    def draft_summary(_args: dict[str, Any]) -> ToolResult:
        ctx.report(94, "正在整理总结内容")
        if len(ctx.documents) == 1:
            result = generate_summary(
                ctx.provider,
                SummaryRequest(
                    options=ctx.options,
                    transcript=ctx.augmented_transcript_for(ctx.documents[0]),
                    title=ctx.documents[0].title,
                    document_id=ctx.documents[0].id,
                    memory_context=ctx.memory_context,
                ),
                clock=lambda: 0.0,
            )
        else:
            result = generate_merged_summary(
                ctx.provider,
                MergedSummaryRequest(
                    options=ctx.options,
                    sources=tuple(
                        SourceMaterial(
                            title=item.title,
                            transcript=ctx.augmented_transcript_for(item),
                        )
                        for item in ctx.documents
                    ),
                    title=ctx.title or ctx.documents[0].title,
                    existing_markdown=ctx.existing_markdown,
                    memory_context=ctx.memory_context,
                ),
                clock=lambda: 0.0,
            )
        ctx.draft = replace(
            result,
            evidence_count=len(ctx.evidence),
            memory_used=tuple(item.content for item in (ctx.used_memories or [])),
            agent_trace=(),
        )
        return ToolResult(
            observation=f"草稿已生成，正文 {len(result.markdown)} 字",
            data={"length": len(result.markdown)},
        )

    def verify_draft(_args: dict[str, Any]) -> ToolResult:
        if ctx.draft is None:
            return ToolResult(observation="还没有草稿，先调用 draft_summary")
        ctx.report(97, "正在核对总结内容是否与视频一致")
        verdict = review_summary(
            ctx.provider,
            options=ctx.options,
            material=ctx.draft.material,
            markdown=ctx.draft.markdown,
            title=ctx.title or ctx.document.title,
        )
        ctx.review = verdict
        ctx.review_note = verdict.note
        return ToolResult(
            observation=verdict.note,
            data={"passed": verdict.passed, "issues": [item.line for item in verdict.issues]},
        )

    def repair_draft(_args: dict[str, Any]) -> ToolResult:
        if ctx.draft is None or ctx.review is None:
            return ToolResult(observation="没有可修复的草稿或核对结论")
        if ctx.review.passed:
            return ToolResult(observation="核对已通过，不需要修复")
        draft = repair_summary(
            ctx.provider,
            options=ctx.options,
            markdown=ctx.draft.markdown,
            issues=ctx.review.issues,
        )
        if not keep_repaired(
            ctx.draft.markdown,
            draft.markdown,
            sections=ctx.options.sections,
        ):
            ctx.notes.append("修复稿明显缩水，保留原稿")
            return ToolResult(observation="修复稿明显缩水，保留原稿")
        ctx.review_note = f"{ctx.review_note}｜已按清单修改"
        ctx.draft = replace(
            ctx.draft,
            markdown=draft.markdown,
            html=markdown_to_html(draft.markdown),
            prompt_tokens=ctx.draft.prompt_tokens + draft.prompt_tokens,
            completion_tokens=ctx.draft.completion_tokens + draft.completion_tokens,
            review_note=ctx.review_note,
        )
        return ToolResult(
            observation="已按核对清单修改草稿",
            data={"length": len(draft.markdown)},
        )

    def finalize_summary(_args: dict[str, Any]) -> ToolResult:
        if ctx.draft is None:
            return ToolResult(observation="还没有草稿，不能定稿")
        if ctx.review is None:
            return ToolResult(observation="定稿前必须先核对当前草稿")
        if ctx.used_memories:
            mark_memories_used(ctx.session, ctx.used_memories)
        return ToolResult(
            observation="总结稿已具备交付条件",
            data={"finalized": True},
            done=True,
        )

    return [
        AgentTool(
            "inspect_video",
            "查看视频",
            "查看时长、转写段数、画面证据和可用证据类型",
            inspect_video,
        ),
        AgentTool(
            "read_transcript",
            "读取转写",
            "按关键词或顺序读取视频原话；需要上下文时用",
            read_transcript,
        ),
        AgentTool(
            "search_evidence",
            "检索证据",
            "在转写或画面文字里查找具体观点、数字、步骤或例子",
            search,
        ),
        AgentTool(
            "read_evidence",
            "读取证据",
            "读取某一条证据的完整内容",
            read_evidence,
        ),
        AgentTool(
            "memory_search",
            "检索记忆",
            "查找用户已确认的写作偏好、受众或这个系列的历史约定",
            memory_search,
        ),
        AgentTool(
            "draft_summary",
            "写草稿",
            "根据当前已读证据和用户约束生成总结草稿",
            draft_summary,
        ),
        AgentTool(
            "verify_draft",
            "核对草稿",
            "对照素材检查遗漏和无依据内容；定稿前必须做",
            verify_draft,
        ),
        AgentTool(
            "repair_draft",
            "修复草稿",
            "按核对发现的问题修改草稿；没有问题时不必调用",
            repair_draft,
        ),
        AgentTool(
            "finalize_summary",
            "定稿",
            "在草稿已核对后提交总结稿",
            finalize_summary,
        ),
    ]


def run_summary_agent(
    session: Session,
    provider: Any,
    document: Document | Sequence[Document],
    options: SummaryOptions,
    *,
    title: str | None = None,
    existing_markdown: str = "",
    on_progress: Progress | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> SummaryResult:
    """运行总结 Agent；模型不配合时回退到标准总结。"""

    started = clock()
    documents = [document] if isinstance(document, Document) else list(document)
    if not documents:
        raise ValueError("总结 Agent 至少需要一条视频素材")
    primary = documents[0]
    evidence = [
        item
        for source in documents
        for item in build_document_evidence(session, source)
    ]
    transcript_parts = []
    for source in documents:
        lines = [
            f"[{item.timecode or '00:00'}] {item.text}"
            for item in evidence
            if item.document_id == source.id and item.kind == "transcript"
        ]
        if len(documents) > 1:
            transcript_parts.append(f"《{source.title}》\n" + "\n".join(lines))
        else:
            transcript_parts.extend(lines)
    transcript = "\n".join(transcript_parts)
    ctx = SummaryAgentContext(
        session=session,
        provider=provider,
        document=primary,
        documents=documents,
        options=options,
        evidence=evidence,
        transcript=transcript,
        visual_text=visual_transcript(evidence),
        title=title or primary.title,
        existing_markdown=existing_markdown,
        on_progress=on_progress,
    )

    def fallback(state: dict[str, Any]) -> ToolResult:
        ctx.report(95, "自主处理没有顺利完成，改用基础生成方式")
        if len(documents) == 1:
            result = generate_summary(
                provider,
                SummaryRequest(
                    options=options,
                    transcript=ctx.augmented_transcript_for(documents[0]),
                    title=documents[0].title,
                    document_id=documents[0].id,
                    memory_context=ctx.memory_context,
                ),
                clock=lambda: 0.0,
            )
        else:
            result = generate_merged_summary(
                provider,
                MergedSummaryRequest(
                    options=options,
                    sources=tuple(
                        SourceMaterial(
                            title=item.title,
                            transcript=ctx.augmented_transcript_for(item),
                        )
                        for item in documents
                    ),
                    title=title or documents[0].title,
                    existing_markdown=existing_markdown,
                    memory_context=ctx.memory_context,
                ),
                clock=lambda: 0.0,
            )
        ctx.draft = replace(
            result,
            evidence_count=len(evidence),
            memory_used=tuple(item.content for item in (ctx.used_memories or [])),
        )
        return ToolResult(
            observation="已改用基础生成方式",
            data={"fallback": True},
            done=True,
        )

    runtime = AgentRuntime(
        provider,
        _agent_tools(ctx),
        system=_AGENT_SYSTEM,
        max_steps=10,
    )
    outcome = runtime.run(
        goal=(
            f"为{len(documents)}条视频（{title or primary.title}）生成一篇符合用户约束、"
            "可核对证据的总结稿。"
            "先判断是否需要看画面或查记忆，再决定读什么、写什么、何时核对。"
        ),
        state={
            "document_ids": [item.id for item in documents],
            "title": title or primary.title,
            "duration_seconds": primary.duration_seconds,
            "options": options.as_dict(),
            "evidence_count": len(evidence),
            "observations": [],
        },
        fallback=fallback,
    )

    if ctx.draft is None:
        # 理论上 fallback 会填上；如果工具全失败，再兜一次标准总结
        fallback({})

    result = ctx.draft
    quality = {
        "agent_mode": "smart",
        "document_count": len(documents),
        "evidence_count": len(evidence),
        "visual_evidence_count": sum(
            1 for item in evidence if item.kind == "frame_ocr"
        ),
        "memory_used": [item.content for item in (ctx.used_memories or [])],
        "fallback_used": outcome.fallback_used,
        "review_note": ctx.review_note,
        "issues": [item.line for item in (ctx.review.issues if ctx.review else ())],
        "notes": list(ctx.notes or []),
    }
    return replace(
        result,
        review_note=ctx.review_note or result.review_note,
        agent_verified=ctx.review is not None and not outcome.fallback_used,
        agent_trace=tuple(outcome.trace),
        quality_report=quality,
        evidence_count=len(evidence),
        memory_used=tuple(item.content for item in (ctx.used_memories or [])),
        prompt_tokens=result.prompt_tokens + outcome.prompt_tokens,
        completion_tokens=result.completion_tokens + outcome.completion_tokens,
        duration_seconds=max(0.0, clock() - started),
    )
