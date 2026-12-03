from sqlalchemy import func, select

from app.models import AttendanceRecord, Student, User
from tests.conftest import PASSWORD, login, tick


def test_create_class_rejects_duplicates_ignoring_case(client, school):
    admin = login(client, "admin@school.example.com")
    assert client.post("/api/admin/classes", headers=admin, json={"name": "Basic 6C"}).status_code == 201
    assert client.post("/api/admin/classes", headers=admin, json={"name": "basic 6c"}).status_code == 409
    assert client.post("/api/admin/classes", headers=admin, json={"name": "   "}).status_code == 422


def test_register_student_creates_parent_account_from_email(client, school, db):
    admin = login(client, "admin@school.example.com")
    r = client.post(
        "/api/admin/students", headers=admin,
        json={"full_name": "Esi New", "admission_no": "N-1", "parent_name": "Parent New",
              "parent_email": "  Brand.New@School.Example.com ", "class_id": school.class_a.id},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["student"]["parent_email"] == "brand.new@school.example.com"
    temp = body["parent_credentials"]["temporary_password"]
    assert temp and len(temp) >= 10
    # The parent can sign in with the registration email and must choose a new password.
    login_r = client.post("/api/auth/login", json={"email": "brand.new@school.example.com", "password": temp})
    assert login_r.status_code == 200
    assert login_r.json()["role"] == "parent"
    assert login_r.json()["must_change_password"] is True


def test_second_child_reuses_the_parents_account(client, school, db):
    admin = login(client, "admin@school.example.com")
    r = client.post(
        "/api/admin/students", headers=admin,
        json={"full_name": "Akua Two", "admission_no": "N-2", "parent_name": "Parent Two",
              "parent_email": "p2@school.example.com", "class_id": school.class_b.id},
    )
    assert r.status_code == 201
    assert r.json()["parent_credentials"]["temporary_password"] is None
    assert db.scalar(select(func.count()).select_from(User).where(User.email == "p2@school.example.com")) == 1
    parent = login(client, "p2@school.example.com")
    assert len(client.get("/api/parent/children", headers=parent).json()) == 2


def test_registration_validation(client, school):
    admin = login(client, "admin@school.example.com")
    base = {"full_name": "X", "admission_no": "N-9", "parent_name": "P",
            "parent_email": "x@school.example.com", "class_id": school.class_a.id}
    assert client.post("/api/admin/students", headers=admin, json={**base, "admission_no": "A-1"}).status_code == 409
    assert client.post("/api/admin/students", headers=admin, json={**base, "class_id": 9999}).status_code == 422
    assert client.post("/api/admin/students", headers=admin, json={**base, "parent_email": "not-an-email"}).status_code == 422
    # A staff address cannot be reused as a parent login.
    assert client.post("/api/admin/students", headers=admin, json={**base, "parent_email": "t1@school.example.com"}).status_code == 409


def test_deleting_a_student_removes_their_records_and_lonely_parent(client, school, db):
    teacher = login(client, "t1@school.example.com")
    admin = login(client, "admin@school.example.com")
    client.post("/api/attendance/sync", headers=teacher, json={"records": [tick(school.s2, school.class_a)]})
    assert client.delete(f"/api/admin/students/{school.s2.id}", headers=admin).status_code == 204
    db.expunge_all()  # this session cached the student when the fixture created it
    assert db.get(Student, school.s2.id) is None
    assert db.scalar(select(func.count()).select_from(AttendanceRecord)) == 0
    # p2 had only this child, so the login goes too.
    assert client.post("/api/auth/login", json={"email": "p2@school.example.com", "password": PASSWORD}).status_code == 401


def test_deleting_one_of_two_children_keeps_the_parent(client, school, db):
    admin = login(client, "admin@school.example.com")
    assert client.delete(f"/api/admin/students/{school.s3.id}", headers=admin).status_code == 204
    parent = login(client, "p1@school.example.com")
    assert [c["full_name"] for c in client.get("/api/parent/children", headers=parent).json()] == ["Kofi Test"]


def test_deleting_a_teacher_keeps_the_attendance_they_recorded(client, school, db):
    teacher = login(client, "t1@school.example.com")
    admin = login(client, "admin@school.example.com")
    client.post("/api/attendance/sync", headers=teacher, json={"records": [tick(school.s1, school.class_a)]})
    assert client.delete(f"/api/admin/teachers/{school.t1.id}", headers=admin).status_code == 204
    record = db.scalar(select(AttendanceRecord))
    assert record is not None and record.recorded_by is None
    assert client.get("/api/teacher/classes", headers=teacher).status_code == 401


def test_reset_password_signs_the_user_out_and_forces_a_change(client, school):
    admin = login(client, "admin@school.example.com")
    parent = login(client, "p1@school.example.com")
    r = client.post(f"/api/admin/users/{school.p1.id}/reset-password", headers=admin)
    assert r.status_code == 200
    temp = r.json()["temporary_password"]
    assert client.get("/api/parent/children", headers=parent).status_code == 401
    again = client.post("/api/auth/login", json={"email": "p1@school.example.com", "password": temp})
    assert again.json()["must_change_password"] is True
    # The old password no longer works.
    assert client.post("/api/auth/login", json={"email": "p1@school.example.com", "password": PASSWORD}).status_code == 401


def test_admin_passwords_cannot_be_reset_through_the_api(client, school):
    admin = login(client, "admin@school.example.com")
    assert client.post(f"/api/admin/users/{school.admin.id}/reset-password", headers=admin).status_code == 404


def test_assigning_classes_to_a_teacher(client, school):
    admin = login(client, "admin@school.example.com")
    r = client.put(
        f"/api/admin/teachers/{school.t1.id}/classes", headers=admin,
        json={"class_ids": [school.class_a.id, school.class_b.id]},
    )
    assert sorted(r.json()["class_ids"]) == sorted([school.class_a.id, school.class_b.id])
    teacher = login(client, "t1@school.example.com")
    assert len(client.get("/api/teacher/classes", headers=teacher).json()) == 2
    assert client.put(
        f"/api/admin/teachers/{school.t1.id}/classes", headers=admin, json={"class_ids": [9999]}
    ).status_code == 422


def test_admin_can_correct_a_wrong_tick(client, school, db):
    teacher = login(client, "t1@school.example.com")
    admin = login(client, "admin@school.example.com")
    client.post("/api/attendance/sync", headers=teacher, json={"records": [tick(school.s1, school.class_a)]})
    record = db.scalar(select(AttendanceRecord))
    assert client.delete(f"/api/admin/attendance/{record.id}", headers=teacher).status_code == 403
    assert client.delete(f"/api/admin/attendance/{record.id}", headers=admin).status_code == 204
    assert client.delete(f"/api/admin/attendance/{record.id}", headers=admin).status_code == 404
