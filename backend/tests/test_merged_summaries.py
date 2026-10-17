from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect

from app.application import worker as worker_module
from app.application.services import (
    create_job_batch,
    delete_document,
    list_document_summaries,
    summary_digests,
)
from app.application.worker import LocalWorker
from app.infrastructure import database as database_module
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.deepseek import Completion
from app.infrastructure.models import (
    Document,
    Job,
    JobBatch,
    SummaryDocument,
    SummaryRevision,
    SummarySource,
    TranscriptSegment,
)
from app.main import app
from app.schemas import JobBatchCreate

BODY = "这是一段用于校验的总结正文，长度要与真实生成结果相当。" * 8
MARKDOWN = (
    f"## 一句话摘要\n{BODY}\n## 核心观点\n- 观点\n## 行动项与待办\n- 待办"
)


class StubProvider:
    """每次调用都回同一份成稿：够跑通「提炼 → 合并 → 审稿」三步。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def complete(self, system, user, *, max_tokens, temperature=0.3):
        self.calls.append((system, user))
        return Completion(text=MARKDOWN, prompt_tokens=10, completion_tokens=5)


def _document(session, title: str) -> Document:
    document = Document(
        title=title,
        platform="bilibili",
        source_type="url",
        source_value=f"https://example.com/{title}",
        status="draft",
    )
    session.add(document)
    session.flush()
    document.segments.append(
        TranscriptSegment(
            position=1,
            start_ms=0,
            text="这是一段足够长的测试文案内容，用来触发总结生成流程。" * 4,
            raw_text="原文",
        )
    )
    return document


def _completed_batch(session, count: int = 2) -> JobBatch:
    batch = create_job_batch(
        session,
        JobBatchCreate(
            sources=[f"https://www.bilibili.com/video/BV1m{i}" for i in range(count)],
            mode="fast",
            client_request_id=str(uuid4()),
            summary_mode="merge",
            summary_title="职业规划合集",
        ),
    )
    for index, job in enumerate(batch.jobs, start=1):
        document = _document(session, f"第 {index} 期")
        job.document_id = document.id
        job.status = "completed"
        job.progress = 100
    session.commit()
    return batch


def test_batch_merge_generates_one_summary_covering_all_videos(monkeypatch) -> None:
    init_database()
    provider = StubProvider()
    monkeypatch.setattr(
        worker_module, "build_summary_client", lambda *_args, **_kwargs: provider
    )
    with SessionLocal() as session:
        batch = _completed_batch(session)
        batch_id = batch.id

    LocalWorker()._resume_batch_summaries()

    with SessionLocal() as session:
        batch = session.get(JobBatch, batch_id)
        assert batch is not None
        assert batch.summary_status == "done"
        assert batch.summary_document_id
        assert batch.summary_prompt_tokens > 0
        assert batch.summary_completion_tokens > 0
        summary = session.get(SummaryDocument, batch.summary_document_id)
        assert summary is not None
        assert summary.title == "职业规划合集"
        assert summary.source_count == 2
        assert [link.document_id for link in summary.sources]
        # 子任务本身不各出一份稿子
        assert all(job.summary_document_id is None for job in batch.jobs)


def test_merging_into_existing_summary_can_append_or_overwrite(monkeypatch) -> None:
    init_database()
    provider = StubProvider()
    monkeypatch.setattr(
        worker_module, "build_summary_client", lambda *_args, **_kwargs: provider
    )
    with SessionLocal() as session:
        first = _document(session, "第一期")
        second = _document(session, "第二期")
        target = SummaryDocument(
            document_id=first.id,
            title="旧合集",
            doc_type="general",
            status="ready",
            content_markdown="## 一句话摘要\n旧的内容",
            content_html="<h2>一句话摘要</h2><p>旧的内容</p>",
            options="{}",
        )
        session.add(target)
        session.flush()
        session.add(SummarySource(summary_id=target.id, document_id=first.id, position=1))
        session.commit()
        target_id, first_id, second_id = target.id, first.id, second.id

        appended = Job(
            document_id=second.id,
            platform="bilibili",
            source_type="url",
            source_value="https://example.com/2",
            status="running",
            stage="summarizing",
            summary_options="{}",
            summary_target_id=target_id,
            summary_output="new",
            summary_title="新合集",
        )
        session.add(appended)
        session.commit()
        appended_id = appended.id

    with SessionLocal() as session:
        LocalWorker()._summarize(
            session,
            session.get(Job, appended_id),
            session.get(Document, second_id),
        )

    with SessionLocal() as session:
        old_target = session.get(SummaryDocument, target_id)
        assert old_target is not None
        assert old_target.content_markdown == "## 一句话摘要\n旧的内容"
        appended = session.get(Job, appended_id)
        assert appended is not None
        created = session.get(SummaryDocument, appended.summary_document_id)
        assert created is not None
        assert created.id != target_id
        assert created.title == "新合集"
        assert {link.document_id for link in created.sources} == {first_id, second_id}

        overwrite_job = Job(
            document_id=second_id,
            platform="bilibili",
            source_type="url",
            source_value="https://example.com/2",
            status="running",
            stage="summarizing",
            summary_options="{}",
            summary_target_id=target_id,
            summary_output="overwrite",
        )
        session.add(overwrite_job)
        session.commit()
        overwrite_id = overwrite_job.id

    with SessionLocal() as session:
        LocalWorker()._summarize(
            session,
            session.get(Job, overwrite_id),
            session.get(Document, second_id),
        )

    with SessionLocal() as session:
        target = session.get(SummaryDocument, target_id)
        assert target is not None
        assert target.content_markdown != "## 一句话摘要\n旧的内容"
        revision = session.query(SummaryRevision).filter_by(summary_id=target_id).one()
        assert revision.content_markdown == "## 一句话摘要\n旧的内容"
        # 覆盖后素材关系扩到两条，没有丢第一条
        assert {link.document_id for link in target.sources} == {first_id, second_id}

        with TestClient(app) as client:
            restored = client.post(f"/api/summaries/{target_id}/restore")
        assert restored.status_code == 200
        assert restored.json()["content_markdown"] == "## 一句话摘要\n旧的内容"


def test_preflight_rejects_existing_target_with_separate_mode() -> None:
    init_database()
    with SessionLocal() as session:
        document = _document(session, "素材")
        target = SummaryDocument(
            document_id=document.id,
            title="已有总结",
            doc_type="general",
            status="ready",
            content_markdown="## 一句话摘要\n内容",
            content_html="<h2>一句话摘要</h2><p>内容</p>",
            options="{}",
        )
        session.add(target)
        session.commit()
        target_id = target.id

    with TestClient(app) as client:
        response = client.post(
            "/api/job-batches/preflight",
            json={
                "sources": ["https://www.bilibili.com/video/BV1preflight"],
                "summary_mode": "separate",
                "summary_target_id": target_id,
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["can_submit"] is False
    assert "合并成一篇" in body["summary_error"]


def test_preflight_accepts_merge_mode_and_reports_missing_target() -> None:
    init_database()
    with TestClient(app) as client:
        missing = client.post(
            "/api/job-batches/preflight",
            json={
                "sources": ["https://www.bilibili.com/video/BV1preflight2"],
                "summary_mode": "merge",
                "summary_target_id": "no-such-summary",
            },
        )

    assert missing.status_code == 200
    assert missing.json()["can_submit"] is False
    assert "不存在" in missing.json()["summary_error"]


def test_batch_status_stays_running_while_merged_summary_is_pending() -> None:
    init_database()
    with SessionLocal() as session:
        batch = _completed_batch(session)
        from app.application.services import serialize_job_batch

        assert serialize_job_batch(batch).status == "running"
        batch.summary_status = "done"
        batch.summary_progress = 100
        session.commit()
        assert serialize_job_batch(batch).status == "completed"


def test_deleting_one_source_keeps_the_merged_summary() -> None:
    """合并稿牵连多条视频：删掉其中一条，稿子要留下，素材列表少一条。"""

    init_database()
    with SessionLocal() as session:
        first = _document(session, "要删的一期")
        second = _document(session, "留下的一期")
        summary = SummaryDocument(
            document_id=first.id,
            title="合集",
            doc_type="general",
            status="ready",
            content_markdown="## 一句话摘要\n内容",
            content_html="<h2>一句话摘要</h2><p>内容</p>",
            options="{}",
        )
        session.add(summary)
        session.flush()
        session.add_all(
            [
                SummarySource(summary_id=summary.id, document_id=first.id, position=1),
                SummarySource(summary_id=summary.id, document_id=second.id, position=2),
            ]
        )
        session.commit()
        summary_id, first_id, second_id = summary.id, first.id, second.id

        delete_document(session, session.get(Document, first_id))

    with SessionLocal() as session:
        kept = session.get(SummaryDocument, summary_id)
        assert kept is not None
        assert kept.document_id == second_id
        assert [link.document_id for link in kept.sources] == [second_id]


def test_migration_adds_merge_columns_and_backfills_summary_sources(
    monkeypatch, tmp_path
) -> None:
    """老库升级：批次补上合并字段，历史总结补一条素材关系。"""

    legacy_engine = create_engine(f"sqlite:///{tmp_path / 'legacy-merge.db'}")
    with legacy_engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE documents (id VARCHAR(36) PRIMARY KEY)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE jobs (id VARCHAR(36) PRIMARY KEY, document_id VARCHAR(36), "
            "batch_id VARCHAR(36))"
        )
        connection.exec_driver_sql(
            "CREATE TABLE job_batches (id VARCHAR(36) PRIMARY KEY)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE summary_documents (id VARCHAR(36) PRIMARY KEY, "
            "document_id VARCHAR(36), created_at DATETIME)"
        )
        connection.exec_driver_sql("INSERT INTO documents (id) VALUES ('doc-1')")
        connection.exec_driver_sql(
            "INSERT INTO summary_documents (id, document_id, created_at) "
            "VALUES ('sum-1', 'doc-1', CURRENT_TIMESTAMP)"
        )
    monkeypatch.setattr(database_module, "current_engine", lambda: legacy_engine)

    database_module.init_database()

    batch_columns = {
        column["name"] for column in inspect(legacy_engine).get_columns("job_batches")
    }
    assert {"summary_mode", "summary_status", "summary_document_id"} <= batch_columns
    with legacy_engine.begin() as connection:
        rows = connection.exec_driver_sql(
            "SELECT summary_id, document_id FROM summary_sources"
        ).all()
    assert rows == [("sum-1", "doc-1")]


def test_merged_summary_does_not_show_up_as_a_single_video_version() -> None:
    """合并稿挂在第一条素材上，但「视频稿」那一栏只能看到这条视频自己的单篇稿。"""

    init_database()
    with SessionLocal() as session:
        first = _document(session, "主素材")
        second = _document(session, "另一条")
        single = SummaryDocument(
            document_id=first.id,
            title="单篇稿",
            doc_type="general",
            status="ready",
            content_markdown="单篇",
            content_html="<p>单篇</p>",
            options="{}",
        )
        merged = SummaryDocument(
            document_id=first.id,
            title="合并稿",
            doc_type="general",
            status="ready",
            content_markdown="合并",
            content_html="<p>合并</p>",
            options="{}",
        )
        session.add_all([single, merged])
        session.flush()
        session.add(SummarySource(summary_id=single.id, document_id=first.id, position=1))
        session.add_all(
            [
                SummarySource(summary_id=merged.id, document_id=first.id, position=1),
                SummarySource(summary_id=merged.id, document_id=second.id, position=2),
            ]
        )
        session.commit()
        first_id, single_id = first.id, single.id

        digest = summary_digests(session, [first_id])[first_id]
        assert digest.id == single_id
        assert digest.count == 1
        versions = list_document_summaries(session, first_id)
        assert [item.id for item in versions] == [single_id]


def test_batch_api_returns_merge_settings() -> None:
    """界面靠这几个字段画合并卡片，字段名不能只对一半。"""

    with TestClient(app) as client:
        created = client.post(
            "/api/job-batches",
            json={
                "sources": ["https://www.bilibili.com/video/BV1api1"],
                "mode": "fast",
                "client_request_id": str(uuid4()),
                "summary_mode": "merge",
                "summary_title": "接口层的合集",
            },
        )

    assert created.status_code == 201
    body = created.json()
    assert body["summary_mode"] == "merge"
    assert body["summary_status"] == "pending"
    assert body["summary_title"] == "接口层的合集"
    assert body["summary_id"] is None
    assert body["summary_output"] == "new"
