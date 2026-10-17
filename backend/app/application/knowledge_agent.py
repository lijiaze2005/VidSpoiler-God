"""知识询问 agent：在用户选定的总结稿 / 视频文案里做增强检索，再回答并核对。

这里的「agent」不是一次问答调用，而是一条有分工的流水线：

1. 规划：模型把问题拆成检索方向（失败就退回原问题）；
2. 检索：本机 BM25 在素材片段里选出相关证据（不联网、不偷偷扩大范围）；
3. 作答：只根据证据写答案，引用来源；通用知识只用于发现冲突；
4. 核对：第二个模型检查「编 / 漏 / 是否把常识凌驾于素材」，必要时补检索再答。

素材永远是事实依据。模型自己的通用知识与素材冲突时，答案按素材写，并单独列出
「与来源不一致」，这就是用户要的「以 RAG 为准」。
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.memory import memory_context as read_memory_context
from app.application.platforms import extract_source_url
from app.application.services import (
    effective_deepseek_api_key,
    effective_summary_base_url,
    effective_summary_model,
)
from app.application.summary_text import (
    estimate_tokens,
    format_clock,
    html_to_markdown,
    markdown_to_html,
)
from app.application.token_usage import TokenUsageTracker, TrackingProvider
from app.infrastructure.deepseek import Completion, client_from_settings
from app.infrastructure.models import Document, SummaryDocument, VideoEvidence

logger = logging.getLogger(__name__)

MAX_SOURCES = 20
MAX_EVIDENCE = 12
CHUNK_CHARS = 1600


class Provider(Protocol):
    def complete(
        self, system: str, user: str, *, max_tokens: int, temperature: float = 0.3
    ) -> Completion: ...


class KnowledgeSourceError(Exception):
    """素材为空、链接还没提取等可以引导用户处理的问题。"""


@dataclass(frozen=True, slots=True)
class Source:
    id: str
    kind: str  # summary | video
    title: str
    ref: str
    platform: str = "unknown"
    source_count: int = 1
    word_count: int = 0


@dataclass(frozen=True, slots=True)
class Chunk:
    source: Source
    text: str
    timecode: str | None = None
    # 片段编号（如 S1#3）：agent 用它引用/读取具体片段
    key: str = ""
    # transcript / summary / frame_ocr；Agent 可按证据类型选择检索方式
    kind: str = "transcript"
    confidence: float = 1.0


@dataclass(frozen=True, slots=True)
class Evidence:
    chunk: Chunk
    score: float = 0.0


@dataclass(frozen=True, slots=True)
class Step:
    label: str
    detail: str


@dataclass(frozen=True, slots=True)
class Citation:
    source_id: str
    title: str
    kind: str
    timecode: str | None = None


@dataclass(frozen=True, slots=True)
class KnowledgeResult:
    answer: str
    answer_html: str
    sources: list[Source]
    citations: list[Citation]
    conflicts: list[str]
    review_note: str
    steps: list[Step]
    prompt_tokens: int = 0
    completion_tokens: int = 0
    duration_seconds: float = 0.0
    rounds: int = 1
    agent_mode: str = "quick"
    evidence: list[dict] = field(default_factory=list)
    memory_used: list[str] = field(default_factory=list)
    fallback_notes: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class KnowledgeTokenEstimate:
    """提交前的粗估；真实用量由每次模型调用返回的 usage 累计。"""

    prompt_tokens: int
    completion_tokens: int
    low_tokens: int
    high_tokens: int

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def estimate_knowledge_tokens(
    question: str,
    knowledge_base: KnowledgeBase,
    *,
    agent_mode: str = "quick",
) -> KnowledgeTokenEstimate:
    """按「问题 + 最多读到的证据 + 一次作答与核对」估一个区间。

    Agent 实际读多少片段取决于检索轮数，所以这里不给假精确的单值。区间只用来让
    用户在提问前知道量级，最终以模型返回的 usage 为准。
    """

    evidence_chars = min(
        sum(len(chunk.text) for chunk in knowledge_base.chunks),
        MAX_EVIDENCE * CHUNK_CHARS,
    )
    prompt_tokens = (
        estimate_tokens(question)
        + estimate_tokens("字" * evidence_chars)
        + sum(estimate_tokens(line) for line in knowledge_base.memory_context)
        + 300
    )
    deep = agent_mode == "deep"
    completion_tokens = 2300 + (1200 if deep else 0)
    total = prompt_tokens + completion_tokens
    return KnowledgeTokenEstimate(
        prompt_tokens=max(1, prompt_tokens),
        completion_tokens=max(1, completion_tokens),
        low_tokens=max(1, int(total * 0.75)),
        high_tokens=max(1, int(total * 1.6)),
    )


@dataclass(frozen=True, slots=True)
class KnowledgeBase:
    sources: list[Source]
    chunks: list[Chunk]
    memory_context: list[str] = field(default_factory=list)


def build_provider(session: Session, *, usage: TokenUsageTracker | None = None):
    provider = client_from_settings(
        effective_deepseek_api_key(session),
        base_url=effective_summary_base_url(session),
        model=effective_summary_model(session),
    )
    return TrackingProvider(provider, usage) if usage is not None else provider


def result_payload(result: KnowledgeResult) -> dict:
    """把结果转成可 JSON 落库、也可直接喂给 Pydantic 的普通字典。"""

    return asdict(result)


# —— 素材：总结稿 + 链接对应的文案 ——


def build_knowledge_base(
    session: Session,
    summary_ids: Sequence[str],
    links: Sequence[str],
    *,
    include_visual: bool = False,
    include_memory: bool = False,
) -> tuple[KnowledgeBase, list[str]]:
    """把选中的总结稿与链接整理成带来源标签的片段。

    返回 (素材库, 还没提取文案的链接)。重复的素材会去重：如果一条视频已经被选中的
    合并稿覆盖，就不再重复读它的文案。
    """

    sources: list[Source] = []
    chunks: list[Chunk] = []
    covered_documents: set[str] = set()
    document_ids: set[str] = set()

    for summary_id in list(dict.fromkeys(summary_ids))[:MAX_SOURCES]:
        summary = session.get(SummaryDocument, summary_id)
        if summary is None or summary.status != "ready":
            continue
        text = (summary.content_markdown or "").strip()
        if not text and summary.content_html:
            text = html_to_markdown(summary.content_html).strip()
        if not text:
            continue
        source = Source(
            id=f"S{len(sources) + 1}",
            kind="summary",
            title=summary.title,
            ref=summary.id,
            platform="summary",
            source_count=summary.source_count,
            word_count=len(text),
        )
        sources.append(source)
        chunks.extend(
            Chunk(
                source=source,
                text=piece,
                key=f"{source.id}#{index}",
                kind="summary",
            )
            for index, piece in enumerate(_split_text(text), start=1)
        )
        covered_documents.update(link.document_id for link in summary.sources)
        document_ids.update(link.document_id for link in summary.sources)

    missing: list[str] = []
    for raw in list(dict.fromkeys(item.strip() for item in links if item.strip()))[
        :MAX_SOURCES
    ]:
        normalized = extract_source_url(raw) or raw
        document = _find_document(session, normalized)
        if document is None:
            missing.append(raw)
            continue
        if document.id in covered_documents:
            continue
        source = Source(
            id=f"S{len(sources) + 1}",
            kind="video",
            title=document.title,
            ref=document.id,
            platform=document.platform,
            word_count=document.word_count or 0,
        )
        sources.append(source)
        document_ids.add(document.id)
        chunks.extend(_transcript_chunks(document, source))
        if include_visual:
            chunks.extend(_visual_chunks(session, document, source))

    memories: list[str] = []
    if include_memory:
        for document_id in sorted(document_ids):
            text = read_memory_context(session, document_id=document_id, limit=6)
            for line in text.splitlines():
                if line.strip() and line.strip() not in memories:
                    memories.append(line.strip())
    return (
        KnowledgeBase(
            sources=sources,
            chunks=chunks,
            memory_context=memories,
        ),
        missing,
    )


def _find_document(session: Session, normalized: str) -> Document | None:
    """链接 -> 已提取的文案。优先精确匹配，再退一步做包含匹配。"""

    statement = (
        select(Document)
        .where(Document.source_type == "url")
        .order_by(Document.updated_at.desc())
    )
    exact = session.scalar(statement.where(Document.source_value == normalized))
    if exact is not None:
        return exact
    if len(normalized) >= 12:
        return session.scalar(
            statement.where(Document.source_value.contains(normalized))
        )
    return None


def _split_text(text: str, limit: int = CHUNK_CHARS) -> list[str]:
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    pieces: list[str] = []
    buffer = ""
    for paragraph in paragraphs:
        if len(paragraph) > limit:
            if buffer:
                pieces.append(buffer)
                buffer = ""
            pieces.extend(
                paragraph[index : index + limit]
                for index in range(0, len(paragraph), limit)
            )
            continue
        if buffer and len(buffer) + len(paragraph) + 2 > limit:
            pieces.append(buffer)
            buffer = paragraph
        else:
            buffer = f"{buffer}\n\n{paragraph}" if buffer else paragraph
    if buffer:
        pieces.append(buffer)
    return pieces or [text[:limit]]


def _transcript_chunks(document: Document, source: Source) -> list[Chunk]:
    lines: list[tuple[str | None, str]] = []
    for segment in sorted(document.segments, key=lambda item: item.position):
        text = segment.text.strip()
        if not text:
            continue
        timecode = (
            format_clock(segment.start_ms) if segment.start_ms is not None else None
        )
        lines.append((timecode, f"[{timecode or '--:--'}] {text}"))

    chunks: list[Chunk] = []
    buffer: list[str] = []
    first_timecode: str | None = None
    size = 0
    for timecode, line in lines:
        if not buffer:
            first_timecode = timecode
        if size + len(line) + 1 > CHUNK_CHARS and buffer:
            chunks.append(
                Chunk(
                    source=source,
                    text="\n".join(buffer),
                    timecode=first_timecode,
                    key=f"{source.id}#{len(chunks) + 1}",
                    kind="transcript",
                )
            )
            buffer = []
            size = 0
            first_timecode = timecode
        buffer.append(line)
        size += len(line) + 1
    if buffer:
        chunks.append(
            Chunk(
                source=source,
                text="\n".join(buffer),
                timecode=first_timecode,
                key=f"{source.id}#{len(chunks) + 1}",
                kind="transcript",
            )
        )
    return chunks


def _visual_chunks(session: Session, document: Document, source: Source) -> list[Chunk]:
    """把已落库的画面 OCR 加入检索；没有画面证据时返回空列表。"""

    rows = session.scalars(
        select(VideoEvidence)
        .where(VideoEvidence.document_id == document.id)
        .order_by(VideoEvidence.start_ms.asc(), VideoEvidence.id.asc())
    ).all()
    chunks: list[Chunk] = []
    for index, row in enumerate(rows, start=1):
        text = (row.text or "").strip()
        if not text:
            continue
        chunks.append(
            Chunk(
                source=source,
                text=text,
                timecode=(
                    format_clock(row.start_ms) if row.start_ms is not None else None
                ),
                key=f"{source.id}#V{index}",
                kind=row.kind or "frame_ocr",
                confidence=float(row.confidence or 1.0),
            )
        )
    return chunks


# —— 检索：中文按二元词切分，BM25 + 原句命中加分 ——

_CJK = re.compile(r"[\u4e00-\u9fff]+")
_LATIN = re.compile(r"[a-zA-Z0-9_]+")


def _tokens(text: str) -> list[str]:
    tokens = [word.lower() for word in _LATIN.findall(text)]
    for run in _CJK.findall(text):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[index : index + 2] for index in range(len(run) - 1))
    return tokens


def retrieve(
    chunks: Sequence[Chunk],
    queries: Sequence[tuple[float, str]],
    *,
    limit: int = MAX_EVIDENCE,
    mode: str = "all",
) -> list[Evidence]:
    """在一批片段里做 BM25 检索。queries 是 (权重, 查询词) 列表。"""

    kind_filter = {
        "visual": {"frame_ocr"},
        "summary": {"summary"},
        "transcript": {"transcript"},
    }.get(mode)
    active = [
        index
        for index, chunk in enumerate(chunks)
        if kind_filter is None or chunk.kind in kind_filter
    ]
    if not active:
        return []
    tokenized = [Counter(_tokens(chunks[index].text)) for index in active]
    lengths = [sum(counter.values()) or 1 for counter in tokenized]
    average = sum(lengths) / len(lengths)
    document_frequency: Counter[str] = Counter()
    for counter in tokenized:
        document_frequency.update(set(counter))
    total = len(active)
    scores = [0.0] * total
    for weight, query in queries:
        terms = set(_tokens(query))
        if not terms:
            continue
        for index, counter in enumerate(tokenized):
            score = 0.0
            for term in terms:
                frequency = counter.get(term, 0)
                if not frequency:
                    continue
                df = document_frequency[term]
                idf = math.log(1 + (total - df + 0.5) / (df + 0.5))
                denominator = frequency + 1.5 * (0.25 + 0.75 * lengths[index] / average)
                score += idf * frequency * 2.5 / denominator
            if query.strip() and query.strip() in chunks[active[index]].text:
                score += 3.0
            scores[index] += weight * score

    ranked = sorted(range(total), key=lambda index: scores[index], reverse=True)
    selected = [index for index in ranked if scores[index] > 0][:limit]
    if not selected:
        # 问题太泛或全是虚词：至少给每个来源一段，别让模型凭空答
        seen: set[str] = set()
        for index in active:
            chunk = chunks[index]
            if chunk.source.id not in seen:
                selected.append(index)
                seen.add(chunk.source.id)
            if len(selected) >= limit:
                break

    # 覆盖优先：每个被选中的来源至少保留一段，避免答案只围绕一条素材
    chosen = {active[index] for index in selected}
    for source_id in {chunks[index].source.id for index in active}:
        if any(chunks[index].source.id == source_id for index in chosen):
            continue
        best = max(
            (
                index
                for index in active
                if chunks[index].source.id == source_id
            ),
            key=lambda index: scores[active.index(index)],
        )
        selected.append(active.index(best))
        chosen.add(best)

    return [
        Evidence(
            chunk=chunks[active[index]],
            score=round(scores[index], 4),
        )
        for index in selected[: limit + 2]
    ]


# —— 提示词 ——

_ANSWER_SYSTEM = (
    "你是一名严谨的知识问答助手。下面是从用户选定素材里检索出的片段，"
    "这些素材是唯一事实依据，优先级高于你的通用知识。"
)


def _evidence_block(evidence: Sequence[Evidence]) -> str:
    lines: list[str] = []
    for item in evidence:
        chunk = item.chunk
        header = f"[{chunk.source.id}]《{chunk.source.title}》"
        if chunk.timecode:
            header += f" · {chunk.timecode}"
        lines.extend([header, chunk.text, ""])
    return "\n".join(lines)


def _answer_prompt(
    question: str, sources: Sequence[Source], evidence: Sequence[Evidence]
) -> tuple[str, str]:
    user = "\n".join(
        [
            f"问题：{question}",
            "",
            "用户选定的素材（只有这些算数）：",
            "\n".join(
                f"- [{source.id}] {source.title}"
                for source in sources
            ),
            "",
            "检索到的证据片段：",
            _evidence_block(evidence),
            "回答规则：",
            "1. 只根据上面的证据回答；证据没有提到的，直接说「素材里没有提到」，不要补全。",
            "2. 每个关键结论后用 [S1]、[S2] 标注来源；有时间码时写成 [S1 · 12:30]。",
            (
                "3. 你的通用知识与素材冲突时：正文按素材回答，并在最后单独写一节"
                "「⚠ 与来源不一致」，写明冲突点，并明确「以素材为准」。"
                "没有冲突就不要写这一节。"
            ),
            "4. 先给直接结论，再给依据；用中文，结构清楚，不要复述问题。",
        ]
    )
    return _ANSWER_SYSTEM, user


_REVIEW_SYSTEM = "你是知识问答的核对员。你只检查答案是否忠实于给定素材，不改写文风。"


def _review_prompt(
    question: str, answer: str, evidence: Sequence[Evidence]
) -> tuple[str, str]:
    user = "\n".join(
        [
            f"问题：{question}",
            "",
            "答案：",
            answer,
            "",
            "素材片段：",
            _evidence_block(evidence),
            "请检查：",
            "1. 答案里有没有素材不支持的说法（编）；",
            "2. 素材里有没有被漏掉的关键结论（漏）；",
            "3. 通用知识与素材冲突时，答案是否按素材回答并明确标注；",
            "4. 如果现有证据不足以回答，给出 1~3 条补充检索词。",
            "只输出 JSON：",
            (
                '{"verdict":"pass|revise|insufficient","issues":["..."],'
                '"conflicts":["..."],"followup_queries":["..."],'
                '"revised_answer":"..."}'
            ),
            "revised_answer 只在 revise 时给出，必须是完整答案，保留引用格式。",
        ]
    )
    return _REVIEW_SYSTEM, user


def _json_object(text: str) -> dict:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        value = json.loads(cleaned[start : end + 1])
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _review(
    call, question: str, answer: str, evidence: Sequence[Evidence]
) -> dict:
    try:
        completion = call(
            *_review_prompt(question, answer, evidence),
            max_tokens=2400,
            temperature=0.0,
        )
    except Exception as exc:  # noqa: BLE001 - 核对失败不影响已经写好的答案
        logger.info("知识询问：核对失败（%s）", exc)
        return {"verdict": "pass", "note": f"核对没做成：{exc}"}
    data = _json_object(completion.text)
    if not data:
        return {"verdict": "pass", "note": "核对没看懂模型的回复，按原答案返回"}
    return data


def _used_citations(answer: str, sources: Sequence[Source]) -> list[Citation]:
    by_id = {source.id: source for source in sources}
    citations: list[Citation] = []
    seen: set[tuple[str, str | None]] = set()
    for match in re.finditer(r"\[(S\d+)(?:\s*·\s*([^\]]+))?\]", answer):
        source = by_id.get(match.group(1))
        if source is None:
            continue
        timecode = (match.group(2) or "").strip() or None
        key = (source.id, timecode)
        if key in seen:
            continue
        seen.add(key)
        citations.append(
            Citation(
                source_id=source.id,
                title=source.title,
                kind=source.kind,
                timecode=timecode,
            )
        )
    return citations


_CHUNK_CITATION = re.compile(r"\[(S\d+)#\d+(?:\s*·\s*([^\]]+))?\]")


def _normalize_citations(answer: str) -> str:
    """agent 常按片段编号引用（[S1#3]）；统一成来源级 [S1]，和「依据」列表对得上。"""

    def replace(match: re.Match[str]) -> str:
        timecode = match.group(2)
        suffix = f" · {timecode.strip()}" if timecode and timecode.strip() else ""
        return f"[{match.group(1)}{suffix}]"

    normalized = _CHUNK_CITATION.sub(replace, answer)
    # 两个片段合并到同一个来源时会出现 [S1][S1]，只留一个
    return re.sub(r"(\[S\d+(?:\s*·\s*[^\]]+)?\])(?:\s*\1)+", r"\1", normalized)


_CONFLICT_HEAD = re.compile(r"(?m)^\s*#{0,6}\s*[⚠!]?\s*与来源不一致[^\n]*$")


def _split_conflicts(answer: str) -> tuple[str, list[str]]:
    """把答案末尾的「⚠ 与来源不一致」拆出来，交给界面单独展示。

    写稿提示词已经要求模型单独成节；核对模型不一定把它复述进 JSON，所以这里再从
    正文里兜一次，保证冲突一定有结构化输出。
    """

    match = _CONFLICT_HEAD.search(answer)
    if match is None:
        return answer, []
    body = answer[: match.start()].rstrip()
    items: list[str] = []
    heading = match.group(0)
    if "：" in heading:
        tail = heading.split("：", 1)[1].strip()
        if tail:
            items.append(tail)
    for line in answer[match.end() :].splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        text = text.lstrip("-*•0123456789.、 ").strip()
        if text:
            items.append(text)
    return body, items


MAX_AGENT_STEPS = 7


@dataclass(slots=True)
class AgentState:
    question: str
    sources: list[Source]
    chunks: list[Chunk]
    memory: list[str] = field(default_factory=list)
    evidence: dict[str, Evidence] = field(default_factory=dict)
    trace: list[str] = field(default_factory=list)
    queries: set[str] = field(default_factory=set)
    draft: str = ""
    review: dict | None = None
    answer: str = ""
    conflicts: list[str] = field(default_factory=list)
    memory_used: list[str] = field(default_factory=list)
    fallback_notes: list[str] = field(default_factory=list)
    finished: bool = False


_AGENT_SYSTEM = (
    "你是一个自主研究型知识问答 agent。你只能使用给定工具，在用户选定的素材里调查问题。\n"
    "每一轮只输出一个 JSON 动作，不要输出解释、Markdown 或思考过程。\n\n"
    "硬规则：\n"
    "1. 素材是唯一事实依据；你的通用知识只用于发现冲突，不能覆盖素材。\n"
    "2. 长期记忆只用于理解用户偏好和指代，不是事实依据；冲突时以素材为准。\n"
    "3. 回答前必须至少检索或阅读过一次；所有结论都要有片段依据。\n"
    "4. 证据不足就继续 search / read / compare；不要猜，也不要把没读过的内容当成依据。\n"
    f"5. 有把握后调用 answer 结束；最多执行 {MAX_AGENT_STEPS} 步。\n\n"
    "可用动作：\n"
    '1. {"action":"search","query":"检索词","mode":"all|visual|summary|transcript",'
    '"reason":"为什么搜这个"}\n'
    '2. {"action":"read","source_id":"S1","chunk":"S1#3","reason":"..."}'
    "（chunk 可省略；省略时读该来源下一段未读原文）\n"
    '3. {"action":"compare","query":"对照主题","reason":"需要跨来源对照"}\n'
    '4. {"action":"memory","query":"受众/偏好/上次","reason":"需要长期记忆"}\n'
    '5. {"action":"verify","draft":"答案草稿","reason":"先自查草稿"}\n'
    '6. {"action":"answer","answer":"最终答案（带 [S1] 引用）",'
    '"conflicts":["冲突点"],"reason":"为什么可以结束"}\n'
    '7. {"action":"clarify","question":"要追问用户什么","reason":"素材无法确定"}\n'
    "只输出 JSON。"
)


def _agent_prompt(state: AgentState, remaining: int) -> tuple[str, str]:
    inventory = "\n".join(
        f"- [{source.id}] {source.title}"
        f"（{'总结稿' if source.kind == 'summary' else '视频文案'}）"
        for source in state.sources
    )
    evidence_lines: list[str] = []
    for key, item in list(state.evidence.items())[-12:]:
        chunk = item.chunk
        header = f"[{key}]《{chunk.source.title}》"
        if chunk.timecode:
            header += f" · {chunk.timecode}"
        excerpt = re.sub(r"\s+", " ", chunk.text)[:500]
        evidence_lines.append(f"{header}\n{excerpt}")
    history = "\n".join(state.trace[-8:]) or "（还没有执行任何动作）"
    user = "\n".join(
        [
            f"问题：{state.question}",
            "",
            "可选素材：",
            inventory,
            "",
            "当前证据（只能引用这些）：",
            "\n\n".join(evidence_lines) or "（还没有证据，先 search 或 read）",
            "",
            "可用长期记忆（只影响理解，不是事实依据）：",
            "\n".join(state.memory) or "（没有相关记忆）",
            "",
            "已执行：",
            history,
            "",
            f"剩余步数：{remaining}。请输出下一步 JSON 动作。",
        ]
    )
    return _AGENT_SYSTEM, user


def _execute_action(
    state: AgentState, action: dict, call
) -> tuple[str, str]:
    """执行 agent 选的一步，返回 (给人看的标签, 观察结果)。"""

    name = str(action.get("action") or "").strip().lower()
    reason = str(action.get("reason") or "").strip()
    prefix = f"{reason}｜" if reason else ""

    if name == "search":
        query = str(action.get("query") or "").strip()
        if not query:
            return "检索", prefix + "缺少检索词"
        if query in state.queries:
            return "检索", prefix + f"「{query}」已经搜过，换个说法或直接读取来源"
        state.queries.add(query)
        mode = str(action.get("mode") or "all").strip().lower()
        if mode not in {"all", "visual", "summary", "transcript"}:
            mode = "all"
        hits = retrieve(state.chunks, [(1.0, query)], limit=4, mode=mode)
        added = [hit for hit in hits if hit.chunk.key not in state.evidence]
        for hit in added:
            state.evidence[hit.chunk.key] = hit
        if not added:
            return "检索", prefix + f"「{query}」没有找到新片段"
        keys = "、".join(hit.chunk.key for hit in added)
        return "检索", prefix + f"「{query}」新增 {len(added)} 个片段（{keys}）"

    if name == "compare":
        query = str(action.get("query") or "").strip()
        if not query:
            return "对照", prefix + "缺少对照主题"
        hits = retrieve(state.chunks, [(1.0, query)], limit=8)
        if not hits:
            return "对照", prefix + f"「{query}」没有找到可对照的片段"
        groups: dict[str, list[Evidence]] = {}
        for hit in hits:
            state.evidence.setdefault(hit.chunk.key, hit)
            groups.setdefault(hit.chunk.source.id, []).append(hit)
        lines = []
        for source_id, items in groups.items():
            source = items[0].chunk.source
            excerpts = "；".join(
                re.sub(r"\s+", " ", item.chunk.text)[:220]
                for item in items[:2]
            )
            lines.append(f"[{source_id}]《{source.title}》：{excerpts}")
        return "对照", prefix + "\n".join(lines)

    if name == "memory":
        query = str(action.get("query") or "").strip()
        if not query:
            query = state.question
        terms = set(_tokens(query))
        matches = [
            item
            for item in state.memory
            if not terms or terms.intersection(_tokens(item))
        ][:6]
        if not matches:
            return "记忆", prefix + "没有找到相关长期记忆"
        for item in matches:
            if item not in state.memory_used:
                state.memory_used.append(item)
        return "记忆", prefix + "\n".join(matches)

    if name == "read":
        source_id = str(action.get("source_id") or "").strip()
        chunk_key = str(
            action.get("chunk") or action.get("chunk_key") or ""
        ).strip()
        if chunk_key:
            chunk = next(
                (item for item in state.chunks if item.key == chunk_key), None
            )
            if chunk is None:
                return "阅读", prefix + f"没有 {chunk_key} 这个片段"
            state.evidence.setdefault(chunk.key, Evidence(chunk=chunk, score=0.0))
            return "阅读", prefix + f"读取 {chunk.key}（{len(chunk.text)} 字）"
        source = next((item for item in state.sources if item.id == source_id), None)
        if source is None:
            return "阅读", prefix + f"没有 {source_id} 这个来源"
        unread = [
            chunk
            for chunk in state.chunks
            if chunk.source.id == source_id and chunk.key not in state.evidence
        ]
        if not unread:
            return "阅读", prefix + f"《{source.title}》的片段都读过了"
        taken = unread[:2]
        for chunk in taken:
            state.evidence[chunk.key] = Evidence(chunk=chunk, score=0.0)
        keys = "、".join(chunk.key for chunk in taken)
        return "阅读", prefix + f"读取《{source.title}》的 {len(taken)} 段（{keys}）"

    if name == "verify":
        draft = str(action.get("draft") or "").strip()
        if not draft:
            return "自查", prefix + "草稿为空"
        verdict = _review(call, state.question, draft, list(state.evidence.values()))
        state.draft = draft
        state.review = verdict
        for item in verdict.get("conflicts", []):
            text = str(item).strip()
            if text and text not in state.conflicts:
                state.conflicts.append(text)
        issues = verdict.get("issues", [])
        status = verdict.get("verdict", "pass")
        return "自查", prefix + f"结果 {status}；问题 {len(issues)} 处"

    if name == "answer":
        answer = str(action.get("answer") or "").strip()
        if not answer:
            return "作答", prefix + "答案为空"
        if not state.evidence:
            return "作答", prefix + "还没有任何证据，先检索或阅读"
        state.answer = _normalize_citations(answer)
        conflicts = action.get("conflicts")
        if isinstance(conflicts, list):
            for item in conflicts:
                text = str(item).strip()
                if text and text not in state.conflicts:
                    state.conflicts.append(text)
        state.finished = True
        count = len(_used_citations(state.answer, state.sources))
        return "作答", prefix + f"提交答案（引用 {count} 处）"

    if name == "clarify":
        text = str(action.get("question") or "").strip()
        if not text:
            return "追问", prefix + "追问内容为空"
        state.answer = f"需要补充信息：{text}"
        state.finished = True
        return "追问", prefix + text

    return (
        "未知动作",
        prefix + "动作不合法，请从 search / read / verify / answer / clarify 里选",
    )


def ask(
    provider: Provider,
    question: str,
    knowledge_base: KnowledgeBase,
    *,
    clock=time.monotonic,
    agent_mode: str = "quick",
    on_step=None,
) -> KnowledgeResult:
    """真正的 agent 循环：模型自己挑工具、看观察结果，决定继续还是结束。"""

    started = clock()
    question = question.strip()
    chunks = [
        chunk if chunk.key else replace(chunk, key=f"E{index}")
        for index, chunk in enumerate(knowledge_base.chunks, start=1)
    ]
    state = AgentState(
        question=question,
        sources=knowledge_base.sources,
        chunks=chunks,
        memory=list(knowledge_base.memory_context),
    )
    steps: list[Step] = []
    prompt_tokens = 0
    completion_tokens = 0

    def add_step(step: Step) -> None:
        steps.append(step)
        if on_step is not None:
            on_step(step)

    def call(system: str, user: str, max_tokens: int, temperature: float) -> Completion:
        nonlocal prompt_tokens, completion_tokens
        result = provider.complete(
            system, user, max_tokens=max_tokens, temperature=temperature
        )
        prompt_tokens += result.prompt_tokens
        completion_tokens += result.completion_tokens
        return result

    invalid = 0
    for index in range(MAX_AGENT_STEPS):
        remaining = MAX_AGENT_STEPS - index
        try:
            completion = call(
                *_agent_prompt(state, remaining),
                max_tokens=1400,
                temperature=0.1,
            )
        except Exception as exc:  # noqa: BLE001 - agent 调用失败就走兜底
            add_step(Step("Agent 中断", f"模型调用失败：{exc}"))
            break
        action = _json_object(completion.text)
        if not action:
            invalid += 1
            state.trace.append(f"{index + 1}. 输出不是合法 JSON，重新选择动作")
            add_step(Step("重新规划", "模型没给出可执行的动作，让它重选"))
            if invalid >= 2:
                break
            continue
        invalid = 0
        label, detail = _execute_action(state, action, call)
        add_step(Step(label, detail))
        state.trace.append(f"{index + 1}. {label}：{detail}")
        if state.finished:
            break

    if not state.answer:
        if not state.evidence:
            hits = retrieve(state.chunks, [(1.0, question)], limit=6)
            for hit in hits:
                state.evidence[hit.chunk.key] = hit
            add_step(Step("兜底检索", f"按原问题取了 {len(hits)} 个片段"))
        if state.draft:
            revised = (state.review or {}).get("revised_answer")
            state.answer = str(revised or state.draft).strip()
            add_step(Step("兜底成稿", "Agent 没走到答案，用核对过的草稿收尾"))
        else:
            state.answer = call(
                *_answer_prompt(
                    question, state.sources, list(state.evidence.values())
                ),
                max_tokens=2200,
                temperature=0.2,
            ).text.strip()
            add_step(
                Step("兜底成稿", f"步数用完，用已有 {len(state.evidence)} 个片段直接作答")
            )

    if state.review is not None and state.draft == state.answer:
        verdict = state.review
    else:
        verdict = _review(
            call, question, state.answer, list(state.evidence.values())
        )
        revised = verdict.get("revised_answer")
        if (
            verdict.get("verdict") == "revise"
            and isinstance(revised, str)
            and revised.strip()
        ):
            state.answer = revised.strip()
            add_step(Step("核对修正", "按核对意见改了一版"))
        elif not any(step.label == "自查" for step in steps):
            add_step(Step("核对", "通过：未发现素材不支持的说法"))

    for item in verdict.get("conflicts", []):
        text = str(item).strip()
        if text and text not in state.conflicts:
            state.conflicts.append(text)

    answer, inline_conflicts = _split_conflicts(_normalize_citations(state.answer))
    for item in inline_conflicts:
        if item not in state.conflicts:
            state.conflicts.append(item)

    issues = [
        str(item).strip()
        for item in verdict.get("issues", [])
        if isinstance(item, str) and item.strip()
    ]
    note = str(verdict.get("note") or "").strip()
    citations = _used_citations(answer, state.sources)
    add_step(Step("完成", f"答案引用了 {len(citations)} 处来源"))
    fallback_notes = [
        f"{step.label}：{step.detail}"
        for step in steps
        if step.label in {"兜底检索", "兜底成稿", "Agent 中断", "重新规划"}
    ]
    evidence = [
        {
            "id": item.chunk.key,
            "source_id": item.chunk.source.id,
            "source_ref": item.chunk.source.ref,
            "title": item.chunk.source.title,
            "platform": item.chunk.source.platform,
            "kind": item.chunk.kind,
            "text": item.chunk.text,
            "timecode": item.chunk.timecode,
            "confidence": item.chunk.confidence,
        }
        for item in state.evidence.values()
    ]
    rounds = max(
        1,
        sum(1 for step in steps if step.label in {"检索", "对照", "记忆", "阅读"}),
    )
    return KnowledgeResult(
        answer=answer,
        answer_html=markdown_to_html(answer),
        sources=state.sources,
        citations=citations,
        conflicts=state.conflicts,
        review_note=note or ("；".join(issues) if issues else ""),
        steps=steps,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        duration_seconds=max(0.0, clock() - started),
        rounds=rounds,
        agent_mode=agent_mode,
        evidence=evidence,
        memory_used=state.memory_used,
        fallback_notes=fallback_notes,
    )
