"""Server-rendered web portal: parents see their children, admins manage the school."""

import secrets
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select

from . import audit, fees, notifications, reports, retention, services, staff
from .config import get_settings
from .deps import DB, user_from_token
from .models import AttendanceRecord, AuditEvent, Payment, Role, SchoolClass, Student, User
from .security import create_token, csrf_token

BASE_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
templates.env.filters["hhmm"] = lambda dt: dt.strftime("%H:%M") if dt else "-"
templates.env.filters["nice_date"] = lambda d: d.strftime("%a %d %b %Y")
templates.env.filters["short_date"] = lambda d: f"{d.day} {d.strftime('%b')}"
templates.env.filters["score"] = lambda v: f"{v:.1f}"
# Times stored in UTC, shown in school time.
templates.env.filters["local_hhmm"] = lambda dt: dt.astimezone(services.school_tz()).strftime("%H:%M") if dt else "-"
templates.env.filters["local_date"] = lambda dt: dt.astimezone(services.school_tz()).strftime("%a %d %b %Y") if dt else ""
templates.env.globals["school_name"] = get_settings().school_name

router = APIRouter(prefix="/portal", include_in_schema=False)

SESSION_COOKIE = "session"
LOGIN_CSRF_COOKIE = "login_csrf"

NOTICES = {
    "class_added": "Class added.",
    "classes_saved": "Classes updated.",
    "student_deleted": "Student and all their records were removed.",
    "teacher_deleted": "Teacher account removed.",
    "student_added_existing": "Student added to the existing parent account.",
    "password_changed": "Your password was changed.",
    "record_deleted": "That attendance entry was removed.",
    "school_saved": "School details saved.",
    "term_saved": "Term saved.",
    "holiday_added": "Days with no school added.",
    "holiday_removed": "That day is a school day again.",
    "subject_added": "Subject added.",
    "subject_saved": "Subject updated.",
    "class_saved": "Class settings saved.",
    "grading_saved": "Grading scale saved.",
    "scores_saved": "Results saved.",
    "remarks_saved": "Remarks saved.",
    "published": "Report cards published. Parents can now see them in the portal.",
    "unpublished": "Report cards unpublished. Parents can no longer see them, and they can be changed again.",
    "fee_added": "Fee added.",
    "fee_saved": "Fee updated. Every bill for this class and term now uses the new amount.",
    "fee_removed": "Fee removed from this class's bills.",
    "fees_copied": "Fees copied from the earlier term. Check the amounts.",
    "class_billed": "The class is billed for the term.",
    "payment_recorded": "Payment recorded.",
    "payment_voided": "Payment voided. It no longer counts towards the balance.",
    "adjustment_added": "Saved. The balance below includes it.",
    "adjustment_removed": "Removed from the bill.",
    "student_billed": "The student is billed for the term.",
    "student_unbilled": "The student is no longer billed for the term. Payments already recorded are kept.",
    "parent_changed": "The child now appears under this parent's login.",
    "parent_merged": "The child now appears under this parent's login. The old login had no children left, so it was removed.",
    "staff_settings_saved": "Start of the day saved.",
    "staff_added": "Added to the staff list.",
    "staff_saved": "Details saved.",
    "clock_added": "Entry added, marked as entered by hand.",
    "clock_removed": "Entry removed.",
    "device_approved": "Device accepted. Its scans now come in, including any it kept while waiting.",
    "device_stopped": "Scans from that device are no longer accepted.",
    "student_left": "Marked as left. The records are kept for the periods below, then deleted.",
    "student_readmitted": "Re-admitted. The student is back in their class, with all their records.",
    "retention_saved": "Keeping periods saved. The next daily run applies them.",
}


class RedirectTo(Exception):
    def __init__(self, url: str):
        self.url = url


# ------------------------------------------------------------------ helpers


def _cookie_args() -> dict:
    return {
        "httponly": True,
        "samesite": "lax",
        "secure": get_settings().cookie_secure,
        "path": "/portal",
    }


