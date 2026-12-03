"""The audit log: every change a signed-in person makes to the school's records is written
down automatically, in the same transaction, with who did it, when and from where.

It works at the database session, so no page can forget it: the portal and the API set
the acting user on the session (`act_as`), and before each save the changes to the
records below become AuditEvent rows. Changes with nobody acting (a device sending
scans, a failed sign-in counting up) are not logged, nor are teachers' attendance ticks,
which are themselves the record of who ticked; the office removing a tick is logged. Passwords and sign-in tokens are
never written down, only that they changed.
"""

from datetime import date, datetime

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from . import services
from .models import (
    Assessment,
    AttendanceRecord,
    AuditEvent,
    Device,
    FeeAdjustment,
    FeeItem,
    GradeBand,
    Holiday,
    Payment,
    ReportCard,
    SchoolClass,
    SchoolProfile,
    StaffClock,
    StaffMember,
    Student,
    Subject,
    Term,
    TermBill,
    User,
)

ACTOR = "audit_actor"

# Never written to the log; only that they changed.
SECRET = {"password_hash", "token_version"}
# Bookkeeping that is not a decision by anyone.
IGNORED = {"failed_logins", "locked_until", "updated_at", "updated_by", "last_seen_at", "last_ip", "received_at"}
# Columns holding an account: shown as the person's name, not a number.
PEOPLE = {"received_by", "voided_by", "entered_by", "created_by", "recorded_by", "class_teacher_id",
          "parent_id", "user_id", "actor_id"}


def act_as(db: Session, user: User | None, ip: str = "") -> None:
    """Record changes made through this session as made by `user`."""
    if user is None:
        db.info.pop(ACTOR, None)
    else:
        db.info[ACTOR] = (user.id, f"{user.full_name} <{user.email}>", ip[:45])


def act_as_command_line(db: Session) -> None:
    db.info[ACTOR] = (None, "command line (server)", "")


# ---------------------------------------------------------------- describing


def _money(v) -> str:
    from .fees import money  # fees imports reports, which must not import this at load time
    return money(v) if isinstance(v, int) else str(v)


def _value(obj, field: str, v, db: Session | None = None) -> str:
    if v is None or v == "":
        return "empty"
    if field in PEOPLE and db is not None:
        person = db.get(User, v)
        return person.full_name if person else f"account #{v}"
    if field in ("amount",) and isinstance(obj, (FeeItem, FeeAdjustment, Payment)):
        return _money(v)
    if isinstance(v, datetime):
        return v.astimezone(services.school_tz()).strftime("%d %b %Y %H:%M")
    if isinstance(v, date):
        return v.strftime("%d %b %Y")
    if isinstance(v, bool):
        return "yes" if v else "no"
    text = str(v)
    return text if len(text) <= 120 else text[:117] + "..."


def _student(db: Session, student_id) -> str:
    s = db.get(Student, student_id) if student_id else None
    return f"{s.full_name} ({s.admission_no})" if s else f"student #{student_id}"


def _describe(db: Session, obj) -> tuple[str, str] | None:
    """(kind, a readable name) for the records that are logged; None for the rest."""
    if isinstance(obj, User):
        return obj.role, f"{obj.full_name} ({obj.email})"
    if isinstance(obj, Student):
        return "student", f"{obj.full_name} ({obj.admission_no})"
    if isinstance(obj, SchoolClass):
        return "class", obj.name
    if isinstance(obj, AttendanceRecord):
        return "attendance", f"{'arrival' if obj.kind == 'in' else 'departure'} of {_student(db, obj.student_id)} at {_value(obj, '', obj.occurred_at)}"
    if isinstance(obj, Assessment):
        subject = db.get(Subject, obj.subject_id)
        return "result", f"{subject.name if subject else 'a subject'} for {_student(db, obj.student_id)}"
    if isinstance(obj, ReportCard):
        return "report card", f"report card of {_student(db, obj.student_id)}"
    if isinstance(obj, Payment):
        number = f"receipt {obj.id:06d}, " if obj.id else ""  # a new payment gets its number on saving
        return "payment", f"{number}{_money(obj.amount)} for {_student(db, obj.student_id)}"
    if isinstance(obj, FeeAdjustment):
        return "fee adjustment", f"{obj.description} ({_money(obj.amount)}) for {_student(db, obj.student_id)}"
    if isinstance(obj, FeeItem):
        cls = db.get(SchoolClass, obj.class_id)
        return "fee", f"{obj.name} ({_money(obj.amount)}) for {cls.name if cls else 'a class'}"
    if isinstance(obj, TermBill):
        return "bill", f"term bill of {_student(db, obj.student_id)}"
    if isinstance(obj, Term):
        return "term", f"{obj.name}, {obj.academic_year}"
    if isinstance(obj, Holiday):
        return "holiday", f"{_value(obj, '', obj.day)} {obj.description}".strip()
    if isinstance(obj, Subject):
        return "subject", obj.name
    if isinstance(obj, GradeBand):
        return "grade", f"{obj.grade} from {obj.min_score}"
    if isinstance(obj, SchoolProfile):
        return "school details", "school details"
    if isinstance(obj, Device):
        return "device", f"{obj.name or 'device'} {obj.serial}".strip()
    if isinstance(obj, StaffMember):
        return "staff", obj.full_name
    if isinstance(obj, StaffClock):
        if obj.source != "manual":
            return None  # scans come from devices
        member = db.get(StaffMember, obj.staff_id) if obj.staff_id else None
        what = "arrival" if obj.kind == "in" else "departure"
        return "staff clock-in", f"{what} by hand for {member.full_name if member else 'staff'} at {_value(obj, '', obj.occurred_at)}"
    return None


