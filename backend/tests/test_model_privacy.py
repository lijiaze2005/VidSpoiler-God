"""模型的对外口径：界面只说「模型 1/2/3/4」和它的特点，不说具体是哪家的什么模型。

用户需要知道的是「哪个快、哪个准、多大、时间轴多细」，不是模型的名字。
序号写死：装了哪几个、删掉哪一个，都不许让别的模型换号。
"""

import re

import pytest
from fastapi.testclient import TestClient

from app.domain import EngineUnavailableError, ModelEngine
from app.infrastructure import model_store
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.model_catalog import CATALOG, public_model_name
from app.infrastructure.models import Job
from app.main import app

client = TestClient(app)

# 界面上不允许出现的字样（不区分大小写）：模型名、引擎名、来源站
BANNED = (
    "sensevoice",
    "sense-voice",
    "faster-whisper",
    "whisper",
    "ct-transformer",
    "sherpa",
    "阿里",
    "modelscope",
    "huggingface",
    "hf-mirror",
)

# 序号是固定的：改动它等于让老用户认不出自己的模型
EXPECTED_LABELS = {
    "sensevoice-small": "模型 1",
    "faster-whisper-small": "模型 2",
    "faster-whisper-medium": "模型 3",
    "punct-ct-transformer-zh-en": "模型 4",
}


@pytest.fixture(autouse=True)
def _database():
    init_database()


def _leaks(text: str) -> bool:
    lowered = text.lower()
    return any(token in lowered for token in BANNED)


def test_catalog_labels_are_fixed_numbers():
    assert {key: spec.name for key, spec in CATALOG.items()} == EXPECTED_LABELS


def test_catalog_user_facing_text_has_no_model_names():
    for spec in CATALOG.values():
        for field in (spec.name, spec.description, spec.languages, spec.note or ""):
            assert not _leaks(field), f"{spec.id} 的文案里还有模型名：{field}"


def test_models_endpoint_lists_numbers_and_features_only():
    payload = client.get("/api/models").json()
    assert payload["models"], "模型目录不该是空的"
    for model in payload["models"]:
        assert re.fullmatch(r"模型 \d", model["name"]), model["name"]
        for field in ("name", "description", "languages", "note", "message"):
            value = model.get(field) or ""
            assert not _leaks(value), f"{model['id']} 的 {field} 里还有模型名：{value}"


def test_missing_engine_message_does_not_name_the_package(monkeypatch):
    monkeypatch.setattr(model_store, "package_available", lambda _engine: False)
    with pytest.raises(EngineUnavailableError) as excinfo:
        model_store.ensure_engine_ready(ModelEngine.FASTER_WHISPER, "精准时间轴")
    message = str(excinfo.value)
    assert not _leaks(message), message
    assert "运行组件" in message


def test_missing_model_message_uses_the_number(monkeypatch):
    monkeypatch.setattr(model_store, "package_available", lambda _engine: True)
    monkeypatch.setattr(model_store, "resolve_engine", lambda _engine: None)
    with pytest.raises(EngineUnavailableError) as excinfo:
        model_store.ensure_engine_ready(ModelEngine.FASTER_WHISPER, "精准时间轴")
    message = str(excinfo.value)
    assert "模型 2、模型 3" in message
    assert not _leaks(message), message


def test_public_model_name_prefers_the_number_by_id():
    assert public_model_name("faster-whisper-small", "faster-whisper small（推荐）") == "模型 2"


def test_public_model_name_hides_legacy_names():
    # 老任务库里存的是旧模型名，而且没有能对上的模型编号
    assert public_model_name(None, "SenseVoice Small（极速文本）") == "识别模型"
    assert public_model_name("removed-model", "某个下架的模型") == "识别模型"


def test_public_model_name_keeps_neutral_values():
    assert public_model_name(None, "模型 3") == "模型 3"
    assert public_model_name(None, None) is None


def test_job_list_hides_the_legacy_model_name():
    with SessionLocal() as session:
        job = Job(
            source_type="url",
            source_value="https://example.com/old",
            mode="accurate",
            model_id="faster-whisper-small",
            model_name="faster-whisper small（推荐）",
            status="completed",
        )
        session.add(job)
        session.commit()
        job_id = job.id

    items = client.get("/api/jobs?limit=20").json()["items"]
    mine = next(item for item in items if item["id"] == job_id)
    assert mine["model_name"] == "模型 2"
