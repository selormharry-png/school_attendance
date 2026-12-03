"""Report cards as a PDF file, one A4 page per card.

Draws the same layout as the printable page (templates/report_print.html) from the
same data (reports.build_report), so both always show the same thing."""

from pathlib import Path

from fpdf import FPDF, FontFace
from fpdf.enums import TableCellFillMode

FONTS = Path(__file__).parent / "fonts"

INK = (23, 35, 58)
INK_SOFT = (74, 88, 112)
BAND = (31, 58, 122)
RULE = (201, 214, 232)
WASH = (242, 246, 251)
STAMP = (165, 39, 30)
WHITE = (255, 255, 255)

MARGIN = 13  # mm


def _score(value) -> str:
    return f"{value:.1f}"


# fpdf2 justifies wrapped table text by default, which stretches the gaps between
# words; every table here sets text_align so text reads like the printed page.
class SchoolPDF(FPDF):
    def __init__(self, format: str | tuple[float, float] = "A4"):
        super().__init__(orientation="P", unit="mm", format=format)
        self.add_font("Atkinson", "", str(FONTS / "AtkinsonHyperlegible-Regular.ttf"))
        self.add_font("Atkinson", "B", str(FONTS / "AtkinsonHyperlegible-Bold.ttf"))
        self.set_margins(MARGIN, 12, MARGIN)
        self.set_auto_page_break(True, margin=10)
        self.set_text_color(*INK)
        self.set_draw_color(*RULE)
        self.set_line_width(0.25)

    def font(self, size: float, bold: bool = False, color=INK):
        self.set_font("Atkinson", "B" if bold else "", size)
        self.set_text_color(*color)

    def heading(self, text: str):
        self.ln(4)
        self.font(11.5, bold=True, color=BAND)
        self.cell(0, 6, text.upper(), new_x="LMARGIN", new_y="NEXT")
        self.ln(1)
        self.font(9.5)


