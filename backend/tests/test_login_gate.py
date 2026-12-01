from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_local_content_readable_without_login() -> None:
    # 本地单机版不设登录门：文案列表与总结文档列表直接可读。
    assert client.get("/api/documents").status_code == 200
    assert client.get("/api/summaries").status_code == 200
