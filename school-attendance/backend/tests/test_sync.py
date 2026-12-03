from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import func, select

from app import services
from app.models import AttendanceRecord
from app.schemas import SyncRecordIn
from tests.conftest import iso, login, tick


def count(db):
    return db.scalar(select(func.count()).select_from(AttendanceRecord))


def sync(client, headers, *records):
    return client.post("/api/attendance/sync", headers=headers, json={"records": list(records)})


def statuses(response):
    return [item["status"] for item in response.json()["results"]]


def test_ticks_are_stored_with_the_device_time_and_the_teacher(client, school, db):
    teacher = login(client, "t1@school.example.com")
    earlier = datetime.now(timezone.utc) - timedelta(hours=3)  # ticked offline, synced later
    r = sync(client, teacher, tick(school.s1, school.class_a, "in", at=earlier))
    assert r.status_code == 200
    assert statuses(r) == ["created"]
    record = db.scalar(select(AttendanceRecord))
    assert abs((record.occurred_at - earlier).total_seconds()) < 1
    assert record.received_at > record.occurred_at + timedelta(hours=2)
    assert record.recorded_by == school.t1.id
    assert record.source == "tick"


def test_sending_the_same_batch_twice_creates_no_duplicates(client, school, db):
    teacher = login(client, "t1@school.example.com")
    batch = [tick(school.s1, school.class_a, "in"), tick(school.s2, school.class_a, "in")]
    assert statuses(sync(client, teacher, *batch)) == ["created", "created"]
    # The phone never saw the response, so it retries the same records.
    assert statuses(sync(client, teacher, *batch)) == ["duplicate", "duplicate"]
    assert count(db) == 2


def test_same_client_id_twice_in_one_batch(client, school, db):
    teacher = login(client, "t1@school.example.com")
    one = tick(school.s1, school.class_a)
    assert statuses(sync(client, teacher, one, one)) == ["created", "duplicate"]
    assert count(db) == 1


def test_a_duplicate_that_slips_past_the_lookup_is_caught_by_the_database(school, db):
    """Two requests with the same record arriving together: the unique constraint decides."""
    cid = uuid4()
    db.add(AttendanceRecord(
        client_id=str(cid), student_id=school.s1.id, class_id=school.class_a.id, kind="in",
        occurred_at=datetime.now(timezone.utc), source="tick", recorded_by=school.t1.id,
    ))
    db.commit()

    class BlindSession:
        """Behaves like the real session but pretends no record exists yet."""

        def __init__(self, real):
            self._real = real

        def scalars(self, stmt, *args, **kwargs):
            if str(stmt).lstrip().startswith("SELECT attendance_records.client_id"):
                return iter(())
            return self._real.scalars(stmt, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._real, name)

    rec = SyncRecordIn(
        client_id=cid, student_id=school.s1.id, class_id=school.class_a.id,
        kind="in", occurred_at=datetime.now(timezone.utc),
    )
    results = services.ingest_records(BlindSession(db), school.t1, [rec])
    assert [r.status for r in results] == ["duplicate"]
    assert count(db) == 1
    # The session is still healthy afterwards.
    ok = SyncRecordIn(
        client_id=uuid4(), student_id=school.s2.id, class_id=school.class_a.id,
        kind="in", occurred_at=datetime.now(timezone.utc),
    )
    assert [r.status for r in services.ingest_records(db, school.t1, [ok])] == ["created"]


def test_a_teacher_cannot_record_for_a_class_they_do_not_take(client, school, db):
    teacher = login(client, "t1@school.example.com")
    r = sync(client, teacher, tick(school.s3, school.class_b))
    assert statuses(r) == ["rejected"]
    assert "not assigned" in r.json()["results"][0]["reason"]
    assert count(db) == 0


def test_the_student_must_belong_to_the_class_claimed(client, school, db):
    teacher = login(client, "t1@school.example.com")
    r = sync(client, teacher, tick(school.s3, school.class_a))  # s3 is in class B
    assert statuses(r) == ["rejected"]
    assert count(db) == 0
    # An unknown student is rejected the same way.
    ghost = tick(school.s1, school.class_a)
    ghost["student_id"] = 99999
    assert statuses(sync(client, teacher, ghost)) == ["rejected"]


