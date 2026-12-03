from datetime import datetime, time, timedelta, timezone

from app import services
from tests.conftest import login, tick


def sync(client, headers, *records):
    assert client.post("/api/attendance/sync", headers=headers, json={"records": list(records)}).status_code == 200


def at_local(day_offset: int, hour: int, minute: int = 0) -> datetime:
    """A moment on a school day relative to today, in the school's timezone."""
    tz = services.school_tz()
    day = datetime.now(tz).date() + timedelta(days=day_offset)
    return datetime.combine(day, time(hour, minute), tzinfo=tz)


def test_parent_sees_only_their_own_children(client, school):
    p1 = login(client, "p1@school.example.com")
    p2 = login(client, "p2@school.example.com")
    assert sorted(c["full_name"] for c in client.get("/api/parent/children", headers=p1).json()) == [
        "Kofi Test", "Yaw Test",
    ]
    assert [c["full_name"] for c in client.get("/api/parent/children", headers=p2).json()] == ["Abena Test"]


def test_a_parent_cannot_open_another_familys_child(client, school):
    p2 = login(client, "p2@school.example.com")
    # 404, not 403, so ids cannot be probed.
    r = client.get(f"/api/parent/children/{school.s1.id}/attendance", headers=p2)
    assert r.status_code == 404
    assert client.get("/api/parent/children/99999/attendance", headers=p2).status_code == 404


def test_daily_summary_uses_first_arrival_and_last_departure(client, school):
    teacher = login(client, "t1@school.example.com")
    parent = login(client, "p1@school.example.com")
    sync(
        client, teacher,
        tick(school.s1, school.class_a, "in", at=at_local(-1, 7, 40)),
        tick(school.s1, school.class_a, "in", at=at_local(-1, 7, 55)),   # second device, later
        tick(school.s1, school.class_a, "out", at=at_local(-1, 13, 30)),
        tick(school.s1, school.class_a, "out", at=at_local(-1, 14, 5)),
    )
    days = client.get(f"/api/parent/children/{school.s1.id}/attendance?days=7", headers=parent).json()
    assert len(days) == 1
    assert days[0]["first_in"].startswith(at_local(-1, 7, 40).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M"))
    assert days[0]["last_out"].startswith(at_local(-1, 14, 5).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M"))


def test_a_range_starts_at_midnight_so_no_day_is_cut_in_half(client, school):
    """Seven days means today and the six days before it. The seventh day back must
    not appear as a lone departure with no arrival."""
    teacher = login(client, "t1@school.example.com")
    parent = login(client, "p1@school.example.com")
    sync(
        client, teacher,
        tick(school.s1, school.class_a, "in", at=at_local(-7, 7, 50)),
        tick(school.s1, school.class_a, "out", at=at_local(-7, 23, 30)),
        tick(school.s1, school.class_a, "in", at=at_local(-6, 7, 50)),
        tick(school.s1, school.class_a, "out", at=at_local(-6, 14, 0)),
    )
    url = f"/api/parent/children/{school.s1.id}/attendance"
    seven = client.get(f"{url}?days=7", headers=parent).json()
    assert len(seven) == 1
    assert seven[0]["first_in"] is not None and seven[0]["last_out"] is not None
    assert len(client.get(f"{url}?days=8", headers=parent).json()) == 2


def test_children_overview_shows_todays_status(client, school):
    teacher = login(client, "t1@school.example.com")
    parent = login(client, "p1@school.example.com")
    sync(client, teacher, tick(school.s1, school.class_a, "in", at=datetime.now(timezone.utc) - timedelta(minutes=1)))
    children = {c["full_name"]: c for c in client.get("/api/parent/children", headers=parent).json()}
    assert children["Kofi Test"]["today"]["first_in"] is not None
    assert children["Kofi Test"]["today"]["last_out"] is None
    assert children["Yaw Test"]["today"] == {"first_in": None, "last_out": None}