def _header(pdf: SchoolPDF, c: dict, staff: bool):
    term, school = c["term"], c["school"]
    if staff and not c["published"]:
        pdf.font(9.5, bold=True, color=STAMP)
        pdf.set_draw_color(*STAMP)
        pdf.set_dash_pattern(dash=1, gap=1)
        pdf.cell(0, 7, "DRAFT: NOT YET PUBLISHED TO PARENTS", border=1, align="C",
                 new_x="LMARGIN", new_y="NEXT")
        pdf.set_dash_pattern()
        pdf.set_draw_color(*RULE)
        pdf.ln(3)
    # The lines keep their height when the school's details are empty, as on the page.
    pdf.font(18, bold=True)
    pdf.cell(0, 9, school.name.upper(), align="C", new_x="LMARGIN", new_y="NEXT")
    address = " | ".join(x for x in (school.address, school.tagline) if x)
    pdf.font(9.5, color=INK_SOFT)
    pdf.cell(0, 5.5, address, align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.font(9.5, bold=True, color=INK_SOFT)
    pdf.cell(0, 5.5, f"ACADEMIC YEAR: {term.academic_year} | {term.name} REPORT CARD".upper(),
             align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)


def _facts(pdf: SchoolPDF, c: dict):
    term, att = c["term"], c["attendance"]
    attendance = (f"{att['present']} / {att['total']} days ({att['percent']}%)" if att["total"]
                  else "No school days yet")
    rows = [
        ("Student name", c["student"].full_name, "Student ID", c["student"].admission_no),
        ("Class", c["school_class"].name if c["school_class"] else "",
         "Term dates", f"{term.starts_on.day} {term.starts_on:%b} to {term.ends_on.day} {term.ends_on:%b} {term.ends_on.year}"),
        ("Class teacher", c["class_teacher"].full_name if c["class_teacher"] else "", "Attendance", attendance),
    ]
    st = c.get("fees")
    if st is not None and st.billed:
        rows.append(("Fees for the term", c["fees_text"]["charges"], "Fees balance", c["fees_text"]["balance"]))
    label = FontFace(emphasis="BOLD", fill_color=WASH)
    pdf.font(9.5)
    with pdf.table(col_widths=(17, 33, 17, 33), first_row_as_headings=False, line_height=6.5,
                   padding=(0.6, 1.6), v_align="MIDDLE", text_align="LEFT") as table:
        for a, b, c2, d in rows:
            row = table.row()
            row.cell(a, style=label)
            row.cell(b)
            row.cell(c2, style=label)
            row.cell(d)


def _results_graded(pdf: SchoolPDF, c: dict):
    pdf.heading("1. Academic performance")
    head = FontFace(emphasis="BOLD", color=WHITE, fill_color=BAND)
    with pdf.table(
        col_widths=(30, 15, 15, 12, 8, 30), headings_style=head, line_height=6, padding=(0.6, 1.6),
        cell_fill_color=WASH, cell_fill_mode=TableCellFillMode.EVEN_ROWS,
        text_align=("LEFT", "CENTER", "CENTER", "CENTER", "CENTER", "LEFT"), v_align="MIDDLE",
    ) as table:
        table.row([
            "Subject", f"Class score ({c['class_max']}%)", f"Exam score ({c['exam_max']}%)",
            "Total (100%)", "Grade", "Remarks",
        ])
        for r in c["rows"]:
            table.row([
                r["subject"].name,
                f"{_score(r['class_score'])} / {c['class_max']}" if r["class_score"] is not None else "-",
                f"{_score(r['exam_score'])} / {c['exam_max']}" if r["exam_score"] is not None else "-",
                _score(r["total"]) if r["total"] is not None else "-",
                r["grade"] or "",
                r["remark"],
            ])
        if not c["rows"]:
            table.row(["No subjects have been chosen for this class.", "", "", "", "", ""])

    pdf.heading("2. Grading scale")
    entries = [(f"{b['low']} - {b['high']}" if b["high"] > b["low"] else str(b["low"]),
                b["grade"] + (f" / {b['label']}" if b["label"] else "")) for b in c["bands"]]
    entries.append(("Weighting", f"Class score ({c['class_max']}%) + exam ({c['exam_max']}%)"))
    _key(pdf, entries)


def _results_descriptive(pdf: SchoolPDF, c: dict):
    pdf.heading("1. Developmental snapshot")
    head = FontFace(emphasis="BOLD", color=WHITE, fill_color=BAND)
    with pdf.table(
        col_widths=(38, 30, 32), headings_style=head, line_height=6, padding=(0.6, 1.6),
        cell_fill_color=WASH, cell_fill_mode=TableCellFillMode.EVEN_ROWS, v_align="MIDDLE",
        text_align="LEFT",
    ) as table:
        table.row(["Learning area", "Term assessment", "What was observed"])
        for r in c["rows"]:
            name = r["subject"].name + (f" ({r['subject'].detail})" if r["subject"].detail else "")
            level = f"{r['level_label']} ({r['level']})" if r["level"] else "Not assessed"
            table.row([name, level, r["remark"]])
        if not c["rows"]:
            table.row(["No learning areas have been chosen for this class.", "", ""])
    pdf.heading("2. Key")
    _key(pdf, list(c["levels"]))


def _key(pdf: SchoolPDF, entries: list[tuple[str, str]]):
    """The key in two columns, like the printed page."""
    label = FontFace(emphasis="BOLD", fill_color=WASH)
    pdf.font(8.5)
    if len(entries) % 2:
        entries = entries + [("", "")]
    with pdf.table(col_widths=(14, 36, 14, 36), first_row_as_headings=False, line_height=5,
                   padding=(0.4, 1.6), text_align="LEFT") as table:
        for i in range(0, len(entries), 2):
            row = table.row()
            for code, text in entries[i:i + 2]:
                row.cell(code, style=label)
                row.cell(text)
    pdf.font(9.5)


def _remarks(pdf: SchoolPDF, c: dict):
    pdf.heading("3. Remarks")
    head_title = c["school"].head_title or "Head Teacher"
    label = FontFace(emphasis="BOLD", fill_color=WASH)
    with pdf.table(col_widths=(26, 74), first_row_as_headings=False, line_height=6, padding=(1, 1.6),
                   text_align="LEFT") as table:
        for name, text in (("Class teacher's remark", c["teacher_remark"]), (f"{head_title}'s remark", c["head_remark"])):
            row = table.row()
            row.cell(name, style=label)
            row.cell(text)


def _signatures(pdf: SchoolPDF, c: dict):
    pdf.ln(14)
    if pdf.will_page_break(18):
        pdf.add_page()
    head_title = c["school"].head_title or "Head Teacher"
    people = [
        (c["class_teacher"].full_name if c["class_teacher"] else "", "Class teacher"),
        (c["school"].head_name, head_title),
        ("Parent / Guardian", "Acknowledgement signature"),
    ]
    gap = 8
    width = (pdf.epw - 2 * gap) / 3
    y = pdf.get_y()
    pdf.set_draw_color(*INK)
    for i, (name, role) in enumerate(people):
        x = pdf.l_margin + i * (width + gap)
        pdf.line(x, y, x + width, y)
        pdf.set_xy(x, y + 1.5)
        pdf.font(9.5, bold=True)
        pdf.cell(width, 5, name)
        pdf.set_xy(x, y + 6.5)
        pdf.font(9.5)
        pdf.cell(width, 5, role)
    pdf.set_draw_color(*RULE)


def render(cards: list[dict], *, staff: bool, after_card=None) -> bytes:
    """One page per card. `staff` adds the draft banner to unpublished cards.

    `after_card(pdf, card)` may add pages after each card, such as the student's bill."""
    pdf = SchoolPDF()
    pdf.set_title("Report cards" if len(cards) != 1 else f"Report card, {cards[0]['student'].full_name}")
    pdf.set_creator("School Attendance")
    if not cards:
        pdf.add_page()
        pdf.font(11)
        pdf.cell(0, 8, "There are no students in this class.")
    for c in cards:
        add_card(pdf, c, staff)
        if after_card is not None:
            after_card(pdf, c)
    return bytes(pdf.output())


def add_card(pdf: SchoolPDF, c: dict, staff: bool) -> None:
    """One report card on a new page (also used in a student's full record)."""
    pdf.add_page()
    _header(pdf, c, staff)
    _facts(pdf, c)
    if c["report_type"] == "descriptive":
        _results_descriptive(pdf, c)
    else:
        _results_graded(pdf, c)
    _remarks(pdf, c)
    _signatures(pdf, c)
