"""富文本导出：把编辑器的 HTML 转成文档模型，再渲染成 Word / 打印用 HTML。

编辑器能产生的标签是可枚举的（工具栏就那些），所以这里只解析一个受限子集，
不做通用 HTML 支持——范围收窄之后，版式还原和测试都可靠得多。
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from html import escape
from html.parser import HTMLParser

from docx import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_COLOR_INDEX
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4}
# blockquote 单独处理（要区成引用块），这里只放普通段落与代码块
BLOCK_TAGS = {"p", "div", "pre"}
INLINE_STYLE_TAGS = {
    "strong": "bold",
    "b": "bold",
    "em": "italic",
    "i": "italic",
    "u": "underline",
    "s": "strike",
    "del": "strike",
    "code": "code",
}
EAST_ASIA_FONT = "等线"
FALLBACK_FONTS = ("等线", "微软雅黑", "宋体")


@dataclass(slots=True)
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    code: bool = False
    color: str | None = None
    highlight: str | None = None
    size_pt: float | None = None
    link: str | None = None


@dataclass(slots=True)
class Block:
    kind: str  # heading | paragraph | item | quote | code | rule | table
    runs: list[Run] = field(default_factory=list)
    level: int = 1
    ordered: bool = False
    rows: list[list[list[Run]]] = field(default_factory=list)
    align: str | None = None


_RGB = re.compile(r"rgba?\((\d+),\s*(\d+),\s*(\d+)")
_PX = re.compile(r"([\d.]+)\s*px")


def _to_hex(value: str) -> str | None:
    value = value.strip()
    match = _RGB.match(value)
    if match:
        return "".join(f"{int(part):02X}" for part in match.groups())
    if value.startswith("#"):
        digits = value[1:]
        if len(digits) == 3:
            return "".join(char * 2 for char in digits).upper()
        if len(digits) == 6:
            return digits.upper()
    return None


def _align_from(style: str) -> str | None:
    match = re.search(r"text-align:\s*([^;]+)", style)
    return match.group(1).strip() if match else None


class _HtmlReader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[Block] = []
        self._runs: list[Run] = []
        self._styles: list[dict[str, object]] = []
        self._kind: str | None = None
        self._level = 1
        self._ordered = False
        self._align: str | None = None
        self._list_stack: list[bool] = []
        self._table: list[list[list[Run]]] | None = None
        self._row: list[list[Run]] | None = None
        self._cell: list[Run] | None = None

    # --- 样式栈 ---
    def _merged(self) -> dict[str, object]:
        merged: dict[str, object] = {}
        for layer in self._styles:
            merged.update(layer)
        return merged

    def _emit(self, text: str) -> None:
        if not text:
            return
        style = self._merged()
        run = Run(
            text=text,
            bold=bool(style.get("bold")),
            italic=bool(style.get("italic")),
            underline=bool(style.get("underline")),
            strike=bool(style.get("strike")),
            code=bool(style.get("code")),
            color=style.get("color"),  # type: ignore[arg-type]
            highlight=style.get("highlight"),  # type: ignore[arg-type]
            size_pt=style.get("size_pt"),  # type: ignore[arg-type]
            link=style.get("link"),  # type: ignore[arg-type]
        )
        if self._cell is not None:
            self._cell.append(run)
        else:
            self._runs.append(run)

    def _flush(self) -> None:
        # 表格单元格里的内容单独攒着，不要漏成顶层段落
        if self._row is not None:
            self._runs = []
            self._kind = None
            return
        if self._kind is None:
            self._runs = []
            return
        text = "".join(run.text for run in self._runs).strip()
        if text:
            self.blocks.append(
                Block(
                    kind=self._kind,
                    runs=self._runs,
                    level=self._level,
                    ordered=self._ordered,
                    align=self._align,
                )
            )
        self._runs = []
        self._kind = None
        self._align = None

    def _open_block(self, kind: str) -> None:
        """开一个新块；已经在块里（例如 li 里套 p）就保持不变。"""

        if self._cell is not None or self._row is not None:
            return
        if self._kind is not None:
            return
        self._flush()
        self._kind = kind

    # --- HTMLParser 回调 ---
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name: value or "" for name, value in attrs}
        if tag in HEADING_TAGS:
            self._open_block("heading")
            self._level = HEADING_TAGS[tag]
            align = _align_from(attributes.get("style", ""))
            if align:
                self._align = align
            return
        if tag in BLOCK_TAGS:
            self._open_block("code" if tag == "pre" else "paragraph")
            align = _align_from(attributes.get("style", ""))
            if align:
                self._align = align
            return
        if tag == "blockquote":
            self._open_block("quote")
            return
        if tag in {"ul", "ol"}:
            self._flush()
            self._list_stack.append(tag == "ol")
            return
        if tag == "li":
            if self._cell is not None or self._row is not None:
                return
            self._flush()
            self._kind = "item"
            self._ordered = bool(self._list_stack[-1]) if self._list_stack else False
            self._level = max(1, len(self._list_stack))
            return
        if tag == "br":
            self._emit("\n")
            return
        if tag == "hr":
            if self._cell is not None or self._row is not None:
                return
            self._flush()
            self.blocks.append(Block(kind="rule"))
            return
        if tag == "table":
            self._flush()
            self._table = []
            return
        if tag == "tr":
            self._row = []
            return
        if tag in {"td", "th"}:
            self._cell = []
            return
        if tag == "a":
            self._styles.append({"link": attributes.get("href") or ""})
            return
        if tag == "span":
            layer: dict[str, object] = {}
            style = attributes.get("style", "")
            color = re.search(r"color:\s*([^;]+)", style)
            if color:
                layer["color"] = _to_hex(color.group(1))
            background = re.search(r"background-color:\s*([^;]+)", style)
            if background:
                layer["highlight"] = _to_hex(background.group(1))
            size = _PX.search(style)
            if size:
                layer["size_pt"] = round(float(size.group(1)) * 0.75, 1)
            text_align = re.search(r"text-align:\s*([^;]+)", style)
            if text_align and self._kind:
                self._align = text_align.group(1).strip()
            self._styles.append(layer)
            return
        if tag in INLINE_STYLE_TAGS:
            self._styles.append({INLINE_STYLE_TAGS[tag]: True})

    def handle_endtag(self, tag: str) -> None:
        if tag in HEADING_TAGS or tag in BLOCK_TAGS or tag in {"li", "blockquote"}:
            self._flush()
            return
        if tag in {"ul", "ol"}:
            self._flush()
            if self._list_stack:
                self._list_stack.pop()
            return
        if tag in {"td", "th"}:
            if self._row is not None and self._cell is not None:
                self._row.append(self._cell)
            self._cell = None
            return
        if tag == "tr":
            if self._table is not None and self._row is not None:
                self._table.append(self._row)
            self._row = None
            return
        if tag == "table":
            if self._table:
                self.blocks.append(Block(kind="table", rows=self._table))
            self._table = None
            return
        if tag == "a" and self._styles:
            self._styles.pop()
            return
        if tag == "span" and self._styles:
            self._styles.pop()
            return
        if tag in INLINE_STYLE_TAGS and self._styles:
            self._styles.pop()

    def handle_data(self, data: str) -> None:
        if data.strip() or (data and self._runs):
            self._emit(data if data.strip() else " ")

    def close(self) -> None:
        super().close()
        self._flush()


def parse_html(html: str) -> list[Block]:
    reader = _HtmlReader()
    reader.feed(html or "")
    reader.close()
    return reader.blocks


def blocks_from_text(text: str) -> list[Block]:
    """纯文本文案（提取出来的文字稿）走同一条渲染管线：空行分段。"""

    blocks: list[Block] = []
    for chunk in re.split(r"\n{2,}", text.strip()):
        line = chunk.strip()
        if line:
            blocks.append(Block(kind="paragraph", runs=[Run(text=line)]))
    return blocks


def _style_paragraph(paragraph, block: Block) -> None:
    if block.align == "center":
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    elif block.align == "right":
        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    elif block.align in {"justify", "both"}:
        paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY


def _apply_run(run, source: Run) -> None:
    run.bold = source.bold
    run.italic = source.italic
    run.underline = source.underline
    run.font.strike = source.strike
    run.font.name = EAST_ASIA_FONT
    # Word 里中文用的是「东亚字体」这一栏，只设 font.name 会落到西文字体上
    run._element.rPr.rFonts.set(qn("w:eastAsia"), EAST_ASIA_FONT)
    if source.size_pt:
        run.font.size = Pt(source.size_pt)
    if source.color:
        run.font.color.rgb = RGBColor.from_string(source.color)
    if source.highlight:
        run.font.highlight_color = WD_COLOR_INDEX.YELLOW
    if source.link:
        run.font.color.rgb = RGBColor.from_string("0B5FFF")
        run.font.underline = True


def _add_rule(document) -> None:
    paragraph = document.add_paragraph()
    properties = paragraph._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "BFBFBF")
    borders.append(bottom)
    properties.append(borders)


def render_docx(
    blocks: list[Block],
    *,
    title: str | None = None,
    subtitle: str | None = None,
) -> bytes:
    document = DocxDocument()
    # 页面几何要和 PDF 打印样式一致（A4，上下 18mm、左右 16mm）。
    # python-docx 默认是 Letter + 1 英寸边距，不设的话「预览看到的页数」和 Word 里对不上。
    page = document.sections[0]
    page.page_width = Mm(210)
    page.page_height = Mm(297)
    page.top_margin = Mm(18)
    page.bottom_margin = Mm(18)
    page.left_margin = Mm(16)
    page.right_margin = Mm(16)
    normal = document.styles["Normal"]
    normal.font.name = EAST_ASIA_FONT
    normal.font.size = Pt(11)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), EAST_ASIA_FONT)

    if title:
        heading = document.add_paragraph(style="Heading 1")
        _apply_run(heading.add_run(title), Run(text=title, bold=True))
    if subtitle:
        caption = document.add_paragraph()
        caption_run = caption.add_run(subtitle)
        caption_run.font.size = Pt(9)
        caption_run.font.color.rgb = RGBColor.from_string("808080")

    list_index = 0
    for block in blocks:
        if block.kind == "rule":
            _add_rule(document)
            continue
        if block.kind == "table":
            if not block.rows:
                continue
            width = max(len(row) for row in block.rows)
            table = document.add_table(rows=len(block.rows), cols=width)
            table.style = "Table Grid"
            for row_index, row in enumerate(block.rows):
                for column_index in range(width):
                    cell = table.cell(row_index, column_index)
                    cell.text = ""
                    paragraph = cell.paragraphs[0]
                    if column_index < len(row):
                        for source in row[column_index]:
                            _apply_run(paragraph.add_run(source.text), source)
            continue

        if block.kind == "heading":
            level = min(4, max(1, block.level))
            paragraph = document.add_paragraph(style=f"Heading {level}")
            for source in block.runs:
                _apply_run(paragraph.add_run(source.text), source)
            continue

        if block.kind == "item":
            list_index += 1
            style = "List Number" if block.ordered else "List Bullet"
            paragraph = document.add_paragraph(style=style)
        elif block.kind == "quote" or block.kind == "code":
            paragraph = document.add_paragraph()
            paragraph.paragraph_format.left_indent = Pt(24)
        else:
            paragraph = document.add_paragraph()
        _style_paragraph(paragraph, block)
        for source in block.runs:
            _apply_run(paragraph.add_run(source.text), source)
        if block.kind in {"quote", "code"}:
            for run in paragraph.runs:
                run.italic = block.kind == "quote"
                if block.kind == "code":
                    run.font.name = "Consolas"
                    run._element.rPr.rFonts.set(qn("w:eastAsia"), EAST_ASIA_FONT)

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


PRINT_STYLE = """
@page { size: A4; margin: 18mm 16mm; }
body {
  font-family: "Microsoft YaHei", "微软雅黑", "PingFang SC", sans-serif;
  font-size: 11pt; line-height: 1.75; color: #1F2329; margin: 0;
}
h1 { font-size: 20pt; margin: 0 0 12pt; }
h2 { font-size: 15pt; margin: 18pt 0 8pt; border-bottom: 1px solid #E5E6EB; padding-bottom: 4pt; }
h3 { font-size: 13pt; margin: 14pt 0 6pt; }
p { margin: 0 0 8pt; }
ul, ol { margin: 0 0 8pt 18pt; }
li { margin-bottom: 4pt; }
blockquote { margin: 8pt 0; padding: 6pt 10pt; border-left: 3px solid #D9D9D9; color: #4E5969; }
table { border-collapse: collapse; width: 100%; margin: 8pt 0; }
th, td { border: 1px solid #D9D9D9; padding: 5pt 7pt; text-align: left; vertical-align: top; }
th { background: #F7F8FA; }
pre { background: #F7F8FA; padding: 8pt; border-radius: 4pt; white-space: pre-wrap; }
a { color: #0B5FFF; text-decoration: none; }
.doc-meta { color: #86909C; font-size: 9pt; margin-bottom: 14pt; }
""".strip()


def render_print_html(*, title: str, body_html: str, meta: str | None = None) -> str:
    """给无头浏览器打印用的完整页面：中文字体与分页规则都在这里定。"""

    caption = f'<div class="doc-meta">{escape(meta)}</div>' if meta else ""
    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        f"<title>{escape(title)}</title><style>{PRINT_STYLE}</style></head><body>"
        f"{caption}{body_html}</body></html>"
    )