def _set_session(response, user: User) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        create_token(user),
        max_age=get_settings().token_minutes * 60,
        **_cookie_args(),
    )


def render(request: Request, name: str, status_code: int = 200, **ctx):
    session = request.cookies.get(SESSION_COOKIE)
    ctx.setdefault("csrf", csrf_token(session) if session else "")
    ctx.setdefault("user", None)
    ctx["notice"] = NOTICES.get(request.query_params.get("ok", ""))
    return templates.TemplateResponse(request, name, ctx, status_code=status_code)


def web_user(*roles: str, allow_password_change: bool = False):
    def dependency(request: Request, db: DB) -> User:
        user = user_from_token(db, request.cookies.get(SESSION_COOKIE))
        if user is None:
            raise RedirectTo("/portal/login")
        if user.must_change_password and not allow_password_change:
            raise RedirectTo("/portal/change-password")
        if roles and user.role not in roles:
            raise RedirectTo("/portal")
        audit.act_as(db, user, request.client.host if request.client else "")
        return user

    return dependency


async def check_csrf(request: Request, token: str) -> None:
    session = request.cookies.get(SESSION_COOKIE)
    expected = csrf_token(session) if session else ""
    if not session or not secrets.compare_digest(token, expected):
        raise RedirectTo("/portal/login")


AnyUser = Annotated[User, Depends(web_user(allow_password_change=True))]
ActiveUser = Annotated[User, Depends(web_user())]
ParentUser = Annotated[User, Depends(web_user(Role.PARENT))]
AdminUser = Annotated[User, Depends(web_user(Role.ADMIN))]


def credentials_page(request: Request, user: User, title: str, email: str, temp: str | None):
    response = render(
        request,
        "credentials.html",
        user=user,
        title=title,
        email=email,
        temp=temp,
        emailed=notifications.smtp_enabled(),
    )
    response.headers["Cache-Control"] = "no-store"
    return response


# ------------------------------------------------------- home-screen icon


