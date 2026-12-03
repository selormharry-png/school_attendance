"""Business logic shared by the JSON API and the web portal."""

import logging
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import get_settings
from .models import (
    AttendanceRecord,
    LoginFailure,
    Role,
    SchoolClass,
    Student,
    User,
    utcnow,
)
from .schemas import SyncRecordIn, SyncResultItem
from .security import generate_temp_password, hash_password, password_problem, verify_password


log = logging.getLogger(__name__)


class ServiceError(Exception):
    """A problem the caller can show to the user (bad input, conflict...)."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def normalize_email(email: str) -> str:
    return email.strip().lower()


def school_tz():
    try:
        return ZoneInfo(get_settings().school_timezone)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


# ----------------------------------------------------------------- accounts


def authenticate(db: Session, email: str, password: str) -> User | None:
    """Check credentials. Locks an account after repeated failures."""
    settings = get_settings()
    user = db.scalar(select(User).where(User.email == normalize_email(email)))
    now = utcnow()

    if user is None or not user.is_active or (user.locked_until and user.locked_until > now):
        verify_password(password, None)  # keep timing similar for every failure
        return None

    if not verify_password(password, user.password_hash):
        user.failed_logins += 1
        if user.failed_logins >= settings.login_max_failures:
            user.locked_until = now + timedelta(minutes=settings.login_lock_minutes)
            user.failed_logins = 0
        db.commit()
        return None

    user.failed_logins = 0
    user.locked_until = None
    db.commit()
    return user


def address_blocked(db: Session, ip: str) -> bool:
    """Too many wrong passwords from this address lately (across every account)."""
    if not ip:
        return False
    settings = get_settings()
    since = utcnow() - timedelta(minutes=settings.login_ip_window_minutes)
    count = db.scalar(select(func.count()).select_from(LoginFailure).where(
        LoginFailure.ip == ip, LoginFailure.at >= since))
    return count >= settings.login_ip_max_failures


def record_login_failure(db: Session, ip: str) -> None:
    if not ip:
        return
    now = utcnow()
    db.add(LoginFailure(ip=ip[:45], at=now))
    # Keep the table small: older failures no longer matter.
    db.execute(delete(LoginFailure).where(LoginFailure.at < now - timedelta(days=1)))
    db.commit()


def create_user(db: Session, *, email: str, full_name: str, role: str) -> tuple[User, str]:
    email = normalize_email(email)
    if db.scalar(select(User.id).where(User.email == email)):
        raise ServiceError("An account with this email already exists.", 409)
    temp = generate_temp_password()
    user = User(
        email=email,
        full_name=full_name.strip(),
        role=role,
        password_hash=hash_password(temp),
        must_change_password=True,
    )
    db.add(user)
    db.flush()
    return user, temp


def reset_password(db: Session, user: User) -> str:
    temp = generate_temp_password()
    user.password_hash = hash_password(temp)
    user.must_change_password = True
    user.token_version += 1
    user.failed_logins = 0
    user.locked_until = None
    return temp


def change_password(db: Session, user: User, current: str, new: str) -> None:
    if not verify_password(current, user.password_hash):
        raise ServiceError("Current password is incorrect.", 400)
    problem = password_problem(new)
    if problem:
        raise ServiceError(problem, 422)
    if verify_password(new, user.password_hash):
        raise ServiceError("Choose a password different from the current one.", 422)
    user.password_hash = hash_password(new)
    user.must_change_password = False
    user.token_version += 1  # signs out every other session
    db.commit()


def set_teacher_classes(db: Session, teacher: User, class_ids: list[int]) -> None:
    ids = set(class_ids)
    classes = list(db.scalars(select(SchoolClass).where(SchoolClass.id.in_(ids)))) if ids else []
    if len(classes) != len(ids):
        raise ServiceError("One or more classes do not exist.", 422)
    teacher.classes = classes


def create_class(db: Session, name: str) -> SchoolClass:
    name = name.strip()
    if not name:
        raise ServiceError("Class name is required.", 422)
    if db.scalar(select(SchoolClass.id).where(func.lower(SchoolClass.name) == name.lower())):
        raise ServiceError("A class with this name already exists.", 409)
    cls = SchoolClass(name=name)
    db.add(cls)
    db.flush()
    return cls


def register_student(
    db: Session,
    *,
    full_name: str,
    admission_no: str,
    parent_name: str = "",
    parent_email: str = "",
    class_id: int,
    parent_id: int | None = None,
) -> tuple[Student, User, str | None]:
    """Create a student and link them to a parent account.

    The parent is either an existing account chosen by the office (parent_id), or
    found or made from the parent's email. If that email already has an account (a
    second child), it is reused, so a parent has one login for all their children.
    Returns (student, parent, temporary_password or None when the account existed).
    """
    full_name, admission_no = full_name.strip(), admission_no.strip()
    if not full_name or not admission_no:
        raise ServiceError("Give the student's full name and admission number.", 422)
    if db.scalar(select(Student.id).where(Student.admission_no == admission_no)):
        raise ServiceError("A student with this admission number already exists.", 409)
    if not db.get(SchoolClass, class_id):
        raise ServiceError("Class does not exist.", 422)

    temp = None
    if parent_id:
        parent = db.get(User, parent_id)
        if parent is None or parent.role != Role.PARENT:
            raise ServiceError("Choose a parent from the list.", 422)
    else:
        email = normalize_email(parent_email)
        if "@" not in email or not parent_name.strip():
            raise ServiceError("Choose an existing parent, or give the new parent's name and email.", 422)
        parent = db.scalar(select(User).where(User.email == email))
        if parent is None:
            parent, temp = create_user(db, email=email, full_name=parent_name, role=Role.PARENT)
        elif parent.role != Role.PARENT:
            raise ServiceError("This email already belongs to a staff account.", 409)

    student = Student(
        full_name=full_name.strip(),
        admission_no=admission_no,
        parent_id=parent.id,
        class_id=class_id,
    )
    db.add(student)
    db.flush()
    return student, parent, temp


def parents(db: Session, q: str = "") -> list[User]:
    """Parent accounts, optionally only those whose name, email or child's name matches."""
    rows = list(db.scalars(select(User).where(User.role == Role.PARENT).order_by(User.full_name)))
    q = q.strip().lower()
    if q:
        rows = [
            p for p in rows
            if q in p.full_name.lower() or q in p.email
            or any(q in c.full_name.lower() or q in c.admission_no.lower() for c in p.children)
        ]
    return rows


