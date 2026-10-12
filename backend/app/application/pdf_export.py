"""PDF 导出：把 HTML 交给本机已有的 Chrome / Edge 无头打印。

不引入 WeasyPrint 之类的本地渲染引擎——那类方案在 Windows 上要额外带 GTK/Pango
运行库，打包成本高；而这个应用本来就在用本机浏览器（平台登录取 Cookie），
复用它出 PDF 既省依赖，中文字体也直接用系统自带的。
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from app.infrastructure.browser_login import browser_candidates

PDF_UNAVAILABLE_MESSAGE = (
    "没找到本机的 Chrome 或 Edge，无法生成 PDF；可以先用「复制全文」或在浏览器里打印另存为 PDF"
)
PRINT_TIMEOUT_SECONDS = 90.0


class PdfExportError(RuntimeError):
    """PDF 生成失败：没有浏览器、打印超时，或浏览器没能产出文件。"""


def browser_ready() -> bool:
    return bool(browser_candidates())


def html_to_pdf(html: str, *, timeout: float = PRINT_TIMEOUT_SECONDS) -> bytes:
    browsers = browser_candidates()
    if not browsers:
        raise PdfExportError(PDF_UNAVAILABLE_MESSAGE)

    with tempfile.TemporaryDirectory(prefix="vtw-pdf-") as folder:
        base = Path(folder)
        source = base / "document.html"
        target = base / "document.pdf"
        source.write_text(html, encoding="utf-8")
        last_error = ""
        for browser in browsers:
            command = [
                str(browser),
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                "--no-pdf-header-footer",
                f"--user-data-dir={base / 'profile'}",
                f"--print-to-pdf={target}",
                source.as_uri(),
            ]
            try:
                subprocess.run(command, capture_output=True, timeout=timeout, check=False)
            except (OSError, subprocess.TimeoutExpired) as exc:
                last_error = str(exc)
                continue
            if target.is_file() and target.stat().st_size > 0:
                return target.read_bytes()
            last_error = f"{browser.name} 没有产出 PDF"

    raise PdfExportError(f"PDF 生成失败：{last_error or '未知原因'}")
