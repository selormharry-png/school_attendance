"""JSON API used by the mobile app (and available to other clients)."""

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import select

from . import notifications, services
from .deps import DB, auth
from .models import AttendanceRecord, Role, SchoolClass, Student, User
from .schemas import (
    AttendanceOut,
    ChangePasswordIn,
    ClassIn,
    ClassOut,
    CredentialsOut,
    LoginIn,
    RosterClass,
    RosterStudent,
    StudentIn,
    StudentOut,
    SyncIn,
    SyncOut,
    TeacherIn,
    TokenOut,
)
from .security import create_token

router = APIRouter(prefix="/api")

Admin = Annotated[User, Depends(auth(Role.ADMIN))]
StaffUser = Annotated[User, Depends(auth(Role.TEACHER, Role.ADMIN))]
ParentUser = Annotated[User, Depends(auth(Role.PARENT))]
AnyUser = Annotated[User, Depends(auth(allow_password_change=True))]


def token_out(user: User) -> TokenOut:
    return TokenOut(
        access_token=create_token(user),
        role=user.role,
        full_name=user.full_name,
        must_change_password=user.must_change_password,
    )


# --------------------------------------------------------------------- auth


@router.post("/auth/login", response_model=TokenOut, tags=["auth"])
def login(body: LoginIn, db: DB, request: Request):
    ip = request.client.host if request.client else ""
    if services.address_blocked(db, ip):
        raise HTTPException(429, "Too many wrong passwords from this connection. Please wait 15 minutes.")
    user = services.authenticate(db, body.email, body.password)
    if user is None:
        services.record_login_failure(db, ip)
        raise HTTPException(401, "Invalid email or password.")
    return token_out(user)


@router.post("/auth/change-password", response_model=TokenOut, tags=["auth"])
def change_password(body: ChangePasswordIn, user: AnyUser, db: DB):
    services.change_password(db, user, body.current_password, body.new_password)
    return token_out(user)


@router.get("/auth/me", tags=["auth"])
def me(user: AnyUser):
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "must_change_password": user.must_change_password,
    }


# -------------------------------------------------------------------- admin


class TeacherOut(BaseModel):
    id: int
    full_name: str
    email: str
    class_ids: list[int]


class StudentCreatedOut(BaseModel):
    student: StudentOut
    parent_credentials: CredentialsOut


class ClassIdsIn(BaseModel):
    class_ids: list[int]


def student_out(s: Student) -> StudentOut:
    return StudentOut(
        id=s.id,
        full_name=s.full_name,
        admission_no=s.admission_no,
        class_id=s.class_id,
        class_name=s.school_class.name if s.school_class else None,
        parent_email=s.parent.email,
    )


@router.post("/admin/classes", response_model=ClassOut, status_code=201, tags=["admin"])
def create_class(body: ClassIn, _: Admin, db: DB):
    cls = services.create_class(db, body.name)
    db.commit()
    return ClassOut(id=cls.id, name=cls.name)


@router.get("/admin/classes", response_model=list[ClassOut], tags=["admin"])
def list_classes(_: Admin, db: DB):
    return [ClassOut(id=c.id, name=c.name) for c in db.scalars(select(SchoolClass).order_by(SchoolClass.name))]


@router.post("/admin/teachers", response_model=CredentialsOut, status_code=201, tags=["admin"])
def create_teacher(body: TeacherIn, _: Admin, db: DB, tasks: BackgroundTasks):
    teacher, temp = services.create_user(
        db, email=body.email, full_name=body.full_name, role=Role.TEACHER
    )
    services.set_teacher_classes(db, teacher, body.class_ids)
    db.commit()
    tasks.add_task(notifications.send_credentials, teacher.email, teacher.full_name, temp)
    return CredentialsOut(user_id=teacher.id, email=teacher.email, temporary_password=temp)


@router.get("/admin/teachers", response_model=list[TeacherOut], tags=["admin"])
def list_teachers(_: Admin, db: DB):
    rows = db.scalars(select(User).where(User.role == Role.TEACHER).order_by(User.full_name))
    return [
        TeacherOut(id=t.id, full_name=t.full_name, email=t.email, class_ids=[c.id for c in t.classes])
        for t in rows
    ]


@router.put("/admin/teachers/{teacher_id}/classes", response_model=TeacherOut, tags=["admin"])
def assign_teacher_classes(teacher_id: int, body: ClassIdsIn, _: Admin, db: DB):
    teacher = db.get(User, teacher_id)
    if teacher is None or teacher.role != Role.TEACHER:
        raise HTTPException(404, "Teacher not found.")
    services.set_teacher_classes(db, teacher, body.class_ids)
    db.commit()
    return TeacherOut(
        id=teacher.id, full_name=teacher.full_name, email=teacher.email,
        class_ids=[c.id for c in teacher.classes],
    )


@router.delete("/admin/teachers/{teacher_id}", status_code=204, tags=["admin"])
def delete_teacher(teacher_id: int, _: Admin, db: DB):
    teacher = db.get(User, teacher_id)
    if teacher is None or teacher.role != Role.TEACHER:
        raise HTTPException(404, "Teacher not found.")
    db.delete(teacher)
    db.commit()