def change_parent(db: Session, student: Student, new_parent: User) -> User | None:
    """Move a child to another parent's login, e.g. a brother registered under a second
    email. The old login is deleted when it has no children left; it is returned then."""
    if new_parent.role != Role.PARENT:
        raise ServiceError("Choose a parent account.", 422)
    old = student.parent
    if old.id == new_parent.id:
        return None
    student.parent_id = new_parent.id
    db.flush()
    db.expire(old, ["children"])
    db.expire(new_parent, ["children"])
    remaining = db.scalar(select(func.count()).select_from(Student).where(Student.parent_id == old.id))
    if remaining == 0 and old.role == Role.PARENT:
        db.delete(old)
        db.flush()
        return old
    return None


def delete_student(db: Session, student: Student) -> None:
    """Remove a student and all their records. The parent account goes too if it
    has no other children."""
    parent = student.parent
    db.delete(student)
    db.flush()
    remaining = db.scalar(
        select(func.count()).select_from(Student).where(Student.parent_id == parent.id)
    )
    if remaining == 0 and parent.role == Role.PARENT:
        db.delete(parent)


# --------------------------------------------------------------- attendance


def allowed_class_ids(db: Session, user: User) -> set[int]:
    if user.role == Role.ADMIN:
        return set(db.scalars(select(SchoolClass.id)))
    return {c.id for c in user.classes}


