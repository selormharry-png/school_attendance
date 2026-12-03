"""School fees as PDF files: a receipt, a term statement and the office's arrears list.

Uses the same fonts and colours as the report card (report_pdf)."""

from fpdf import FontFace
from fpdf.enums import TableCellFillMode

from . import reports
from .fees import METHODS, Statement, money, receipt_no
from .models import Payment, SchoolProfile
from .report_pdf import BAND, INK_SOFT, STAMP, WASH, WHITE, SchoolPDF

HEAD = FontFace(emphasis="BOLD", color=WHITE, fill_color=BAND)
LABEL = FontFace(emphasis="BOLD", fill_color=WASH)
BOLD = FontFace(emphasis="BOLD")


def _date(d) -> str:
    return f"{d.day} {d:%b %Y}"


def _school_header(pdf: SchoolPDF, school: SchoolProfile, title: str) -> None:
    pdf.font(16, bold=True)
    pdf.cell(0, 8, school.name.upper(), align="C", new_x="LMARGIN", new_y="NEXT")
    address = " | ".join(x for x in (school.address, school.tagline) if x)
    pdf.font(9, color=INK_SOFT)
    pdf.cell(0, 5, address, align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.font(10, bold=True, color=INK_SOFT)
    pdf.cell(0, 6, title.upper(), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.font(9.5)


def _facts(pdf: SchoolPDF, rows: list[tuple[str, str, str, str]]) -> None:
    pdf.font(9.5)
    with pdf.table(col_widths=(18, 32, 18, 32), first_row_as_headings=False, line_height=6,
                   padding=(0.6, 1.6), text_align="LEFT", v_align="MIDDLE") as table:
        for a, b, c, d in rows:
            row = table.row()
            row.cell(a, style=LABEL)
            row.cell(b)
            row.cell(c, style=LABEL)
            row.cell(d)


def _void_banner(pdf: SchoolPDF, text: str) -> None:
    pdf.font(10, bold=True, color=STAMP)
    pdf.set_draw_color(*STAMP)
    pdf.multi_cell(0, 6, text, border=1, align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.set_draw_color(201, 214, 232)
    pdf.ln(2)
    pdf.font(9.5)


def receipt(payment: Payment, st: Statement, school: SchoolProfile, received_by: str) -> bytes:
    """One receipt on an A5 page."""
    cur = school.currency
    pdf = SchoolPDF(format=(148, 210))  # A5, in mm
    pdf.set_title(f"Receipt {receipt_no(payment)}")
    pdf.add_page()
    _school_header(pdf, school, "Official receipt")
    if payment.voided_at:
        _void_banner(pdf, f"VOID: this payment was cancelled. Reason: {payment.void_reason}")
    student = st.student
    _facts(pdf, [
        ("Receipt no.", receipt_no(payment), "Date paid", _date(payment.paid_on)),
        ("Student", student.full_name, "Student ID", student.admission_no),
        ("Class", st.school_class.name if st.school_class else "", "For", f"{st.term.name}, {st.term.academic_year}"),
    ])
    pdf.ln(4)
    pdf.font(9.5, color=INK_SOFT)
    pdf.cell(0, 6, "Amount received", align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.font(20, bold=True)
    pdf.cell(0, 11, money(payment.amount, cur), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.font(9.5)
    with pdf.table(col_widths=(30, 70), first_row_as_headings=False, line_height=6, padding=(0.6, 1.6),
                   text_align="LEFT") as table:
        for label, value in (
            ("Paid by", payment.payer or ""),
            ("Method", METHODS.get(payment.method, payment.method)),
            ("Reference", payment.reference or ""),
            ("Received by", received_by),
            ("Balance for the term", _balance_text(st, cur)),
        ):
            row = table.row()
            row.cell(label, style=LABEL)
            row.cell(value)
    pdf.ln(14)
    width = 55
    x = pdf.w - pdf.r_margin - width
    y = pdf.get_y()
    pdf.set_draw_color(23, 35, 58)
    pdf.line(x, y, x + width, y)
    pdf.set_xy(x, y + 1.5)
    pdf.cell(width, 5, "Signature and stamp", align="C")
    return bytes(pdf.output())


def _balance_text(st: Statement, cur: str) -> str:
    if st.balance > 0:
        return f"{money(st.balance, cur)} still to pay"
    if st.balance < 0:
        return f"Paid in full, {money(-st.balance, cur)} in credit"
    return "Paid in full"


def statements(sts: list[Statement], school: SchoolProfile) -> bytes:
    """Each student's term bill, payments and balance, one A4 page each."""
    cur = school.currency
    pdf = SchoolPDF()
    pdf.set_title("Fees statement")
    if not sts:
        pdf.add_page()
        pdf.font(11)
        pdf.cell(0, 8, "There are no students to show.")
    for st in sts:
        add_statement_page(pdf, st, school)
    return bytes(pdf.output())


def add_statement_page(pdf: SchoolPDF, st: Statement, school: SchoolProfile) -> None:
    """One student's bill for the term on a new page (also used after a report card)."""
    cur = school.currency
    pdf.add_page()
    term = st.term
    _school_header(pdf, school, f"Fees statement | {term.name}, {term.academic_year}")
    _facts(pdf, [
        ("Student", st.student.full_name, "Student ID", st.student.admission_no),
        ("Class", st.school_class.name if st.school_class else "", "Term dates",
         f"{_date(term.starts_on)} to {_date(term.ends_on)}"),
    ])

    pdf.heading("Fees for the term")
    with pdf.table(col_widths=(75, 25), headings_style=HEAD, line_height=6, padding=(0.6, 1.6),
                   text_align=("LEFT", "RIGHT"), cell_fill_color=WASH,
                   cell_fill_mode=TableCellFillMode.EVEN_ROWS) as table:
        table.row(["Item", f"Amount ({cur})"])
        if not st.billed:
            table.row(["Not billed for this term.", ""])
        for item in st.items:
            table.row([item.name, money(item.amount)])
        for adj in st.adjustments:
            label = f"Discount: {adj.description}" if adj.amount < 0 else adj.description
            table.row([label, money(adj.amount)])
        row = table.row()
        row.cell("Total fees", style=BOLD)
        row.cell(money(st.charges), style=BOLD)

    pdf.heading("Payments")
    with pdf.table(col_widths=(14, 18, 20, 30, 18), headings_style=HEAD, line_height=6, padding=(0.6, 1.6),
                   text_align=("LEFT", "LEFT", "LEFT", "LEFT", "RIGHT"), cell_fill_color=WASH,
                   cell_fill_mode=TableCellFillMode.EVEN_ROWS) as table:
        table.row(["Receipt", "Date", "Method", "Reference", f"Amount ({cur})"])
        if not st.payments:
            table.row(["No payments yet.", "", "", "", ""])
        for p in st.payments:
            amount = "Voided" if p.voided_at else money(p.amount)
            table.row([receipt_no(p), _date(p.paid_on), METHODS.get(p.method, p.method), p.reference, amount])
        row = table.row()
        row.cell("Total paid", style=BOLD, colspan=4)
        row.cell(money(st.paid), style=BOLD)

    pdf.ln(4)
    with pdf.table(col_widths=(75, 25), first_row_as_headings=False, line_height=7, padding=(0.8, 1.6),
                   text_align=("LEFT", "RIGHT")) as table:
        due = st.balance
        row = table.row()
        row.cell("Balance to pay" if due >= 0 else "Credit (paid more than the fees)",
                 style=FontFace(emphasis="BOLD", fill_color=WASH, size_pt=11))
        row.cell(money(abs(due), cur), style=FontFace(emphasis="BOLD", fill_color=WASH, size_pt=11))
    pdf.ln(2)
    pdf.font(8.5, color=INK_SOFT)
    pdf.cell(0, 5, f"Balance on {_date(reports.today())}. Payments made after this date are not shown.",
             new_x="LMARGIN", new_y="NEXT")


def arrears(groups: list[dict], term, school: SchoolProfile) -> bytes:
    """Students who still owe for the term, class by class."""
    cur = school.currency
    pdf = SchoolPDF()
    pdf.set_title(f"Fees owed, {term.name} {term.academic_year}")
    pdf.add_page()
    _school_header(pdf, school, f"Fees owed | {term.name}, {term.academic_year}")
    if not groups:
        pdf.font(11)
        pdf.cell(0, 8, "Nobody owes fees for this term.", new_x="LMARGIN", new_y="NEXT")
    for group in groups:
        if pdf.will_page_break(30):
            pdf.add_page()
        pdf.heading(group["school_class"].name)
        with pdf.table(col_widths=(36, 16, 16, 16, 16), headings_style=HEAD, line_height=6, padding=(0.6, 1.6),
                       text_align=("LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT"), cell_fill_color=WASH,
                       cell_fill_mode=TableCellFillMode.EVEN_ROWS) as table:
            table.row(["Student", "Student ID", "Fees", "Paid", f"Owed ({cur})"])
            for st in group["rows"]:
                table.row([st.student.full_name, st.student.admission_no, money(st.charges), money(st.paid),
                           money(st.balance)])
            row = table.row()
            row.cell(f"{len(group['rows'])} owing", style=BOLD, colspan=4)
            row.cell(money(group["total"]), style=BOLD)
    if groups:
        pdf.ln(4)
        pdf.font(11, bold=True)
        total = sum(g["total"] for g in groups)
        pdf.cell(0, 7, f"Total owed: {money(total, cur)}", align="R", new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())
