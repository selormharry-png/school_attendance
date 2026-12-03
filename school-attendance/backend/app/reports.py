"""Report cards: terms and the school calendar, subjects, grading, scores and remarks."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import services
from .models import (
    Assessment,
    GradeBand,
    Holiday,
    ReportCard,
    ReportType,
    Role,
    SchoolClass,
    SchoolProfile,
    Student,
    Subject,
    Term,
    User,
    utcnow,
)
from .services import ServiceError


@dataclass(frozen=True)
class Band:
    min_score: int
    grade: str
    label: str


# Used until the school saves its own scale on the Grading page.
DEFAULT_BANDS = [
    Band(80, "A1", "Outstanding"),
    Band(75, "B2", "Very good"),
    Band(70, "B3", "Very good"),
    Band(65, "C4", "Credit"),
    Band(60, "C5", "Credit"),
    Band(50, "D6", "Pass"),
    Band(0, "F9", "Fail"),
]

# Levels for descriptive (nursery) learning areas, best first.
LEVELS = [
    ("CD", "Consistently demonstrating"),
    ("DA", "Developing appropriately for age"),
    ("EM", "Emerging skill, needs reinforcement"),
    ("NYA", "Not yet apparent, requires focus"),
]
LEVEL_LABELS = dict(LEVELS)
REPORT_TYPES = {ReportType.GRADED: "Graded (scores and grades)", ReportType.DESCRIPTIVE: "Descriptive (levels, for nursery)"}


def today() -> date:
    return datetime.now(services.school_tz()).date()


# ------------------------------------------------------------- school profile


def profile(db: Session) -> SchoolProfile:
    row = db.get(SchoolProfile, 1)
    if row is None:
        row = SchoolProfile(id=1, name="", address="", tagline="", head_name="",
                            head_title="Head Teacher", class_score_max=30, currency="GHS",
                            staff_start_time="07:30", staff_late_grace=0, keep_attendance_years=2,
                            keep_results_years=2, keep_fees_years=6, keep_audit_years=6,
                            last_purge_summary="")
        db.add(row)
        db.flush()
    return row


def save_profile(
    db: Session, *, name: str, address: str, tagline: str, head_name: str, head_title: str,
    class_score_max: int, currency: str | None = None,
) -> SchoolProfile:
    row = profile(db)
    if not 0 < class_score_max < 100:
        raise ServiceError("The class score must be out of a number between 1 and 99.", 422)
    if class_score_max != row.class_score_max and db.scalar(
        select(func.count()).select_from(Assessment).where(
            (Assessment.class_score.is_not(None)) | (Assessment.exam_score.is_not(None))
        )
    ):
        raise ServiceError(
            "Scores have already been entered, so the class score and exam split can no "
            "longer be changed.", 409,
        )
    row.name, row.address, row.tagline = name.strip(), address.strip(), tagline.strip()
    row.head_name, row.head_title = head_name.strip(), head_title.strip() or "Head Teacher"
    row.class_score_max = class_score_max
    if currency is not None:
        row.currency = currency.strip().upper()[:8] or "GHS"
    return row


# ---------------------------------------------------------------- grading


def grade_bands(db: Session) -> list[Band]:
    rows = list(db.scalars(select(GradeBand).order_by(GradeBand.min_score.desc())))
    if not rows:
        return list(DEFAULT_BANDS)
    return [Band(r.min_score, r.grade, r.label) for r in rows]


def save_grade_bands(db: Session, bands: list[Band]) -> None:
    """Replace the grading scale. Every total from 0 to 100 must get a grade."""
    bands = [b for b in bands if b.grade.strip() or b.label.strip()]
    if not bands:
        raise ServiceError("Add at least one grade.", 422)
    mins = [b.min_score for b in bands]
    if any(not b.grade.strip() for b in bands):
        raise ServiceError("Every row needs a grade, such as A1.", 422)
    if any(m < 0 or m > 100 for m in mins):
        raise ServiceError("Lowest scores must be between 0 and 100.", 422)
    if len(set(mins)) != len(mins):
        raise ServiceError("Two grades start at the same score.", 422)
    if 0 not in mins:
        raise ServiceError("One grade must start at 0, so every total gets a grade.", 422)
    for row in db.scalars(select(GradeBand)):
        db.delete(row)
    db.flush()
    for b in bands:
        db.add(GradeBand(min_score=b.min_score, grade=b.grade.strip()[:8], label=b.label.strip()[:60]))


def grade_for(total: float | None, bands: list[Band]) -> Band | None:
    if total is None:
        return None
    for band in sorted(bands, key=lambda b: -b.min_score):
        if total >= band.min_score:
            return band
    return None


def band_ranges(bands: list[Band]) -> list[dict]:
    """The scale as printed on the card: "80 - 100  A1  Outstanding"."""
    ordered = sorted(bands, key=lambda b: -b.min_score)
    rows, upper = [], 100
    for band in ordered:
        rows.append({"low": band.min_score, "high": upper, "grade": band.grade, "label": band.label})
        upper = band.min_score - 1
    return rows


# ------------------------------------------------------------ terms, calendar


def terms(db: Session) -> list[Term]:
    return list(db.scalars(select(Term).order_by(Term.starts_on.desc())))


def _check_term_dates(db: Session, starts_on: date, ends_on: date, term_id: int | None) -> None:
    if ends_on < starts_on:
        raise ServiceError("The term must end after it starts.", 422)
    if (ends_on - starts_on).days > 200:
        raise ServiceError("A term cannot be longer than 200 days.", 422)
    clash = db.scalar(
        select(Term).where(Term.starts_on <= ends_on, Term.ends_on >= starts_on, Term.id != (term_id or 0))
    )
    if clash:
        raise ServiceError(f"These dates overlap {clash.name}, {clash.academic_year}.", 409)


def save_term(
    db: Session, *, academic_year: str, name: str, starts_on: date, ends_on: date,
    term: Term | None = None,
) -> Term:
    academic_year, name = academic_year.strip(), name.strip()
    if not academic_year or not name:
        raise ServiceError("Give the academic year and the term's name.", 422)
    _check_term_dates(db, starts_on, ends_on, term.id if term else None)
    same = db.scalar(
        select(Term).where(
            func.lower(Term.academic_year) == academic_year.lower(),
            func.lower(Term.name) == name.lower(),
        )
    )
    if same and (term is None or same.id != term.id):
        raise ServiceError(f"{name}, {academic_year} already exists.", 409)
    if term is None:
        term = Term()
        db.add(term)
    term.academic_year, term.name, term.starts_on, term.ends_on = academic_year, name, starts_on, ends_on
    # Holidays outside the new dates no longer mean anything.
    for h in list(term.holidays):
        if not starts_on <= h.day <= ends_on:
            term.holidays.remove(h)
    db.flush()
    return term


def add_holiday(db: Session, term: Term, first: date, last: date | None, description: str) -> int:
    """Mark one weekday, or every weekday from first to last, as no school. Returns how many."""
    last = last or first
    if last < first:
        raise ServiceError("The last day must be on or after the first.", 422)
    if first < term.starts_on or last > term.ends_on:
        raise ServiceError("Holidays must fall inside the term.", 422)
    taken = {h.day for h in term.holidays}
    added = 0
    day = first
    while day <= last:
        if day.weekday() < 5 and day not in taken:
            term.holidays.append(Holiday(day=day, description=description.strip()[:80]))
            added += 1
        day += timedelta(days=1)
    if not added and first == last and first.weekday() >= 5:
        raise ServiceError("That day is a weekend, which is never a school day.", 422)
    db.flush()
    return added


def school_days(term: Term, until: date | None = None) -> list[date]:
    """Weekdays of the term that are not holidays, up to `until` if given."""
    end = min(term.ends_on, until) if until else term.ends_on
    off = {h.day for h in term.holidays}
    days, day = [], term.starts_on
    while day <= end:
        if day.weekday() < 5 and day not in off:
            days.append(day)
        day += timedelta(days=1)
    return days


def school_calendar(db: Session, first: date, last: date) -> tuple[set[date], dict[date, str]]:
    """From first to last: the school days (weekdays in a term, not holidays), and the
    holidays with their reasons. Days outside every term are in neither."""
    school: set[date] = set()
    holidays: dict[date, str] = {}
    for term in db.scalars(select(Term).where(Term.starts_on <= last, Term.ends_on >= first)):
        off = {h.day: h.description for h in term.holidays}
        day = max(first, term.starts_on)
        while day <= min(last, term.ends_on):
            if day in off:
                holidays[day] = off[day] or "Holiday"
            elif day.weekday() < 5:
                school.add(day)
            day += timedelta(days=1)
    return school, holidays


def school_day_set(db: Session, first: date, last: date) -> set[date]:
    """Weekdays from first to last that fall in a term and are not holidays."""
    return school_calendar(db, first, last)[0]


def current_term(db: Session) -> Term | None:
    """The term running today, else the most recent one that has started, else the next."""
    now = today()
    started = db.scalar(select(Term).where(Term.starts_on <= now).order_by(Term.starts_on.desc()))
    return started or db.scalar(select(Term).order_by(Term.starts_on))


def attendance_in_term(db: Session, student_id: int, term: Term) -> dict:
    """School days so far this term, and on how many an arrival was recorded."""
    days = school_days(term, until=today())
    start = services.day_bounds(term.starts_on)[0]
    end = services.day_bounds(term.ends_on)[1]
    records = [r for r in services.records_for_student(db, student_id, start) if r.occurred_at < end]
    arrived = {row["date"] for row in services.daily_summary(records) if row["first_in"]}
    present = len(arrived & set(days))
    total = len(days)
    return {"present": present, "total": total, "percent": round(100 * present / total, 1) if total else None}


# ---------------------------------------------------------------- subjects


def subjects(db: Session) -> list[Subject]:
    return list(db.scalars(select(Subject).order_by(Subject.kind, Subject.position, Subject.name)))


def create_subject(db: Session, *, name: str, detail: str, kind: str, position: int) -> Subject:
    name = name.strip()
    if not name:
        raise ServiceError("Subject name is required.", 422)
    if kind not in REPORT_TYPES:
        raise ServiceError("Choose graded or descriptive.", 422)
    if db.scalar(select(Subject.id).where(func.lower(Subject.name) == name.lower())):
        raise ServiceError("A subject with this name already exists.", 409)
    subject = Subject(name=name, detail=detail.strip(), kind=kind, position=position)
    db.add(subject)
    db.flush()
    return subject


def update_subject(db: Session, subject: Subject, *, name: str, detail: str, position: int) -> None:
    name = name.strip()
    if not name:
        raise ServiceError("Subject name is required.", 422)
    clash = db.scalar(select(Subject.id).where(func.lower(Subject.name) == name.lower(), Subject.id != subject.id))
    if clash:
        raise ServiceError("A subject with this name already exists.", 409)
    subject.name, subject.detail, subject.position = name, detail.strip(), position


def save_class_settings(
    db: Session, cls: SchoolClass, *, report_type: str, class_teacher_id: int | None,
    subject_ids: list[int],
) -> None:
    if report_type not in REPORT_TYPES:
        raise ServiceError("Choose how this class is assessed.", 422)
    teacher = None
    if class_teacher_id:
        teacher = db.get(User, class_teacher_id)
        if teacher is None or teacher.role != Role.TEACHER:
            raise ServiceError("The class teacher must be a teacher account.", 422)
        if cls not in teacher.classes:
            teacher.classes.append(cls)  # the class teacher always takes the class
    ids = set(subject_ids)
    chosen = list(db.scalars(select(Subject).where(Subject.id.in_(ids)))) if ids else []
    if len(chosen) != len(ids):
        raise ServiceError("One or more subjects do not exist.", 422)
    if any(s.kind != report_type for s in chosen):
        raise ServiceError("A graded class can only take graded subjects, and a descriptive class only descriptive ones.", 422)
    cls.report_type = report_type
    cls.class_teacher_id = teacher.id if teacher else None
    cls.subjects = chosen


# ----------------------------------------------------------- who may do what


def class_subjects(cls: SchoolClass) -> list[Subject]:
    """The class's subjects in report card order."""
    return sorted(cls.subjects, key=lambda s: (s.position, s.name.lower()))


