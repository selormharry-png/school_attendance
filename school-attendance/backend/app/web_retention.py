"""Portal pages for students who leave, the Data retention page, and the full-record download."""

import re
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from . import record_pdf, reports, retention, services
from .deps import DB
from .models import Student, User
from .web import AdminUser, ParentUser, _classes, check_csrf, render

router = APIRouter(prefix="/portal", include_in_schema=False)


def not_found(request: Request, user: User):
    return render(request, "not_found.html", status_code=404, user=user)


def _date(value: str) -> date | None:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


def _record(db, student: Student, for_parent: bool) -> Response:
    body = record_pdf.build(db, student, for_parent=for_parent)
    name = re.sub(r"[^A-Za-z0-9]+", "-", f"{student.full_name}-{student.admission_no}").strip("-").lower()
    return Response(body, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="student-record-{name}.pdf"',
        "Cache-Control": "no-store",
    })


# ------------------------------------------------------------- leaving


def _leave_page(request, user, db, student, status_code=200, error=None, form=None):
    p = reports.profile(db)
    return render(request, "admin_student_leave.html", status_code=status_code, user=user, student=student,
                  reasons=retention.REASONS, today=reports.today(), profile=p, form=form or {}, error=error)


@router.get("/admin/students/{student_id}/leave", response_class=HTMLResponse)
def leave_page(request: Request, student_id: int, user: AdminUser, db: DB):
    student = db.get(Student, student_id)
    if student is None or student.left_on is not None:
        return not_found(request, user)
    return _leave_page(request, user, db, student)


@router.post("/admin/students/{student_id}/leave")
async def leave_save(
    request: Request, student_id: int, user: AdminUser, db: DB, csrf: Annotated[str, Form()],
    left_on: Annotated[str, Form()] = "", reason: Annotated[str, Form()] = "",
):
    await check_csrf(request, csrf)
    student = db.get(Student, student_id)
    if student is None:
        return not_found(request, user)
    try:
        retention.mark_left(db, student, left_on=_date(left_on), reason=reason)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _leave_page(request, user, db, db.get(Student, student_id), exc.status, exc.message,
                           form={"left_on": left_on, "reason": reason})
    return RedirectResponse("/portal/admin/retention?ok=student_left", 303)


@router.post("/admin/students/{student_id}/readmit")
async def readmit(
    request: Request, student_id: int, user: AdminUser, db: DB,
    class_id: Annotated[int, Form()], csrf: Annotated[str, Form()],
):
    await check_csrf(request, csrf)
    student = db.get(Student, student_id)
    if student is None:
        return not_found(request, user)
    try:
        retention.readmit(db, student, class_id)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _retention_page(request, user, db, exc.status, exc.message)
    return RedirectResponse("/portal/admin/students?ok=student_readmitted", 303)


# ------------------------------------------------------ data retention page


def _retention_page(request, user, db, status_code=200, error=None):
    former = retention.former_students(db)
    return render(request, "admin_retention.html", status_code=status_code, user=user, profile=reports.profile(db),
                  former=[(s, retention.plan(db, s)) for s in former], due=retention.due(db),
                  classes=_classes(db), today=reports.today(), error=error)


@router.get("/admin/retention", response_class=HTMLResponse)
def retention_page(request: Request, user: AdminUser, db: DB):
    return _retention_page(request, user, db)


@router.post("/admin/retention")
async def retention_save(
    request: Request, user: AdminUser, db: DB, csrf: Annotated[str, Form()],
    attendance: Annotated[str, Form()] = "", results: Annotated[str, Form()] = "",
    fees: Annotated[str, Form()] = "", audit_years: Annotated[str, Form()] = "",
):
    await check_csrf(request, csrf)
    try:
        retention.save_settings(db, attendance=attendance, results=results, fees=fees, audit_years=audit_years)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _retention_page(request, user, db, exc.status, exc.message)
    return RedirectResponse("/portal/admin/retention?ok=retention_saved", 303)


# ------------------------------------------------------- full-record download


@router.get("/admin/students/{student_id}/record.pdf")
def record_for_office(request: Request, student_id: int, user: AdminUser, db: DB):
    student = db.get(Student, student_id)
    return _record(db, student, for_parent=False) if student else not_found(request, user)


@router.get("/children/{student_id}/record.pdf")
def record_for_parent(request: Request, student_id: int, user: ParentUser, db: DB):
    student = db.get(Student, student_id)
    if student is None or student.parent_id != user.id:
        return not_found(request, user)
    return _record(db, student, for_parent=True)