def test_clock_checks(client, school, db):
    teacher = login(client, "t1@school.example.com")
    now = datetime.now(timezone.utc)
    r = sync(
        client, teacher,
        tick(school.s1, school.class_a, at=now + timedelta(minutes=2)),   # small drift: fine
        tick(school.s1, school.class_a, at=now + timedelta(minutes=30)),  # phone clock wrong
        tick(school.s2, school.class_a, at=now - timedelta(days=13)),     # long offline: fine
        tick(school.s2, school.class_a, at=now - timedelta(days=15)),     # too old
    )
    assert statuses(r) == ["created", "rejected", "created", "rejected"]
    assert "future" in r.json()["results"][1]["reason"].lower()
    assert count(db) == 2


def test_one_bad_record_does_not_block_the_rest_of_the_batch(client, school, db):
    teacher = login(client, "t1@school.example.com")
    r = sync(
        client, teacher,
        tick(school.s1, school.class_a),
        tick(school.s3, school.class_b),  # not this teacher's class
        tick(school.s2, school.class_a, "out"),
    )
    assert statuses(r) == ["created", "rejected", "created"]
    assert [item["client_id"] for item in r.json()["results"]][1] != ""
    assert count(db) == 2


def test_results_come_back_in_request_order_with_the_client_ids(client, school):
    teacher = login(client, "t1@school.example.com")
    records = [tick(school.s1, school.class_a), tick(school.s2, school.class_a)]
    r = sync(client, teacher, *records)
    assert [i["client_id"] for i in r.json()["results"]] == [rec["client_id"] for rec in records]


def test_malformed_requests_are_refused(client, school):
    teacher = login(client, "t1@school.example.com")
    naive = tick(school.s1, school.class_a)
    naive["occurred_at"] = "2026-10-14T08:00:00"  # no timezone
    assert sync(client, teacher, naive).status_code == 422
    bad_kind = tick(school.s1, school.class_a)
    bad_kind["kind"] = "lunch"
    assert sync(client, teacher, bad_kind).status_code == 422
    bad_id = tick(school.s1, school.class_a)
    bad_id["client_id"] = "not-a-uuid"
    assert sync(client, teacher, bad_id).status_code == 422
    too_many = [tick(school.s1, school.class_a) for _ in range(501)]
    assert sync(client, teacher, *too_many).status_code == 422
    assert sync(client, teacher).status_code == 200  # an empty batch is harmless


def test_admin_can_sync_for_any_class_but_parents_cannot_sync(client, school, db):
    admin = login(client, "admin@school.example.com")
    parent = login(client, "p1@school.example.com")
    assert statuses(sync(client, admin, tick(school.s3, school.class_b))) == ["created"]
    assert sync(client, parent, tick(school.s1, school.class_a)).status_code == 403


def test_class_attendance_lists_todays_ticks_for_the_teacher(client, school):
    teacher = login(client, "t1@school.example.com")
    other = login(client, "t2@school.example.com")
    sync(client, teacher, tick(school.s1, school.class_a, "in"))
    r = client.get(f"/api/teacher/classes/{school.class_a.id}/attendance", headers=teacher)
    assert [(x["student_id"], x["kind"]) for x in r.json()] == [(school.s1.id, "in")]
    # Another teacher cannot read this class.
    assert client.get(f"/api/teacher/classes/{school.class_a.id}/attendance", headers=other).status_code == 403


def test_roster_contains_only_the_teachers_classes(client, school):
    teacher = login(client, "t1@school.example.com")
    classes = client.get("/api/teacher/classes", headers=teacher).json()
    assert [c["name"] for c in classes] == ["Basic 4A"]
    assert [s["full_name"] for s in classes[0]["students"]] == ["Abena Test", "Kofi Test"]
    assert set(classes[0]["students"][0]) == {"id", "full_name", "admission_no"}  # no parent details
