"""The document factory: create, edit and read real Office and PDF files.

One tool, seven actions:

* ``create_docx`` / ``edit_docx``   headings, styled paragraphs, lists, tables
* ``create_xlsx`` / ``edit_xlsx``   sheets, tables, formulas
* ``create_pptx``                   multi-slide decks with bullets and tables
* ``create_pdf``                    clean report-style PDFs
* ``read_document``                 text and tables back out of any of the four

Everything lands in ``workspace/outputs/docs/``. Content is described with a
small JSON block schema so the planner can compose documents without writing
layout code, and every block type is validated before a file is touched.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from core.creative_director import CreativeDirector, hex_to_rgb
from tools.base_tool import BaseTool, ToolError

try:  # optional at import time so the core still boots without Stage 2 deps
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    _HAS_DOCX = True
except Exception:  # pragma: no cover - exercised only on a bare install
    _HAS_DOCX = False

try:
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    _HAS_XLSX = True
except Exception:  # pragma: no cover
    _HAS_XLSX = False

try:
    from pptx import Presentation
    from pptx.dml.color import RGBColor as PptxRGBColor
    from pptx.util import Inches, Pt as PptxPt

    _HAS_PPTX = True
except Exception:  # pragma: no cover
    _HAS_PPTX = False

try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import (
        ListFlowable,
        ListItem,
        PageBreak,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    _HAS_PDF = True
except Exception:  # pragma: no cover
    _HAS_PDF = False

try:
    from pypdf import PdfReader

    _HAS_PYPDF = True
except Exception:  # pragma: no cover
    _HAS_PYPDF = False


ACTIONS = (
    "create_docx",
    "edit_docx",
    "create_xlsx",
    "edit_xlsx",
    "create_pptx",
    "create_pdf",
    "read_document",
)

SUPPORTED_SUFFIXES = (".docx", ".xlsx", ".pptx", ".pdf")

_ALIGN = {
    "left": 0,
    "center": 1,
    "right": 2,
    "justify": 3,
}


def _need(flag: bool, package: str) -> None:
    if not flag:
        raise ToolError(
            f"this action needs the '{package}' package; install it with "
            f"`pip install {package}`"
        )


class DocArchitectTool(BaseTool):
    """Create, edit and read .docx, .xlsx, .pptx and .pdf files."""

    name = "doc_architect"
    description = (
        "Create, edit and read real documents: Word (.docx), Excel (.xlsx), "
        "PowerPoint (.pptx) and PDF. Files are saved under workspace/outputs/docs."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": list(ACTIONS),
                "description": "Which document operation to run.",
            },
            "filename": {
                "type": "string",
                "description": "File name to write (extension optional), inside workspace/outputs/docs.",
            },
            "path": {
                "type": "string",
                "description": "Existing file to edit or read (absolute, or relative to the docs folder).",
            },
            "content": {
                "type": "object",
                "description": (
                    "Document description. docx: {title, blocks:[{type: heading|paragraph|"
                    "bullets|numbered|table|page_break, ...}]}. xlsx: {sheets:[{name, rows, "
                    "header, widths}]}. pptx: {title, subtitle, slides:[{title, bullets, "
                    "table, notes}]}. pdf: {title, subtitle, sections:[{heading, paragraphs, "
                    "bullets, table}]}."
                ),
            },
        },
        "required": ["action"],
    }

    def __init__(self, settings: Any, director: Optional[CreativeDirector] = None) -> None:
        super().__init__()
        self.settings = settings
        self.director = director if director is not None else CreativeDirector()
        self.docs_dir = Path(settings.docs_dir)
        self.docs_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------- routing
    async def execute(self, **kwargs: Any) -> Dict[str, Any]:
        action = str(kwargs.get("action") or "").strip()
        if action not in ACTIONS:
            raise ToolError(
                f"doc_architect: unknown action {action!r}; choose one of {', '.join(ACTIONS)}"
            )
        handler = getattr(self, f"_do_{action}")
        return handler(
            filename=kwargs.get("filename"),
            path=kwargs.get("path"),
            content=kwargs.get("content") or {},
        )

    # ---------------------------------------------------------------- paths
    def _safe_name(self, filename: Optional[str], suffix: str, default: str) -> str:
        name = str(filename or "").strip() or default
        if "/" in name or "\\" in name or name in (".", "..") or ".." in name:
            raise ToolError("doc_architect: filename must be a plain file name, not a path")
        if not name.lower().endswith(suffix):
            name = f"{name}{suffix}"
        return name

    def _output_path(self, filename: Optional[str], suffix: str, default: str) -> Path:
        path = self.docs_dir / self._safe_name(filename, suffix, default)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def _input_path(self, path: Optional[str]) -> Path:
        raw = str(path or "").strip()
        if not raw:
            raise ToolError("doc_architect: 'path' is required for this action")
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self.docs_dir / candidate
        if not candidate.is_file():
            raise ToolError(f"doc_architect: file not found: {candidate}")
        if candidate.suffix.lower() not in SUPPORTED_SUFFIXES:
            raise ToolError(
                f"doc_architect: unsupported file type {candidate.suffix!r}; "
                f"supported: {', '.join(SUPPORTED_SUFFIXES)}"
            )
        return candidate

    @staticmethod
    def _result(path: Path, action: str, **detail: Any) -> Dict[str, Any]:
        return {
            "ok": True,
            "action": action,
            "path": str(path),
            "bytes": path.stat().st_size,
            **detail,
        }

    # ================================================================ DOCX
    def _add_docx_blocks(
        self,
        document: Any,
        blocks: Sequence[Dict[str, Any]],
        theme: Optional[Dict[str, Any]] = None,
    ) -> int:
        theme = theme or {}
        accent = theme.get("accent")
        added = 0
        for block in blocks or []:
            if not isinstance(block, dict):
                raise ToolError("doc_architect: every docx block must be an object")
            kind = str(block.get("type") or "paragraph").lower()
            if kind == "heading":
                level = int(block.get("level") or 1)
                heading = document.add_heading(
                    str(block.get("text") or ""), level=max(1, min(level, 9))
                )
                if accent:
                    for run in heading.runs:
                        run.font.color.rgb = RGBColor(*hex_to_rgb(accent))
            elif kind in ("title", "subtitle"):
                heading = document.add_heading(
                    str(block.get("text") or ""), level=0 if kind == "title" else 2
                )
                if accent:
                    for run in heading.runs:
                        run.font.color.rgb = RGBColor(*hex_to_rgb(accent))
            elif kind == "paragraph":
                paragraph = document.add_paragraph()
                run = paragraph.add_run(str(block.get("text") or ""))
                run.bold = bool(block.get("bold"))
                run.italic = bool(block.get("italic"))
                if block.get("size"):
                    run.font.size = Pt(float(block["size"]))
                align = str(block.get("align") or "").lower()
                if align in _ALIGN:
                    paragraph.alignment = _ALIGN[align]
            elif kind in ("bullets", "bullet_list", "unordered"):
                for item in block.get("items") or []:
                    document.add_paragraph(str(item), style="List Bullet")
            elif kind in ("numbered", "number_list", "ordered"):
                for item in block.get("items") or []:
                    document.add_paragraph(str(item), style="List Number")
            elif kind == "table":
                headers = list(block.get("headers") or [])
                rows = [list(row) for row in (block.get("rows") or [])]
                width = max([len(headers)] + [len(row) for row in rows] + [1])
                table = document.add_table(rows=0, cols=width)
                table.style = str(block.get("style") or "Table Grid")
                if headers:
                    cells = table.add_row().cells
                    for index in range(width):
                        text = headers[index] if index < len(headers) else ""
                        cells[index].text = str(text)
                        for paragraph in cells[index].paragraphs:
                            for run in paragraph.runs:
                                run.bold = True
                for row in rows:
                    cells = table.add_row().cells
                    for index in range(width):
                        cells[index].text = str(row[index]) if index < len(row) else ""
            elif kind == "page_break":
                document.add_page_break()
            else:
                raise ToolError(f"doc_architect: unknown docx block type {kind!r}")
            added += 1
        return added

    def _do_create_docx(
        self,
        filename: Optional[str],
        path: Optional[str],
        content: Dict[str, Any],
    ) -> Dict[str, Any]:
        _need(_HAS_DOCX, "python-docx")
        target = self._output_path(filename, ".docx", "document.docx")
        content = self.director.style_document(content)
        theme = content.get("theme") or {}
        accent = theme.get("accent")
        document = Document()
        title = str(content.get("title") or "").strip()
        if title:
            heading = document.add_heading(title, level=0)
            if accent:
                for run in heading.runs:
                    run.font.color.rgb = RGBColor(*hex_to_rgb(accent))
            document.core_properties.title = title
        subtitle = str(content.get("subtitle") or "").strip()
        if subtitle:
            document.add_heading(subtitle, level=2)
        blocks = content.get("blocks") or []
        if not isinstance(blocks, list):
            raise ToolError("doc_architect: content.blocks must be a list")
        count = self._add_docx_blocks(document, blocks, theme)
        document.save(str(target))
        return self._result(
            target, "create_docx", blocks=count, palette=content.get("palette")
        )

    def _do_edit_docx(
        self,
        filename: Optional[str],
        path: Optional[str],
        content: Dict[str, Any],
    ) -> Dict[str, Any]:
        _need(_HAS_DOCX, "python-docx")
        source = self._input_path(path)
        if source.suffix.lower() != ".docx":
            raise ToolError("doc_architect: edit_docx needs a .docx file")
        document = Document(str(source))
        content = self.director.style_document(content)
        theme = content.get("theme") or {}
        blocks = content.get("blocks") or []
        if not isinstance(blocks, list):
            raise ToolError("doc_architect: content.blocks must be a list")
        count = self._add_docx_blocks(document, blocks, theme)
        target = source
        if filename and str(filename).strip():
            target = self._output_path(filename, ".docx", source.name)
        document.save(str(target))
        return self._result(
            target, "edit_docx", blocks=count, source=str(source), palette=content.get("palette")
        )

    # ================================================================ XLSX
    @staticmethod
    def _write_rows(sheet: Any, rows: Sequence[Sequence[Any]], header: bool) -> int:
        written = 0
        for row in rows or []:
            if not isinstance(row, (list, tuple)):
                raise ToolError("doc_architect: every xlsx row must be a list of cells")
            sheet.append(list(row))
            written += 1
        if header and written:
            for cell in sheet[1]:
                cell.font = Font(bold=True)
            sheet.freeze_panes = "A2"
        return written

    def _do_create_xlsx(
        self,
        filename: Optional[str],
        path: Optional[str],
        content: Dict[str, Any],
    ) -> Dict[str, Any]:
        _need(_HAS_XLSX, "openpyxl")
        target = self._output_path(filename, ".xlsx", "workbook.xlsx")
        workbook = Workbook()
        default_sheet = workbook.active
        sheets = content.get("sheets") or []
        if not isinstance(sheets, list):
            raise ToolError("doc_architect: content.sheets must be a list")

        total_rows = 0
        for index, spec in enumerate(sheets):
            if not isinstance(spec, dict):
                raise ToolError("doc_architect: every sheet must be an object")
            name = str(spec.get("name") or f"Sheet{index + 1}")
            if index == 0 and not default_sheet.title == name:
                default_sheet.title = name
                sheet = default_sheet
            else:
                sheet = workbook.create_sheet(title=name)
            rows = spec.get("rows") or []
            total_rows += self._write_rows(sheet, rows, bool(spec.get("header")))
            widths = spec.get("widths") or []
            for column_index, width in enumerate(widths, start=1):
                sheet.column_dimensions[get_column_letter(column_index)].width = float(width)
            if not widths and rows:
                columns = max(
                    (len(row) for row in rows if isinstance(row, (list, tuple))), default=1
                )
                for column_index in range(1, columns + 1):
                    sheet.column_dimensions[get_column_letter(column_index)].width = 18
        if not sheets:
            default_sheet.append(["empty"])
            default_sheet.title = "Sheet1"

        workbook.save(str(target))
        return self._result(
            target, "create_xlsx", sheets=[ws.title for ws in workbook.worksheets], rows=total_rows
        )

    def _do_edit_xlsx(
        self,
        filename: Optional[str],
        path: Optional[str],
        content: Dict[str, Any],
    ) -> Dict[str, Any]:
        _need(_HAS_XLSX, "openpyxl")
        source = self._input_path(path)
        if source.suffix.lower() != ".xlsx":
            raise ToolError("doc_architect: edit_xlsx needs an .xlsx file")
        workbook = load_workbook(str(source))
        sheet_name = str(content.get("sheet") or workbook.sheetnames[0])
        if sheet_name in workbook.sheetnames:
            sheet = workbook[sheet_name]
        else:
            sheet = workbook.create_sheet(title=sheet_name)

        appended = self._write_rows(
            sheet, content.get("rows") or [], bool(content.get("header"))
        )
        cells = content.get("cells") or {}
        if not isinstance(cells, dict):
            raise ToolError("doc_architect: content.cells must be an object of A1 -> value")
        for address, value in cells.items():
            sheet[str(address)] = value

        target = source
        if filename and str(filename).strip():
            target = self._output_path(filename, ".xlsx", source.name)
        workbook.save(str(target))
        return self._result(
            target, "edit_xlsx", sheet=sheet_name, rows=appended, cells=len(cells), source=str(source)
        )

    # ================================================================ PPTX
    @staticmethod
    def _paint_background(slide: Any, theme: Dict[str, Any]) -> None:
        """Fill the slide background from the palette, when python-pptx allows it."""
        colour = theme.get("background")
        if not colour:
            return
        try:
            fill = slide.background.fill
            fill.solid()
            fill.fore_color.rgb = PptxRGBColor(*hex_to_rgb(colour))
        except Exception:  # noqa: BLE001 - older python-pptx has no slide background
            return

    @staticmethod
    def _colour_runs(text_frame: Any, colour: Optional[str], size: Optional[float] = None) -> None:
        if not colour:
            return
        rgb = PptxRGBColor(*hex_to_rgb(colour))
        for paragraph in text_frame.paragraphs:
            for run in paragraph.runs:
                run.font.color.rgb = rgb
                if size:
                    run.font.size = PptxPt(float(size))

    def _do_create_pptx(
        self,
        filename: Optional[str],
        path: Optional[str],
        content: Dict[str, Any],
    ) -> Dict[str, Any]:
        _need(_HAS_PPTX, "python-pptx")
        target = self._output_path(filename, ".pptx", "presentation.pptx")
        content = self.director.style_document(content)
        theme = content.get("theme") or {}
        layout = content.get("layout") or self.director.layout_rules()
        deck = Presentation()

        title = str(content.get("title") or "").strip()
        subtitle = str(content.get("subtitle") or "").strip()
        if title:
            slide = deck.slides.add_slide(deck.slide_layouts[0])
            self._paint_background(slide, theme)
            slide.shapes.title.text = title
            self._colour_runs(
                slide.shapes.title.text_frame,
                theme.get("heading"),
                int(layout["title_font_size"]) + 12,
            )
            if subtitle and len(slide.placeholders) > 1:
                slide.placeholders[1].text = subtitle
                self._colour_runs(
                    slide.placeholders[1].text_frame, theme.get("muted"), int(layout["body_font_size"]) + 2
                )

        slides = content.get("slides") or []
        if not isinstance(slides, list):
            raise ToolError("doc_architect: content.slides must be a list")
        made = 0
        for spec in slides:
            if not isinstance(spec, dict):
                raise ToolError("doc_architect: every slide must be an object")
            slide = deck.slides.add_slide(deck.slide_layouts[1])
            self._paint_background(slide, theme)
            slide.shapes.title.text = str(spec.get("title") or "")
            self._colour_runs(
                slide.shapes.title.text_frame, theme.get("heading"), int(layout["title_font_size"])
            )
            body = slide.placeholders[1].text_frame
            body.clear()
            bullets = [str(item) for item in (spec.get("bullets") or [])]
            for index, bullet in enumerate(bullets):
                paragraph = body.paragraphs[0] if index == 0 else body.add_paragraph()
                paragraph.text = bullet
                paragraph.level = 0
            self._colour_runs(body, theme.get("text"), int(layout["body_font_size"]))

            table_spec = spec.get("table") or None
            if isinstance(table_spec, dict):
                headers = list(table_spec.get("headers") or [])
                rows = [list(row) for row in (table_spec.get("rows") or [])]
                columns = max([len(headers)] + [len(row) for row in rows] + [1])
                total_rows = len(rows) + (1 if headers else 0)
                if total_rows:
                    shape = slide.shapes.add_table(
                        total_rows, columns, Inches(0.6), Inches(3.2), Inches(8.8), Inches(0.4 * total_rows)
                    )
                    table = shape.table
                    row_index = 0
                    if headers:
                        for column in range(columns):
                            value = headers[column] if column < len(headers) else ""
                            cell = table.cell(0, column)
                            cell.text = str(value)
                            if theme.get("accent"):
                                cell.fill.solid()
                                cell.fill.fore_color.rgb = PptxRGBColor(*hex_to_rgb(theme["accent"]))
                            self._colour_runs(
                                cell.text_frame, theme.get("background") or theme.get("heading")
                            )
                        row_index = 1
                    body_fill = theme.get("surface") or theme.get("surface_alt")
                    for row in rows:
                        for column in range(columns):
                            value = row[column] if column < len(row) else ""
                            cell = table.cell(row_index, column)
                            cell.text = str(value)
                            if body_fill:
                                # PowerPoint's default table style is light; on a dark
                                # deck that leaves light text on a pale cell.
                                cell.fill.solid()
                                cell.fill.fore_color.rgb = PptxRGBColor(*hex_to_rgb(body_fill))
                            self._colour_runs(cell.text_frame, theme.get("text"))
                        row_index += 1
            notes = str(spec.get("notes") or "").strip()
            if notes:
                slide.notes_slide.notes_text_frame.text = notes
            made += 1

        if not title and not slides:
            slide = deck.slides.add_slide(deck.slide_layouts[1])
            slide.shapes.title.text = "Slide 1"
            made = 1

        deck.save(str(target))
        return self._result(
            target,
            "create_pptx",
            slides=made,
            palette=content.get("palette"),
            layout_rules=layout,
            layout_trimmed=content.get("layout_trimmed") or [],
        )

    # ================================================================= PDF
    def _do_create_pdf(
        self,
        filename: Optional[str],
        path: Optional[str],
        content: Dict[str, Any],
    ) -> Dict[str, Any]:
        _need(_HAS_PDF, "reportlab")
        target = self._output_path(filename, ".pdf", "report.pdf")
        content = self.director.style_document(content)
        theme = content.get("theme") or {}
        accent = theme.get("accent", "#3B82F6")
        muted = theme.get("muted", "#555555")

        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            "SovereignTitle",
            parent=styles["Title"],
            fontSize=22,
            spaceAfter=14,
            textColor=colors.HexColor(accent),
        )
        subtitle_style = ParagraphStyle(
            "SovereignSubtitle", parent=styles["Normal"], fontSize=12,
            textColor=colors.HexColor(muted), spaceAfter=18,
        )
        heading_style = ParagraphStyle(
            "SovereignHeading",
            parent=styles["Heading2"],
            spaceBefore=14,
            spaceAfter=8,
            textColor=colors.HexColor(accent),
        )
        body_style = ParagraphStyle(
            "SovereignBody",
            parent=styles["BodyText"],
            fontSize=10.5,
            leading=15,
            textColor=colors.HexColor(self.director.print_safe_text(content.get("palette"))),
        )

        document = SimpleDocTemplate(
            str(target),
            pagesize=A4,
            leftMargin=2 * cm,
            rightMargin=2 * cm,
            topMargin=2 * cm,
            bottomMargin=2 * cm,
            title=str(content.get("title") or ""),
        )
        story: List[Any] = []
        if content.get("title"):
            story.append(Paragraph(str(content["title"]), title_style))
        if content.get("subtitle"):
            story.append(Paragraph(str(content["subtitle"]), subtitle_style))
        if content.get("title") or content.get("subtitle"):
            story.append(Spacer(1, 6))

        sections = content.get("sections") or []
        if not isinstance(sections, list):
            raise ToolError("doc_architect: content.sections must be a list")
        for section in sections:
            if not isinstance(section, dict):
                raise ToolError("doc_architect: every pdf section must be an object")
            if section.get("heading"):
                story.append(Paragraph(str(section["heading"]), heading_style))
            for text in section.get("paragraphs") or []:
                story.append(Paragraph(str(text), body_style))
                story.append(Spacer(1, 4))
            bullets = [str(item) for item in (section.get("bullets") or [])]
            if bullets:
                story.append(
                    ListFlowable(
                        [ListItem(Paragraph(item, body_style)) for item in bullets],
                        bulletType="bullet",
                        start="•",
                    )
                )
                story.append(Spacer(1, 6))
            table_spec = section.get("table") or None
            if isinstance(table_spec, dict):
                headers = [str(value) for value in (table_spec.get("headers") or [])]
                rows = [[str(value) for value in row] for row in (table_spec.get("rows") or [])]
                data = ([headers] if headers else []) + rows
                if data:
                    width = max(len(row) for row in data)
                    data = [row + [""] * (width - len(row)) for row in data]
                    table = Table(data, repeatRows=1 if headers else 0)
                    table.setStyle(
                        TableStyle(
                            [
                                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor(theme.get("border", "#CCCCCC"))),
                                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(theme.get("surface_alt", "#EEF2F7"))),
                                ("FONTSIZE", (0, 0), (-1, -1), 9),
                                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ]
                        )
                    )
                    story.append(table)
                    story.append(Spacer(1, 8))
            if section.get("page_break"):
                story.append(PageBreak())

        if not story:
            story.append(Paragraph(str(content.get("text") or "Empty report"), body_style))

        document.build(story)
        return self._result(
            target, "create_pdf", sections=len(sections), palette=content.get("palette")
        )

    # ================================================================ READ
    def _do_read_document(
        self,
        filename: Optional[str],
        path: Optional[str],
        content: Dict[str, Any],
    ) -> Dict[str, Any]:
        source = self._input_path(path or filename)
        suffix = source.suffix.lower()
        if suffix == ".docx":
            return self._read_docx(source)
        if suffix == ".xlsx":
            return self._read_xlsx(source)
        if suffix == ".pptx":
            return self._read_pptx(source)
        return self._read_pdf(source)

    def _read_docx(self, source: Path) -> Dict[str, Any]:
        _need(_HAS_DOCX, "python-docx")
        document = Document(str(source))
        paragraphs = [p.text for p in document.paragraphs if p.text.strip()]
        tables: List[List[List[str]]] = []
        for table in document.tables:
            rows = [[cell.text for cell in row.cells] for row in table.rows]
            tables.append(rows)
            paragraphs.append("\n".join("\t".join(row) for row in rows))
        text = "\n".join(paragraphs)
        return {
            "ok": True,
            "action": "read_document",
            "path": str(source),
            "type": "docx",
            "text": text,
            "paragraphs": paragraphs,
            "tables": tables,
            "metadata": {"paragraphs": len(paragraphs), "tables": len(tables)},
        }

    def _read_xlsx(self, source: Path) -> Dict[str, Any]:
        _need(_HAS_XLSX, "openpyxl")
        workbook = load_workbook(str(source), data_only=False)
        sheets: Dict[str, List[List[Any]]] = {}
        lines: List[str] = []
        for sheet in workbook.worksheets:
            rows = []
            for row in sheet.iter_rows(values_only=True):
                if all(cell is None for cell in row):
                    continue
                rows.append(list(row))
            sheets[sheet.title] = rows
            lines.append(f"[{sheet.title}]")
            for row in rows:
                lines.append("\t".join("" if cell is None else str(cell) for cell in row))
        return {
            "ok": True,
            "action": "read_document",
            "path": str(source),
            "type": "xlsx",
            "text": "\n".join(lines),
            "sheets": sheets,
            "metadata": {"sheets": workbook.sheetnames},
        }

    def _read_pptx(self, source: Path) -> Dict[str, Any]:
        _need(_HAS_PPTX, "python-pptx")
        deck = Presentation(str(source))
        slides: List[Dict[str, Any]] = []
        lines: List[str] = []
        for number, slide in enumerate(deck.slides, start=1):
            title = ""
            if slide.shapes.title is not None:
                title = slide.shapes.title.text
            texts: List[str] = []
            tables: List[List[List[str]]] = []
            for shape in slide.shapes:
                if shape.has_text_frame:
                    for paragraph in shape.text_frame.paragraphs:
                        value = "".join(run.text for run in paragraph.runs).strip()
                        if value and value != title:
                            texts.append(value)
                if getattr(shape, "has_table", False):
                    tables.append(
                        [[cell.text for cell in row.cells] for row in shape.table.rows]
                    )
            slides.append({"slide": number, "title": title, "texts": texts, "tables": tables})
            lines.append(f"[slide {number}] {title}")
            lines.extend(texts)
        return {
            "ok": True,
            "action": "read_document",
            "path": str(source),
            "type": "pptx",
            "text": "\n".join(lines),
            "slides": slides,
            "metadata": {"slides": len(slides)},
        }

    def _read_pdf(self, source: Path) -> Dict[str, Any]:
        _need(_HAS_PYPDF, "pypdf")
        reader = PdfReader(str(source))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        return {
            "ok": True,
            "action": "read_document",
            "path": str(source),
            "type": "pdf",
            "text": "\n\n".join(pages).strip(),
            "pages": pages,
            "metadata": {"pages": len(pages)},
        }