def ingest_records(
    db: Session, user: User, records: list[SyncRecordIn]
) -> list[SyncResultItem]:
    """Save a batch of attendance ticks, safely repeatable.

    Each record carries a client_id made on the phone. A record already stored
    comes back as "duplicate" (success for the phone, which can then drop it from
    its queue); a record that can never be valid comes back as "rejected".
    """
    settings = get_settings()
    now = utcnow()
    latest_allowed = now + timedelta(minutes=5)  # tolerate small clock drift
    earliest_allowed = now - timedelta(days=settings.max_offline_days)

    classes_ok = allowed_class_ids(db, user)
    student_ids = {r.student_id for r in records}
    students = (
        {s.id: s for s in db.scalars(select(Student).where(Student.id.in_(student_ids)))}
        if student_ids
        else {}
    )
    existing = set(
        db.scalars(
            select(AttendanceRecord.client_id).where(
                AttendanceRecord.client_id.in_([str(r.client_id) for r in records])
            )
        )
    )

    results: list[SyncResultItem] = []
    for rec in records:
        cid = str(rec.client_id)

        def out(status, reason=None):
            results.append(SyncResultItem(client_id=rec.client_id, status=status, reason=reason))

        if cid in existing:
            out("duplicate")
            continue
        if rec.class_id not in classes_ok:
            out("rejected", "You are not assigned to this class.")
            continue
        student = students.get(rec.student_id)
        if student is None or student.class_id != rec.class_id:
            out("rejected", "Student is not in this class.")
            continue
        if rec.occurred_at > latest_allowed:
            out("rejected", "Time is in the future. Check the phone's clock.")
            continue
        if rec.occurred_at < earliest_allowed:
            out("rejected", f"Older than {settings.max_offline_days} days.")
            continue

        try:
            with db.begin_nested():
                db.add(
                    AttendanceRecord(
                        client_id=cid,
                        student_id=student.id,
                        class_id=rec.class_id,
                        kind=rec.kind,
                        occurred_at=rec.occurred_at,
                        received_at=now,
                        source=rec.source,
                        recorded_by=user.id,
                    )
                )
        except IntegrityError:  # same client_id arrived in a parallel request
            out("duplicate")
            continue
        existing.add(cid)
        out("created")

    db.commit()
    return results


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """Start and end (UTC) of one school day in the school's timezone."""
    tz = school_tz()
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def range_start(days: int) -> datetime:
    """UTC start of the school day `days - 1` days ago.

    Ranges must begin at midnight. Cutting at "now minus N days" would slice the
    first day in half and show a departure with no arrival.
    """
    today = datetime.now(school_tz()).date()
    return day_bounds(today - timedelta(days=days - 1))[0]


def records_for_class_day(db: Session, class_id: int, day: date) -> list[AttendanceRecord]:
    """Every tick for the students currently in a class on one school day."""
    start, end = day_bounds(day)
    return list(
        db.scalars(
            select(AttendanceRecord)
            .join(Student, Student.id == AttendanceRecord.student_id)
            .where(
                Student.class_id == class_id,
                AttendanceRecord.occurred_at >= start,
                AttendanceRecord.occurred_at < end,
            )
            .order_by(AttendanceRecord.occurred_at)
        )
    )


def class_day_overview(db: Session, class_id: int, day: date) -> list[dict]:
    """One row per student in the class: first arrival, last departure, raw ticks."""
    students = list(
        db.scalars(select(Student).where(Student.class_id == class_id).order_by(Student.full_name))
    )
    by_student: dict[int, list[AttendanceRecord]] = defaultdict(list)
    for rec in records_for_class_day(db, class_id, day):
        by_student[rec.student_id].append(rec)
    tz = school_tz()
    rows = []
    for s in students:
        recs = by_student.get(s.id, [])
        summary = daily_summary(recs)
        first_in = summary[0]["first_in"] if summary else None
        last_out = summary[0]["last_out"] if summary else None
        rows.append(
            {
                "student": s,
                "first_in": first_in,
                "last_out": last_out,
                "records": [
                    {"id": r.id, "kind": r.kind, "at": r.occurred_at.astimezone(tz), "source": r.source}
                    for r in recs
                ],
            }
        )
    return rows


def delete_attendance_record(db: Session, record: AttendanceRecord, by: User) -> None:
    """Admin correction for a wrong tick. Logged so removals can be traced."""
    log.info(
        "attendance record %s (student %s, %s at %s) deleted by user %s",
        record.id, record.student_id, record.kind, record.occurred_at.isoformat(), by.id,
    )
    db.delete(record)


def records_for_student(
    db: Session, student_id: int, since: datetime | None = None
) -> list[AttendanceRecord]:
    stmt = select(AttendanceRecord).where(AttendanceRecord.student_id == student_id)
    if since is not None:
        stmt = stmt.where(AttendanceRecord.occurred_at >= since)
    return list(db.scalars(stmt.order_by(AttendanceRecord.occurred_at)))


def daily_summary(records: list[AttendanceRecord]) -> list[dict]:
    """Group ticks into one row per school day: first 'in' and last 'out'."""
    tz = school_tz()
    days: dict[date, dict] = defaultdict(lambda: {"first_in": None, "last_out": None})
    for r in records:  # records arrive in time order
        local = r.occurred_at.astimezone(tz)
        row = days[local.date()]
        if r.kind == "in" and row["first_in"] is None:
            row["first_in"] = local
        elif r.kind == "out":
            row["last_out"] = local
    return [
        {"date": d, "first_in": v["first_in"], "last_out": v["last_out"]}
        for d, v in sorted(days.items(), reverse=True)
    ]


def today_status(db: Session, student_id: int) -> dict:
    today = datetime.now(school_tz()).date()
    summary = daily_summary(records_for_student(db, student_id, day_bounds(today)[0]))
    for row in summary:
        if row["date"] == today:
            return row
    return {"date": today, "first_in": None, "last_out": None}
