"""常用提示词模板：存下来、挑出来、改名、删掉。

模板是用户自己的小抄，只存在本机；上限跟「补充要求」一致，因为模板最终要填进
那个 500 字的输入框里。
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.models import PromptTemplate
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _clean_table():
    """测试库是整个会话共用的，每个用例开头先清一遍，免得互相看到对方的模板。"""

    init_database()
    with SessionLocal() as session:
        session.execute(delete(PromptTemplate))
        session.commit()


def _create(name: str, content: str):
    return client.post("/api/prompt-templates", json={"name": name, "content": content})


def test_list_starts_empty():
    assert client.get("/api/prompt-templates").json() == []


def test_create_returns_saved_template():
    response = _create("强调许可证", "重点讲清楚许可证怎么选。")
    assert response.status_code == 200
    payload = response.json()
    assert payload["name"] == "强调许可证"
    assert payload["content"] == "重点讲清楚许可证怎么选。"
    assert payload["use_count"] == 0
    assert payload["last_used_at"] is None
    assert payload["id"]

    assert [item["id"] for item in client.get("/api/prompt-templates").json()] == [
        payload["id"]
    ]


def test_create_trims_surrounding_whitespace():
    payload = _create("  工具清单  ", "\n把提到的工具名单独列一行。\n").json()
    assert payload["name"] == "工具清单"
    assert payload["content"] == "把提到的工具名单独列一行。"


def test_create_rejects_blank_name():
    assert _create("   ", "内容").status_code == 400


def test_create_rejects_blank_content():
    assert _create("名字", "  \n ").status_code == 400


def test_create_rejects_name_longer_than_limit():
    assert _create("名" * 31, "内容").status_code == 400


def test_create_rejects_content_longer_than_the_prompt_limit():
    assert _create("名字", "字" * 501).status_code == 400
    assert _create("名字", "字" * 500).status_code == 200


def test_saving_an_existing_name_overwrites_its_content():
    first = _create("强调许可证", "旧内容").json()
    again = _create("强调许可证", "新内容")
    assert again.status_code == 200
    assert again.json()["id"] == first["id"]
    assert again.json()["content"] == "新内容"
    assert len(client.get("/api/prompt-templates").json()) == 1


def test_list_puts_the_most_recently_used_first():
    older = _create("先存的", "内容一").json()
    newer = _create("后存的", "内容二").json()
    assert [item["id"] for item in client.get("/api/prompt-templates").json()] == [
        newer["id"],
        older["id"],
    ]

    assert client.post(f"/api/prompt-templates/{older['id']}/use").status_code == 200
    assert [item["id"] for item in client.get("/api/prompt-templates").json()] == [
        older["id"],
        newer["id"],
    ]


def test_mark_used_counts_uses_and_stamps_the_time():
    created = _create("强调许可证", "内容").json()
    assert created["use_count"] == 0

    payload = client.post(f"/api/prompt-templates/{created['id']}/use").json()
    assert payload["use_count"] == 1
    assert payload["last_used_at"]
    assert client.post(f"/api/prompt-templates/{created['id']}/use").json()["use_count"] == 2


def test_mark_used_on_unknown_id_is_404():
    assert client.post("/api/prompt-templates/nope/use").status_code == 404


def test_update_renames_and_rewrites_content():
    created = _create("旧名字", "旧内容").json()
    response = client.patch(
        f"/api/prompt-templates/{created['id']}",
        json={"name": "新名字", "content": "新内容"},
    )
    assert response.status_code == 200
    assert response.json()["name"] == "新名字"
    assert response.json()["content"] == "新内容"
    # 改名不算「用过」，不改变排序
    assert response.json()["last_used_at"] is None


def test_update_can_change_only_the_name():
    created = _create("旧名字", "内容").json()
    payload = client.patch(
        f"/api/prompt-templates/{created['id']}", json={"name": "新名字"}
    ).json()
    assert payload["name"] == "新名字"
    assert payload["content"] == "内容"


def test_update_rejects_blank_name():
    created = _create("名字", "内容").json()
    response = client.patch(
        f"/api/prompt-templates/{created['id']}", json={"name": "   "}
    )
    assert response.status_code == 400


def test_rename_onto_an_existing_name_is_rejected():
    kept = _create("已经有的名字", "内容一").json()
    other = _create("另一个名字", "内容二").json()

    response = client.patch(
        f"/api/prompt-templates/{other['id']}", json={"name": "已经有的名字"}
    )

    assert response.status_code == 400
    names = [item["name"] for item in client.get("/api/prompt-templates").json()]
    assert sorted(names) == ["另一个名字", "已经有的名字"]
    assert client.get("/api/prompt-templates").json()[0]["id"] in {kept["id"], other["id"]}


def test_update_on_unknown_id_is_404():
    assert client.patch("/api/prompt-templates/nope", json={"name": "名字"}).status_code == 404


def test_delete_removes_the_template():
    created = _create("名字", "内容").json()
    response = client.delete(f"/api/prompt-templates/{created['id']}")
    assert response.status_code == 200
    assert response.json() == {"id": created["id"], "removed": True}
    assert client.get("/api/prompt-templates").json() == []


def test_delete_on_unknown_id_is_404():
    assert client.delete("/api/prompt-templates/nope").status_code == 404
