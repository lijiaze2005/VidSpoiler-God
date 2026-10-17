"""质量门：成稿之后由第二个模型对照素材审一遍（查「漏」和「编」）。

审稿本身也要有防线：它读不懂格式、超时、报错，都不能把已经写好的稿子废掉；
它改出来的稿子明显缩水时，也宁可留原稿。
"""

import json

from app.application import review as review_module
from app.application import worker as worker_module
from app.application.worker import LocalWorker
from app.domain.summary_options import default_options
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.deepseek import Completion, DeepSeekError
from app.infrastructure.models import Document, Job, SummaryDocument, TranscriptSegment


class ScriptedProvider:
    """按顺序回脚本：第 1 次是写稿，第 2 次是审稿，第 3 次是改稿。"""

    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, str]] = []

    def complete(self, system, user, *, max_tokens, temperature=0.3):
        self.calls.append((system, user))
        if not self.replies:
            raise AssertionError("模型被多调了一次：脚本里的回复不够")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return Completion(text=reply, prompt_tokens=10, completion_tokens=5)


# 约 220 字，穿过「太短」校验所需的 200 字门槛
BODY = "这是一段用于校验的总结正文，长度要与真实生成结果相当。" * 8
WRITER_MARKDOWN = (
    f"## 一句话摘要\n{BODY}\n## 核心观点\n- 观点\n## 行动项与待办\n- 待办"
)
REVIEW_PASS = "结论：通过"
REVIEW_ISSUES = (
    "结论：有问题\n"
    "- 漏：素材里讲的成本对比没写进来\n"
    "- 编：稿子里的「市占率 30%」素材里找不到依据"
)
REPAIRED_MARKDOWN = (
    f"## 一句话摘要\n{BODY}\n补充：素材里提到的成本对比也写在这里。\n"
    "## 核心观点\n- 观点\n## 行动项与待办\n- 待办"
)


def _prepare_job(session, *, options=None):
    document = Document(
        title="测试视频",
        platform="bilibili",
        source_type="url",
        source_value="https://example.com/v/9",
        status="draft",
    )
    job = Job(
        platform="bilibili",
        source_type="url",
        source_value="https://example.com/v/9",
        status="running",
        summary_options=json.dumps(
            options or {"sections": ["summary", "points", "actions"]}, ensure_ascii=False
        ),
    )
    session.add_all([document, job])
    session.flush()
    document.segments.append(
        TranscriptSegment(
            position=0,
            start_ms=0,
            text="这是一段足够长的测试文案内容，用来触发总结生成流程。" * 3,
            raw_text="这是一段足够长的测试文案内容，用来触发总结生成流程。" * 3,
        )
    )
    job.document_id = document.id
    session.commit()
    return job.id, document.id


def _run_summary(monkeypatch, *replies, options=None):
    init_database()
    provider = ScriptedProvider(*replies)
    monkeypatch.setattr(worker_module, "build_summary_client", lambda *_a, **_k: provider)
    with SessionLocal() as session:
        job_id, document_id = _prepare_job(session, options=options)
        LocalWorker()._summarize(
            session, session.get(Job, job_id), session.get(Document, document_id)
        )
        job = session.get(Job, job_id)
        summary = session.get(SummaryDocument, job.summary_document_id)
        return provider, job, summary


# —— 读结论 ——


def test_a_clean_draft_passes_the_gate() -> None:
    verdict = review_module.parse_verdict(REVIEW_PASS)

    assert verdict.passed is True
    assert verdict.issues == ()
    assert verdict.understood is True
    assert "通过" in verdict.note


def test_issues_are_read_with_their_kind() -> None:
    verdict = review_module.parse_verdict(REVIEW_ISSUES)

    assert verdict.passed is False
    assert [issue.kind for issue in verdict.issues] == [
        review_module.MISSING,
        review_module.FABRICATED,
    ]
    assert "成本对比" in verdict.issues[0].detail
    assert verdict.note.startswith("审稿发现 2 处问题")


def test_a_reply_we_cannot_read_still_lets_the_draft_through() -> None:
    """模型没按格式回话时按通过处理：质量门不该因为格式问题卡住出稿。"""

    verdict = review_module.parse_verdict("我读了，觉得写得挺好，继续保持")

    assert verdict.passed is True
    assert verdict.understood is False
    assert "没看懂" in verdict.note


def test_only_the_two_issue_kinds_count() -> None:
    text = "结论：有问题\n- 建议：文风可以更活泼\n- 漏：少了作者介绍"
    verdict = review_module.parse_verdict(text)

    assert len(verdict.issues) == 1
    assert verdict.issues[0].detail == "少了作者介绍"


