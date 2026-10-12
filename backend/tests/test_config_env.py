from pathlib import Path

import app.config as config_module
from app.config import Settings


def test_defaults_and_ready_flag(monkeypatch):
    for name in (
        "VTW_DEEPSEEK_API_KEY",
        "VTW_DEEPSEEK_MODEL",
        "VTW_DEEPSEEK_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(_env_file=None)
    assert settings.deepseek_model == "deepseek-chat"
    assert settings.deepseek_base_url == "https://api.deepseek.com"
    assert settings.deepseek_api_key == ""
    assert settings.deepseek_ready is False


def test_reads_from_env_file(tmp_path, monkeypatch):
    # 环境变量优先于 .env.local，这里先清掉 conftest 为提交入口准备的假 Key
    monkeypatch.delenv("VTW_DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("VTW_DEEPSEEK_MODEL", raising=False)
    env_file = tmp_path / ".env.local"
    env_file.write_text(
        "VTW_DEEPSEEK_API_KEY=sk-from-file\nVTW_DEEPSEEK_MODEL=deepseek-reasoner\n",
        encoding="utf-8",
    )
    settings = Settings(_env_file=str(env_file))
    assert settings.deepseek_api_key == "sk-from-file"
    assert settings.deepseek_model == "deepseek-reasoner"
    assert settings.deepseek_ready is True


def test_environment_overrides_value_in_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env.local"
    env_file.write_text("VTW_DEEPSEEK_API_KEY=sk-from-file\n", encoding="utf-8")
    monkeypatch.setenv("VTW_DEEPSEEK_API_KEY", "sk-from-env")
    assert Settings(_env_file=str(env_file)).deepseek_api_key == "sk-from-env"


def test_env_files_are_absolute_paths_at_repo_root():
    env_files = config_module.Settings.model_config.get("env_file") or ()
    assert [Path(item).name for item in env_files] == [".env.local", ".env"]
    # 绝对路径：不管从哪个目录起服务，都能读到仓库根目录的 .env.local
    assert all(Path(item).is_absolute() for item in env_files)
    assert config_module.settings.env_file_path == config_module.REPO_ROOT / ".env.local"
