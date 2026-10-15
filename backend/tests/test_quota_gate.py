"""付费门：没开通额度的账号不能转写（付费先按额度模拟）。

门立在服务端，本机只在提交前问一句；和本机有没有文件无关。
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api import account as account_module
from app.application import worker as worker_module
from app.application import entitlement as entitlement_module
from app.infrastructure.account_api import AccountApiError
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.models import Document, Job
from app.main import app

client = TestClient(app)

SOURCE = "https://www.bilibili.com/video/BV1xx411c7mD"


@pytest.fixture(autouse=True)
def _database():
    """TestClient 不经 context manager 起不到 lifespan，这里显式建表。"""

    init_database()


def _stub_quota(monkeypatch, payload: dict[str, object] | Exception) -> None:
    def fake(_token: str, _seconds: float) -> dict[str, object]:
        if isinstance(payload, Exception):
            raise payload
        return payload

    monkeypatch.setattr(account_module.account_api, "quota_check", fake)


def _submit():
    return client.post(
        "/api/jobs",
        json={"source_type": "url", "source": SOURCE, "mode": "fast"},
    )


def test_submit_is_blocked_when_the_account_was_not_opened(monkeypatch):
    _stub_quota(
        monkeypatch,
        {"allowed": False, "reason": "这个账号还没开通转写额度，请联系管理员开通"},
    )

    blocked_source = "https://www.bilibili.com/video/BV1quota0001"
    response = client.post(
        "/api/jobs",
        json={"source_type": "url", "source": blocked_source, "mode": "fast"},
    )

    assert response.status_code == 402
    assert "开通" in response.json()["detail"]
    # 被拦住就不该留下任务记录
    others = client.get("/api/jobs?limit=50").json()["items"]
    assert [item for item in others if item["source_value"] == blocked_source] == []


def test_submit_is_blocked_when_the_quota_is_not_enough(monkeypatch):
    _stub_quota(monkeypatch, {"allowed": False, "reason": "额度不够：这次预计要 40.0 分钟，还剩 3.0 分钟"})

    response = _submit()

    assert response.status_code == 402
    assert "额度不够" in response.json()["detail"]


def test_submit_goes_through_when_the_quota_allows(monkeypatch):
    _stub_quota(monkeypatch, {"allowed": True, "reason": ""})

    response = _submit()

    assert response.status_code == 201
    assert response.json()["source_value"] == SOURCE


def test_unreachable_server_says_so_instead_of_pretending(monkeypatch):
    _stub_quota(
        monkeypatch,
        AccountApiError("SERVER_UNREACHABLE", "连不上账号服务端：请确认服务端已启动"),
    )

    response = _submit()

    assert response.status_code == 503
    assert "连不上账号服务端" in response.json()["detail"]


def test_the_gate_covers_retrying_a_summary_too(monkeypatch):
    """重跑总结也是一次消耗，不能绕过这道门。"""

    _stub_quota(monkeypatch, {"allowed": False, "reason": "这个账号还没开通转写额度，请联系管理员开通"})
    with SessionLocal() as session:
        job = Job(source_type="url", source_value=SOURCE, status="failed")
        session.add(job)
        session.commit()
        job_id = job.id

    response = client.post(f"/api/jobs/{job_id}/retry-summary")
    assert response.status_code == 402


def test_finishing_a_job_reports_the_video_length_once(monkeypatch):
    """跑完按视频实际时长结算一次；再收尾一次不会重复记账。"""

    spent: list[float] = []

    def fake_spend(_token: str, seconds: float) -> dict[str, object]:
        spent.append(seconds)
        return {"allowed": True}

    monkeypatch.setattr(account_module.account_api, "quota_spend", fake_spend)
    # 结算走的是应用层那个模块，它自己绑定 read_token，得单独桩一下「已登录」
    monkeypatch.setattr(entitlement_module, "read_token", lambda: "test-token")

    with SessionLocal() as session:
        document = Document(
            title="按时长计费的视频",
            platform="bilibili",
            source_type="url",
            source_value="https://www.bilibili.com/video/BV1quota0002",
            status="draft",
            duration_seconds=600.0,
        )
        session.add(document)
        session.flush()
        job = Job(
            document_id=document.id,
            source_type="url",
            source_value=document.source_value,
            status="running",
            transcript_source="asr",
            model_name="模型 1",
        )
        session.add(job)
        session.commit()
        job_id = job.id

    with SessionLocal() as session:
        job = session.get(Job, job_id)
        assert job is not None
        worker = worker_module.LocalWorker()
        worker._complete_job(session, job, Path(tempfile.mkdtemp()))
        assert spent == [600.0]
        assert job.usage_reported_at is not None

        # 再收尾一次：标记已在，不该重复扣
        worker._complete_job(session, job, Path(tempfile.mkdtemp()))
        assert spent == [600.0]


def _seed_finished_job(title: str, seconds: float, *, status: str = "completed") -> str:
    """造一条已结束、但用量还没报上去的任务。"""

    init_database()
    with SessionLocal() as session:
        document = Document(
            title=title,
            platform="bilibili",
            source_type="url",
            source_value=f"https://example.com/{title}",
            status="draft",
            duration_seconds=seconds,
        )
        session.add(document)
        session.flush()
        job = Job(
            document_id=document.id,
            source_type="url",
            source_value=document.source_value,
            status=status,
            transcript_source="asr",
        )
        session.add(job)
        session.commit()
        return job.id


def _unreported(job_ids: list[str]) -> list[str]:
    """这些任务里还有哪些没盖章（只看本用例自己造的，别的用例的数据不算）。"""

    with SessionLocal() as session:
        return [
            job_id
            for job_id in job_ids
            if (job := session.get(Job, job_id)) is not None and job.usage_reported_at is None
        ]


def test_pending_usage_is_reported_on_the_next_sync_tick(monkeypatch):
    """当时没报上的用量，等同步再跑时一起补上——一次合并上报，报完就盖章。"""

    spent: list[float] = []
    monkeypatch.setattr(
        account_module.account_api,
        "quota_spend",
        lambda _token, seconds: spent.append(seconds) or {"allowed": True},
    )
    monkeypatch.setattr(entitlement_module, "read_token", lambda: "test-token")

    first = _seed_finished_job("欠账一", 600.0)
    second = _seed_finished_job("欠账二", 300.0)
    still_running = _seed_finished_job("还在跑的", 120.0, status="running")

    with SessionLocal() as session:
        result = entitlement_module.settle_pending_usage(session)

    assert spent == [900.0]
    assert result["reported"] == 2
    # 还在跑的那条不算账，留着收尾时再报
    assert _unreported([first, second, still_running]) == [still_running]

    # 再跑一遍：没有欠账，不再上报
    with SessionLocal() as session:
        entitlement_module.settle_pending_usage(session)
    assert spent == [900.0]


def test_failed_report_keeps_the_marker_for_retry(monkeypatch):
    """服务端不通时不许盖章，否则这笔账就永远丢了。"""

    def boom(_token: str, _seconds: float) -> dict[str, object]:
        raise AccountApiError("SERVER_UNREACHABLE", "连不上账号服务端")

    monkeypatch.setattr(account_module.account_api, "quota_spend", boom)
    monkeypatch.setattr(entitlement_module, "read_token", lambda: "test-token")
    job_id = _seed_finished_job("报不上去的", 240.0)

    with SessionLocal() as session:
        entitlement_module.settle_pending_usage(session)

    assert _unreported([job_id]) == [job_id]


def test_not_logged_in_leaves_everything_pending(monkeypatch):
    """没登录就别动账：留着等登录后再补。"""

    spent: list[float] = []
    monkeypatch.setattr(
        account_module.account_api,
        "quota_spend",
        lambda _token, seconds: spent.append(seconds) or {"allowed": True},
    )
    monkeypatch.setattr(entitlement_module, "read_token", lambda: None)
    job_id = _seed_finished_job("登出期间的", 180.0)

    with SessionLocal() as session:
        entitlement_module.settle_pending_usage(session)

    assert spent == []
    assert _unreported([job_id]) == [job_id]
