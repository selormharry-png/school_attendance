"""Staff attendance: the device connection, the register, late and absent, corrections."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import reports, services, staff
from app.main import app
from app.models import Device, StaffClock, StaffMember
from tests.test_web import page_csrf, web_login

SN = "CKJT201960123"


def local(day: date, hhmm: str) -> str:
    return f"{day.isoformat()} {hhmm}:00"


def attlog(*lines: tuple[str, date, str]) -> str:
    """Lines as a ZKTeco device sends them: PIN, time, status, verify, workcode, reserved."""
    return "".join(f"{pin}\t{local(day, at)}\t0\t1\t0\t0\t0\n" for pin, day, at in lines)


@pytest.fixture
def setup(db, school):
    """A term around today, an approved device, and two staff (Teacher One linked)."""
    today = reports.today()
    start = today - timedelta(days=today.weekday(), weeks=3)
    term = reports.save_term(db, academic_year="2026 - 2027", name="Term 1", starts_on=start,
                             ends_on=start + timedelta(weeks=12))
    device = staff.add_device(db, serial=SN, name="Main gate")
    t1 = staff.save_staff(db, None, full_name="", job_title="Class teacher", pin="12", user_id=school.t1.id)
    guard = staff.save_staff(db, None, full_name="Kwesi Guard", job_title="Security", pin="7", user_id=None)
    staff.save_settings(db, start="07:30", grace="10")
    db.commit()
    return type("S", (), {"term": term, "device": device, "t1": t1, "guard": guard, "today": today})


def last_school_day(before: date) -> date:
    d = before - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


# ---------------------------------------------------------- the device side


def test_a_device_says_hello_and_gets_its_settings(client, setup):
    r = client.get(f"/iclock/cdata?SN={SN}&options=all&pushver=2.4.1&language=69")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    assert f"GET OPTION FROM: {SN}" in r.text
    assert "TransFlag=TransData AttLog" in r.text and "TimeZone=0" in r.text  # Accra is UTC
    assert client.get(f"/iclock/getrequest?SN={SN}").text == "OK"
    assert client.get(f"/iclock/cdata.aspx?SN={SN}&options=all").status_code == 200


def test_scans_are_stored_once_even_when_sent_twice(client, db, setup):
    day = last_school_day(setup.today)
    body = attlog(("12", day, "07:21"), ("12", day, "15:40"), ("7", day, "06:55"))
    r = client.post(f"/iclock/cdata?SN={SN}&table=ATTLOG&Stamp=9999", content=body)
    assert r.status_code == 200 and r.text == "OK: 3"
    again = client.post(f"/iclock/cdata?SN={SN}&table=ATTLOG&Stamp=9999", content=body)
    assert again.text == "OK: 3"  # handled, so the device stops resending
    assert db.scalar(select(func.count()).select_from(StaffClock)) == 3
    clock = db.scalar(select(StaffClock).where(StaffClock.pin == "7"))
    assert clock.staff_id == setup.guard.id and clock.verify == 1 and clock.source == "device"


def test_an_unknown_device_is_remembered_but_its_scans_are_refused_until_approved(client, db, setup):
    other = "NEWDEVICE001"
    assert client.get(f"/iclock/cdata?SN={other}&options=all").status_code == 200
    day = last_school_day(setup.today)
    r = client.post(f"/iclock/cdata?SN={other}&table=ATTLOG", content=attlog(("12", day, "07:00")))
    assert r.status_code == 403  # the device keeps the scan and tries again later
    device = db.scalar(select(Device).where(Device.serial == other))
    assert device is not None and not device.approved and device.last_seen_at is not None
    assert db.scalar(select(func.count()).select_from(StaffClock)) == 0
    staff.add_device(db, serial=other, name="Staff room")
    db.commit()
    assert client.post(f"/iclock/cdata?SN={other}&table=ATTLOG", content=attlog(("12", day, "07:00"))).text == "OK: 1"


def test_templates_photos_and_bad_lines_are_never_stored(client, db, setup):
    r = client.post(f"/iclock/cdata?SN={SN}&table=OPERLOG", content="FP PIN=12\tFID=6\tTMP=AAAA...\n")
    assert r.text == "OK"
    day = last_school_day(setup.today)
    future = setup.today + timedelta(days=3)
    body = "not a scan\n" + attlog(("12", day, "07:10")) + f"12\t{local(future, '07:00')}\t0\t1\n"
    assert client.post(f"/iclock/cdata?SN={SN}&table=ATTLOG", content=body).text == "OK: 3"
    assert db.scalar(select(func.count()).select_from(StaffClock)) == 1
    assert client.post(f"/iclock/cdata?SN={SN}&table=ATTLOG", content=b"x" * (3 * 1024 * 1024)).status_code == 413
    assert client.get("/iclock/cdata?SN=bad%20serial!").status_code == 400


def test_scans_from_an_unknown_number_wait_for_that_person(client, db, setup):
    day = last_school_day(setup.today)
    client.post(f"/iclock/cdata?SN={SN}&table=ATTLOG", content=attlog(("0031", day, "07:05")))
    assert [u["pin"] for u in staff.unmatched_pins(db, day - timedelta(days=1))] == ["31"]
    cook = staff.save_staff(db, None, full_name="Ama Cook", job_title="Kitchen", pin="31", user_id=None)
    db.commit()
    assert staff.unmatched_pins(db, day - timedelta(days=1)) == []
    assert staff.history(db, cook, day, day)[0].arrived.strftime("%H:%M") == "07:05"


# ------------------------------------------------------- arrival, late, absent


def test_first_scan_is_arrival_last_is_departure_and_lateness_counts_the_grace(db, setup):
    day = last_school_day(setup.today)
    staff.receive_attlog(db, setup.device, attlog(
        ("12", day, "07:45"), ("12", day, "07:46"),  # a double scan at the gate is one arrival
        ("7", day, "07:39"),
    ))
    db.commit()
    rows = dict((m.full_name, d) for m, d in staff.register(db, day))
    t1, guard = rows["Teacher One"], rows["Kwesi Guard"]
    assert t1.arrived.strftime("%H:%M") == "07:45" and t1.left is None
    assert t1.late_minutes == 15  # after 07:30 plus 10 minutes' grace, counted from 07:30
    assert guard.late_minutes == 0  # 07:39 is within the grace
    staff.receive_attlog(db, setup.device, attlog(("12", day, "15:30")))
    db.commit()
    assert staff.history(db, setup.t1, day, day)[0].left.strftime("%H:%M") == "15:30"


def test_summary_counts_school_days_only(db, setup):
    term = setup.term
    monday = term.starts_on
    reports.add_holiday(db, term, monday + timedelta(days=2), None, "Holiday")  # Wednesday
    staff.receive_attlog(db, setup.device, attlog(
        ("12", monday, "07:20"), ("12", monday + timedelta(days=1), "08:00"),
        ("12", monday + timedelta(days=5), "09:00"),  # Saturday: extra, not a school day
    ))
    db.commit()
    rows, school_days, _ = staff.summary(db, monday, monday + timedelta(days=6))
    assert school_days == 4  # Mon, Tue, Thu, Fri
    t1 = next(r for r in rows if r.member.id == setup.t1.id)
    assert (t1.present, t1.absent, t1.late, t1.minutes_late, t1.extra_days) == (2, 2, 1, 30, 1)
    guard = next(r for r in rows if r.member.id == setup.guard.id)
    assert (guard.present, guard.absent) == (0, 4)


def test_days_outside_a_term_never_count_as_absent(db, setup):
    before = setup.term.starts_on - timedelta(days=14)
    rows, school_days, _ = staff.summary(db, before, before + timedelta(days=6))
    assert school_days == 0 and all(r.absent == 0 for r in rows)


def test_today_is_not_absent_before_the_day_is_over(db, setup):
    rows = staff.register(db, setup.today)
    assert all(not d.absent for _, d in rows)


# --------------------------------------------------------------- corrections


def test_the_office_adds_a_missed_clock_in_by_hand(db, school, setup):
    day = last_school_day(setup.today)
    with pytest.raises(services.ServiceError, match="why"):
        staff.add_manual(db, school.admin, setup.guard, day=day, at="07:00", kind="in", note="")
    with pytest.raises(services.ServiceError, match="future"):
        staff.add_manual(db, school.admin, setup.guard, day=setup.today + timedelta(days=1), at="07:00",
                         kind="in", note="Device off")
    with pytest.raises(services.ServiceError, match="07:30"):
        staff.add_manual(db, school.admin, setup.guard, day=day, at="7am", kind="in", note="Device off")
    entry = staff.add_manual(db, school.admin, setup.guard, day=day, at="06:50", kind="in", note="Device off")
    staff.add_manual(db, school.admin, setup.guard, day=day, at="14:00", kind="out", note="Device off")
    db.commit()
    d = staff.history(db, setup.guard, day, day)[0]
    assert d.arrived.strftime("%H:%M") == "06:50" and d.left.strftime("%H:%M") == "14:00" and d.manual
    assert entry.entered_by == school.admin.id
    staff.receive_attlog(db, setup.device, attlog(("7", day, "16:00")))
    db.commit()
    scan = db.scalar(select(StaffClock).where(StaffClock.source == "device"))
    with pytest.raises(services.ServiceError, match="cannot be removed"):
        staff.remove_manual(db, scan)


def test_device_numbers_are_unique_and_tidied(db, setup):
    with pytest.raises(services.ServiceError, match="already belongs"):
        staff.save_staff(db, None, full_name="Someone", job_title="", pin="012", user_id=None)
    with pytest.raises(services.ServiceError, match="digits"):
        staff.save_staff(db, None, full_name="Someone", job_title="", pin="12 3", user_id=None)


# ------------------------------------------------------------------- portal


def test_every_staff_page_renders_for_the_office(client, db, school, setup):
    day = last_school_day(setup.today)
    staff.receive_attlog(db, setup.device, attlog(("12", day, "07:50"), ("99", day, "07:00")))
    db.commit()
    web_login(client, "admin@school.example.com")
    for url in ("/portal/admin/staff", f"/portal/admin/staff?day={day.isoformat()}", "/portal/admin/staff/people",
                f"/portal/admin/staff/people/{setup.t1.id}", "/portal/admin/staff/devices",
                "/portal/admin/staff/summary", "/portal/admin/staff/people?pin=99"):
        r = client.get(url)
        assert r.status_code == 200, url
        assert "<script" not in r.text.lower(), url
    register = client.get(f"/portal/admin/staff?day={day.isoformat()}").text
    assert "20 min late" in register and "Absent" in register and "Add as staff" in register
    pdf = client.get(f"/portal/admin/staff/summary.pdf?first={setup.term.starts_on.isoformat()}")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_the_office_manages_staff_devices_and_corrections_in_the_portal(client, db, school, setup):
    web_login(client, "admin@school.example.com")
    token = page_csrf(client, "/portal/admin/staff")
    r = client.post("/portal/admin/staff/people", data={"csrf": token, "full_name": "Efua Bursar",
                                                         "job_title": "Bursar", "pin": "40"})
    member = db.scalar(select(StaffMember).where(StaffMember.device_pin == "40"))
    assert r.headers["location"] == f"/portal/admin/staff/people/{member.id}?ok=staff_added"
    day = last_school_day(setup.today)
    r = client.post(f"/portal/admin/staff/people/{member.id}/clocks", data={
        "csrf": token, "day": day.isoformat(), "at": "07:05", "kind": "in", "note": "Device was off"})
    assert r.headers["location"].endswith("ok=clock_added")
    entry = db.scalar(select(StaffClock).where(StaffClock.staff_id == member.id))
    page = client.get(f"/portal/admin/staff/people/{member.id}").text
    assert "by hand (Head Admin): Device was off" in page
    assert client.post(f"/portal/admin/staff/clocks/{entry.id}/delete", data={"csrf": token}).status_code == 303
    assert db.scalar(select(func.count()).select_from(StaffClock).where(StaffClock.staff_id == member.id)) == 0

    r = client.post("/portal/admin/staff/devices", data={"csrf": token, "serial": "abc12345", "name": "Staff room"})
    assert r.headers["location"].endswith("ok=device_approved")
    device = db.scalar(select(Device).where(Device.serial == "ABC12345"))
    assert device.approved
    client.post(f"/portal/admin/staff/devices/{device.id}/stop", data={"csrf": token})
    db.expire_all()
    assert not db.get(Device, device.id).approved

    r = client.post("/portal/admin/staff/settings", data={"csrf": token, "start": "25:00", "grace": "5"})
    assert r.status_code == 422


def test_a_teacher_sees_their_own_week_and_nobody_else_sees_staff_pages(client, db, school, setup):
    staff.receive_attlog(db, setup.device, attlog(("12", setup.today, "07:25")))
    db.commit()
    web_login(client, "t1@school.example.com")
    home = client.get("/portal").text
    assert "Your clock-ins this week" in home and "07:25" in home
    assert client.get("/portal/admin/staff").headers["location"] == "/portal"
    parent = TestClient(app, follow_redirects=False)
    web_login(parent, "p1@school.example.com")
    assert parent.get("/portal/admin/staff/summary.pdf").headers["location"] == "/portal"
    other_teacher = TestClient(app, follow_redirects=False)
    web_login(other_teacher, "t2@school.example.com")
    assert "Your clock-ins this week" not in other_teacher.get("/portal").text  # not on the staff list


def test_the_summary_covers_completed_days_only(db, setup):
    staff.receive_attlog(db, setup.device, attlog(("12", setup.today, "09:00")))
    db.commit()
    rows, school_days, counted_to = staff.summary(db, setup.today, setup.today)
    assert counted_to < setup.today and rows == [] and school_days == 0
    rows, school_days, _ = staff.summary(db, setup.term.starts_on, setup.today)
    t1 = next(r for r in rows if r.member.id == setup.t1.id)
    assert t1.school_days == school_days and t1.late == 0  # today's late arrival is not in it yet