def can_enter_scores(user: User, cls: SchoolClass) -> bool:
    return user.role == Role.ADMIN or (user.role == Role.TEACHER and cls in user.classes)


def can_write_teacher_remark(user: User, cls: SchoolClass) -> bool:
    """The class teacher writes it. If the class has none, any of its teachers may."""
    if user.role == Role.ADMIN:
        return True
    if cls.class_teacher_id:
        return user.id == cls.class_teacher_id
    return can_enter_scores(user, cls)


def classes_for(db: Session, user: User) -> list[SchoolClass]:
    if user.role == Role.ADMIN:
        return list(db.scalars(select(SchoolClass).order_by(SchoolClass.name)))
    return list(user.classes)


# ------------------------------------------------------------ report cards


def class_students(db: Session, cls: SchoolClass) -> list[Student]:
    return list(db.scalars(select(Student).where(Student.class_id == cls.id).order_by(Student.full_name)))


def cards_for(db: Session, term: Term, student_ids: list[int]) -> dict[int, ReportCard]:
    if not student_ids:
        return {}
    return {
        c.student_id: c
        for c in db.scalars(
            select(ReportCard).where(ReportCard.term_id == term.id, ReportCard.student_id.in_(student_ids))
        )
    }


def card_for(db: Session, student: Student, term: Term) -> ReportCard:
    card = db.scalar(select(ReportCard).where(ReportCard.student_id == student.id, ReportCard.term_id == term.id))
    if card is None:
        card = ReportCard(student_id=student.id, term_id=term.id, class_id=student.class_id,
                          teacher_remark="", head_remark="")
        db.add(card)
        db.flush()
    elif card.published_at is None:
        card.class_id = student.class_id  # follows the student until it is published
    return card


