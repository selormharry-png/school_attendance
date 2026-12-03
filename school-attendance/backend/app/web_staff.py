"""Portal pages for staff attendance: the daily register, staff and devices, the summary,
and corrections entered by the office."""

import re
from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select

from . import reports, services, staff, staff_pdf
from .config import get_settings
from .deps import DB
from .models import Device, Role, StaffClock, StaffMember, User
from .web import AdminUser, check_csrf, render

router = APIRouter(prefix="/portal/admin/staff", include_in_schema=False)


def not_found(request: Request, user: User):
    return render(request, "not_found.html", status_code=404, user=user)


def _date(value: str | None, default: date) -> date:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return default


def _teachers(db) -> list[User]:
    return list(db.scalars(select(User).where(User.role == Role.TEACHER).order_by(User.full_name)))


# ------------------------------------------------------------- the register


def _register_page(request, user, db, day: date, status_code=200, error=None):
    rows = staff.register(db, day)
    start, grace = staff.late_after(db)
    school_day = day in staff.school_day_set(db, day, day)
    return render(
        request, "staff_register.html", status_code=status_code, user=user, day=day, rows=rows,
        present=sum(1 for _, d in rows if d.present), late=sum(1 for _, d in rows if d.late_minutes),
        school_day=school_day, today=reports.today(), start=start, grace=grace,
        unmatched=staff.unmatched_pins(db, day - timedelta(days=7)),
        devices=staff.devices(db), error=error,
    )


@router.get("", response_class=HTMLResponse)
def register_page(request: Request, user: AdminUser, db: DB, day: str = ""):
    return _register_page(request, user, db, _date(day, reports.today()))


@router.post("/settings")
async def settings_save(
    request: Request, user: AdminUser, db: DB,
    start: Annotated[str, Form()], csrf: Annotated[str, Form()], grace: Annotated[str, Form()] = "0",
):
    await check_csrf(request, csrf)
    try:
        staff.save_settings(db, start=start, grace=grace)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _register_page(request, user, db, reports.today(), exc.status, exc.message)
    return RedirectResponse("/portal/admin/staff?ok=staff_settings_saved", 303)


# ------------------------------------------------------------------- people


def _people_page(request, user, db, status_code=200, error=None, form=None):
    people = staff.staff_list(db)
    listed = {p.user_id for p in people if p.user_id}
    return render(request, "staff_people.html", status_code=status_code, user=user, people=people,
                  teachers=[t for t in _teachers(db) if t.id not in listed], form=form or {}, error=error)


@router.get("/people", response_class=HTMLResponse)
def people_page(request: Request, user: AdminUser, db: DB, pin: str = ""):
    # "Add as staff" on the register comes here with the device number filled in.
    return _people_page(request, user, db, form={"pin": pin[:20]} if pin else None)


@router.post("/people")
async def people_add(
    request: Request, user: AdminUser, db: DB, csrf: Annotated[str, Form()],
    full_name: Annotated[str, Form()] = "", job_title: Annotated[str, Form()] = "",
    pin: Annotated[str, Form()] = "", user_id: Annotated[str, Form()] = "",
):
    await check_csrf(request, csrf)
    try:
        member = staff.save_staff(db, None, full_name=full_name, job_title=job_title, pin=pin,
                                  user_id=int(user_id) if user_id.isdigit() else None)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _people_page(request, user, db, exc.status, exc.message,
                            form={"full_name": full_name, "job_title": job_title, "pin": pin})
    return RedirectResponse(f"/portal/admin/staff/people/{member.id}?ok=staff_added", 303)


def _person_page(request, user, db, member, status_code=200, error=None, form=None):
    today = reports.today()
    first = today - timedelta(days=30)
    days = staff.history(db, member, first, today)
    listed = {p.user_id for p in staff.staff_list(db) if p.user_id and p.id != member.id}
    names = {u.id: u.full_name for u in db.scalars(select(User).where(User.role == Role.ADMIN))}
    return render(
        request, "staff_person.html", status_code=status_code, user=user, member=member, days=days,
        teachers=[t for t in _teachers(db) if t.id not in listed], today=today, staff_names=names,
        verify=staff.VERIFY, form=form or {}, error=error,
    )


@router.get("/people/{member_id}", response_class=HTMLResponse)
def person_page(request: Request, member_id: int, user: AdminUser, db: DB):
    member = db.get(StaffMember, member_id)
    return _person_page(request, user, db, member) if member else not_found(request, user)


