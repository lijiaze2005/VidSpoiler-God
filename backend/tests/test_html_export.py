import io

from docx import Document

from app.application.html_export import (
    blocks_from_text,
    parse_html,
    render_docx,
    render_print_html,
)

SAMPLE_HTML = (
    "<h2>一句话摘要</h2>"
    "<p>这段是<strong>加粗</strong>与<em>斜体</em>，还有"
    '<span style="color: rgb(230, 0, 0); font-size: 20px">红色大字</span>。</p>'
    "<ul><li><p>第一条</p></li><li><p>第二条</p></li></ul>"
    "<blockquote><p>引用一句</p></blockquote>"
    "<table><tbody><tr><th><p>列一</p></th><th><p>列二</p></th></tr>"
    "<tr><td><p>甲</p></td><td><p>乙</p></td></tr></tbody></table>"
    "<hr><p style=\"text-align: center\">居中结尾</p>"
)


def test_parse_html_captures_blocks_and_styles():
    blocks = parse_html(SAMPLE_HTML)
    kinds = [block.kind for block in blocks]
    assert kinds[0] == "heading" and blocks[0].runs[0].text == "一句话摘要"
    assert "item" in kinds and "quote" in kinds and "table" in kinds and "rule" in kinds

    paragraph = next(block for block in blocks if block.kind == "paragraph")
    bold = next(run for run in paragraph.runs if run.text == "加粗")
    assert bold.bold is True
    colored = next(run for run in paragraph.runs if run.text == "红色大字")
    assert colored.color == "E60000"
    assert colored.size_pt == 15.0

    table = next(block for block in blocks if block.kind == "table")
    assert table.rows[0][0][0].text == "列一"
    assert table.rows[1][1][0].text == "乙"

    centered = [block for block in blocks if block.align == "center"]
    assert centered and centered[0].runs[0].text == "居中结尾"


def test_render_docx_keeps_headings_lists_and_table():
    content = render_docx(parse_html(SAMPLE_HTML), title="测试视频", subtitle="示例视频 · 会议纪要")
    document = Document(io.BytesIO(content))
    texts = [paragraph.text for paragraph in document.paragraphs]
    assert "测试视频" in texts
    assert "一句话摘要" in texts
    styles = {paragraph.style.name for paragraph in document.paragraphs}
    assert "Heading 1" in styles and "Heading 2" in styles and "List Bullet" in styles

    table = document.tables[0]
    assert table.cell(0, 0).text == "列一"
    assert table.cell(1, 1).text == "乙"

    colored_runs = [
        run
        for paragraph in document.paragraphs
        for run in paragraph.runs
        if run.text == "红色大字"
    ]
    assert colored_runs and colored_runs[0].font.color.rgb is not None


def test_blocks_from_text_wraps_paragraphs():
    blocks = blocks_from_text("第一段\n\n第二段")
    assert [block.kind for block in blocks] == ["paragraph", "paragraph"]
    assert [block.runs[0].text for block in blocks] == ["第一段", "第二段"]


def test_render_print_html_embeds_title_and_fonts():
    html = render_print_html(
        title="标题", body_html="<h2>一句话摘要</h2>", meta="来源：示例视频（B站）"
    )
    assert html.startswith("<!doctype html>")
    assert "Microsoft YaHei" in html
    assert "来源：示例视频（B站）" in html
