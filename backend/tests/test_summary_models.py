import json

from sqlalchemy import select

from app.domain.enums import JobStage
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.models import Document, Job, SummaryDocument


def _make_document(session) -> Document:
    document = Document(
        title="测试视频",
        platform="bilibili",
        source_type="url",
        source_value="https://example.com/v/1",
        status="draft",
    )
    session.add(document)
    session.flush()
    return document


def test_stage_enum_has_summarizing():
    assert JobStage.SUMMARIZING.value == "summarizing"


def test_summary_document_roundtrip():
    init_database()
    with SessionLocal() as session:
        document = _make_document(session)
        summary = SummaryDocument(
            document_id=document.id,
            title="测试视频 · 会议与访谈纪要",
            doc_type="meeting",
            options=json.dumps({"doc_type": "meeting"}, ensure_ascii=False),
            status="ready",
            content_html="<h2>一句话摘要</h2><p>内容</p>",
            content_markdown="## 一句话摘要\n内容",
            model="deepseek-chat",
            chunk_count=1,
            prompt_tokens=100,
            completion_tokens=50,
            duration_seconds=12.5,
        )
        session.add(summary)
        session.commit()
        loaded = session.scalar(select(SummaryDocument).where(SummaryDocument.id == summary.id))
        assert loaded.content_html.startswith("<h2>")
        assert json.loads(loaded.options)["doc_type"] == "meeting"
        assert loaded.model == "deepseek-chat"


def test_deleting_document_cascades_summaries():
    init_database()
    with SessionLocal() as session:
        document = _make_document(session)
        session.add(
            SummaryDocument(
                document_id=document.id,
                title="t",
                doc_type="general",
                options="{}",
                status="ready",
            )
        )
        session.commit()
        document_id = document.id
        session.delete(document)
        session.commit()
        remaining = session.scalars(
            select(SummaryDocument).where(SummaryDocument.document_id == document_id)
        ).all()
        assert remaining == []


def test_job_summary_columns_exist():
    init_database()
    with SessionLocal() as session:
        job = Job(
            platform="bilibili",
            source_type="url",
            source_value="https://example.com/v/2",
            summary_options=json.dumps({"doc_type": "general"}),
            stage_timings=json.dumps({"transcribe": 12.0}),
        )
        session.add(job)
        session.commit()
        loaded = session.get(Job, job.id)
        assert loaded.summary_document_id is None
        assert json.loads(loaded.stage_timings)["transcribe"] == 12.0