def _changes(db: Session, obj) -> list[str]:
    state = inspect(obj)
    out = []
    for attr in state.mapper.column_attrs:
        name = attr.key
        if name in IGNORED:
            continue
        hist = state.attrs[name].history
        if not hist.has_changes():
            continue
        old = hist.deleted[0] if hist.deleted else None
        new = hist.added[0] if hist.added else None
        if old == new:
            continue
        label = name.replace("_", " ")
        if name in SECRET:
            if name == "password_hash":
                out.append("password changed")
            continue
        out.append(f"{label}: {_value(obj, name, old, db)} -> {_value(obj, name, new, db)}")
    # A teacher's classes are a list, not a column.
    if isinstance(obj, User) and "classes" in state.attrs:
        hist = state.attrs["classes"].history
        if hist.added or hist.deleted:
            out.append("classes: " + ", ".join(
                [f"+{c.name}" for c in hist.added] + [f"-{c.name}" for c in hist.deleted]))
    if isinstance(obj, SchoolClass) and "subjects" in state.attrs:
        hist = state.attrs["subjects"].history
        if hist.added or hist.deleted:
            out.append("subjects: " + ", ".join(
                [f"+{s.name}" for s in hist.added] + [f"-{s.name}" for s in hist.deleted]))
    return out


def _new_values(db: Session, obj) -> list[str]:
    state = inspect(obj)
    out = []
    for attr in state.mapper.column_attrs:
        name = attr.key
        if name in SECRET or name in IGNORED or name in ("id", "created_at"):
            continue
        v = getattr(obj, name)
        if v in (None, "", False):
            continue
        out.append(f"{name.replace('_', ' ')}: {_value(obj, name, v, db)}")
    return out


def _before_flush(session: Session, flush_context, instances) -> None:
    actor = session.info.get(ACTOR)
    if actor is None:
        return
    actor_id, actor_name, ip = actor
    events = []
    for obj in list(session.new):
        if isinstance(obj, AttendanceRecord):
            continue  # a teacher's tick is itself the record, with who made it
        described = _describe(session, obj)
        if described:
            events.append(("added", described, _new_values(session, obj)))
    for obj in list(session.dirty):
        if not session.is_modified(obj, include_collections=True):
            continue
        described = _describe(session, obj)
        if described:
            changes = _changes(session, obj)
            if changes:
                events.append(("changed", described, changes))
    # Removing a student takes their attendance with it: one entry, not one per tick.
    gone = {obj.id for obj in session.deleted if isinstance(obj, Student)}
    for obj in list(session.deleted):
        if getattr(obj, "student_id", None) in gone:
            continue
        described = _describe(session, obj)
        if described:
            events.append(("removed", described, []))
    for action, (kind, name), details in events:
        session.add(AuditEvent(actor_id=actor_id, actor=actor_name[:200], ip=ip, action=action, kind=kind,
                               summary=f"{kind.capitalize()} {action}: {name}"[:500], details="\n".join(details)))


def install(session_factory) -> None:
    event.listen(session_factory, "before_flush", _before_flush)
