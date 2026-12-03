from datetime import datetime, timedelta, timezone

import jwt
from sqlalchemy import select

from app.config import get_settings
from app.models import LoginFailure, User, utcnow
from tests.conftest import PASSWORD, login


def test_login_returns_token_and_role(client, school):
    r = client.post("/api/auth/login", json={"email": "t1@school.example.com", "password": PASSWORD})
    assert r.status_code == 200
    body = r.json()
    assert body["role"] == "teacher"
    assert body["must_change_password"] is False
    assert body["access_token"]


def test_login_email_is_case_insensitive(client, school):
    r = client.post("/api/auth/login", json={"email": "T1@School.Example.com", "password": PASSWORD})
    assert r.status_code == 200


def test_wrong_password_and_unknown_email_look_identical(client, school):
    wrong = client.post("/api/auth/login", json={"email": "t1@school.example.com", "password": "nope-nope"})
    unknown = client.post("/api/auth/login", json={"email": "nobody@school.example.com", "password": "nope-nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_account_locks_after_repeated_failures(client, school, db):
    limit = get_settings().login_max_failures
    for _ in range(limit):
        client.post("/api/auth/login", json={"email": "t1@school.example.com", "password": "wrong-pass"})
    # Even the right password is refused while locked.
    r = client.post("/api/auth/login", json={"email": "t1@school.example.com", "password": PASSWORD})
    assert r.status_code == 401
    user = db.scalar(select(User).where(User.email == "t1@school.example.com"))
    user.locked_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    assert client.post(
        "/api/auth/login", json={"email": "t1@school.example.com", "password": PASSWORD}
    ).status_code == 200


def test_requests_without_valid_token_are_refused(client, school):
    assert client.get("/api/teacher/classes").status_code == 401
    assert client.get("/api/teacher/classes", headers={"Authorization": "Bearer junk"}).status_code == 401
    expired = jwt.encode(
        {"sub": str(school.t1.id), "role": "teacher", "tv": 0,
         "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
        get_settings().secret_key, algorithm="HS256",
    )
    r = client.get("/api/teacher/classes", headers={"Authorization": f"Bearer {expired}"})
    assert r.status_code == 401


def test_token_signed_with_another_key_is_refused(client, school):
    forged = jwt.encode(
        {"sub": str(school.admin.id), "role": "admin", "tv": 0,
         "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        "some-other-secret-key-that-is-long-enough-1234567890", algorithm="HS256",
    )
    assert client.get("/api/admin/classes", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_deactivated_account_token_stops_working(client, school, db):
    headers = login(client, "t1@school.example.com")
    assert client.get("/api/teacher/classes", headers=headers).status_code == 200
    user = db.get(User, school.t1.id)
    user.is_active = False
    db.commit()
    assert client.get("/api/teacher/classes", headers=headers).status_code == 401


def test_temporary_password_forces_a_change_before_anything_else(client, school):
    admin = login(client, "admin@school.example.com")
    created = client.post(
        "/api/admin/teachers", headers=admin,
        json={"full_name": "New Teacher", "email": "new@school.example.com", "class_ids": [school.class_a.id]},
    ).json()
    temp = created["temporary_password"]
    r = client.post("/api/auth/login", json={"email": "new@school.example.com", "password": temp})
    assert r.json()["must_change_password"] is True
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    blocked = client.get("/api/teacher/classes", headers=headers)
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "password_change_required"
    assert client.get("/api/auth/me", headers=headers).status_code == 200

    changed = client.post(
        "/api/auth/change-password", headers=headers,
        json={"current_password": temp, "new_password": "A-better-pass-9"},
    )
    assert changed.status_code == 200
    assert changed.json()["must_change_password"] is False
    # The old token died with the password change; the new one works.
    assert client.get("/api/auth/me", headers=headers).status_code == 401
    new_headers = {"Authorization": f"Bearer {changed.json()['access_token']}"}
    assert client.get("/api/teacher/classes", headers=new_headers).status_code == 200


def test_change_password_rules(client, school):
    headers = login(client, "p2@school.example.com")

    def attempt(current, new):
        return client.post(
            "/api/auth/change-password", headers=headers,
            json={"current_password": current, "new_password": new},
        )

    assert attempt("wrong-current", "A-better-pass-9").status_code == 400
    assert attempt(PASSWORD, "short1").status_code == 422
    assert attempt(PASSWORD, "12345678").status_code == 422
    assert attempt(PASSWORD, PASSWORD).status_code == 422
    assert attempt(PASSWORD, "x" * 80).status_code == 422  # beyond bcrypt's 72-byte limit
    assert attempt(PASSWORD, "A-better-pass-9").status_code == 200


def test_roles_are_enforced(client, school):
    parent = login(client, "p1@school.example.com")
    teacher = login(client, "t1@school.example.com")
    admin = login(client, "admin@school.example.com")
    assert client.get("/api/admin/students", headers=parent).status_code == 403
    assert client.get("/api/admin/students", headers=teacher).status_code == 403
    assert client.get("/api/teacher/classes", headers=parent).status_code == 403
    assert client.get("/api/parent/children", headers=teacher).status_code == 403
    assert client.get("/api/admin/students", headers=admin).status_code == 200


def test_one_address_trying_many_accounts_is_slowed_down(client, school, db, monkeypatch):
    """Each account locks after 5 wrong passwords; this stops one address going through
    many accounts. A correct password from elsewhere still works."""
    monkeypatch.setattr(get_settings(), "login_ip_max_failures", 3)
    for email in ("a@x.com", "b@x.com", "p1@school.example.com"):
        r = client.post("/api/auth/login", json={"email": email, "password": "wrong-pass-1"})
        assert r.status_code == 401
    r = client.post("/api/auth/login", json={"email": "p2@school.example.com", "password": PASSWORD})
    assert r.status_code == 429 and "wait 15 minutes" in r.json()["detail"]
    page = client.get("/portal/login")
    csrf = page.text.split('name="csrf" value="')[1].split('"')[0]
    r = client.post("/portal/login", data={"email": "p2@school.example.com", "password": PASSWORD, "csrf": csrf})
    assert r.status_code == 429 and "Too many wrong passwords" in r.text
    # Old failures stop counting after the window.
    for f in db.scalars(select(LoginFailure)):
        f.at = utcnow() - timedelta(minutes=16)
    db.commit()
    assert client.post("/api/auth/login", json={"email": "p2@school.example.com", "password": PASSWORD}).status_code == 200
