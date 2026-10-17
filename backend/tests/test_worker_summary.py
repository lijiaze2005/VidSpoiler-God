import json

import pytest

from app.application import worker as worker_module
from app.application.summarization import SummaryResult
from app.application.worker import LocalWorker
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.deepseek import Completion, DeepSeekError
from app.infrastructure.models import Document, Job, SummaryDocument, TranscriptSegment


class StubProvider:
    def __init__(self, reply=None, error=None):
        self.reply = reply
        self.error = error
        self.calls = []

    def complete(self, system, user, *, max_tokens, temperature=0.3):
        self.calls.append((system, user))
        if self.error:
            raise self.error
        return Completion(text=self.reply, prompt_tokens=10, completion_tokens=5)


# 约 220 字，穿过「太短」校验所需的 200 字门槛
GOOD_BODY = "这是一段用于校验的总结正文，长度要与真实生成结果相当。" * 8
GOOD_MARKDOWN = (
    f"## 一句话摘要\n{GOOD_BODY}\n## 核心观点\n- 观点\n## 行动项与待办\n- 待办"
)


def _prepare_job(session, *, segments=("第一句", "第二句")):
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
            {"doc_type": "meeting", "sections": ["summary", "points", "actions"]},
            ensure_ascii=False,
        ),
    )
    session.add_all([document, job])
    session.flush()
    document.segments.extend(
        TranscriptSegment(
            position=index,
            start_ms=index * 1000,
            text="这是一段足够长的测试文案内容，用来触发总结生成流程。" * 3,
            raw_text=text,
        )
        for index, text in enumerate(segments)
    )
    job.document_id = document.id
    session.commit()
    return job.id, document.id


def test_summarize_stage_writes_document_and_timings(monkeypatch):
    init_database()
    provider = StubProvider(reply=GOOD_MARKDOWN)
    monkeypatch.setattr(worker_module, "build_summary_client", lambda *_args, **_kwargs: provider)
    with SessionLocal() as session:
        job_id, document_id = _prepare_job(session)
        LocalWorker()._summarize(
            session, session.get(Job, job_id), session.get(Document, document_id)
        )
        job = session.get(Job, job_id)
        assert job.summary_document_id
        summary = session.get(SummaryDocument, job.summary_document_id)
        assert summary.content_html.startswith("<h2>")
        assert summary.model
        timings = json.loads(job.stage_timings or "{}")
        assert "summarize" in timings


def test_summarize_records_cumulative_token_usage(monkeypatch):
    init_database()
    provider = StubProvider(reply=GOOD_MARKDOWN)
    monkeypatch.setattr(worker_module, "build_summary_client", lambda *_args, **_kwargs: provider)
    with SessionLocal() as session:
        job_id, document_id = _prepare_job(session)
        LocalWorker()._summarize(
            session, session.get(Job, job_id), session.get(Document, document_id)
        )
        job = session.get(Job, job_id)
        assert job.prompt_tokens > 0
        assert job.completion_tokens > 0
        summary = session.get(SummaryDocument, job.summary_document_id)
        assert job.prompt_tokens == summary.prompt_tokens
        assert job.completion_tokens == summary.completion_tokens


def test_worker_stops_when_account_is_disabled(monkeypatch):
    init_database()
    provider = StubProvider(reply=GOOD_MARKDOWN)
    monkeypatch.setattr(worker_module, "build_summary_client", lambda *_args, **_kwargs: provider)
    monkeypatch.setattr(worker_module.settings, "account_gate_enabled", True)
    monkeypatch.setattr(worker_module, "read_token", lambda: "test-token")
    monkeypatch.setattr(
        worker_module.account_api,
        "quota_check",
        lambda *_args, **_kwargs: {"allowed": False, "reason": "账号已被停用"},
    )
    with SessionLocal() as session:
        job_id, _document_id = _prepare_job(session)
        LocalWorker()._process(job_id)
        job = session.get(Job, job_id)
        assert job.status == "failed"
        assert job.error_code == "ACCOUNT_DISABLED"
        assert "停用" in job.message
        assert provider.calls == []


