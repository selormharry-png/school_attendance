"""The staff attendance summary as a PDF, in the same style as report cards and fees."""

from datetime import date, time

from fpdf.enums import TableCellFillMode

from .fees_pdf import BOLD, HEAD, _school_header
from .models import SchoolProfile
from .report_pdf import INK_SOFT, WASH, SchoolPDF
from .staff import Summary


def _d(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


def summary(rows: list[Summary], school_days: int, first: date, last: date, school: SchoolProfile,
            start: time, grace: int) -> bytes:
    pdf = SchoolPDF()
    pdf.set_title(f"Staff attendance, {_d(first)} to {_d(last)}")
    pdf.add_page()
    _school_header(pdf, school, f"Staff attendance | {_d(first)} to {_d(last)}")
    pdf.font(9, color=INK_SOFT)
    late_rule = f"after {start:%H:%M}" + (f" (with {grace} minutes' grace)" if grace else "")
    pdf.multi_cell(0, 5, f"{school_days} school days in this period (weekdays in a term, holidays left out). "
                         f"Late means arriving {late_rule}. Absent means no clock-in on a school day.",
                   new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    pdf.font(9.5)
    with pdf.table(
        col_widths=(30, 11, 10, 10, 10, 10, 12, 10), headings_style=HEAD, line_height=6, padding=(0.6, 1.4),
        text_align=("LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"),
        cell_fill_color=WASH, cell_fill_mode=TableCellFillMode.EVEN_ROWS,
    ) as table:
        table.row(["Staff member", "Device no.", "Days", "Present", "Absent", "Late", "Minutes late", "By hand"])
        for r in rows:
            name = r.member.full_name + (f"\n{r.member.job_title}" if r.member.job_title else "")
            table.row([name, r.member.device_pin or "", str(r.school_days), str(r.present), str(r.absent),
                       str(r.late), str(r.minutes_late), str(r.manual)])
        if not rows:
            table.row(["No staff on the list yet.", "", "", "", "", "", "", ""])
        if rows:
            row = table.row()
            row.cell("Total", style=BOLD, colspan=3)
            for value in (sum(r.present for r in rows), sum(r.absent for r in rows), sum(r.late for r in rows),
                          sum(r.minutes_late for r in rows), sum(r.manual for r in rows)):
                row.cell(str(value), style=BOLD)
    pdf.ln(3)
    pdf.font(8.5, color=INK_SOFT)
    pdf.multi_cell(0, 4.5, '"By hand" counts days whose clock-in or clock-out was added by the office, '
                           "for example when the device was off.", new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())
