import json

from fastapi.testclient import TestClient

from app.application.knowledge_agent import (
    Chunk,
    KnowledgeBase,
    Source,
    _normalize_citations,
    _split_conflicts,
    ask,
    build_knowledge_base,
    retrieve,
)
from app.application.memory import confirm_memory, propose_memory
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.deepseek import Completion
from app.infrastructure.models import (
    Document,
    SummaryDocument,
    TranscriptSegment,
    VideoEvidence,
)
from app.main import app

FALLBACK_ANSWER = "素材里提到普朗克开启了量子时代 [S1]。"


class AgentProvider:
    """按系统提示词分派：agent 动作 / 核对 / 兜底成稿。"""

    def __init__(self, actions, *, review=None) -> None:
        self.actions = list(actions)
        self.calls: list[str] = []
        self.review = review or {
            "verdict": "pass",
            "issues": [],
            "conflicts": [],
            "followup_queries": [],
        }

    def complete(self, system, user, *, max_tokens, temperature=0.3):
        self.calls.append(system)
        if "自主研究" in system:
            action = (
                self.actions.pop(0)
                if self.actions
                else {
                    "action": "answer",
                    "answer": FALLBACK_ANSWER,
                    "reason": "没有更多动作",
                }
            )
            text = json.dumps(action, ensure_ascii=False)
        elif "核对员" in system:
            text = json.dumps(self.review, ensure_ascii=False)
        else:
            text = FALLBACK_ANSWER
        return Completion(text=text, prompt_tokens=10, completion_tokens=5)


def _seed(session) -> tuple[str, str]:
    document = Document(
        title="普朗克与量子",
        platform="bilibili",
        source_type="url",
        source_value="https://www.bilibili.com/video/BV1planck",
        status="draft",
        word_count=60,
    )
    document.segments.extend(
        [
            TranscriptSegment(
                position=1,
                start_ms=3000,
                text="普朗克提出能量不是连续的，而是一份一份的，称为能量子。",
            ),
            TranscriptSegment(
                position=2,
                start_ms=9000,
                text="这个假设后来成为量子力学的重要起点。",
            ),
        ]
    )
    session.add(document)
    session.flush()
    summary = SummaryDocument(
        document_id=document.id,
        title="普朗克笔记",
        doc_type="general",
        status="ready",
        content_markdown=(
            "## 核心观点\n"
            "普朗克在 1900 年提出能量子假说：能量只能以离散的份额吸收或发射。\n\n"
            "## 影响\n"
            "这一假说打破了经典物理中能量连续变化的观念。"
        ),
        content_html="<p>占位</p>",
        options="{}",
    )
    session.add(summary)
    session.commit()
    return summary.id, document.source_value


def test_retrieval_favours_the_matching_chunk() -> None:
    source = Source(id="S1", kind="video", title="素材", ref="d1")
    chunks = [
        Chunk(source=source, text="今天讲的是如何做红烧肉，先准备五花肉和冰糖。"),
        Chunk(source=source, text="普朗克提出能量子假说，能量是一份一份的。"),
    ]
    evidence = retrieve(chunks, [(1.0, "普朗克的能量子是什么")])

    assert evidence[0].chunk.text.startswith("普朗克")


def test_conflict_section_is_split_out_of_the_answer() -> None:
    body, conflicts = _split_conflicts(
        "结论按素材回答 [S1]。\n\n"
        "⚠ 与来源不一致：常识认为能量连续，素材说能量是一份一份的，以素材为准。\n"
    )
    assert body == "结论按素材回答 [S1]。"
    assert conflicts == ["常识认为能量连续，素材说能量是一份一份的，以素材为准。"]


def test_fragment_citations_are_normalized_to_sources() -> None:
    assert (
        _normalize_citations("先看 [S1#3]，再看 [S2#1 · 00:12]。")
        == "先看 [S1]，再看 [S2 · 00:12]。"
    )


def test_agent_answers_with_citations_and_flags_conflicts() -> None:
    init_database()
    with SessionLocal() as session:
        summary_id, link = _seed(session)
        base, missing = build_knowledge_base(session, [summary_id], [link])

    assert missing == []
    assert len(base.sources) == 2
    assert {source.kind for source in base.sources} == {"summary", "video"}

    provider = AgentProvider(
        [
            {"action": "search", "query": "普朗克 能量子", "reason": "先找相关片段"},
            {"action": "read", "source_id": "S1", "reason": "读原文确认"},
            {
                "action": "answer",
                "answer": "普朗克提出能量是一份一份的，称为能量子 [S1 · 00:03]。",
                "conflicts": ["常识与素材冲突；按规则以素材为准。"],
                "reason": "证据足够",
            },
        ]
    )
    result = ask(provider, "普朗克提出了什么？", base)

    assert "能量子" in result.answer
    assert result.citations
    assert result.citations[0].source_id in {"S1", "S2"}
    assert result.conflicts and "以素材为准" in result.conflicts[0]
    labels = [step.label for step in result.steps]
    assert labels[:3] == ["检索", "阅读", "作答"]
    assert "完成" in labels
    assert result.conflicts == ["常识与素材冲突；按规则以素材为准。"]
    assert result.answer_html.startswith("<")