def assessments_for(db: Session, term: Term, student_ids: list[int]) -> dict[tuple[int, int], Assessment]:
    if not student_ids:
        return {}
    rows = db.scalars(
        select(Assessment).where(Assessment.term_id == term.id, Assessment.student_id.in_(student_ids))
    )
    return {(a.student_id, a.subject_id): a for a in rows}


def is_complete(a: Assessment | None, kind: str) -> bool:
    if a is None:
        return False
    if kind == ReportType.DESCRIPTIVE:
        return bool(a.level)
    return a.class_score is not None and a.exam_score is not None


def class_progress(db: Session, cls: SchoolClass, term: Term) -> list[dict]:
    """One row per student: how much of the report is filled in, and whether it is published."""
    students = class_students(db, cls)
    ids = [s.id for s in students]
    marks = assessments_for(db, term, ids)
    cards = cards_for(db, term, ids)
    rows = []
    for s in students:
        card = cards.get(s.id)
        done = sum(1 for subj in cls.subjects if is_complete(marks.get((s.id, subj.id)), subj.kind))
        rows.append({
            "student": s,
            "done": done,
            "total": len(cls.subjects),
            "teacher_remark": bool(card and card.teacher_remark.strip()),
            "head_remark": bool(card and card.head_remark.strip()),
            "published": bool(card and card.published_at),
        })
    return rows


