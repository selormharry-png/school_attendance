"""Data retention: students who leave, keeping periods, automatic deletion, the full record."""

import re
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import audit, fees, reports, retention, services
from app.main import app
from app.models import (
    Assessment,
    AttendanceRecord,
    AuditEvent,
    Payment,
    ReportCard,
    ReportType,
    Student,
    TermBill,
    User,
)
from tests.conftest import login
from tests.test_web import page_csrf, web_login


def pdf_pages(body: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page[^s]", body))


def count(db, model, student_id):
    return db.scalar(select(func.count()).select_from(model).where(model.student_id == student_id))


@pytest.fixture
def history(db, school):
    """Kofi Test (Basic 4A) with a term of attendance, a result, a report card, a bill and a payment."""
    today = reports.today()
    start = today - timedelta(days=today.weekday(), weeks=4)
    term = reports.save_term(db, academic_year="2026 - 2027", name="Term 1", starts_on=start,
                             ends_on=start + timedelta(weeks=12))
    maths = reports.create_subject(db, name="Mathematics", detail="", kind=ReportType.GRADED, position=0)
    reports.save_class_settings(db, school.class_a, report_type=ReportType.GRADED, class_teacher_id=None,
                                subject_ids=[maths.id])
    reports.save_subject_sheet(db, school.admin, school.class_a, term, maths,
                               {school.s1.id: {"class_score": "20", "exam_score": "55"},
                                school.s2.id: {"class_score": "22", "exam_score": "50"}})
    reports.save_remarks(db, school.admin, school.class_a, term, {school.s1.id: {"teacher_remark": "Good"}})
    fees.add_fee_item(db, term, school.class_a, name="Tuition", amount="1000", position=0)
    fees.bill_class(db, school.class_a, term)
    fees.record_payment(db, school.admin, school.s1, term, amount="400", method="cash", paid_on=today,
                        reference="", payer="")
    tz = services.school_tz()
    db.add(AttendanceRecord(client_id=str(uuid4()), student_id=school.s1.id, class_id=school.class_a.id,
                            kind="in", occurred_at=datetime.combine(start, time(7, 30), tzinfo=tz)))
    db.commit()
    return SimpleNamespace(term=term)


# ------------------------------------------------------------ leaving


def test_a_student_who_leaves_is_in_no_class_but_keeps_their_records(client, db, school, history):
    retention.mark_left(db, school.s1, left_on=reports.today(), reason="Graduated")
    db.commit()
    assert school.s1.class_id is None and school.s1.last_class == "Basic 4A"
    assert count(db, AttendanceRecord, school.s1.id) == 1 and count(db, Payment, school.s1.id) == 1
    teacher = login(client, "t1@school.example.com")
    roster = client.get("/api/teacher/classes", headers=teacher).json()
    assert "Kofi Test" not in str(roster)
    # The unpaid balance is still on the list of who owes.
    owing = fees.arrears(db, history.term)
    assert any(st.student.id == school.s1.id for g in owing for st in g["rows"])
    with pytest.raises(services.ServiceError, match="already"):
        retention.mark_left(db, school.s1, left_on=reports.today(), reason="Graduated")


def test_readmitting_brings_everything_back(db, school, history):
    retention.mark_left(db, school.s1, left_on=reports.today(), reason="Withdrawn")
    retention.readmit(db, school.s1, school.class_b.id)
    db.commit()
    assert school.s1.left_on is None and school.s1.class_id == school.class_b.id
    assert retention.plan(db, school.s1) is None


def test_leaving_needs_a_date_and_a_reason(db, school):
    with pytest.raises(services.ServiceError, match="date"):
        retention.mark_left(db, school.s1, left_on=None, reason="Graduated")
    with pytest.raises(services.ServiceError, match="why"):
        retention.mark_left(db, school.s1, left_on=reports.today(), reason="Bored")
    with pytest.raises(services.ServiceError, match="two months"):
        retention.mark_left(db, school.s1, left_on=reports.today() + timedelta(days=90), reason="Graduated")


# ------------------------------------------------------------ deleting


def test_each_kind_is_deleted_when_its_period_is_over(db, school, history):
    left = date(2025, 7, 30)
    retention.mark_left(db, school.s1, left_on=left, reason="Graduated")
    db.commit()

    retention.purge(db, today=date(2026, 7, 30))  # one year on: nothing due yet
    db.commit()
    assert count(db, AttendanceRecord, school.s1.id) == 1

    result = retention.purge(db, today=date(2027, 7, 30))  # two years: attendance and results go
    db.commit()
    assert (result.attendance, result.results, result.fees, result.students) == (1, 1, 0, 0)
    assert count(db, AttendanceRecord, school.s1.id) == 0
    assert count(db, Assessment, school.s1.id) == 0 and count(db, ReportCard, school.s1.id) == 0
    assert count(db, Payment, school.s1.id) == 1 and count(db, TermBill, school.s1.id) == 1

    kofi, parent = school.s1.id, school.p1.id
    result = retention.purge(db, today=date(2031, 7, 30))  # six years: fees and the student go
    db.commit()
    assert result.students == 1 and result.fees == 1
    assert db.get(Student, kofi) is None
    # Parent One still has Yaw Test, so the login stays.
    assert db.get(User, parent) is not None
    again = retention.purge(db, today=date(2031, 7, 31))
    assert again.summary() == "nothing was due"


def test_the_last_child_takes_the_parent_login_with_them(db, school):
    abena, parent = school.s2.id, school.p2.id
    retention.mark_left(db, school.s2, left_on=date(2020, 1, 10), reason="Transferred to another school")
    db.commit()
    retention.purge(db)
    db.commit()
    assert db.get(Student, abena) is None and db.get(User, parent) is None


def test_the_name_leaves_the_activity_log_but_the_entries_stay(db, school):
    audit.act_as(db, school.admin, "203.0.113.5")
    school.s2.full_name = "Abena Renamed"
    db.commit()
    audit.act_as(db, None)
    audit.act_as(db, school.p2, "198.51.100.7")
    school.p2.password_hash = "changed"  # the parent changes their password, which is logged with their name
    db.commit()
    audit.act_as(db, None)
    abena = school.s2.id
    retention.mark_left(db, school.s2, left_on=date(2020, 1, 10), reason="Withdrawn")
    db.commit()
    retention.purge(db)
    db.commit()
    texts = [e.summary + e.details + e.actor for e in db.scalars(select(AuditEvent))]
    assert not any("Abena" in t or "A-2" in t for t in texts)  # the old and the new name are both gone
    assert not any("Parent Two" in t or "p2@school" in t for t in texts)
    assert any(f"a former student (#{abena})" in t for t in texts)
    assert any("a former parent" in t for t in texts)
    assert any(e.kind == "retention" and "deleted completely" in e.summary for e in db.scalars(select(AuditEvent)))


def test_old_activity_log_entries_go_after_their_period(db, school):
    db.add(AuditEvent(actor="x", ip="", action="added", kind="class", summary="old", details="",
                      at=datetime(2015, 1, 1, tzinfo=services.school_tz())))
    db.add(AuditEvent(actor="x", ip="", action="added", kind="class", summary="new", details=""))
    db.commit()
    result = retention.purge(db)
    db.commit()
    assert result.audit_events == 1
    assert [e.summary for e in db.scalars(select(AuditEvent)) if e.kind == "class"] == ["new"]


def test_a_dry_run_changes_nothing(db, school, history):
    retention.mark_left(db, school.s1, left_on=date(2020, 1, 10), reason="Graduated")
    db.commit()
    result = retention.purge(db, dry_run=True)
    db.rollback()
    assert result.students == 1 and "Kofi Test" in result.names
    assert db.get(Student, school.s1.id) is not None and count(db, Payment, school.s1.id) == 1


def test_the_daily_run_does_the_work_once_a_day(db, school):
    from app.database import SessionLocal
    abena = school.s2.id
    retention.mark_left(db, school.s2, left_on=date(2020, 1, 10), reason="Withdrawn")
    db.commit()
    retention.run_daily(SessionLocal)
    db.expire_all()
    assert db.get(Student, abena) is None
    assert reports.profile(db).last_purge_on == reports.today()


def test_keeping_periods_are_checked(db):
    with pytest.raises(services.ServiceError, match="whole number"):
        retention.save_settings(db, attendance="two", results="2", fees="6", audit_years="6")
    with pytest.raises(services.ServiceError, match="Activity log"):
        retention.save_settings(db, attendance="2", results="2", fees="6", audit_years="0")
    retention.save_settings(db, attendance="1", results="3", fees="7", audit_years="7")
    p = reports.profile(db)
    assert (p.keep_attendance_years, p.keep_results_years, p.keep_fees_years, p.keep_audit_years) == (1, 3, 7, 7)


def test_leap_days_do_not_break_the_dates():
    assert retention.add_years(date(2028, 2, 29), 2) == date(2030, 2, 28)


# ------------------------------------------------------------ portal


def test_the_office_marks_a_student_as_left_and_back_in_the_portal(client, db, school, history):
    web_login(client, "admin@school.example.com")
    token = page_csrf(client, "/portal/admin/students")
    assert client.get(f"/portal/admin/students/{school.s1.id}/leave").status_code == 200
    r = client.post(f"/portal/admin/students/{school.s1.id}/leave", data={
        "csrf": token, "left_on": reports.today().isoformat(), "reason": "Graduated"})
    assert r.headers["location"] == "/portal/admin/retention?ok=student_left"
    students = client.get("/portal/admin/students").text.split("<h2>Register a student")[0]
    assert "Kofi Test" not in students and "1 former student" in students
    page = client.get("/portal/admin/retention").text
    assert "Kofi Test" in page and "Graduated" in page and "was in Basic 4A" in page
    r = client.post(f"/portal/admin/students/{school.s1.id}/readmit",
                    data={"csrf": token, "class_id": school.class_a.id})
    assert r.headers["location"] == "/portal/admin/students?ok=student_readmitted"
    r = client.post("/portal/admin/retention", data={"csrf": token, "attendance": "1", "results": "1",
                                                      "fees": "5", "audit_years": "5"})
    assert r.headers["location"].endswith("ok=retention_saved")


def test_the_full_record_for_the_office_and_the_parent(client, db, school, history):
    web_login(client, "admin@school.example.com")
    r = client.get(f"/portal/admin/students/{school.s1.id}/record.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert r.headers["content-disposition"] == 'attachment; filename="student-record-kofi-test-a-1.pdf"'
    assert pdf_pages(r.content) == 3  # the record, the (unpublished) report card, the fee statement

    parent = TestClient(app, follow_redirects=False)
    web_login(parent, "p1@school.example.com")
    mine = parent.get(f"/portal/children/{school.s1.id}/record.pdf")
    assert pdf_pages(mine.content) == 2  # parents get only published report cards
    reports.publish_class(db, school.class_a, history.term)
    db.commit()
    assert pdf_pages(parent.get(f"/portal/children/{school.s1.id}/record.pdf").content) == 3
    other = TestClient(app, follow_redirects=False)
    web_login(other, "p2@school.example.com")
    assert other.get(f"/portal/children/{school.s1.id}/record.pdf").status_code == 404


def test_the_parent_is_told_when_records_will_be_deleted(client, db, school, history):
    retention.mark_left(db, school.s1, left_on=date(2025, 7, 30), reason="Graduated")
    db.commit()
    web_login(client, "p1@school.example.com")
    page = client.get(f"/portal/children/{school.s1.id}").text
    assert "left the school on Wed 30 Jul 2025 (graduated)" in page
    assert "keeps these records until Wed 30 Jul 2031" in page
    assert "Left the school on" in client.get("/portal").text


def test_removing_one_name_leaves_similar_ones_alone(db, school):
    services.register_student(db, full_name="Abena Test Junior", admission_no="A-21", parent_name="P",
                              parent_email="p21@school.example.com", class_id=school.class_a.id)
    db.add(AuditEvent(actor="x", ip="", action="added", kind="student", summary="Student added: Abena Test Junior (A-21)",
                      details=""))
    db.commit()
    retention.mark_left(db, school.s2, left_on=date(2020, 1, 10), reason="Withdrawn")  # Abena Test, A-2
    db.add(AuditEvent(actor="x", ip="", action="changed", kind="student", summary="Student changed: Abena Test (A-2)",
                      details=""))
    db.commit()
    retention.purge(db)
    db.commit()
    summaries = [e.summary for e in db.scalars(select(AuditEvent))]
    assert "Student added: Abena Test Junior (A-21)" in summaries
    assert not any(s.startswith("Student changed: Abena Test (A-2)") for s in summaries)


def test_the_purge_command_can_show_what_it_would_delete(db, school, capsys):
    from app import cli
    abena = school.s2.id
    retention.mark_left(db, school.s2, left_on=date(2020, 1, 10), reason="Withdrawn")
    db.commit()
    cli.purge(SimpleNamespace(dry_run=True))
    out = capsys.readouterr().out
    assert "Would delete: 1 former student(s) deleted completely" in out and "Abena Test" in out
    db.expire_all()
    assert db.get(Student, abena) is not None
    cli.purge(SimpleNamespace(dry_run=False))
    db.expire_all()
    assert db.get(Student, abena) is None
