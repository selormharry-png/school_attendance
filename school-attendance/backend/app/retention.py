"""Data retention: how long a student's records are kept after they leave, and deleting
them when that time is over.

Ghana's Data Protection Act (Act 843) asks that personal data is not kept longer than
needed. The office marks a student as left; from then on each kind of record is kept
for the school's period (set on the Data retention page) and then deleted by `purge`,
which runs once a day. When every kind has gone, the student and, if they were the
last child, the parent's login are deleted, and the student's name is taken out of the
activity log. The activity log itself is kept for its own period.
"""

import logging
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import assistant, audit, reports, services
from .models import (
    Assessment,
    AttendanceRecord,
    AuditEvent,
    FeeAdjustment,
    Payment,
    ReportCard,
    SchoolClass,
    Student,
    TermBill,
)
from .services import ServiceError

log = logging.getLogger(__name__)

REASONS = ["Graduated", "Transferred to another school", "Withdrawn", "Other"]
MAX_YEARS = 30


def add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 February in a year that has none
        return day.replace(year=day.year + years, day=28)


# ---------------------------------------------------------------- settings


def save_settings(db: Session, *, attendance: str, results: str, fees: str, audit_years: str) -> None:
    def years(raw: str, what: str, minimum: int = 0) -> int:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            raise ServiceError(f"{what}: give a whole number of years.", 422) from None
        if not minimum <= value <= MAX_YEARS:
            raise ServiceError(f"{what}: between {minimum} and {MAX_YEARS} years.", 422)
        return value

    profile = reports.profile(db)
    profile.keep_attendance_years = years(attendance, "Attendance")
    profile.keep_results_years = years(results, "Results and report cards")
    profile.keep_fees_years = years(fees, "Fees and payments")
    profile.keep_audit_years = years(audit_years, "Activity log", minimum=1)


@dataclass
class Plan:
    """When each kind of a former student's records is deleted."""

    student: Student
    attendance: date
    results: date
    fees: date

    @property
    def everything(self) -> date:
        return max(self.attendance, self.results, self.fees)


def plan(db: Session, student: Student) -> Plan | None:
    if student.left_on is None:
        return None
    p = reports.profile(db)
    return Plan(student=student,
                attendance=add_years(student.left_on, p.keep_attendance_years),
                results=add_years(student.left_on, p.keep_results_years),
                fees=add_years(student.left_on, p.keep_fees_years))


# --------------------------------------------------------- leaving and back


def mark_left(db: Session, student: Student, *, left_on: date | None, reason: str) -> None:
    if student.left_on is not None:
        raise ServiceError("This student is already marked as left.", 409)
    if left_on is None:
        raise ServiceError("Give the date the student left.", 422)
    if left_on > reports.today() + timedelta(days=60):
        raise ServiceError("The leaving date can be at most two months ahead.", 422)
    if reason not in REASONS:
        raise ServiceError("Choose why the student left.", 422)
    student.left_on, student.leaving_reason = left_on, reason
    student.last_class = student.school_class.name if student.school_class else ""
    student.class_id = None  # off class lists, teachers' rosters and new bills


def readmit(db: Session, student: Student, class_id: int) -> None:
    if student.left_on is None:
        raise ServiceError("This student has not left.", 409)
    if db.get(SchoolClass, class_id) is None:
        raise ServiceError("Choose a class.", 422)
    student.left_on, student.leaving_reason, student.last_class = None, "", ""
    student.class_id = class_id


def former_students(db: Session) -> list[Student]:
    return list(db.scalars(select(Student).where(Student.left_on.is_not(None))
                           .order_by(Student.left_on.desc(), Student.full_name)))


# ------------------------------------------------------------------ deleting


@dataclass
class Purge:
    attendance: int = 0  # students whose attendance was deleted
    results: int = 0
    fees: int = 0
    students: int = 0  # deleted completely
    audit_events: int = 0
    names: list[str] = field(default_factory=list)  # never written anywhere; for the dry run only

    def summary(self) -> str:
        parts = []
        if self.students:
            parts.append(f"{self.students} former student(s) deleted completely")
        if self.attendance:
            parts.append(f"attendance of {self.attendance}")
        if self.results:
            parts.append(f"results of {self.results}")
        if self.fees:
            parts.append(f"fee records of {self.fees}")
        if self.audit_events:
            parts.append(f"{self.audit_events} old activity-log entries")
        return "; ".join(parts) or "nothing was due"


def _has(db: Session, model, student_id: int) -> bool:
    return db.scalar(select(model.id).where(model.student_id == student_id).limit(1)) is not None


def _whole(words: list[str]) -> re.Pattern:
    # Whole words only: "A-2" must not match inside "A-21", another student's number.
    return re.compile(r"(?<![\w@.-])(?:" + "|".join(re.escape(w) for w in words) + r")(?![\w@-])")


