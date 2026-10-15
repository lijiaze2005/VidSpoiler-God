"""按账号分数据空间：登 A 看不到 B 的东西，没登录什么都看不到。

同一台电脑上可以注册多个账号，但每个账号一套自己的库、自己的封面；
模型与更新包是共享的，不按账号复制。
"""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.infrastructure import account_store, workspace
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.models import Document
from app.main import app

client = TestClient(app)


def _login_as(monkeypatch, phone: str | None) -> None:
    """把本机登录态换成一个（不写真实文件）。"""

    monkeypatch.setattr(
        account_store, "read_session", lambda: ({"phone": phone} if phone else None)
    )


def _seed(title: str) -> None:
    init_database()
    with SessionLocal() as session:
        session.add(
            Document(
                title=title,
                platform="bilibili",
                source_type="url",
                source_value=f"https://example.com/{title}",
                status="draft",
            )
        )
        session.commit()


def _titles() -> list[str]:
    return [item["title"] for item in client.get("/api/documents?limit=20").json()["items"]]


def test_two_accounts_never_see_each_other(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")

    _login_as(monkeypatch, "13800000001")
    _seed("甲账号的文案")
    assert _titles() == ["甲账号的文案"]

    # 换号 —— 就像用户在界面上退出再登另一个账号
    _login_as(monkeypatch, "13800000002")
    init_database()
    assert _titles() == []
    _seed("乙账号的文案")
    assert _titles() == ["乙账号的文案"]

    # 换回甲：还是只有甲的东西
    _login_as(monkeypatch, "13800000001")
    init_database()
    assert _titles() == ["甲账号的文案"]


def test_logged_out_sees_nothing(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")

    _login_as(monkeypatch, "13800000003")
    _seed("某个账号的文案")

    _login_as(monkeypatch, None)
    init_database()
    assert _titles() == []


def test_each_account_has_its_own_database_file(monkeypatch, tmp_path) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setattr(settings, "data_dir", data_dir)

    for phone in ("13800000004", "13800000005"):
        _login_as(monkeypatch, phone)
        init_database()

    assert (data_dir / "accounts" / "13800000004" / "workbench.db").exists()
    assert (data_dir / "accounts" / "13800000005" / "workbench.db").exists()
    # 没登录时用的是空空间，不是谁的家
    _login_as(monkeypatch, None)
    assert workspace.workspace_dir() == data_dir / "accounts" / "_anon"


def test_models_and_updates_stay_shared(monkeypatch, tmp_path) -> None:
    """模型几百兆，不能按账号复制一份。"""

    data_dir = tmp_path / "data"
    monkeypatch.setattr(settings, "data_dir", data_dir)

    _login_as(monkeypatch, "13800000006")
    assert settings.models_root == data_dir / "models"
    assert settings.updates_dir == data_dir / "updates"

    _login_as(monkeypatch, "13800000007")
    assert settings.models_root == data_dir / "models"


def test_covers_follow_the_account(monkeypatch, tmp_path) -> None:
    from app.infrastructure.cover_store import cover_dir

    data_dir = tmp_path / "data"
    monkeypatch.setattr(settings, "data_dir", data_dir)

    _login_as(monkeypatch, "13800000008")
    assert cover_dir() == data_dir / "accounts" / "13800000008" / "covers"

    _login_as(monkeypatch, "13800000009")
    assert cover_dir() == data_dir / "accounts" / "13800000009" / "covers"


def test_old_files_at_the_root_are_left_alone(monkeypatch, tmp_path) -> None:
    """升级前躺在数据目录根下的那套文件不再被读取，也不去动它。"""

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    old_db = data_dir / "workbench.db"
    old_db.write_bytes(b"")
    connection = sqlite3.connect(old_db)
    connection.execute("CREATE TABLE documents (id VARCHAR(36) PRIMARY KEY)")
    connection.close()
    monkeypatch.setattr(settings, "data_dir", data_dir)

    _login_as(monkeypatch, "13800000010")
    init_database()

    # 老文件原样留着（不搬、不删），但当前账号的数据空间是干净的
    assert old_db.exists()
    assert (data_dir / "accounts" / "13800000010" / "workbench.db").exists()
    assert _titles() == []
