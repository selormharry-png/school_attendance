"""The audit log: changes by signed-in people are written down, with who and what."""

from datetime import timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import audit, cli, reports
from app.main import app
from app.models import AuditEvent, Payment
from tests.conftest import PASSWORD, login, tick
from tests.test_web import page_csrf, web_login


def events(db, kind=None):
    db.expire_all()
    stmt = select(AuditEvent).order_by(AuditEvent.id)
    if kind:
        stmt = stmt.where(AuditEvent.kind == kind)
    return list(db.scalars(stmt))


def test_changes_without_anyone_signed_in_are_not_logged(db, school):
    # The fixture itself created classes, accounts and students with nobody acting.
    assert events(db) == []


def test_portal_changes_are_logged_with_who_and_from_where(client, db, school):
    web_login(client, "admin@school.example.com")
    token = page_csrf(client, "/portal/admin/classes")
    client.post("/portal/admin/classes", data={"csrf": token, "name": "Basic 6C"})
    [e] = events(db, "class")
    assert e.action == "added" and e.summary == "Class added: Basic 6C"
    assert e.actor == "Head Admin <admin@school.example.com>" and e.actor_id == school.admin.id
    assert e.ip == "testclient"

    client.post(f"/portal/admin/students/{school.s2.id}/delete", data={"csrf": token})
    removed = [e for e in events(db) if e.action == "removed"]
    assert any(e.summary == "Student removed: Abena Test (A-2)" for e in removed)
    assert any(e.kind == "parent" for e in removed)  # her parent had no other child


def test_a_teachers_score_change_shows_old_and_new(client, db, school):
    term = reports.save_term(db, academic_year="2026 - 2027", name="Term 1",
                             starts_on=reports.today() - timedelta(days=7), ends_on=reports.today() + timedelta(days=60))
    maths = reports.create_subject(db, name="Mathematics", detail="", kind="graded", position=0)
    reports.save_class_settings(db, school.class_a, report_type="graded", class_teacher_id=None, subject_ids=[maths.id])
    db.commit()
    web_login(client, "t1@school.example.com")
    url = f"/portal/reports/{term.id}/{school.class_a.id}/subjects/{maths.id}"
    token = page_csrf(client, url)
    client.post(url, data={"csrf": token, f"class_score-{school.s1.id}": "20", f"exam_score-{school.s1.id}": "50"})
    client.post(url, data={"csrf": token, f"class_score-{school.s1.id}": "25", f"exam_score-{school.s1.id}": "50"})
    added, changed = events(db, "result")
    assert added.action == "added" and "Mathematics for Kofi Test (A-1)" in added.summary
    assert changed.action == "changed" and changed.details == "class score: 20.0 -> 25.0"
    assert changed.actor.startswith("Teacher One")


def test_payments_and_voids_are_logged_with_amounts(client, db, school):
    term = reports.save_term(db, academic_year="2026 - 2027", name="Term 1",
                             starts_on=reports.today() - timedelta(days=7), ends_on=reports.today() + timedelta(days=60))
    db.commit()
    web_login(client, "admin@school.example.com")
    token = page_csrf(client, "/portal/admin/fees")
    client.post(f"/portal/admin/fees/students/{school.s1.id}/{term.id}/payments", data={
        "csrf": token, "amount": "250", "method": "cash", "paid_on": reports.today().isoformat()})
    payment = db.scalar(select(Payment))
    client.post(f"/portal/admin/fees/payments/{payment.id}/void", data={"csrf": token, "reason": "Wrong child"})
    added, voided = events(db, "payment")
    assert added.summary == "Payment added: 250.00 for Kofi Test (A-1)"
    assert voided.action == "changed" and f"receipt {payment.id:06d}" in voided.summary
    assert "void reason: empty -> Wrong child" in voided.details


def test_passwords_are_never_written_down(client, db, school):
    web_login(client, "p1@school.example.com")
    token = page_csrf(client, "/portal/change-password")
    client.post("/portal/change-password", data={"csrf": token, "current_password": PASSWORD,
                                                 "new_password": "A-new-pass-word-9", "confirm_password": "A-new-pass-word-9"})
    [e] = events(db, "parent")
    assert e.details == "password changed" and "$2b$" not in e.details and "A-new-pass" not in e.details


def test_api_changes_are_logged_too(client, db, school):
    headers = login(client, "admin@school.example.com")
    client.post("/api/admin/classes", headers=headers, json={"name": "Basic 1A"})
    assert [e.summary for e in events(db, "class")] == ["Class added: Basic 1A"]
    # Teachers' attendance ticks from the phone are not office decisions: not logged.
    teacher = login(client, "t1@school.example.com")
    client.post("/api/attendance/sync", headers=teacher, json={"records": [tick(school.s1, school.class_a)]})
    assert events(db, "attendance") == []


def test_command_line_changes_say_so(db, school, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "Command-line-pass-1")
    cli.create_admin(SimpleNamespace(email="head@school.example.com", name="Head", generate=False))
    [e] = events(db, "admin")
    assert e.actor == "command line (server)" and e.actor_id is None


def test_the_office_reads_and_searches_the_activity_page(client, db, school):
    audit.act_as(db, school.admin, "203.0.113.9")
    school.s1.full_name = "Kofi Renamed"
    db.commit()
    audit.act_as(db, None)
    web_login(client, "admin@school.example.com")
    page = client.get("/portal/admin/activity").text
    assert "Student changed: Kofi Renamed (A-1)" in page and "full name: Kofi Test -&gt; Kofi Renamed" in page
    assert "203.0.113.9" in page
    assert "Kofi Renamed" in client.get("/portal/admin/activity?q=A-1").text
    assert "Nothing matches" in client.get("/portal/admin/activity?q=zzzz").text
    assert "Kofi Renamed" in client.get("/portal/admin/activity?kind=student").text
    teacher = TestClient(app, follow_redirects=False)
    web_login(teacher, "t1@school.example.com")
    assert teacher.get("/portal/admin/activity").headers["location"] == "/portal"
