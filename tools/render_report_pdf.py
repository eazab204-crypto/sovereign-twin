"""Render a report: DejaVu Sans for prose, DejaVu Sans Mono for code."""
import re, sys
from pathlib import Path
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, Paragraph, Preformatted, SimpleDocTemplate, Table, TableStyle

#: Usage: render_report_pdf.py SOURCE.md OUTPUT.pdf COMMIT [FOOTER TITLE]
#: Everything is a positional argument so this file carries no path of its own
#: and can render any report in the repository.
def main(argv=None) -> int:
    """Render one report. Imported, this module does nothing at all."""
    argv = list(sys.argv[1:] if argv is None else argv)
    ARGS = argv
    if len(ARGS) < 3:
        raise SystemExit("usage: render_report_pdf.py SOURCE.md OUTPUT.pdf COMMIT [footer title]")
    SRC = Path(ARGS[0])
    OUT = Path(ARGS[1])
    HEAD_SHA = ARGS[2]
    FOOTER = ARGS[3] if len(ARGS) > 3 else "sovereign-twin - feat/phase4-web-operator"

    pdfmetrics.registerFont(TTFont("Body", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
    pdfmetrics.registerFont(TTFont("BodyBold", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"))
    pdfmetrics.registerFont(TTFont("Mono", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"))
    import arabic_reshaper
    from bidi.algorithm import get_display

    ARABIC = re.compile("[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]+(?:[ \u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]*[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF])*")
    styles = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=styles["BodyText"], fontName="Body", fontSize=8.5, leading=12, spaceAfter=5)
    h1 = ParagraphStyle("h1", parent=styles["Heading1"], fontName="BodyBold", fontSize=16, leading=20, spaceAfter=10)
    h3 = ParagraphStyle("h3", parent=styles["Heading3"], fontName="BodyBold", fontSize=10, leading=13, spaceBefore=8, spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], fontName="BodyBold", fontSize=12, leading=15, spaceBefore=10, spaceAfter=6)
    code_para = ParagraphStyle("code", parent=body, fontName="Mono", fontSize=6.8, leading=8.4,
                                backColor=colors.HexColor("#f4f4f4"), borderPadding=3, leftIndent=4, spaceAfter=2)
    cell_body = ParagraphStyle("cellbody", parent=body, fontName="Body", fontSize=7, leading=8.6, spaceAfter=0)
    cell_header = ParagraphStyle("cellheader", parent=cell_body, fontName="BodyBold")
    mono = ParagraphStyle("mono", parent=body, fontName="Mono", fontSize=6.5, leading=8,
                          backColor=colors.HexColor("#f4f4f4"), borderPadding=3, leftIndent=4, spaceAfter=6)

    def escape(text):
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def shape(run):
        return get_display(arabic_reshaper.reshape(run))

    def inline_code(text):
        """Code stays literal, but Arabic inside it still needs a face with glyphs."""
        text = escape(text)
        return ARABIC.sub(lambda m: '<font face="Body">' + shape(m.group(0)) + "</font>", text)

    def inline(text):
        text = escape(text)
        pieces = re.split(r"(`[^`]+`)", text)
        out = []
        for piece in pieces:
            if len(piece) > 1 and piece.startswith("`") and piece.endswith("`"):
                out.append(piece)
            else:
                out.append(ARABIC.sub(lambda m: shape(m.group(0)), piece))
        text = "".join(out)
        text = re.sub(r"`([^`]+)`", r'<font face="Mono" size="7.5">\1</font>', text)
        text = re.sub(r"\*\*([^*]+)\*\*", r'<b>\1</b>', text)
        return text

    def merge_bullet_continuations(raw_lines):
        """A bullet's wrapped remainder belongs to the bullet, not to the margin.

        Markdown indents it by two spaces, and a renderer that treats every
        non-bullet line as a new paragraph drops that indent and prints the
        continuation as its own paragraph at the left margin - which reads as a
        separate item.
        """
        merged = []
        for raw in raw_lines:
            if (merged and raw.startswith("  ") and not raw.startswith("  - ")
                    and merged[-1].startswith("- ")):
                merged[-1] = merged[-1].rstrip() + " " + raw.strip()
            else:
                merged.append(raw)
        return merged


    story, paragraph, lines, index = [], [], merge_bullet_continuations(
        SRC.read_text(encoding="utf-8").splitlines()), 0
    def flush():
        if paragraph:
            story.append(Paragraph(inline(" ".join(paragraph)), body)); paragraph.clear()

    while index < len(lines):
        line = lines[index].rstrip()
        if line.startswith("```"):
            flush(); index += 1; block = []
            while index < len(lines) and not lines[index].rstrip().startswith("```"):
                block.append(lines[index].rstrip()); index += 1
            if ARABIC.search("\n".join(block)):
                # DejaVu Sans Mono has no Arabic, so a code block that carries Arabic
                # is set line by line with the Arabic runs in the prose face.
                for code_line in block:
                    story.append(Paragraph(inline_code(code_line) or " ", code_para))
            else:
                # A block that fits on one page is kept on one page: the diffstat was
                # split across a page boundary and read as two tables with no header.
                rendered = Preformatted("\n".join(block), mono)
                if len(block) <= 60:
                    story.append(KeepTogether(rendered))
                else:
                    story.append(rendered)
            index += 1; continue
        if line.startswith("# "):
            flush(); story.append(Paragraph(inline(line[2:]), h1))
        elif line.startswith("### "):
            # A third-level heading used to be printed literally as "### ...".
            flush(); story.append(Paragraph(inline(line[4:]), h3))
        elif line.startswith("## "):
            flush(); story.append(Paragraph(inline(line[3:]), h2))
        elif line.startswith("|"):
            flush(); table_rows = []
            while index < len(lines) and lines[index].startswith("|"):
                cells = [c.strip().replace("\\|", "|")
                         for c in re.split(r"(?<!\\)\|", lines[index].strip().strip("|"))]
                if not set("".join(cells)) <= set("-: "):
                    table_rows.append(cells)
                index += 1
            # A table is set as a real table, not as monospace text: a monospace row
            # longer than the page was cut off at the right edge, and a Preformatted
            # block cannot split, so a long table lost its tail. A Table wraps its
            # cells and splits across pages with the header repeated.
            if table_rows:
                columns = max(len(row) for row in table_rows)
                for row in table_rows:
                    while len(row) < columns:
                        row.append("")
                weights = []
                for position in range(columns):
                    widest = max(len(row[position]) for row in table_rows)
                    weights.append(max(widest, 8))
                total = float(sum(weights))
                available = A4[0] - 32 * mm
                # Every column gets a floor before the rest is shared by width, or a
                # short column such as Label is squeezed to two characters and wraps
                # into six lines.
                floor = min(58.0, available / (2.0 * columns))
                spare = available - floor * columns
                widths = [floor + spare * weight / total for weight in weights]
                data = []
                for row_index, row in enumerate(table_rows):
                    data.append([
                        Paragraph(inline(cell) or " ",
                                  cell_header if row_index == 0 else cell_body)
                        for cell in row
                    ])
                table = Table(data, colWidths=widths, repeatRows=1)
                table.setStyle(TableStyle([
                    ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#bbbbbb")),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 3),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                    ("TOPPADDING", (0, 0), (-1, -1), 2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ]))
                story.append(table)
            continue
        elif line.startswith("- "):
            flush(); story.append(Paragraph(inline(line[2:]), ParagraphStyle("b", parent=body, leftIndent=12, bulletIndent=4, spaceAfter=2), bulletText="\u2022"))
        elif line.strip() == "":
            flush()
        else:
            paragraph.append(line.strip())
        index += 1
    flush()
    doc = SimpleDocTemplate(str(OUT), pagesize=A4, leftMargin=16*mm, rightMargin=16*mm,
                            topMargin=15*mm, bottomMargin=15*mm, title=FOOTER)
    def footer(canvas, d):
        canvas.saveState(); canvas.setFont("Body", 7)
        canvas.setFillColor(colors.HexColor("#666666"))
        canvas.drawString(16*mm, 9*mm, f"{FOOTER} at {HEAD_SHA}")
        canvas.drawRightString(A4[0]-16*mm, 9*mm, f"page {d.page}")
        canvas.restoreState()
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    print("pdf", OUT.stat().st_size, "bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