def _scrub_audit(db: Session, key: str, names: list[str], label: str) -> None:
    """Replace a person's name in the activity log entries about them, keeping the entries.

    Entries about a person are found by `key`, which is unique to them (a student's
    admission number, a parent's email): a name alone could be part of someone else's.
    Earlier names count too: "full name: Old -> New" in those entries adds "Old"."""
    like = f"%{key}%"
    key_re = _whole([key])
    about = [e for e in db.scalars(select(AuditEvent).where(
        AuditEvent.summary.like(like) | AuditEvent.details.like(like) | AuditEvent.actor.like(like)))
        if key_re.search(e.summary + "\n" + e.details + "\n" + e.actor)]
    words = {key, *(n for n in names if n)}
    for e in about:
        for old, new_name in re.findall(r"full name: (.+?) -> (.+)", e.details):
            words |= {old.strip(), new_name.strip()}
    matcher = _whole(sorted(words, key=len, reverse=True))  # longest first: "A B" before "A"
    for e in about:
        e.summary = matcher.sub(label, e.summary)[:500]
        e.details = matcher.sub(label, e.details)
        e.actor = matcher.sub(label, e.actor)[:200]


def purge(db: Session, *, today: date | None = None, dry_run: bool = False) -> Purge:
    """Delete what is past its keeping period. Safe to run any number of times."""
    today = today or reports.today()
    result = Purge()
    # Nobody is acting: the deletions themselves are not logged one by one (that would
    # write the names down again); one summary entry is added at the end.
    audit.act_as(db, None)
    for student in former_students(db):
        p = plan(db, student)
        did = []
        if today >= p.attendance and _has(db, AttendanceRecord, student.id):
            did.append("attendance")
            if not dry_run:
                db.execute(delete(AttendanceRecord).where(AttendanceRecord.student_id == student.id))
            result.attendance += 1
        if today >= p.results and (_has(db, Assessment, student.id) or _has(db, ReportCard, student.id)):
            did.append("results")
            if not dry_run:
                db.execute(delete(Assessment).where(Assessment.student_id == student.id))
                db.execute(delete(ReportCard).where(ReportCard.student_id == student.id))
            result.results += 1
        if today >= p.fees and any(_has(db, m, student.id) for m in (TermBill, FeeAdjustment, Payment)):
            did.append("fees")
            if not dry_run:
                for model in (Payment, FeeAdjustment, TermBill):
                    db.execute(delete(model).where(model.student_id == student.id))
            result.fees += 1
        if today >= p.everything:
            result.students += 1
            result.names.append(student.full_name)
            if not dry_run:
                parent = student.parent
                last_child = len(parent.children) == 1
                _scrub_audit(db, student.admission_no, [student.full_name], f"a former student (#{student.id})")
                if last_child:  # the parent's login goes too: so does their name
                    _scrub_audit(db, parent.email, [parent.full_name], f"a former parent (#{parent.id})")
                db.expire(student)
                services.delete_student(db, student)
        elif did:
            result.names.append(f"{student.full_name}: {', '.join(did)}")
    keep = reports.profile(db).keep_audit_years
    cutoff = services.day_bounds(add_years(today, -keep))[0]
    old = db.scalars(select(AuditEvent.id).where(AuditEvent.at < cutoff)).all()
    result.audit_events = len(old)
    if not dry_run:
        if old:
            db.execute(delete(AuditEvent).where(AuditEvent.at < cutoff))
        profile = reports.profile(db)
        profile.last_purge_on = today
        profile.last_purge_summary = result.summary()[:500]
        if result.summary() != "nothing was due":
            db.add(AuditEvent(actor_id=None, actor="automatic data retention", ip="", action="removed",
                              kind="retention", summary=f"Records past their keeping period deleted: {result.summary()}"[:500],
                              details=""))
        db.flush()
    return result


def due(db: Session, within_days: int = 90) -> list[dict]:
    """What the next runs will delete, soonest first (for the Data retention page)."""
    today = reports.today()
    horizon = today + timedelta(days=within_days)
    rows = []
    for student in former_students(db):
        p = plan(db, student)
        for what, when in (("Attendance", p.attendance), ("Results and report cards", p.results),
                           ("Fees and payments", p.fees)):
            if when <= horizon:
                rows.append({"student": student, "what": what, "when": when})
        if p.everything <= horizon:
            rows.append({"student": student, "what": "The student and everything left", "when": p.everything})
    return sorted(rows, key=lambda r: (r["when"], r["student"].full_name))


def run_daily(session_factory) -> None:
    """Purge once a day. Called by the server in the background; with several server
    processes the date check means only the first run of the day does the work."""
    with session_factory() as db:
        profile = reports.profile(db)
        if profile.last_purge_on == reports.today():
            db.commit()
            return
        result = purge(db)
        assistant.delete_old(db)  # Help conversations are kept for a day
        db.commit()
        log.info("data retention: %s", result.summary())