@router.post("/admin/students", response_model=StudentCreatedOut, status_code=201, tags=["admin"])
def create_student(body: StudentIn, _: Admin, db: DB, tasks: BackgroundTasks):
    student, parent, temp = services.register_student(
        db,
        full_name=body.full_name,
        admission_no=body.admission_no,
        parent_name=body.parent_name,
        parent_email=body.parent_email,
        class_id=body.class_id,
    )
    db.commit()
    if temp:
        tasks.add_task(notifications.send_credentials, parent.email, parent.full_name, temp)
    return StudentCreatedOut(
        student=student_out(student),
        parent_credentials=CredentialsOut(
            user_id=parent.id, email=parent.email, temporary_password=temp
        ),
    )


@router.get("/admin/students", response_model=list[StudentOut], tags=["admin"])
def list_students(_: Admin, db: DB):
    return [student_out(s) for s in db.scalars(select(Student).order_by(Student.full_name))]


@router.delete("/admin/students/{student_id}", status_code=204, tags=["admin"])
def delete_student(student_id: int, _: Admin, db: DB):
    student = db.get(Student, student_id)
    if student is None:
        raise HTTPException(404, "Student not found.")
    services.delete_student(db, student)
    db.commit()


@router.delete("/admin/attendance/{record_id}", status_code=204, tags=["admin"])
def delete_attendance(record_id: int, admin: Admin, db: DB):
    """Correct a wrong tick. Teachers cannot do this; the office can."""
    record = db.get(AttendanceRecord, record_id)
    if record is None:
        raise HTTPException(404, "Attendance record not found.")
    services.delete_attendance_record(db, record, admin)
    db.commit()


@router.post("/admin/users/{user_id}/reset-password", response_model=CredentialsOut, tags=["admin"])
def reset_user_password(user_id: int, _: Admin, db: DB, tasks: BackgroundTasks):
    user = db.get(User, user_id)
    if user is None or user.role == Role.ADMIN:
        raise HTTPException(404, "User not found.")
    temp = services.reset_password(db, user)
    db.commit()
    tasks.add_task(notifications.send_credentials, user.email, user.full_name, temp)
    return CredentialsOut(user_id=user.id, email=user.email, temporary_password=temp)


# ------------------------------------------------------------------ teacher


def _class_for_staff(db, user: User, class_id: int) -> SchoolClass:
    cls = db.get(SchoolClass, class_id)
    if cls is None or class_id not in services.allowed_class_ids(db, user):
        raise HTTPException(403, "You are not assigned to this class.")
    return cls


@router.get("/teacher/classes", response_model=list[RosterClass], tags=["teacher"])
def my_classes(user: StaffUser, db: DB):
    """The teacher's classes with student rosters. The app caches this for offline use."""
    ids = services.allowed_class_ids(db, user)
    classes = db.scalars(select(SchoolClass).where(SchoolClass.id.in_(ids)).order_by(SchoolClass.name))
    return [
        RosterClass(
            id=c.id,
            name=c.name,
            students=[
                RosterStudent(id=s.id, full_name=s.full_name, admission_no=s.admission_no)
                for s in sorted(c.students, key=lambda s: s.full_name.lower())
            ],
        )
        for c in classes
    ]


@router.get(
    "/teacher/classes/{class_id}/attendance", response_model=list[AttendanceOut], tags=["teacher"]
)
def class_attendance(
    class_id: int,
    user: StaffUser,
    db: DB,
    day: Annotated[date | None, Query(alias="date")] = None,
):
    """All ticks for a class on one school day (defaults to today)."""
    _class_for_staff(db, user, class_id)
    day = day or datetime.now(services.school_tz()).date()
    rows = services.records_for_class_day(db, class_id, day)
    return [
        AttendanceOut(
            id=r.id, student_id=r.student_id, class_id=r.class_id,
            kind=r.kind, occurred_at=r.occurred_at, source=r.source,
        )
        for r in rows
    ]


@router.post("/attendance/sync", response_model=SyncOut, tags=["teacher"])
def sync_attendance(body: SyncIn, user: StaffUser, db: DB):
    """Upload ticks recorded on the phone (online or queued offline). Safe to repeat."""
    return SyncOut(results=services.ingest_records(db, user, body.records))


# ------------------------------------------------------------------- parent


class TodayOut(BaseModel):
    first_in: AwareDatetime | None
    last_out: AwareDatetime | None


class ChildOut(BaseModel):
    id: int
    full_name: str
    admission_no: str
    class_name: str | None
    today: TodayOut


class DayOut(BaseModel):
    date: date
    first_in: AwareDatetime | None
    last_out: AwareDatetime | None


def _own_child(db, parent: User, student_id: int) -> Student:
    student = db.get(Student, student_id)
    # 404 (not 403) so a parent cannot discover which student ids exist.
    if student is None or student.parent_id != parent.id:
        raise HTTPException(404, "Student not found.")
    return student


@router.get("/parent/children", response_model=list[ChildOut], tags=["parent"])
def my_children(user: ParentUser, db: DB):
    out = []
    for s in sorted(user.children, key=lambda s: s.full_name.lower()):
        today = services.today_status(db, s.id)
        out.append(
            ChildOut(
                id=s.id,
                full_name=s.full_name,
                admission_no=s.admission_no,
                class_name=s.school_class.name if s.school_class else None,
                today=TodayOut(first_in=today["first_in"], last_out=today["last_out"]),
            )
        )
    return out


@router.get("/parent/children/{student_id}/attendance", response_model=list[DayOut], tags=["parent"])
def child_attendance(
    student_id: int, user: ParentUser, db: DB, days: Annotated[int, Query(ge=1, le=366)] = 30
):
    student = _own_child(db, user, student_id)
    since = services.range_start(days)
    return [
        DayOut(**row) for row in services.daily_summary(services.records_for_student(db, student.id, since))
    ]
