from __future__ import annotations

import io
import json
import re
import zipfile
from collections.abc import Sequence
from html import escape

from app.application.html_export import (
    blocks_from_text,
    parse_html,
    render_docx,
    render_print_html,
)
from app.application.pdf_export import html_to_pdf
from app.application.text_formatting import transcript_as_text, transcript_blocks
from app.domain.summary_options import DOC_TYPE_LABELS
from app.infrastructure.models import Document
from app.infrastructure.platform_media import platform_label

DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF_MEDIA_TYPE = "application/pdf"


def _source_meta(*, document_title: str, platform: str, summary) -> str:
    parts = [f"来源：{document_title}（{platform_label(platform)}）"]
    if summary is not None:
        parts.append(f"类型：{DOC_TYPE_LABELS.get(summary.doc_type, summary.doc_type)}")
        parts.append(f"生成时间：{summary.created_at:%Y-%m-%d %H:%M}")
        if summary.model:
            parts.append(f"模型：{summary.model}")
        parts.append(
            f"用量：{summary.prompt_tokens + summary.completion_tokens} tokens"
        )
    return " · ".join(parts)


def export_summary(
    summary,
    *,
    document_title: str,
    platform: str,
    file_format: str,
) -> tuple[bytes, str, str]:
    """总结稿导出：正文以编辑后的 HTML 为准，Word 与 PDF 共用同一份内容。"""

    safe_format = file_format.lower()
    meta = _source_meta(document_title=document_title, platform=platform, summary=summary)
    if safe_format == "docx":
        blocks = parse_html(summary.content_html)
        return (
            render_docx(blocks, title=summary.title, subtitle=meta),
            DOCX_MEDIA_TYPE,
            "docx",
        )
    if safe_format == "pdf":
        html = render_print_html(
            title=summary.title, body_html=summary.content_html, meta=meta
        )
        return html_to_pdf(html), PDF_MEDIA_TYPE, "pdf"
    raise ValueError("总结稿只支持 Word（docx）与 PDF 导出")


def export_document_file(
    document: Document,
    file_format: str,
    *,
    paragraphs: bool = False,
) -> tuple[bytes, str, str]:
    """文案导出 Word / PDF：正文规则与编辑页、txt 导出完全一致。"""

    safe_format = file_format.lower()
    text = transcript_as_text(_segment_tuples(document), paragraphs=paragraphs)
    meta = _source_meta(document_title=document.title, platform=document.platform, summary=None)
    if safe_format == "docx":
        return (
            render_docx(blocks_from_text(text), title=document.title, subtitle=meta),
            DOCX_MEDIA_TYPE,
            "docx",
        )
    if safe_format == "pdf":
        body = "".join(
            f"<p>{escape(line)}</p>" for line in text.splitlines() if line.strip()
        )
        html = render_print_html(title=document.title, body_html=body, meta=meta)
        return html_to_pdf(html), PDF_MEDIA_TYPE, "pdf"
    raise ValueError("文案只支持 Word（docx）与 PDF 导出")


def timestamp(milliseconds: int | None, separator: str = ",") -> str:
    total = max(0, milliseconds or 0)
    hours, remain = divmod(total, 3_600_000)
    minutes, remain = divmod(remain, 60_000)
    seconds, millis = divmod(remain, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{separator}{millis:03d}"


def _segment_tuples(document: Document) -> list[tuple[int | None, int | None, str]]:
    segments = sorted(document.segments, key=lambda item: item.position)
    return [(segment.start_ms, segment.end_ms, segment.text) for segment in segments]


def export_document(
    document: Document,
    file_format: str,
    *,
    paragraphs: bool = False,
) -> tuple[str, str, str]:
    """导出文档。

    paragraphs 即 documents.paragraph_body：与编辑页、预览共用同一份正文规则
    （见 transcript_as_text）——一条分段一块，整理过的一段之间空一行。
    srt / vtt 是字幕文件格式，始终按分段逐条输出。
    """

    segments = sorted(document.segments, key=lambda item: item.position)
    safe_format = file_format.lower()

    if safe_format == "txt":
        # 与编辑页看到的一致：不额外补标点，整理过则段落之间空行
        content = transcript_as_text(_segment_tuples(document), paragraphs=paragraphs)
        return content, "text/plain; charset=utf-8", "txt"

    if safe_format == "srt":
        blocks = [
            f"{index}\n{timestamp(segment.start_ms)} --> {timestamp(segment.end_ms)}\n{segment.text.strip()}"
            for index, segment in enumerate(segments, start=1)
            if segment.text.strip()
        ]
        return "\n\n".join(blocks) + "\n", "application/x-subrip; charset=utf-8", "srt"

    if safe_format == "vtt":
        blocks = [
            f"{timestamp(segment.start_ms, '.')} --> {timestamp(segment.end_ms, '.')}\n{segment.text.strip()}"
            for segment in segments
            if segment.text.strip()
        ]
        return "WEBVTT\n\n" + "\n\n".join(blocks) + "\n", "text/vtt; charset=utf-8", "vtt"

    if safe_format == "json":
        payload = {
            "id": document.id,
            "title": document.title,
            "platform": document.platform,
            "source": document.source_value,
            "duration_seconds": document.duration_seconds,
            # 与 txt 导出、编辑页同一份正文
            "paragraphs": transcript_blocks(_segment_tuples(document)),
            "segments": [
                {
                    "position": segment.position,
                    "start_ms": segment.start_ms,
                    "end_ms": segment.end_ms,
                    "text": segment.text,
                    "raw_text": segment.raw_text,
                }
                for segment in segments
            ],
        }
        return json.dumps(payload, ensure_ascii=False, indent=2), "application/json; charset=utf-8", "json"

    raise ValueError("不支持的导出格式")


def documents_as_zip(
    documents: Sequence[Document],
    *,
    file_format: str,
) -> bytes:
    """把多篇文案打成一个 zip：每篇一个文件，内容与单篇导出逐字节一致。

    单篇导出怎么写（含 txt / srt 的 BOM），这里就怎么写——两条路径必须同源，
    否则同一篇文案「单独导出」和「批量导出」的结果会不一样。
    """

    buffer = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for document in documents:
            content, _, extension = export_document(
                document,
                file_format,
                paragraphs=document.paragraph_body,
            )
            data = (
                content.encode("utf-8-sig")
                if extension in {"txt", "srt"}
                else content.encode("utf-8")
            )
            bundle.writestr(_entry_name(document.title, extension, used), data)
    return buffer.getvalue()


def _entry_name(title: str, extension: str, used: set[str]) -> str:
    """压缩包里的文件名：非法字符换成下划线，重名补序号。

    标题是用户自己改的，可能带 `/` 或 `:`（Windows 上不合法），也可能两篇同名；
    截断到 80 字是为了别撞上路径长度限制。
    """

    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip()[:80] or "未命名文案"
    name = f"{safe}.{extension}"
    index = 2
    while name in used:
        name = f"{safe} ({index}).{extension}"
        index += 1
    used.add(name)
    return name