@router.post("/people/{member_id}")
async def person_save(
    request: Request, member_id: int, user: AdminUser, db: DB, csrf: Annotated[str, Form()],
    full_name: Annotated[str, Form()] = "", job_title: Annotated[str, Form()] = "",
    pin: Annotated[str, Form()] = "", user_id: Annotated[str, Form()] = "", active: Annotated[str, Form()] = "",
):
    await check_csrf(request, csrf)
    member = db.get(StaffMember, member_id)
    if member is None:
        return not_found(request, user)
    try:
        staff.save_staff(db, member, full_name=full_name, job_title=job_title, pin=pin,
                         user_id=int(user_id) if user_id.isdigit() else None, active=active == "1")
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _person_page(request, user, db, db.get(StaffMember, member_id), exc.status, exc.message)
    return RedirectResponse(f"/portal/admin/staff/people/{member.id}?ok=staff_saved", 303)


@router.post("/people/{member_id}/clocks")
async def manual_add(
    request: Request, member_id: int, user: AdminUser, db: DB, csrf: Annotated[str, Form()],
    day: Annotated[str, Form()] = "", at: Annotated[str, Form()] = "", kind: Annotated[str, Form()] = "",
    note: Annotated[str, Form()] = "",
):
    await check_csrf(request, csrf)
    member = db.get(StaffMember, member_id)
    if member is None:
        return not_found(request, user)
    try:
        staff.add_manual(db, user, member, day=_date(day, None) if day else None, at=at, kind=kind, note=note)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _person_page(request, user, db, member, exc.status, exc.message,
                            form={"day": day, "at": at, "kind": kind, "note": note})
    return RedirectResponse(f"/portal/admin/staff/people/{member.id}?ok=clock_added", 303)


@router.post("/clocks/{clock_id}/delete")
async def manual_delete(request: Request, clock_id: int, user: AdminUser, db: DB, csrf: Annotated[str, Form()]):
    await check_csrf(request, csrf)
    entry = db.get(StaffClock, clock_id)
    if entry is None or entry.source != "manual":
        return not_found(request, user)
    member_id = entry.staff_id
    staff.remove_manual(db, entry)
    db.commit()
    return RedirectResponse(f"/portal/admin/staff/people/{member_id}?ok=clock_removed", 303)


# ------------------------------------------------------------------ devices


def _devices_page(request, user, db, status_code=200, error=None):
    portal = get_settings().portal_url
    host = re.sub(r"^https?://", "", portal).split("/")[0]
    return render(request, "staff_devices.html", status_code=status_code, user=user,
                  devices=staff.devices(db), server=host, https=portal.startswith("https://"), error=error)


@router.get("/devices", response_class=HTMLResponse)
def devices_page(request: Request, user: AdminUser, db: DB):
    return _devices_page(request, user, db)


@router.post("/devices")
async def device_add(
    request: Request, user: AdminUser, db: DB, serial: Annotated[str, Form()], csrf: Annotated[str, Form()],
    name: Annotated[str, Form()] = "",
):
    await check_csrf(request, csrf)
    try:
        staff.add_device(db, serial=serial, name=name)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _devices_page(request, user, db, exc.status, exc.message)
    return RedirectResponse("/portal/admin/staff/devices?ok=device_approved", 303)


@router.post("/devices/{device_id}/stop")
async def device_stop(request: Request, device_id: int, user: AdminUser, db: DB, csrf: Annotated[str, Form()]):
    await check_csrf(request, csrf)
    device = db.get(Device, device_id)
    if device is None:
        return not_found(request, user)
    device.approved = False
    db.commit()
    return RedirectResponse("/portal/admin/staff/devices?ok=device_stopped", 303)


# ------------------------------------------------------------------ summary


def _range(first: str, last: str) -> tuple[date, date]:
    today = reports.today()
    end = _date(last, today)
    start = _date(first, end.replace(day=1))
    if start > end:
        start, end = end, start
    return max(start, end - timedelta(days=370)), end


@router.get("/summary", response_class=HTMLResponse)
def summary_page(request: Request, user: AdminUser, db: DB, first: str = "", last: str = ""):
    start, end = _range(first, last)
    rows, school_days, counted_to = staff.summary(db, start, end)
    late_time, grace = staff.late_after(db)
    terms = reports.terms(db)
    return render(request, "staff_summary.html", user=user, rows=rows, school_days=school_days,
                  first=start, last=end, counted_to=counted_to, terms=terms, start=late_time, grace=grace,
                  today=reports.today())


@router.get("/summary.pdf")
def summary_pdf(request: Request, user: AdminUser, db: DB, first: str = "", last: str = ""):
    start, end = _range(first, last)
    rows, school_days, counted_to = staff.summary(db, start, end)
    late_time, grace = staff.late_after(db)
    body = staff_pdf.summary(rows, school_days, start, max(start, counted_to), reports.profile(db), late_time, grace)
    return Response(body, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="staff-attendance-{start.isoformat()}-to-{end.isoformat()}.pdf"',
        "Cache-Control": "no-store",
    })