def _published(db: Session, term: Term, student_ids: list[int]) -> set[int]:
    return {sid for sid, card in cards_for(db, term, student_ids).items() if card.published_at}


def _parse_score(raw: str, maximum: int, what: str) -> float | None:
    raw = (raw or "").strip().replace(",", ".")
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        raise ServiceError(f"{what} must be a number.", 422) from None
    if not 0 <= value <= maximum:
        raise ServiceError(f"{what} must be between 0 and {maximum}.", 422)
    if round(value, 1) != value:
        raise ServiceError(f"{what} can have at most one decimal place.", 422)
    return value


def save_subject_sheet(
    db: Session, user: User, cls: SchoolClass, term: Term, subject: Subject, entries: dict[int, dict],
) -> dict[int, str]:
    """Save one subject's results for a class. Nothing is saved if any row is wrong.

    `entries` maps student id to the submitted fields. Returns {student_id: problem}
    for the rows that need fixing (empty when everything was saved).
    """
    if not can_enter_scores(user, cls):
        raise ServiceError("You do not take this class.", 403)
    if subject not in cls.subjects:
        raise ServiceError("This class does not take that subject.", 422)
    students = {s.id: s for s in class_students(db, cls)}
    locked = _published(db, term, list(students))
    class_max = profile(db).class_score_max
    exam_max = 100 - class_max
    existing = assessments_for(db, term, list(students))

    parsed, problems = {}, {}
    for sid, fields in entries.items():
        if sid not in students:
            continue
        try:
            if subject.kind == ReportType.DESCRIPTIVE:
                level = (fields.get("level") or "").strip() or None
                if level and level not in LEVEL_LABELS:
                    raise ServiceError("Choose a level from the list.", 422)
                values = {"level": level, "class_score": None, "exam_score": None}
            else:
                values = {
                    "class_score": _parse_score(fields.get("class_score", ""), class_max, "Class score"),
                    "exam_score": _parse_score(fields.get("exam_score", ""), exam_max, "Exam score"),
                    "level": None,
                }
            values["remark"] = (fields.get("remark") or "").strip()[:200]
        except ServiceError as exc:
            problems[sid] = exc.message
            continue
        current = existing.get((sid, subject.id))
        unchanged = current is not None and all(getattr(current, k) == v for k, v in values.items())
        blank = current is None and all(v in (None, "") for v in values.values())  # 0 is a score
        if unchanged or blank:
            continue
        if sid in locked:
            problems[sid] = "This report card is published. Ask the office to unpublish it first."
            continue
        parsed[sid] = values
    if problems:
        return problems
    for sid, values in parsed.items():
        row = existing.get((sid, subject.id))
        if row is None:
            row = Assessment(student_id=sid, term_id=term.id, subject_id=subject.id)
            db.add(row)
        for key, value in values.items():
            setattr(row, key, value)
        row.updated_by = user.id
    db.flush()
    return {}


