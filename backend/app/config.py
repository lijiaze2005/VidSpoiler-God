from __future__ import annotations

import os
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# 仓库根目录：.env.local 放在这里，与启动器的工作目录一致，也不受「在哪个目录起服务」影响
REPO_ROOT = Path(__file__).resolve().parents[2]


def default_data_dir() -> Path:
    override = os.getenv("VTW_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()

    local_app_data = os.getenv("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "VideoTranscriptWorkbench"
    return Path.home() / ".video-transcript-workbench"


class Settings(BaseSettings):
    app_name: str = "VidSpoiler"
    app_version: str = "0.1.5"
    data_dir: Path = default_data_dir()
    worker_enabled: bool = True
    upload_max_mb: int = 4096
    # 模型安装目录。留空时使用 data_dir/models。
    models_dir: Path | None = None
    download_retries: int = 3
    download_timeout_seconds: float = 60.0
    # 版本更新：默认查 GitHub Releases。要换成镜像或自建服务时，用
    # VTW_UPDATE_API_BASE / VTW_UPDATE_REPO 覆盖，不用改代码。
    update_api_base: str = "https://api.github.com"
    update_repo: str = "splexuan/video-transcript-workbench"
    # 自动检查的节流间隔（小时）：每打开一次页面都会问一次版本，靠它避免反复打远程。
    update_check_interval_hours: float = 12.0
    # 精准识别（faster-whisper）运行参数：只在 CPU 上推理，不依赖 CUDA / cuDNN。
    # 留空用 int8（实测最快的 CPU 精度），可显式指定 ctranslate2 支持的其它精度。
    whisper_compute_type: str = ""
    whisper_beam_size: int = 5
    # VAD 预处理需要 onnxruntime。部分 Windows 环境下 onnxruntime 加载即崩溃，
    # 因此默认关闭；显式打开时会先在子进程里探测可用性，避免拖垮主进程。
    whisper_vad: bool = False
    dev_origins: tuple[str, ...] = (
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    )

    # AI 总结：Key 走 .env.local / 环境变量，不进数据库、不下发到前端
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-chat"
    deepseek_base_url: str = "https://api.deepseek.com"

    # 账号服务端（Django）的地址：本机开发指向本机的 8000，将来上线改成云主机地址
    server_base_url: str = "http://127.0.0.1:8000"
    server_timeout_seconds: float = 15.0

    model_config = SettingsConfigDict(
        env_prefix="VTW_",
        case_sensitive=False,
        env_file=(str(REPO_ROOT / ".env.local"), str(REPO_ROOT / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def deepseek_ready(self) -> bool:
        return bool(self.deepseek_api_key.strip())

    @property
    def env_file_path(self) -> Path:
        """`.env.local` 的绝对路径：提示用户去哪儿填 Key，也供接口回给前端。"""

        return REPO_ROOT / ".env.local"

    @property
    def database_url(self) -> str:
        """当前数据空间的库地址（按登录账号变）。"""

        from app.infrastructure.workspace import workspace_dir

        return f"sqlite:///{(workspace_dir() / 'workbench.db').as_posix()}"

    @property
    def inbox_dir(self) -> Path:
        from app.infrastructure.workspace import workspace_dir

        return workspace_dir() / "inbox"

    @property
    def work_dir(self) -> Path:
        from app.infrastructure.workspace import workspace_dir

        return workspace_dir() / "work"

    @property
    def models_root(self) -> Path:
        return self.models_dir or (self.data_dir / "models")

    @property
    def updates_dir(self) -> Path:
        """下载好的新版本压缩包放这里；替换程序目录由用户手动完成。"""

        return self.data_dir / "updates"


settings = Settings()
