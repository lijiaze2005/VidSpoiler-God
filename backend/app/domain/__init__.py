from app.domain.enums import JobStage, JobStatus, Platform, SourceType
from app.domain.model import (
    EngineUnavailableError,
    InstallProgress,
    ModelDownloadError,
    ModelEngine,
    ModelError,
    ModelFile,
    ModelInstallBusyError,
    ModelNotFoundError,
    ModelSpec,
    ModelState,
    ModelStatus,
    ModelTier,
    human_size,
)
from app.domain.provider import ProviderSpec
from app.domain.transcript import MediaInfo, TranscriptChunk


class AccountBlocked(RuntimeError):
    """账号已停用，或无法确认账号状态。"""


__all__ = [
    "AccountBlocked",
    "EngineUnavailableError",
    "InstallProgress",
    "JobStage",
    "JobStatus",
    "MediaInfo",
    "ModelDownloadError",
    "ModelEngine",
    "ModelError",
    "ModelFile",
    "ModelInstallBusyError",
    "ModelNotFoundError",
    "ModelSpec",
    "ModelState",
    "ModelStatus",
    "ModelTier",
    "Platform",
    "ProviderSpec",
    "SourceType",
    "TranscriptChunk",
    "human_size",
]
