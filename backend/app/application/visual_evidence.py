"""本地视频画面证据：抽关键帧并尝试本地 OCR。

OCR 是可选能力。没装配 OCR 引擎、抽帧失败或视频没有画面时，调用方拿到一个
带说明的降级结果，总结 Agent 会继续走纯文本路径。
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from app.infrastructure.media import find_tool
from app.infrastructure.models import Document, VideoEvidence

VIDEO_SUFFIXES = {".mp4", ".mkv", ".mov", ".webm", ".avi"}


@dataclass(frozen=True, slots=True)
class VisualExtractionResult:
    frames: int
    evidence_count: int
    ocr_available: bool
    note: str = ""


def _extract_frames(
    source: Path,
    workspace: Path,
    *,
    interval_seconds: int = 90,
    max_frames: int = 12,
) -> list[tuple[Path, int]]:
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        return []
    target = workspace / "agent_frames"
    target.mkdir(parents=True, exist_ok=True)
    pattern = str(target / "frame_%03d.jpg")
    result = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-i",
            str(source),
            "-vf",
            f"fps=1/{max(1, interval_seconds)},scale=1280:-1",
            "-frames:v",
            str(max_frames),
            pattern,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )
    if result.returncode != 0:
        return []
    return [
        (path, index * interval_seconds * 1000)
        for index, path in enumerate(sorted(target.glob("frame_*.jpg")))
    ]


_OCR_ENGINE = None
_OCR_FAILED = False


def _ocr_image(frame: Path) -> tuple[str, float] | None:
    """尝试本地 RapidOCR；未安装时返回 None，不抛异常。"""

    global _OCR_ENGINE, _OCR_FAILED
    if _OCR_FAILED:
        return None
    if _OCR_ENGINE is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except Exception:  # noqa: BLE001 - OCR 是可选依赖，任何导入失败都降级
            _OCR_FAILED = True
            return None
        try:
            _OCR_ENGINE = RapidOCR()
        except Exception:  # noqa: BLE001 - 引擎初始化失败同样降级
            _OCR_FAILED = True
            return None
    try:
        result, _elapsed = _OCR_ENGINE(str(frame))
    except Exception:  # noqa: BLE001 - 单帧识别失败不应中断整条任务
        return None
    lines: list[str] = []
    scores: list[float] = []
    for item in result or []:
        if not isinstance(item, (list, tuple)) or len(item) < 3:
            continue
        text = str(item[1] or "").strip()
        if not text:
            continue
        lines.append(text)
        try:
            scores.append(float(item[2]))
        except (TypeError, ValueError):
            pass
    if not lines:
        return None
    return "\n".join(lines), (sum(scores) / len(scores) if scores else 0.5)


def collect_visual_evidence(
    session: Session,
    document: Document,
    source: Path,
    workspace: Path,
    *,
    interval_seconds: int = 90,
    max_frames: int = 12,
) -> VisualExtractionResult:
    """抽帧并保存 OCR 证据；重复调用会先清掉旧画面证据。"""

    if source.suffix.lower() not in VIDEO_SUFFIXES:
        return VisualExtractionResult(0, 0, False, "不是视频文件，跳过画面分析")
    frames = _extract_frames(
        source,
        workspace,
        interval_seconds=interval_seconds,
        max_frames=max_frames,
    )
    if not frames:
        return VisualExtractionResult(0, 0, False, "没有抽到可用画面")

    session.query(VideoEvidence).filter_by(
        document_id=document.id, kind="frame_ocr"
    ).delete()
    saved = 0
    ocr_available = False
    for frame, start_ms in frames:
        recognized = _ocr_image(frame)
        if recognized is None:
            continue
        ocr_available = True
        text, confidence = recognized
        session.add(
            VideoEvidence(
                document_id=document.id,
                kind="frame_ocr",
                text=text,
                start_ms=start_ms,
                end_ms=start_ms,
                confidence=confidence,
                meta='{"source":"local_frame_ocr"}',
            )
        )
        saved += 1
    session.commit()
    note = (
        f"已分析 {len(frames)} 帧，保存 {saved} 条画面文字"
        if saved
        else f"已抽取 {len(frames)} 帧，但本地 OCR 不可用，已降级为纯文本"
    )
    return VisualExtractionResult(
        frames=len(frames),
        evidence_count=saved,
        ocr_available=ocr_available,
        note=note,
    )