@router.get("/manifest.webmanifest")
def manifest():
    """Lets parents and staff add the portal to their phone's home screen, like an app.

    Nothing is installed and nothing works offline: the icon simply opens the portal
    full screen, without the browser's address bar."""
    name = get_settings().school_name
    return JSONResponse(
        {
            "name": name,
            "short_name": name if len(name) <= 12 else "School",
            "description": "Attendance, report cards and school fees.",
            "start_url": "/portal",
            "scope": "/portal",
            "display": "standalone",
            "background_color": "#f7f9fc",
            "theme_color": "#17233a",
            "icons": [
                {"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
                {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
                {"src": "/static/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png",
                 "purpose": "maskable"},
            ],
        },
        media_type="application/manifest+json",
        headers={"Cache-Control": "public, max-age=86400"},
    )


# -------------------------------------------------------------- login/logout


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: DB):
    if user_from_token(db, request.cookies.get(SESSION_COOKIE)):
        return RedirectResponse("/portal", 303)
    token = request.cookies.get(LOGIN_CSRF_COOKIE) or secrets.token_urlsafe(24)
    response = render(request, "login.html", login_csrf=token)
    response.set_cookie(LOGIN_CSRF_COOKIE, token, max_age=3600, **_cookie_args())
    return response


@router.post("/login")
def login_submit(
    request: Request,
    db: DB,
    email: Annotated[str, Form()],
    password: Annotated[str, Form()],
    csrf: Annotated[str, Form()],
):
    cookie = request.cookies.get(LOGIN_CSRF_COOKIE, "")
    if not cookie or not secrets.compare_digest(cookie, csrf):
        return RedirectResponse("/portal/login", 303)
    ip = request.client.host if request.client else ""
    if services.address_blocked(db, ip):
        return render(
            request, "login.html", status_code=429, login_csrf=cookie, email=email,
            error="Too many wrong passwords from this connection. Please wait 15 minutes and try again.",
        )
    user = services.authenticate(db, email, password[:200])
    if user is None:
        services.record_login_failure(db, ip)
        return render(
            request,
            "login.html",
            status_code=401,
            login_csrf=cookie,
            error="Invalid email or password.",
            email=email,
        )
    target = "/portal/change-password" if user.must_change_password else "/portal"
    response = RedirectResponse(target, 303)
    _set_session(response, user)
    return response


@router.post("/logout")
async def logout(request: Request, csrf: Annotated[str, Form()]):
    await check_csrf(request, csrf)
    response = RedirectResponse("/portal/login", 303)
    response.delete_cookie(SESSION_COOKIE, path="/portal")
    return response


@router.get("/change-password", response_class=HTMLResponse)
def change_password_page(request: Request, user: AnyUser):
    return render(request, "change_password.html", user=user, forced=user.must_change_password)


@router.post("/change-password")
async def change_password_submit(
    request: Request,
    user: AnyUser,
    db: DB,
    current_password: Annotated[str, Form()],
    new_password: Annotated[str, Form()],
    confirm_password: Annotated[str, Form()],
    csrf: Annotated[str, Form()],
):
    await check_csrf(request, csrf)

    def fail(message: str):
        return render(
            request, "change_password.html", status_code=400, user=user,
            forced=user.must_change_password, error=message,
        )

    if new_password != confirm_password:
        return fail("The two new passwords do not match.")
    try:
        services.change_password(db, user, current_password[:200], new_password[:200])
    except services.ServiceError as exc:
        return fail(exc.message)
    response = RedirectResponse("/portal?ok=password_changed", 303)
    _set_session(response, user)  # the old session was just invalidated
    return response


# ------------------------------------------------------------------- parents


@router.get("", response_class=HTMLResponse)
def home(request: Request, user: ActiveUser, db: DB):
    if user.role == Role.ADMIN:
        return RedirectResponse("/portal/admin", 303)
    if user.role == Role.TEACHER:
        return render(request, "teacher_notice.html", user=user, term=reports.current_term(db),
                      my_week=staff.my_week(db, user))
    children = []
    for s in siblings(user):
        account = fees.account(db, s)
        cards = reports.published_cards(db, s)
        children.append({
            "student": s,
            "today": services.today_status(db, s.id),
            "fees": account[0] if account else None,
            "report": cards[0] if cards else None,
        })
    return render(request, "home.html", user=user, children=children, money=fees.money,
                  currency=reports.profile(db).currency)


def siblings(parent: User) -> list[Student]:
    """A parent's children in the order they are listed everywhere."""
    return sorted(parent.children, key=lambda s: s.full_name.lower())


def register_weeks(rows: list[dict], weeks: int = 4, school_days: set[date] | None = None,
                   holidays: dict[date, str] | None = None) -> list[dict]:
    """The last few school weeks (Monday to Friday) as a register grid.

    A school day (from the term calendar) that is over with no arrival is "absent".
    Holidays are marked. Days outside any term stay blank, never "absent": the school
    may be on vacation. Without a calendar every day without an arrival is blank.
    """
    by_date = {r["date"]: r for r in rows}
    school_days, holidays = school_days or set(), holidays or {}
    today = datetime.now(services.school_tz()).date()
    monday = today - timedelta(days=today.weekday())
    grid = []
    for back in range(weeks - 1, -1, -1):
        start = monday - timedelta(weeks=back)
        cells = []
        for i in range(5):
            day = start + timedelta(days=i)
            row = by_date.get(day)
            if day > today:
                state = "future"
            elif row and row["first_in"]:
                state = "present"
            elif row and row["last_out"]:
                state = "partial"
            elif day in holidays:
                state = "holiday"
            elif day in school_days and day < today:
                state = "absent"
            else:
                state = "none"
            cells.append({"date": day, "state": state, "row": row, "today": day == today,
                          "holiday": holidays.get(day)})
        grid.append({"start": start, "cells": cells})
    return grid


@router.get("/children/{student_id}", response_class=HTMLResponse)
def child_page(request: Request, student_id: int, user: ParentUser, db: DB, days: int = 30):
    student = db.get(Student, student_id)
    if student is None or student.parent_id != user.id:
        return render(request, "not_found.html", status_code=404, user=user)
    days = days if days in (7, 30, 90, 365) else 30
    rows = services.daily_summary(
        services.records_for_student(db, student.id, services.range_start(days))
    )
    # The register grid always covers the last four weeks, whatever range the list shows.
    today = datetime.now(services.school_tz()).date()
    grid_first = today - timedelta(days=today.weekday() + 21)
    grid_start = services.day_bounds(grid_first)[0]
    grid_rows = services.daily_summary(services.records_for_student(db, student.id, grid_start))
    # Absences in the list's period: school days that are over, with no arrival.
    first = today - timedelta(days=days - 1)
    school, holidays = reports.school_calendar(db, min(first, grid_first), today)
    arrived = {r["date"] for r in rows if r["first_in"]}
    absent = sorted((d for d in school if first <= d < today and d not in arrived), reverse=True)
    listed = rows + [{"date": d, "first_in": None, "last_out": None, "absent": True}
                     for d in absent if d not in {r["date"] for r in rows}]
    listed.sort(key=lambda r: r["date"], reverse=True)
    return render(
        request,
        "child.html",
        user=user,
        student=student,
        rows=listed,
        days=days,
        days_present=sum(1 for r in rows if r["first_in"]),
        days_absent=len(absent),
        school_days_counted=len([d for d in school if first <= d < today]),
        weeks=register_weeks(grid_rows, school_days=school, holidays=holidays),
        report_cards=reports.published_cards(db, student),
        siblings=siblings(user),
        leaving=retention.plan(db, student),
        fee_account=fees.account(db, student),
        money=fees.money,
        currency=reports.profile(db).currency,
    )


# --------------------------------------------------------------------- admin


@router.get("/admin", response_class=HTMLResponse)
def admin_home(request: Request, user: AdminUser, db: DB):
    counts = {
        "students": db.scalar(select(func.count()).select_from(Student)),
        "teachers": db.scalar(select(func.count()).select_from(User).where(User.role == Role.TEACHER)),
        "classes": db.scalar(select(func.count()).select_from(SchoolClass)),
    }
    return render(request, "admin_home.html", user=user, counts=counts)


def _classes(db):
    return list(db.scalars(select(SchoolClass).order_by(SchoolClass.name)))


def _parse_day(value: str | None) -> date:
    today = datetime.now(services.school_tz()).date()
    try:
        return date.fromisoformat(value) if value else today
    except ValueError:
        return today


ACTIVITY_PAGE = 100


@router.get("/admin/activity", response_class=HTMLResponse)
def admin_activity(request: Request, user: AdminUser, db: DB, q: str = "", kind: str = "", page: int = 1):
    """The audit log: who changed what, newest first."""
    stmt = select(AuditEvent).order_by(AuditEvent.at.desc(), AuditEvent.id.desc())
    q = q.strip()[:80]
    if q:
        like = f"%{q}%"
        stmt = stmt.where(AuditEvent.summary.ilike(like) | AuditEvent.actor.ilike(like) | AuditEvent.details.ilike(like))
    if kind:
        stmt = stmt.where(AuditEvent.kind == kind[:40])
    page = max(1, min(page, 10_000))
    rows = list(db.scalars(stmt.offset((page - 1) * ACTIVITY_PAGE).limit(ACTIVITY_PAGE + 1)))
    kinds = sorted(set(db.scalars(select(AuditEvent.kind).distinct())))
    return render(request, "admin_activity.html", user=user, rows=rows[:ACTIVITY_PAGE],
                  more=len(rows) > ACTIVITY_PAGE, page=page, q=q, kind=kind, kinds=kinds)


@router.get("/admin/attendance", response_class=HTMLResponse)
def admin_attendance(
    request: Request, user: AdminUser, db: DB, class_id: int | None = None, day: str | None = None
):
    classes = _classes(db)
    selected = next((c for c in classes if c.id == class_id), classes[0] if classes else None)
    the_day = _parse_day(day)
    rows = services.class_day_overview(db, selected.id, the_day) if selected else []
    school, holidays = reports.school_calendar(db, the_day, the_day)
    today = datetime.now(services.school_tz()).date()
    return render(
        request, "admin_attendance.html", user=user, classes=classes, selected=selected,
        day=the_day, rows=rows,
        present=sum(1 for r in rows if r["first_in"]),
        school_day=the_day in school, holiday=holidays.get(the_day),
        # Absent only once the day is over; today they may still be on their way.
        absences_count=the_day in school and the_day < today,
    )


@router.post("/admin/attendance/{record_id}/delete")
async def admin_attendance_delete(
    request: Request, record_id: int, user: AdminUser, db: DB,
    csrf: Annotated[str, Form()], class_id: Annotated[int, Form()], day: Annotated[str, Form()],
):
    await check_csrf(request, csrf)
    record = db.get(AttendanceRecord, record_id)
    if record is not None:
        services.delete_attendance_record(db, record, user)
        db.commit()
    return RedirectResponse(
        f"/portal/admin/attendance?class_id={class_id}&day={_parse_day(day).isoformat()}&ok=record_deleted",
        303,
    )


@router.get("/admin/classes", response_class=HTMLResponse)
def admin_classes(request: Request, user: AdminUser, db: DB):
    return render(request, "admin_classes.html", user=user, classes=_classes(db))


@router.post("/admin/classes")
async def admin_classes_add(
    request: Request, user: AdminUser, db: DB,
    name: Annotated[str, Form()], csrf: Annotated[str, Form()],
):
    await check_csrf(request, csrf)
    try:
        services.create_class(db, name[:80])
        db.commit()
    except services.ServiceError as exc:
        return render(
            request, "admin_classes.html", status_code=exc.status, user=user,
            classes=_classes(db), error=exc.message,
        )
    return RedirectResponse("/portal/admin/classes?ok=class_added", 303)


def _teachers(db):
    return list(db.scalars(select(User).where(User.role == Role.TEACHER).order_by(User.full_name)))


@router.get("/admin/teachers", response_class=HTMLResponse)
def admin_teachers(request: Request, user: AdminUser, db: DB):
    return render(request, "admin_teachers.html", user=user, teachers=_teachers(db), classes=_classes(db))


@router.post("/admin/teachers")
async def admin_teachers_add(
    request: Request, user: AdminUser, db: DB,
    full_name: Annotated[str, Form()],
    email: Annotated[str, Form()],
    csrf: Annotated[str, Form()],
    class_ids: Annotated[list[int], Form()] = [],
):
    await check_csrf(request, csrf)
    try:
        teacher, temp = services.create_user(
            db, email=email[:254], full_name=full_name[:120], role=Role.TEACHER
        )
        services.set_teacher_classes(db, teacher, class_ids)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return render(
            request, "admin_teachers.html", status_code=exc.status, user=user,
            teachers=_teachers(db), classes=_classes(db), error=exc.message,
        )
    notifications.send_credentials(teacher.email, teacher.full_name, temp)
    return credentials_page(request, user, "Teacher account created", teacher.email, temp)


@router.get("/admin/teachers/{teacher_id}/classes", response_class=HTMLResponse)
def admin_teacher_classes(request: Request, teacher_id: int, user: AdminUser, db: DB):
    teacher = db.get(User, teacher_id)
    if teacher is None or teacher.role != Role.TEACHER:
        return render(request, "not_found.html", status_code=404, user=user)
    return render(
        request, "admin_teacher_classes.html", user=user, teacher=teacher,
        classes=_classes(db), selected={c.id for c in teacher.classes},
    )


@router.post("/admin/teachers/{teacher_id}/classes")
async def admin_teacher_classes_save(
    request: Request, teacher_id: int, user: AdminUser, db: DB,
    csrf: Annotated[str, Form()],
    class_ids: Annotated[list[int], Form()] = [],
):
    await check_csrf(request, csrf)
    teacher = db.get(User, teacher_id)
    if teacher is None or teacher.role != Role.TEACHER:
        return render(request, "not_found.html", status_code=404, user=user)
    services.set_teacher_classes(db, teacher, class_ids)
    db.commit()
    return RedirectResponse("/portal/admin/teachers?ok=classes_saved", 303)


@router.get("/admin/teachers/{teacher_id}/delete", response_class=HTMLResponse)
def admin_teacher_delete_confirm(request: Request, teacher_id: int, user: AdminUser, db: DB):
    teacher = db.get(User, teacher_id)
    if teacher is None or teacher.role != Role.TEACHER:
        return render(request, "not_found.html", status_code=404, user=user)
    return render(
        request, "confirm.html", user=user,
        title=f"Remove {teacher.full_name}?",
        message="Their login will stop working. Attendance they already recorded is kept.",
        action=f"/portal/admin/teachers/{teacher.id}/delete",
        back="/portal/admin/teachers",
    )


@router.post("/admin/teachers/{teacher_id}/delete")
async def admin_teacher_delete(
    request: Request, teacher_id: int, user: AdminUser, db: DB, csrf: Annotated[str, Form()]
):
    await check_csrf(request, csrf)
    teacher = db.get(User, teacher_id)
    if teacher is not None and teacher.role == Role.TEACHER:
        db.delete(teacher)
        db.commit()
    return RedirectResponse("/portal/admin/teachers?ok=teacher_deleted", 303)


def _students(db, q: str = ""):
    """Students at the school now. Those who have left are on the Data retention page."""
    rows = list(db.scalars(select(Student).where(Student.left_on.is_(None)).order_by(Student.full_name)))
    q = q.strip().lower()
    if q:
        rows = [s for s in rows if q in s.full_name.lower() or q in s.admission_no.lower()]
    return rows


def _students_page(request, user, db, q="", status_code=200, error=None, form=None):
    return render(
        request, "admin_students.html", status_code=status_code, user=user,
        students=_students(db, q), classes=_classes(db), q=q, parents=services.parents(db),
        former=db.scalar(select(func.count()).select_from(Student).where(Student.left_on.is_not(None))),
        form=form or {}, error=error,
    )


@router.get("/admin/students", response_class=HTMLResponse)
def admin_students(request: Request, user: AdminUser, db: DB, q: str = "", parent_id: int | None = None):
    # "Add another child" on the Parents page comes here with the parent already chosen.
    return _students_page(request, user, db, q[:80], form={"parent_id": parent_id} if parent_id else None)


@router.post("/admin/students")
async def admin_students_add(
    request: Request, user: AdminUser, db: DB,
    full_name: Annotated[str, Form()],
    admission_no: Annotated[str, Form()],
    class_id: Annotated[int, Form()],
    csrf: Annotated[str, Form()],
    parent_id: Annotated[str, Form()] = "",
    parent_name: Annotated[str, Form()] = "",
    parent_email: Annotated[str, Form()] = "",
):
    await check_csrf(request, csrf)
    existing = int(parent_id) if parent_id.isdigit() else None
    try:
        student, parent, temp = services.register_student(
            db,
            full_name=full_name[:120],
            admission_no=admission_no[:40],
            parent_name=parent_name[:120],
            parent_email=parent_email[:254],
            class_id=class_id,
            parent_id=existing,
        )
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        form = {"full_name": full_name, "admission_no": admission_no, "class_id": class_id,
                "parent_id": existing, "parent_name": parent_name, "parent_email": parent_email}
        return _students_page(request, user, db, status_code=exc.status, error=exc.message, form=form)
    if temp is None:
        return RedirectResponse("/portal/admin/students?ok=student_added_existing", 303)
    notifications.send_credentials(parent.email, parent.full_name, temp)
    return credentials_page(
        request, user, f"Student added. Parent account created for {student.full_name}",
        parent.email, temp,
    )


@router.get("/admin/students/{student_id}/parent", response_class=HTMLResponse)
def admin_student_parent(request: Request, student_id: int, user: AdminUser, db: DB, q: str = ""):
    student = db.get(Student, student_id)
    if student is None:
        return render(request, "not_found.html", status_code=404, user=user)
    choices = [p for p in services.parents(db, q[:80]) if p.id != student.parent_id]
    return render(request, "admin_student_parent.html", user=user, student=student, choices=choices, q=q[:80])


@router.post("/admin/students/{student_id}/parent")
async def admin_student_parent_save(
    request: Request, student_id: int, user: AdminUser, db: DB,
    parent_id: Annotated[int, Form()], csrf: Annotated[str, Form()],
):
    await check_csrf(request, csrf)
    student, parent = db.get(Student, student_id), db.get(User, parent_id)
    if student is None or parent is None or parent.role != Role.PARENT:
        return render(request, "not_found.html", status_code=404, user=user)
    removed = services.change_parent(db, student, parent)
    db.commit()
    return RedirectResponse(
        f"/portal/admin/parents?q={parent.email}&ok={'parent_merged' if removed else 'parent_changed'}", 303
    )


@router.get("/admin/parents", response_class=HTMLResponse)
def admin_parents(request: Request, user: AdminUser, db: DB, q: str = ""):
    rows = services.parents(db, q[:80])
    return render(request, "admin_parents.html", user=user, parents=rows, q=q[:80],
                  families=sum(1 for p in rows if len(p.children) > 1))


@router.get("/admin/students/{student_id}/delete", response_class=HTMLResponse)
def admin_student_delete_confirm(request: Request, student_id: int, user: AdminUser, db: DB):
    student = db.get(Student, student_id)
    if student is None:
        return render(request, "not_found.html", status_code=404, user=user)
    records = db.scalar(
        select(func.count()).select_from(AttendanceRecord).where(AttendanceRecord.student_id == student.id)
    )
    payments = db.scalar(select(func.count()).select_from(Payment).where(Payment.student_id == student.id))
    fee_note = (f"It also deletes {payments} fee payment(s) and their receipts; download the fee statements "
                "first if you need to keep them. " if payments else "")
    return render(
        request, "confirm.html", user=user,
        title=f"Remove {student.full_name} permanently?",
        message=(
            f"This deletes the student's details and {records} attendance record(s). {fee_note}"
            "If this is the parent's only child, the parent's login is deleted too. "
            "This cannot be undone."
        ),
        action=f"/portal/admin/students/{student.id}/delete",
        back="/portal/admin/students",
    )


@router.post("/admin/students/{student_id}/delete")
async def admin_student_delete(
    request: Request, student_id: int, user: AdminUser, db: DB, csrf: Annotated[str, Form()]
):
    await check_csrf(request, csrf)
    student = db.get(Student, student_id)
    if student is not None:
        services.delete_student(db, student)
        db.commit()
    return RedirectResponse("/portal/admin/students?ok=student_deleted", 303)


@router.post("/admin/users/{user_id}/reset-password")
async def admin_reset_password(
    request: Request, user_id: int, user: AdminUser, db: DB, csrf: Annotated[str, Form()]
):
    await check_csrf(request, csrf)
    target = db.get(User, user_id)
    if target is None or target.role == Role.ADMIN:
        return render(request, "not_found.html", status_code=404, user=user)
    temp = services.reset_password(db, target)
    db.commit()
    notifications.send_credentials(target.email, target.full_name, temp)
    return credentials_page(request, user, "Password reset", target.email, temp)