def test_agent_can_self_check_and_search_again() -> None:
    source = Source(id="S1", kind="summary", title="笔记", ref="s1")
    base = KnowledgeBase(
        sources=[source],
        chunks=[
            Chunk(source=source, text="第一段：量子假说的背景。"),
            Chunk(source=source, text="第二段：能量子的定义与公式。"),
        ],
    )
    provider = AgentProvider(
        [
            {"action": "search", "query": "能量子", "reason": "初搜"},
            {"action": "verify", "draft": "初稿 [S1]", "reason": "先自查"},
            {"action": "search", "query": "能量子 公式", "reason": "补搜"},
            {"action": "answer", "answer": "最终答案 [S1]", "reason": "完成"},
        ],
        review={
            "verdict": "insufficient",
            "issues": ["缺少公式"],
            "conflicts": [],
            "followup_queries": ["能量子 公式"],
        }
    )
    result = ask(provider, "能量子是什么？", base)

    labels = [step.label for step in result.steps]
    assert labels.count("检索") == 2
    assert "自查" in labels
    assert result.rounds == 2


def test_agent_falls_back_when_the_model_never_returns_json() -> None:
    source = Source(id="S1", kind="summary", title="笔记", ref="s1")
    base = KnowledgeBase(
        sources=[source],
        chunks=[Chunk(source=source, text="普朗克开启了量子时代。")],
    )

    class NoJsonProvider:
        def complete(self, system, user, *, max_tokens, temperature=0.3):
            if "自主研究" in system:
                return Completion(text="不是 JSON", prompt_tokens=1, completion_tokens=1)
            if "核对员" in system:
                return Completion(
                    text='{"verdict":"pass","issues":[],"conflicts":[]}',
                    prompt_tokens=1,
                    completion_tokens=1,
                )
            return Completion(text=FALLBACK_ANSWER, prompt_tokens=1, completion_tokens=1)

    result = ask(NoJsonProvider(), "普朗克做了什么？", base)

    assert result.answer == FALLBACK_ANSWER
    assert any(step.label == "兜底成稿" for step in result.steps)


def test_knowledge_api_rejects_links_without_transcript() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/knowledge/ask",
            json={
                "question": "这个视频讲了什么？",
                "links": ["https://www.bilibili.com/video/BV1not-extracted"],
            },
        )

    assert response.status_code == 422
    assert "还没有提取文案" in response.json()["detail"]


def test_deep_knowledge_base_includes_visual_and_memory() -> None:
    init_database()
    with SessionLocal() as session:
        summary_id, link = _seed(session)
        document = (
            session.query(Document)
            .filter_by(source_value=link)
            .order_by(Document.created_at.desc())
            .first()
        )
        assert document is not None
        document_id = document.id
        session.add(
            VideoEvidence(
                document_id=document_id,
                kind="frame_ocr",
                text="幻灯片：能量子 E = hν",
                start_ms=4000,
                confidence=0.9,
            )
        )
        item = propose_memory(
            session,
            content="回答偏好：先给结论，再列证据",
            kind="preference",
            scope="document",
            scope_ref=document_id,
            source_document_id=document_id,
        )
        assert item is not None
        confirm_memory(session, item.id)
        session.commit()

        base, missing = build_knowledge_base(
            session,
            [summary_id],
            [link],
            include_visual=True,
            include_memory=True,
        )

    assert missing == []
    assert any(chunk.kind == "frame_ocr" for chunk in base.chunks)
    assert any("回答偏好" in line for line in base.memory_context)


def test_deep_agent_can_choose_visual_search_and_use_memory() -> None:
    source = Source(id="S1", kind="video", title="课程", ref="d1")
    base = KnowledgeBase(
        sources=[source],
        chunks=[
            Chunk(
                source=source,
                text="终端里输入 pip install example。",
                key="S1#V1",
                kind="frame_ocr",
                timecode="00:04",
            ),
            Chunk(
                source=source,
                text="先安装依赖，再初始化项目。",
                key="S1#1",
                kind="transcript",
            ),
        ],
        memory_context=["- [preference] 回答偏好：先给结论，再列证据"],
    )
    provider = AgentProvider(
        [
            {"action": "memory", "query": "偏好", "reason": "读取偏好"},
            {
                "action": "search",
                "query": "pip install",
                "mode": "visual",
                "reason": "查画面",
            },
            {
                "action": "answer",
                "answer": "先安装依赖，命令见画面 [S1 · 00:04]。",
                "reason": "证据足够",
            },
        ]
    )
    result = ask(provider, "怎么安装依赖？", base, agent_mode="deep")

    assert result.agent_mode == "deep"
    assert result.memory_used
    assert any(item["kind"] == "frame_ocr" for item in result.evidence)
    assert any(label == "记忆" for label in [step.label for step in result.steps])
