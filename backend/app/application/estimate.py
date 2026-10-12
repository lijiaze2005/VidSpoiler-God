from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.summary_text import (
    CHUNK_TOKEN_LIMIT,
    PREFILL_TOKEN_LIMIT,
    estimate_tokens,
)
from app.domain.summary_options import SummaryOptions
from app.infrastructure.models import Job, SummaryDocument

# 冷启动常量：跑过几条任务之后会被本机实测中位数替换（见 EstimateBook.from_session）
COLD_DOWNLOAD = {
    "bilibili": 60.0,
    "douyin": 45.0,
    "kuaishou": 45.0,
    "xiaohongshu": 45.0,
    "wechat": 90.0,
}
DEFAULT_DOWNLOAD = 90.0
CONVERT_FACTOR = 0.05
CONVERT_FIXED = 3.0
# 每秒音频需要多少秒识别（realtime factor），按模型区分
TRANSCRIBE_FACTORS = {
    "sensevoice-small": 0.12,
    "faster-whisper-small": 0.6,
    "faster-whisper-medium": 1.8,
}
DEFAULT_TRANSCRIBE = 0.3
SUMMARY_SECONDS_PER_1K_TOKENS = 1.5
SUMMARY_FIXED = 10.0
UNCERTAINTY = 1.4
MIN_SAMPLES = 3
# 一个字约 0.7 token，反过来说 1 token 约 1.4 字
CHARS_PER_TOKEN = 1.4


def estimate_summary_tokens(text: str, options: SummaryOptions) -> int:
    return estimate_tokens(text) + options.max_output_tokens


@dataclass(slots=True)
class StageEstimate:
    download: float
    convert: float
    transcribe: float
    summarize: float
    queue: float = 0.0

    @property
    def total(self) -> float:
        return self.download + self.convert + self.transcribe + self.summarize + self.queue

    def as_dict(self) -> dict[str, float]:
        return {
            "download_seconds": round(self.download, 1),
            "convert_seconds": round(self.convert, 1),
            "transcribe_seconds": round(self.transcribe, 1),
            "summarize_seconds": round(self.summarize, 1),
            "queue_seconds": round(self.queue, 1),
            "total_seconds": round(self.total, 1),
            "total_high_seconds": round(self.total * UNCERTAINTY, 1),
        }


@dataclass(slots=True)
class EstimateBook:
    """历史实测的估算参考：样本不足时回落到冷启动常量。"""

    download: dict[str, float] = field(default_factory=dict)
    transcribe: dict[str, float] = field(default_factory=dict)
    summary_rate: float = SUMMARY_SECONDS_PER_1K_TOKENS

    @classmethod
    def empty(cls) -> EstimateBook:
        return cls()

    @classmethod
    def from_session(cls, session: Session) -> EstimateBook:
        downloads: dict[str, list[float]] = defaultdict(list)
        factors: dict[str, list[float]] = defaultdict(list)
        rates: list[float] = []
        jobs = session.scalars(
            select(Job)
            .where(Job.stage_timings.is_not(None))
            .order_by(Job.created_at.desc())
            .limit(500)
        )
        for job in jobs:
            timings = json.loads(job.stage_timings or "{}")
            download = timings.get("download")
            if isinstance(download, (int, float)):
                downloads[job.platform].append(float(download))
            transcribe = timings.get("transcribe")
            audio = timings.get("audio_seconds")
            if (
                isinstance(transcribe, (int, float))
                and isinstance(audio, (int, float))
                and audio > 0
                and job.model_id
            ):
                factors[job.model_id].append(float(transcribe) / float(audio))
        summaries = session.scalars(
            select(SummaryDocument)
            .where(SummaryDocument.status == "ready", SummaryDocument.duration_seconds > 0)
            .order_by(SummaryDocument.created_at.desc())
            .limit(500)
        )
        for summary in summaries:
            rates.append(summary.duration_seconds / (max(summary.prompt_tokens, 1) / 1000))
        return cls(
            download={
                key: median(values)
                for key, values in downloads.items()
                if len(values) >= MIN_SAMPLES
            },
            transcribe={
                key: median(values)
                for key, values in factors.items()
                if len(values) >= MIN_SAMPLES
            },
            summary_rate=(
                median(rates) if len(rates) >= MIN_SAMPLES else SUMMARY_SECONDS_PER_1K_TOKENS
            ),
        )

    def _transcribe_factor(self, model_id: str | None) -> float:
        if model_id and model_id in self.transcribe:
            return self.transcribe[model_id]
        return TRANSCRIBE_FACTORS.get(model_id or "", DEFAULT_TRANSCRIBE)

    def summary_for(self, text_chars: int) -> float:
        tokens = text_chars / CHARS_PER_TOKEN
        chunks = max(1, -(-tokens // CHUNK_TOKEN_LIMIT)) if tokens > PREFILL_TOKEN_LIMIT else 1
        return tokens / 1000 * self.summary_rate * chunks + SUMMARY_FIXED

    def for_link(
        self,
        platform: str,
        *,
        duration_seconds: float | None = None,
        model_id: str | None = None,
        text_chars: int = 0,
        queue_seconds: float = 0.0,
    ) -> StageEstimate:
        # 还没解析出时长时按 5 分钟估，属于「提交前的粗估」
        audio = duration_seconds or 300.0
        download = self.download.get(platform, COLD_DOWNLOAD.get(platform, DEFAULT_DOWNLOAD))
        convert = audio * CONVERT_FACTOR + CONVERT_FIXED
        transcribe = audio * self._transcribe_factor(model_id)
        summarize = self.summary_for(text_chars) if text_chars else SUMMARY_FIXED * 3
        return StageEstimate(download, convert, transcribe, summarize, queue_seconds)

    def for_file(
        self,
        duration_seconds: float,
        *,
        model_id: str | None = None,
        text_chars: int = 0,
        queue_seconds: float = 0.0,
    ) -> StageEstimate:
        convert = duration_seconds * CONVERT_FACTOR + CONVERT_FIXED
        transcribe = duration_seconds * self._transcribe_factor(model_id)
        summarize = self.summary_for(text_chars) if text_chars else SUMMARY_FIXED * 3
        return StageEstimate(0.0, convert, transcribe, summarize, queue_seconds)
