from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api import account as account_module
from app.infrastructure.account_store import clear_session
from app.main import app

client = TestClient(app)

JOB_PAYLOAD = {
    "source_type": "url",
    "source": "https://www.bilibili.com/video/BV1xx411c7mD",
    "summary_options": {"doc_type": "general"},
}


@pytest.fixture
def logged_out(monkeypatch):
    """把 conftest 里的「已登录」桩换回真实逻辑，模拟未登录。"""

    monkeypatch.setattr(account_module, "read_token", lambda: None)
    clear_session()
    yield
    clear_session()


def test_submitting_job_requires_login(logged_out):
    response = client.post("/api/jobs", json=JOB_PAYLOAD)
    assert response.status_code == 401
    assert "登录" in response.json()["detail"]


def test_local_content_is_still_readable_without_login(logged_out):
    # 文案列表与总结文档列表不设登录门：已有的东西不能被扣住
    assert client.get("/api/documents").status_code == 200
    assert client.get("/api/summaries").status_code == 200
