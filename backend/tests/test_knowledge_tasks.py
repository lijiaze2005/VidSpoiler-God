import json
from dataclasses import asdict

from fastapi.testclient import TestClient

from app.api import router as router_module
from app.application import knowledge_tasks
from app.application.knowledge_agent import (
    Chunk,
    KnowledgeBase,
    KnowledgeResult,
    Source,
    Step,
)
from app.infrastructure.database import SessionLocal, init_database, workspace_key
from app.infrastructure.models import Document, KnowledgeAskTask, SummaryDocument
from app.main import app


def _seed_summary() -> str:
    init_database()
    with SessionLocal() as session:
        document = Document(
            title="测试视频",
            platform="bilibili",
            source_type="url",
            source_value="https://example.com/v/knowledge-task",
            status="draft",
        )
        session.add(document)
        session.flush()
        summary = SummaryDocument(
            document_id=document.id,
            title="测试总结",
            doc_type="general",
            status="ready",
            content_markdown="## 核心观点\n普朗克提出能量子假说。",
            content_html="<h2>核心观点</h2><p>普朗克提出能量子假说。</p>",
            options="{}",
        )
        session.add(summary)
        session.commit()
        return summary.id


def _base() -> KnowledgeBase:
    source = Source(id="S1", kind="summary", title="测试总结", ref="summary-1")
    return KnowledgeBase(
        sources=[source],
        chunks=[Chunk(source=source, text="普朗克提出能量子假说。", key="S1#1")],
    )


def test_knowledge_preflight_returns_an_estimate_for_selected_summary():
    summary_id = _seed_summary()

    with TestClient(app) as client:
        response = client.post(
            "/api/knowledge/preflight",
            json={
                "question": "普朗克提出了什么？",
                "summary_ids": [summary_id],
                "agent_mode": "deep",
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["estimated_low_tokens"] > 0
    assert body["estimated_high_tokens"] >= body["estimated_low_tokens"]
    assert "粗估" in body["note"]


def test_knowledge_task_runs_in_background_and_keeps_result(monkeypatch):
    init_database()

    def fake_ask(provider, question, knowledge_base, *, agent_mode="quick", on_step=None):
        step = Step("检索", "找到 1 条相关片段")
        if on_step is not None:
            on_step(step)
        return KnowledgeResult(
            answer="普朗克提出能量子 [S1]。",
            answer_html="<p>普朗克提出能量子 [S1]。</p>",
            sources=knowledge_base.sources,
            citations=[],
            conflicts=[],
            review_note="核对通过",
            steps=[step],
            prompt_tokens=12,
            completion_tokens=4,
            agent_mode=agent_mode,
        )

    monkeypatch.setattr(
        knowledge_tasks, "build_knowledge_base", lambda *_args, **_kwargs: (_base(), [])
    )
    monkeypatch.setattr(
        knowledge_tasks, "build_knowledge_provider", lambda *_args, **_kwargs: object()
    )
    monkeypatch.setattr(knowledge_tasks, "ask_knowledge", fake_ask)

    with SessionLocal() as session:
        task = knowledge_tasks.create_knowledge_task(
            session,
            question="普朗克提出了什么？",
            summary_ids=["summary-1"],
            links=[],
            agent_mode="quick",
        )
        task_id = task.id

    knowledge_tasks.run_knowledge_task(task_id, workspace_key())

    with SessionLocal() as session:
        done = session.get(KnowledgeAskTask, task_id)
        assert done is not None
        assert done.status == "done"
        assert done.prompt_tokens == 12
        assert done.completion_tokens == 4
        assert done.progress == 100
        assert "普朗克" in json.loads(done.result_json)["answer"]
        assert json.loads(done.steps_json)[0]["label"] == "检索"


def test_knowledge_task_api_can_be_polled(monkeypatch):
    summary_id = _seed_summary()
    monkeypatch.setattr(
        router_module.knowledge_tasks,
        "start_knowledge_task",
        lambda *_args, **_kwargs: None,
    )

    with TestClient(app) as client:
        created = client.post(
            "/api/knowledge/tasks",
            json={
                "question": "这篇讲了什么？",
                "summary_ids": [summary_id],
                "agent_mode": "quick",
            },
        )
        assert created.status_code == 202
        task_id = created.json()["id"]
        polled = client.get(f"/api/knowledge/tasks/{task_id}")

    assert polled.status_code == 200
    assert polled.json()["status"] == "queued"


def test_knowledge_task_api_returns_finished_result():
    init_database()
    source = Source(id="S1", kind="summary", title="测试总结", ref="summary-1")
    result = KnowledgeResult(
        answer="普朗克提出能量子 [S1]。",
        answer_html="<p>普朗克提出能量子 [S1]。</p>",
        sources=[source],
        citations=[],
        conflicts=[],
        review_note="核对通过",
        steps=[Step("完成", "答案引用了 1 处来源")],
        prompt_tokens=12,
        completion_tokens=4,
        duration_seconds=1.0,
        agent_mode="quick",
    )
    with SessionLocal() as session:
        task = KnowledgeAskTask(
            question="普朗克提出了什么？",
            summary_ids=json.dumps(["summary-1"]),
            links="[]",
            agent_mode="quick",
            status="done",
            progress=100,
            message="回答完成",
            prompt_tokens=12,
            completion_tokens=4,
            steps_json=json.dumps([{"label": "完成", "detail": "答案引用了 1 处来源"}]),
            result_json=json.dumps(asdict(result), ensure_ascii=False),
        )
        session.add(task)
        session.commit()
        task_id = task.id

    with TestClient(app) as client:
        response = client.get(f"/api/knowledge/tasks/{task_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "done"
    assert body["result"]["answer"] == "普朗克提出能量子 [S1]。"
    assert body["steps"][0]["label"] == "完成"


def test_knowledge_task_fails_when_account_is_disabled(monkeypatch):
    init_database()
    monkeypatch.setattr(knowledge_tasks.settings, "account_gate_enabled", True)
    monkeypatch.setattr(knowledge_tasks, "read_token", lambda: "test-token")
    monkeypatch.setattr(
        knowledge_tasks.account_api,
        "quota_check",
        lambda *_args, **_kwargs: {"allowed": False, "reason": "账号已被停用"},
    )
    with SessionLocal() as session:
        task = knowledge_tasks.create_knowledge_task(
            session,
            question="这个账号还能问吗？",
            summary_ids=["summary-1"],
            links=[],
            agent_mode="quick",
        )
        task_id = task.id

    knowledge_tasks.run_knowledge_task(task_id, workspace_key())

    with SessionLocal() as session:
        failed = session.get(KnowledgeAskTask, task_id)
        assert failed is not None
        assert failed.status == "failed"
        assert "停用" in (failed.error_message or "")
