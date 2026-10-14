import json

import pytest

from app.application import worker as worker_module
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


def test_summarize_uses_saved_options(monkeypatch):
    init_database()
    provider = StubProvider(reply=GOOD_MARKDOWN)
    monkeypatch.setattr(worker_module, "build_summary_client", lambda *_args, **_kwargs: provider)
    with SessionLocal() as session:
        job_id, document_id = _prepare_job(session)
        LocalWorker()._summarize(
            session, session.get(Job, job_id), session.get(Document, document_id)
        )
        # 提示词用的是任务里存下来的选项：会议纪要 + 三个章节
        system, user = provider.calls[0]
        assert "会议记录整理者" in system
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