def save_remarks(
    db: Session, user: User, cls: SchoolClass, term: Term, entries: dict[int, dict],
) -> dict[int, str]:
    """Save class teacher's and head's remarks. Each user only changes what they may write."""
    teacher_ok = can_write_teacher_remark(user, cls)
    head_ok = user.role == Role.ADMIN
    if not (teacher_ok or head_ok):
        raise ServiceError("Only the class teacher or the office can write remarks.", 403)
    students = {s.id: s for s in class_students(db, cls)}
    problems, changes = {}, []
    for sid, fields in entries.items():
        if sid not in students:
            continue
        card = card_for(db, students[sid], term)
        new = {}
        if teacher_ok and "teacher_remark" in fields:
            new["teacher_remark"] = fields["teacher_remark"].strip()[:1000]
        if head_ok and "head_remark" in fields:
            new["head_remark"] = fields["head_remark"].strip()[:1000]
        new = {k: v for k, v in new.items() if getattr(card, k) != v}
        if not new:
            continue
        if card.published_at:
            problems[sid] = "This report card is published. Unpublish it to change the remarks."
            continue
        changes.append((card, new))
    if problems:
        return problems
    for card, new in changes:
        for key, value in new.items():
            setattr(card, key, value)
    db.flush()
    return {}


def publish_class(db: Session, cls: SchoolClass, term: Term) -> int:
    """Let parents see the class's report cards. Refused while any result is missing."""
    students = class_students(db, cls)
    if not students:
        raise ServiceError("There are no students in this class.", 422)
    if not cls.subjects:
        raise ServiceError("Choose this class's subjects first.", 422)
    missing = [r for r in class_progress(db, cls, term) if r["done"] < r["total"]]
    if missing:
        names = ", ".join(r["student"].full_name for r in missing[:3])
        more = f" and {len(missing) - 3} more" if len(missing) > 3 else ""
        raise ServiceError(f"Some results are still missing: {names}{more}.", 409)
    now = utcnow()
    count = 0
    for s in students:
        card = card_for(db, s, term)
        if card.published_at is None:
            card.published_at = now
            count += 1
    db.flush()
    return count


