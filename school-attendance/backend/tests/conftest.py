"""Test setup.

Tests drop and recreate every table, so they NEVER use DATABASE_URL. They use
TEST_DATABASE_URL if set (for example a throwaway PostgreSQL), otherwise a
temporary SQLite file.
"""

import os
import tempfile
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import bcrypt

# Cheap password hashing keeps the suite fast. Must happen before the app is imported.
_gensalt = bcrypt.gensalt
bcrypt.gensalt = lambda rounds=12, prefix=b"2b": _gensalt(rounds=4, prefix=prefix)

os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or (
    f"sqlite:///{tempfile.mkdtemp()}/test.db"
)
os.environ["SECRET_KEY"] = "test-secret-key-" + "x" * 40
os.environ["COOKIE_SECURE"] = "false"
os.environ["SCHOOL_TIMEZONE"] = "Africa/Accra"
os.environ["SMTP_HOST"] = ""
os.environ["RETENTION_AUTO"] = "false"  # tests run retention.purge themselves

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import services  # noqa: E402
from app.database import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base, Role, User  # noqa: E402
from app.security import hash_password  # noqa: E402

PASSWORD = "Sch00l-pass"


@pytest.fixture(autouse=True)
def fresh_database():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture
def client():
    return TestClient(app, follow_redirects=False)


def activate(user: User) -> None:
    """Give a test account a known password and skip the forced password change."""
    user.password_hash = hash_password(PASSWORD)
    user.must_change_password = False


@pytest.fixture
def school(db):
    """Two classes, two teachers, three students and two parents (p1 has two children)."""
    class_a = services.create_class(db, "Basic 4A")
    class_b = services.create_class(db, "Basic 5B")
    admin = User(
        email="admin@school.example.com", full_name="Head Admin", role=Role.ADMIN,
        password_hash=hash_password(PASSWORD), must_change_password=False,
    )
    db.add(admin)
    t1, _ = services.create_user(db, email="t1@school.example.com", full_name="Teacher One", role=Role.TEACHER)
    t2, _ = services.create_user(db, email="t2@school.example.com", full_name="Teacher Two", role=Role.TEACHER)
    services.set_teacher_classes(db, t1, [class_a.id])
    services.set_teacher_classes(db, t2, [class_b.id])
    s1, p1, _ = services.register_student(
        db, full_name="Kofi Test", admission_no="A-1", parent_name="Parent One",
        parent_email="p1@school.example.com", class_id=class_a.id,
    )
    s2, p2, _ = services.register_student(
        db, full_name="Abena Test", admission_no="A-2", parent_name="Parent Two",
        parent_email="p2@school.example.com", class_id=class_a.id,
    )
    s3, _, _ = services.register_student(
        db, full_name="Yaw Test", admission_no="B-1", parent_name="Parent One",
        parent_email="P1@school.example.com", class_id=class_b.id,  # same parent, different case
    )
    for user in (t1, t2, p1, p2):
        activate(user)
    db.commit()
    return SimpleNamespace(
        class_a=class_a, class_b=class_b, admin=admin, t1=t1, t2=t2, p1=p1, p2=p2,
        s1=s1, s2=s2, s3=s3, password=PASSWORD,
    )


def login(client: TestClient, email: str, password: str = PASSWORD) -> dict:
    """API login. Returns Authorization headers."""
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def tick(student, cls, kind="in", at=None, client_id=None, source="tick") -> dict:
    return {
        "client_id": client_id or str(uuid4()),
        "student_id": student.id,
        "class_id": cls.id,
        "kind": kind,
        "occurred_at": iso(at or datetime.now(timezone.utc)),
        "source": source,
    }
