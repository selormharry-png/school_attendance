"""Student absences from the term calendar: a school day that is over with no arrival."""

from datetime import datetime, time, timedelta
from uuid import uuid4

from app import reports, services
from app.models import AttendanceRecord
from app.web import register_weeks
from tests.test_web import web_login


def school_week(db):
    """A term that started on Monday three weeks ago, with that week's Wednesday a holiday."""
    today = reports.today()
    monday = today - timedelta(days=today.weekday(), weeks=3)
    term = reports.save_term(db, academic_year="2026 - 2027", name="Term 1", starts_on=monday,
                             ends_on=monday + timedelta(weeks=12))
    reports.add_holiday(db, term, monday + timedelta(days=2), None, "Founders' Day")
    db.commit()
    return term, monday


def test_the_calendar_knows_school_days_and_holidays(db):
    term, monday = school_week(db)
    school, holidays = reports.school_calendar(db, monday - timedelta(days=7), monday + timedelta(days=6))
    assert monday in school and monday + timedelta(days=2) not in school
    assert holidays == {monday + timedelta(days=2): "Founders' Day"}
    assert monday - timedelta(days=3) not in school  # before the term: never a school day
    assert monday + timedelta(days=5) not in school  # Saturday


def test_the_register_marks_absent_holiday_and_blank_days(db):
    term, monday = school_week(db)
    today = reports.today()
    school, holidays = reports.school_calendar(db, monday - timedelta(days=7), today)
    rows = [{"date": monday, "first_in": "07:00", "last_out": None}]
    cells = {c["date"]: c for w in register_weeks(rows, school_days=school, holidays=holidays) for c in w["cells"]}
    assert cells[monday]["state"] == "present"
    assert cells[monday + timedelta(days=1)]["state"] == "absent"
    assert cells[monday + timedelta(days=2)]["state"] == "holiday"
    if today.weekday() < 5:  # the register shows Monday to Friday
        assert cells[today]["state"] == "none"  # today is never absent: the day is not over
    # Without a calendar nothing is ever called absent.
    plain = [c for w in register_weeks(rows) for c in w["cells"]]
    assert not any(c["state"] in ("absent", "holiday") for c in plain)


def test_the_parent_sees_absences_and_holidays(client, db, school):
    term, monday = school_week(db)
    web_login(client, "p1@school.example.com")
    page = client.get(f"/portal/children/{school.s1.id}?days=30").text
    assert 'class="absent"' in page and 'class="holiday"' in page
    assert "no school, Founders&#39; Day" in page
    assert "absent on <strong>" in page
    assert '<span class="state absent">Absent</span>' in page  # absent days are in the daily list


def test_the_office_sees_who_was_absent(client, db, school):
    term, monday = school_week(db)
    tuesday = monday + timedelta(days=1)
    at = datetime.combine(tuesday, time(7, 30), tzinfo=services.school_tz())
    # Older than the phone may sync, so the arrival is put in directly.
    db.add(AttendanceRecord(client_id=str(uuid4()), student_id=school.s1.id, class_id=school.class_a.id,
                            kind="in", occurred_at=at))
    db.commit()
    web_login(client, "admin@school.example.com")
    page = client.get(f"/portal/admin/attendance?class_id={school.class_a.id}&day={tuesday.isoformat()}").text
    assert "<strong>1</strong> of 2 arrived" in page and "<strong>1</strong> absent" in page
    holiday = client.get(f"/portal/admin/attendance?class_id={school.class_a.id}&day={(monday + timedelta(days=2)).isoformat()}").text
    assert "No school: Founders&#39; Day" in holiday and "absent" not in holiday.split("<table")[0].split("arrived on")[1]
