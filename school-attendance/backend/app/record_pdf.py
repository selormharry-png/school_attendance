"""A student's full record as one PDF: details, attendance by term, every report card and
every fee statement. For a parent who asks for their child's data, or a new school.
"""

from fpdf.enums import TableCellFillMode
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import fees, fees_pdf, report_pdf, reports, retention, services
from .fees_pdf import BOLD, HEAD, LABEL, _school_header
from .models import Assessment, ReportCard, Student, Term
from .report_pdf import INK_SOFT, WASH, SchoolPDF


def _d(day) -> str:
    return f"{day.day} {day:%b %Y}" if day else ""


def _terms_with_attendance(db: Session, student: Student) -> list[Term]:
    first = services.records_for_student(db, student.id)
    if not first:
        return []
    start = first[0].occurred_at.astimezone(services.school_tz()).date()
    return [t for t in reports.terms(db) if t.ends_on >= start and t.starts_on <= reports.today()]


def build(db: Session, student: Student, *, for_parent: bool) -> bytes:
    """The record. A parent's copy has only report cards the school has published."""
    school = reports.profile(db)
    pdf = SchoolPDF()
    pdf.set_title(f"Student record, {student.full_name}")
    pdf.add_page()
    _school_header(pdf, school, "Student record")

    p = retention.plan(db, student)
    rows = [
        ("Student", student.full_name, "Student ID", student.admission_no),
        ("Class", (student.school_class.name if student.school_class else student.last_class) or "",
         "Registered", _d(student.created_at.astimezone(services.school_tz()).date())),
        ("Parent", student.parent.full_name, "Parent email", student.parent.email),
    ]
    if student.left_on:
        rows.append(("Left the school", f"{_d(student.left_on)} ({student.leaving_reason})",
                     "Deleted by", _d(p.everything)))
    pdf.font(9.5)
    with pdf.table(col_widths=(18, 32, 18, 32), first_row_as_headings=False, line_height=6,
                   padding=(0.6, 1.6), text_align="LEFT", v_align="MIDDLE") as table:
        for a, b, c, d in rows:
            row = table.row()
            row.cell(a, style=LABEL)
            row.cell(b)
            row.cell(c, style=LABEL)
            row.cell(d)

    pdf.heading("Attendance by term")
    terms = _terms_with_attendance(db, student)
    with pdf.table(col_widths=(40, 20, 20, 20), headings_style=HEAD, line_height=6, padding=(0.6, 1.6),
                   text_align=("LEFT", "RIGHT", "RIGHT", "RIGHT"), cell_fill_color=WASH,
                   cell_fill_mode=TableCellFillMode.EVEN_ROWS) as table:
        table.row(["Term", "School days", "Present", "Attendance"])
        if not terms:
            table.row(["No attendance recorded.", "", "", ""])
        for t in terms:
            a = reports.attendance_in_term(db, student.id, t)
            table.row([f"{t.name}, {t.academic_year}", str(a["total"]), str(a["present"]),
                       f"{a['percent']}%" if a["percent"] is not None else ""])

    pdf.heading("Fees")
    account = fees.account(db, student)
    with pdf.table(col_widths=(40, 20, 20, 20), headings_style=HEAD, line_height=6, padding=(0.6, 1.6),
                   text_align=("LEFT", "RIGHT", "RIGHT", "RIGHT"), cell_fill_color=WASH,
                   cell_fill_mode=TableCellFillMode.EVEN_ROWS) as table:
        table.row(["Term", f"Fees ({school.currency})", "Paid", "Balance"])
        if not account:
            table.row(["No fees recorded.", "", "", ""])
        for st in account:
            table.row([f"{st.term.name}, {st.term.academic_year}", fees.money(st.charges), fees.money(st.paid),
                       fees.money(st.balance)])
        if account:
            row = table.row()
            row.cell("Total", style=BOLD)
            for v in (sum(s.charges for s in account), sum(s.paid for s in account), sum(s.balance for s in account)):
                row.cell(fees.money(v), style=BOLD)

    pdf.ln(4)
    pdf.font(8.5, color=INK_SOFT)
    pdf.multi_cell(0, 4.5, f"Made on {_d(reports.today())}. The pages that follow are each term's report card "
                           "and fee statement, oldest first.", new_x="LMARGIN", new_y="NEXT")

    # Every term with results or fees, oldest first: its report card, then its statement.
    cards = list(db.scalars(select(ReportCard).where(ReportCard.student_id == student.id)))
    if for_parent:
        card_terms = {c.term_id for c in cards if c.published_at}
    else:
        card_terms = {c.term_id for c in cards}
        card_terms |= set(db.scalars(select(Assessment.term_id).where(Assessment.student_id == student.id)))
    fee_terms = {st.term.id: st for st in account}
    for term in sorted(db.scalars(select(Term).where(Term.id.in_(card_terms | set(fee_terms)))),
                       key=lambda t: t.starts_on):
        if term.id in card_terms:
            report_pdf.add_card(pdf, reports.build_report(db, student, term), staff=not for_parent)
        if term.id in fee_terms:
            fees_pdf.add_statement_page(pdf, fee_terms[term.id], school)
    return bytes(pdf.output())