def test_summarize_uses_saved_options(monkeypatch):
    init_database()
    provider = StubProvider(reply=GOOD_MARKDOWN)
    monkeypatch.setattr(worker_module, "build_summary_client", lambda *_args, **_kwargs: provider)
    with SessionLocal() as session:
        job_id, document_id = _prepare_job(session)
        LocalWorker()._summarize(
            session, session.get(Job, job_id), session.get(Document, document_id)
        )
        # 提示词用的是任务里存下来的选项：人格是通用的（类型交给模型判断），
        # 章节来自任务快照
        system, user = provider.calls[0]
        assert system == "你是一名擅长把长视频浓缩成结构化文档的内容编辑"
        assert "## 行动项与待办" in user


def test_summarize_failure_keeps_transcript_and_leaves_summary_empty(monkeypatch):
    init_database()
    provider = StubProvider(error=DeepSeekError(DeepSeekError.QUOTA, "余额不足"))
    monkeypatch.setattr(worker_module, "build_summary_client", lambda *_args, **_kwargs: provider)
    with SessionLocal() as session:
        job_id, document_id = _prepare_job(session)
        job = session.get(Job, job_id)
        with pytest.raises(DeepSeekError):
            LocalWorker()._summarize(session, job, session.get(Document, document_id))
        assert job.summary_document_id is None
        assert session.get(Document, document_id).segments


def test_short_transcript_fails_before_calling_provider(monkeypatch):
    init_database()
    provider = StubProvider(reply=GOOD_MARKDOWN)
    monkeypatch.setattr(worker_module, "build_summary_client", lambda *_args, **_kwargs: provider)
    with SessionLocal() as session:
        document = Document(
            title="太短",
            platform="local",
            source_type="file",
            source_value="x.mp4",
            status="draft",
        )
        job = Job(platform="local", source_type="file", source_value="x.mp4")
        session.add_all([document, job])
        session.flush()
        job.document_id = document.id
        session.commit()
        with pytest.raises(DeepSeekError):
            LocalWorker()._summarize(session, job, document)
        assert provider.calls == []


def test_error_details_exposes_deepseek_code():
    code, message = worker_module.error_details(
        DeepSeekError(DeepSeekError.KEY_MISSING, "没配 Key")
    )
    assert code == "SUMMARY_KEY_MISSING"
    assert message == "没配 Key"


def test_smart_summary_persists_agent_trace_and_skips_duplicate_review(monkeypatch):
    init_database()
    provider = StubProvider(reply=GOOD_MARKDOWN)
    result = SummaryResult(
        markdown=GOOD_MARKDOWN,
        html="<h2>一句话摘要</h2><p>正文</p>",
        doc_type="meeting",
        chunk_count=1,
        prompt_tokens=10,
        completion_tokens=5,
        duration_seconds=1.0,
        material="素材",
        review_note="核对通过",
        agent_verified=True,
        agent_trace=(
            {
                "action": "inspect_video",
                "label": "查看视频",
                "detail": "看到 2 段转写",
            },
        ),
        quality_report={"agent_mode": "smart", "fallback_used": False},
        evidence_count=2,
    )
    monkeypatch.setattr(worker_module, "build_summary_client", lambda *_args, **_kwargs: provider)
    monkeypatch.setattr(worker_module, "run_summary_agent", lambda *_args, **_kwargs: result)
    monkeypatch.setattr(
        worker_module.LocalWorker,
        "_review",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("不应重复审稿")),
    )
    with SessionLocal() as session:
        job_id, document_id = _prepare_job(session)
        job = session.get(Job, job_id)
        job.summary_agent_mode = "smart"
        session.commit()
        LocalWorker()._summarize(session, job, session.get(Document, document_id))
        summary = session.get(SummaryDocument, job.summary_document_id)

    assert summary is not None
    assert summary.agent_mode == "smart"
    assert summary.evidence_count == 2
    assert "inspect_video" in summary.agent_trace
