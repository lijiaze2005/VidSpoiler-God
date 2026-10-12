import pytest

from app.application.html_export import render_print_html
from app.application.pdf_export import PdfExportError, browser_ready, html_to_pdf


def test_missing_browser_raises_actionable_error(monkeypatch):
    monkeypatch.setattr("app.application.pdf_export.browser_candidates", list)
    with pytest.raises(PdfExportError) as excinfo:
        html_to_pdf("<html><body>内容</body></html>")
    assert "Chrome" in str(excinfo.value) and "PDF" in str(excinfo.value)


def test_html_to_pdf_produces_pdf_bytes():
    if not browser_ready():
        pytest.skip("本机没有 Chrome / Edge，跳过真实打印")
    html = render_print_html(
        title="导出测试",
        body_html="<h2>一句话摘要</h2><p>这是一段用于验证 PDF 导出的中文正文。</p>",
        meta="来源：示例视频（B站）",
    )
    data = html_to_pdf(html, timeout=60.0)
    assert data.startswith(b"%PDF")
    assert len(data) > 1000
