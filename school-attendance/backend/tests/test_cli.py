from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app import cli, reports
from app.models import Role, Student, User
from tests.conftest import login


def args(**kw):
    return SimpleNamespace(**{"generate": False, "force": False, **kw})


def test_create_admin_reads_the_password_from_the_environment(client, db, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "Head-teacher-pass1")
    cli.create_admin(args(email="Head@School.Example.com", name="Head Teacher"))
    assert login(client, "head@school.example.com", "Head-teacher-pass1")
    user = db.scalar(select(User).where(User.email == "head@school.example.com"))
    assert user.role == Role.ADMIN and user.must_change_password is False


def test_create_admin_generated_password_must_be_changed(client, db, capsys):
    cli.create_admin(args(email="head@school.example.com", name="Head", generate=True))
    printed = capsys.readouterr().out
    temp = printed.split(": ")[-1].strip()
    r = client.post("/api/auth/login", json={"email": "head@school.example.com", "password": temp})
    assert r.json()["must_change_password"] is True


def test_create_admin_refuses_weak_passwords_and_duplicates(db, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "12345678")
    with pytest.raises(SystemExit):
        cli.create_admin(args(email="a@school.example.com", name="A"))
    monkeypatch.setenv("ADMIN_PASSWORD", "A-decent-pass-1")
    cli.create_admin(args(email="a@school.example.com", name="A"))
    with pytest.raises(SystemExit):
        cli.create_admin(args(email="a@school.example.com", name="A"))


def test_no_password_source_in_a_non_interactive_shell_is_an_error(db, monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    with pytest.raises(SystemExit):
        cli.create_admin(args(email="a@school.example.com", name="A"))


def test_reset_password_signs_out_existing_sessions(client, school, monkeypatch):
    headers = login(client, "admin@school.example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "Brand-new-pass-7")
    cli.reset_password(args(email="admin@school.example.com"))
    assert client.get("/api/admin/classes", headers=headers).status_code == 401
    assert login(client, "admin@school.example.com", "Brand-new-pass-7")
    with pytest.raises(SystemExit):
        cli.reset_password(args(email="nobody@school.example.com"))


def test_seed_demo_creates_working_accounts_and_refuses_to_repeat(client, db, capsys):
    cli.seed_demo(args())
    out = capsys.readouterr().out
    teacher_pw = [line for line in out.splitlines() if "teacher@example.com" in line][0].split()[-1]
    headers = login(client, "teacher@example.com", teacher_pw)
    classes = client.get("/api/teacher/classes", headers=headers).json()
    assert [c["name"] for c in classes] == ["Basic 4A", "Basic 5B", "KG 2"]
    assert db.scalar(select(func.count()).select_from(Student)) == 7
    # Every demo report card is filled in, so it can be published straight away.
    term = reports.current_term(db)
    teacher = db.scalar(select(User).where(User.email == "teacher@example.com"))
    for cls in teacher.classes:
        assert all(r["done"] == r["total"] > 0 for r in reports.class_progress(db, cls, term)), cls.name
    # Everyone is billed for the term, and some have paid.
    from app import fees
    statements = [fees.statement(db, s, term) for s in db.scalars(select(Student))]
    assert all(st.billed and st.charges > 0 for st in statements)
    assert any(st.paid for st in statements) and any(st.balance > 0 for st in statements)
    # Staff on a device, with scans on past school days.
    from app import staff
    rows, _, _ = staff.summary(db, term.starts_on, reports.today())
    assert len(rows) == 3 and any(r.present for r in rows)
    with pytest.raises(SystemExit):
        cli.seed_demo(args())