def unpublish_class(db: Session, cls: SchoolClass, term: Term) -> None:
    for card in db.scalars(select(ReportCard).where(ReportCard.term_id == term.id, ReportCard.class_id == cls.id)):
        card.published_at = None
    db.flush()


def published_cards(db: Session, student: Student) -> list[ReportCard]:
    return list(
        db.scalars(
            select(ReportCard)
            .join(Term, Term.id == ReportCard.term_id)
            .where(ReportCard.student_id == student.id, ReportCard.published_at.is_not(None))
            .order_by(Term.starts_on.desc())
        )
    )


def build_report(db: Session, student: Student, term: Term) -> dict:
    """Everything the printed report card shows, ready for the template."""
    card = db.scalar(select(ReportCard).where(ReportCard.student_id == student.id, ReportCard.term_id == term.id))
    cls = (card.school_class if card and card.published_at else None) or student.school_class
    school = profile(db)
    class_max = school.class_score_max
    bands = grade_bands(db)
    marks = assessments_for(db, term, [student.id])
    report_type = cls.report_type if cls else ReportType.GRADED

    subject_list = class_subjects(cls) if cls else []
    # A result entered before a subject was taken off the class still belongs on the card.
    listed = {s.id for s in subject_list}
    extra = [a.subject for (_, sid), a in marks.items() if sid not in listed and a.subject.kind == report_type]
    subject_list += sorted(extra, key=lambda s: (s.position, s.name.lower()))

    rows = []
    for subj in subject_list:
        a = marks.get((student.id, subj.id))
        if report_type == ReportType.DESCRIPTIVE:
            rows.append({
                "subject": subj,
                "level": a.level if a else None,
                "level_label": LEVEL_LABELS.get(a.level) if a and a.level else None,
                "remark": a.remark if a else "",
            })
        else:
            total = None
            if a and a.class_score is not None and a.exam_score is not None:
                total = round(a.class_score + a.exam_score, 1)
            band = grade_for(total, bands)
            rows.append({
                "subject": subj,
                "class_score": a.class_score if a else None,
                "exam_score": a.exam_score if a else None,
                "total": total,
                "grade": band.grade if band else None,
                "remark": a.remark if a else "",
            })
    return {
        "school": school,
        "student": student,
        "term": term,
        "school_class": cls,
        "class_teacher": cls.class_teacher if cls else None,
        "report_type": report_type,
        "rows": rows,
        "attendance": attendance_in_term(db, student.id, term),
        "class_max": class_max,
        "exam_max": 100 - class_max,
        "bands": band_ranges(bands),
        "levels": LEVELS,
        "teacher_remark": card.teacher_remark if card else "",
        "head_remark": card.head_remark if card else "",
        "published": bool(card and card.published_at),
    }