def test_issues_are_capped() -> None:
    text = "结论：有问题\n" + "\n".join(f"- 漏：第 {index} 处" for index in range(20))

    assert len(review_module.parse_verdict(text).issues) == review_module.MAX_ISSUES


# —— 改稿的保守校验 ——


def test_a_grown_repair_is_kept() -> None:
    assert review_module.keep_repaired(WRITER_MARKDOWN, REPAIRED_MARKDOWN) is True


def test_a_shrunken_repair_is_rejected() -> None:
    """改完比原稿短一大截，多半是顺手删了内容——宁可留原稿。"""

    assert review_module.keep_repaired(WRITER_MARKDOWN, "## 一句话摘要\n太短了") is False
    assert review_module.keep_repaired(WRITER_MARKDOWN, "   ") is False


def test_a_repair_that_drops_a_section_is_rejected() -> None:
    dropped = f"## 一句话摘要\n{BODY}"

    assert review_module.keep_repaired(
        WRITER_MARKDOWN, dropped, sections=["summary", "points", "actions"]
    ) is False


def test_review_prompt_gives_the_model_both_sides() -> None:
    system, user = review_module.build_review_prompt(
        default_options(), "素材：讲了三件事", "## 一句话摘要\n稿子", title="测试视频"
    )

    assert "校对" in system
    assert "素材：讲了三件事" in user
    assert "## 一句话摘要\n稿子" in user
    assert "测试视频" in user
    assert "不算「漏」" in user


# —— 接到总结流水线上 ——


def test_gate_passes_and_records_the_note(monkeypatch) -> None:
    provider, _job, summary = _run_summary(monkeypatch, WRITER_MARKDOWN, REVIEW_PASS)

    system, review_user = provider.calls[1]
    assert "校对" in system
    assert "检查两类问题" in review_user
    # 审稿拿到的素材就是写稿时用的那一份，否则「有没有漏」无从谈起
    assert "这是一段足够长的测试文案内容" in review_user
    assert summary.content_markdown == WRITER_MARKDOWN
    assert summary.review_note and "通过" in summary.review_note
    # 审稿的用量也记进去，别让账目少一块
    assert summary.prompt_tokens == 20


def test_gate_repairs_what_it_found(monkeypatch) -> None:
    _provider, _job, summary = _run_summary(
        monkeypatch, WRITER_MARKDOWN, REVIEW_ISSUES, REPAIRED_MARKDOWN
    )

    assert "成本对比" in summary.content_markdown
    assert "市占率 30%" not in summary.content_markdown
    assert summary.review_note and "已按清单改好" in summary.review_note
    assert summary.review_note.startswith("审稿发现 2 处问题")


def test_gate_keeps_the_original_when_the_repair_shrinks_it(monkeypatch) -> None:
    _provider, _job, summary = _run_summary(
        monkeypatch, WRITER_MARKDOWN, REVIEW_ISSUES, "## 一句话摘要\n改短了"
    )

    assert summary.content_markdown == WRITER_MARKDOWN
    assert summary.review_note and "保留原稿" in summary.review_note


def test_gate_failure_does_not_stop_the_draft(monkeypatch) -> None:
    """审稿这一步报错（额度、网络）时，稿子照出，只记一笔。"""

    _provider, job, summary = _run_summary(
        monkeypatch,
        WRITER_MARKDOWN,
        DeepSeekError(DeepSeekError.QUOTA, "余额不足"),
    )

    assert summary.content_markdown == WRITER_MARKDOWN
    assert summary.review_note and "审稿没做成" in summary.review_note
    assert job.summary_document_id == summary.id


def test_gate_can_be_switched_off(monkeypatch) -> None:
    monkeypatch.setattr(worker_module.settings, "agent_review", False)
    provider, _job, summary = _run_summary(monkeypatch, WRITER_MARKDOWN)

    assert len(provider.calls) == 1  # 只写稿，一次审稿都没调
    assert summary.review_note is None


def test_review_note_reaches_the_api(monkeypatch) -> None:
    """审稿结论要能被接口读出来，界面上才有得显示。"""

    from app.schemas import SummaryRead

    _provider, job, summary = _run_summary(monkeypatch, WRITER_MARKDOWN, REVIEW_PASS)

    payload = SummaryRead.model_validate(summary)
    assert payload.review_note == summary.review_note
    assert job.summary_document_id == summary.id
