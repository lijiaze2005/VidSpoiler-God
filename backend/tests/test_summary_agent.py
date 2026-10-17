import json

from app.application.memory import confirm_memory, propose_memory
from app.application.summary_agent import run_summary_agent
from app.domain.summary_options import parse_summary_options
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.deepseek import Completion
from app.infrastructure.models import Document, TranscriptSegment

OPTIONS = parse_summary_options(
    {"sections": ["summary", "points", "actions"], "detail": "standard"}
)
BODY = "这是一段足够长的总结正文，用来通过长度校验并代表真实生成结果。" * 8
SUMMARY_MARKDOWN = (
    f"## 一句话摘要\n{BODY}\n## 核心观点\n- 先查看证据再写作\n"
    "## 行动项与待办\n- 核对关键结论"
)
REPAIRED_MARKDOWN = (
    f"## 一句话摘要\n{BODY}\n## 核心观点\n- 已补上画面中的终端命令\n"
    "## 行动项与待办\n- 核对关键结论"
)


def _action(name, **args):
    return json.dumps(
        {"action": name, "args": args, "reason": "测试选择"},
        ensure_ascii=False,
    )


class AgentProvider:
    def __init__(self, actions, *, review="结论：通过", repaired=None):
        self.actions = list(actions)
        self.review = review
        self.repaired = repaired
        self.calls = []

    def complete(self, system, user, *, max_tokens, temperature=0.3):
        self.calls.append((system, user))
        if "总结稿生成 Agent" in system:
            if self.actions:
                text = self.actions.pop(0)
            else:
                text = _action("finalize_summary")
        elif "校对编辑" in system:
            text = self.repaired if self.repaired and "只针对这几处修改" in user else self.review
        else:
            text = SUMMARY_MARKDOWN
        return Completion(text=text, prompt_tokens=10, completion_tokens=5)


def _document(session) -> Document:
    document = Document(
        title="AI 产品课程",
        platform="local",
        source_type="file",
        source_value="course.mp4",
        status="draft",
        duration_seconds=120,
    )
    document.segments.extend(
        [
            TranscriptSegment(
                position=1,
                start_ms=1000,
                end_ms=5000,
                text="做 Agent 项目时，不要只堆组件，要设计工具调用和失败兜底。",
            ),
            TranscriptSegment(
                position=2,
                start_ms=6000,
                end_ms=9000,
                text="上下文管理要区分短期记忆和长期记忆。",
            ),
        ]
    )
    session.add(document)
    session.commit()
    return document


def test_summary_agent_chooses_tools_and_finalizes() -> None:
    init_database()
    provider = AgentProvider(
        [
            _action("inspect_video"),
            _action("search_evidence", query="工具调用"),
            _action("draft_summary"),
            _action("verify_draft"),
            _action("finalize_summary"),
        ]
    )
    with SessionLocal() as session:
        document = _document(session)
        result = run_summary_agent(
            session,
            provider,
            document,
            OPTIONS,
            clock=lambda: 0.0,
        )

    assert result.agent_verified is True
    assert result.evidence_count >= 2
    assert [step["action"] for step in result.agent_trace] == [
        "inspect_video",
        "search_evidence",
        "draft_summary",
        "verify_draft",
        "finalize_summary",
    ]
    assert result.quality_report["evidence_count"] >= 2


def test_summary_agent_repairs_after_verification_finds_issue() -> None:
    init_database()
    provider = AgentProvider(
        [
            _action("draft_summary"),
            _action("verify_draft"),
            _action("repair_draft"),
            _action("finalize_summary"),
        ],
        review="结论：有问题\n- 漏：画面里的终端命令没有写进去",
        repaired=REPAIRED_MARKDOWN,
    )
    with SessionLocal() as session:
        document = _document(session)
        result = run_summary_agent(
            session,
            provider,
            document,
            OPTIONS,
            clock=lambda: 0.0,
        )

    assert "已补上画面中的终端命令" in result.markdown
    assert any(step["action"] == "repair_draft" for step in result.agent_trace)
    assert "已按清单" in (result.review_note or "")


def test_summary_agent_uses_active_memory() -> None:
    init_database()
    provider = AgentProvider(
        [
            _action("memory_search", query="受众"),
            _action("draft_summary"),
            _action("verify_draft"),
            _action("finalize_summary"),
        ]
    )
    with SessionLocal() as session:
        document = _document(session)
        item = propose_memory(
            session,
            content="受众是准备转岗的新人",
            kind="preference",
            scope="document",
            scope_ref=document.id,
            source_document_id=document.id,
        )
        assert item is not None
        confirm_memory(session, item.id)
        result = run_summary_agent(
            session,
            provider,
            document,
            OPTIONS,
            clock=lambda: 0.0,
        )

    assert "受众是准备转岗的新人" in result.memory_used
    summary_prompts = [
        user for system, user in provider.calls if system == "你是一名擅长把长视频浓缩成结构化文档的内容编辑"
    ]
    assert summary_prompts
    assert "受众是准备转岗的新人" in summary_prompts[0]


def test_summary_agent_falls_back_to_standard_generation() -> None:
    init_database()
    provider = AgentProvider(["不是 JSON", "还不是 JSON"])
    with SessionLocal() as session:
        document = _document(session)
        result = run_summary_agent(
            session,
            provider,
            document,
            OPTIONS,
            clock=lambda: 0.0,
        )

    assert result.markdown == SUMMARY_MARKDOWN
    assert result.agent_verified is False
    assert result.quality_report["fallback_used"] is True


def test_summary_agent_can_synthesize_multiple_videos() -> None:
    init_database()
    provider = AgentProvider(
        [
            _action("inspect_video"),
            _action("draft_summary"),
            _action("verify_draft"),
            _action("finalize_summary"),
        ]
    )
    with SessionLocal() as session:
        first = _document(session)
        second = _document(session)
        second.title = "第二期课程"
        session.commit()
        result = run_summary_agent(
            session,
            provider,
            [first, second],
            OPTIONS,
            title="AI 产品课程合集",
            clock=lambda: 0.0,
        )

    assert result.markdown == SUMMARY_MARKDOWN
    assert result.quality_report["document_count"] == 2
    assert result.evidence_count >= 4
