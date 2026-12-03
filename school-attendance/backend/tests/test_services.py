from datetime import date, datetime, timedelta, timezone

from app import services
from app.config import get_settings
from app.models import AttendanceRecord
from app.web import register_weeks


def utc(*args) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


def rec(kind, when) -> AttendanceRecord:
    return AttendanceRecord(client_id="x", student_id=1, kind=kind, occurred_at=when, source="tick")


def test_day_bounds_follow_the_school_timezone(monkeypatch):
    monkeypatch.setattr(get_settings(), "school_timezone", "Pacific/Auckland")  # UTC+13 in October
    start, end = services.day_bounds(date(2026, 10, 14))
    assert start == utc(2026, 10, 13, 11, 0)
    assert end == utc(2026, 10, 14, 11, 0)


def test_days_are_grouped_by_the_school_day_not_the_utc_day(monkeypatch):
    monkeypatch.setattr(get_settings(), "school_timezone", "Pacific/Auckland")
    # 20:00 UTC on the 13th is 09:00 on the 14th in Auckland.
    rows = services.daily_summary([rec("in", utc(2026, 10, 13, 20, 0)), rec("out", utc(2026, 10, 14, 2, 0))])
    assert len(rows) == 1
    assert rows[0]["date"] == date(2026, 10, 14)
    assert rows[0]["first_in"].hour == 9 and rows[0]["last_out"].hour == 15


def test_an_unknown_timezone_falls_back_to_utc(monkeypatch):
    monkeypatch.setattr(get_settings(), "school_timezone", "Not/AZone")
    assert services.day_bounds(date(2026, 10, 14))[0] == utc(2026, 10, 14, 0, 0)


def test_range_start_is_the_start_of_a_school_day():
    for days in (1, 7, 30):
        start = services.range_start(days)
        assert start.astimezone(services.school_tz()).time().isoformat() == "00:00:00"
    today_start = services.day_bounds(datetime.now(services.school_tz()).date())[0]
    assert services.range_start(1) == today_start
    assert services.range_start(8) == today_start - timedelta(days=7)


def test_daily_summary_keeps_first_arrival_and_last_departure_and_orders_newest_first():
    rows = services.daily_summary([
        rec("in", utc(2026, 10, 12, 7, 40)), rec("in", utc(2026, 10, 12, 7, 50)),
        rec("out", utc(2026, 10, 12, 13, 0)), rec("out", utc(2026, 10, 12, 14, 0)),
        rec("in", utc(2026, 10, 13, 8, 0)),
    ])
    assert [r["date"] for r in rows] == [date(2026, 10, 13), date(2026, 10, 12)]
    assert rows[1]["first_in"].minute == 40 and rows[1]["last_out"].hour == 14
    assert rows[0]["last_out"] is None


def test_register_weeks_marks_present_partial_none_and_future():
    today = datetime.now(services.school_tz()).date()
    rows = [
        {"date": today, "first_in": datetime.now(services.school_tz()), "last_out": None},
        {"date": today - timedelta(days=7), "first_in": None, "last_out": datetime.now(services.school_tz())},
    ]
    weeks = register_weeks(rows)
    assert len(weeks) == 4 and all(len(w["cells"]) == 5 for w in weeks)
    cells = [c for w in weeks for c in w["cells"]]
    by_date = {c["date"]: c for c in cells}
    if today.weekday() < 5:
        assert by_date[today]["state"] == "present" and by_date[today]["today"] is True
    last_week = today - timedelta(days=7)
    if last_week.weekday() < 5:
        assert by_date[last_week]["state"] == "partial"
    assert all(c["state"] == "future" for c in cells if c["date"] > today)
    assert all(c["state"] in ("none", "partial", "present") for c in cells if c["date"] <= today)
    assert weeks[-1]["start"] <= today < weeks[-1]["start"] + timedelta(days=7)
