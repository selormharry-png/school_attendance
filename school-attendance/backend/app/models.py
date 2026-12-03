from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """Stores datetimes as UTC and always returns timezone-aware UTC values."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime is not allowed")
        return value.astimezone(timezone.utc)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class Base(DeclarativeBase):
    pass


class Role:
    ADMIN = "admin"
    TEACHER = "teacher"
    PARENT = "parent"


class Kind:
    IN = "in"
    OUT = "out"


class ReportType:
    """How a class is assessed on its report card."""

    GRADED = "graded"  # class score + exam score, total and grade (e.g. JHS)
    DESCRIPTIVE = "descriptive"  # a level per learning area (e.g. nursery)


class_teachers = Table(
    "class_teachers",
    Base.metadata,
    Column("class_id", ForeignKey("school_classes.id", ondelete="CASCADE"), primary_key=True),
    Column("teacher_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)

class_subjects = Table(
    "class_subjects",
    Base.metadata,
    Column("class_id", ForeignKey("school_classes.id", ondelete="CASCADE"), primary_key=True),
    Column("subject_id", ForeignKey("subjects.id", ondelete="CASCADE"), primary_key=True),
)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(16), index=True)
    password_hash: Mapped[str] = mapped_column(String(100))
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Bumped on password change / reset so older login tokens stop working.
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    classes: Mapped[list["SchoolClass"]] = relationship(
        secondary=class_teachers, back_populates="teachers", order_by="SchoolClass.name"
    )
    children: Mapped[list["Student"]] = relationship(back_populates="parent")


class SchoolClass(Base):
    __tablename__ = "school_classes"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    report_type: Mapped[str] = mapped_column(String(12), default=ReportType.GRADED)
    # Writes the class teacher's remark and signs the report card.
    class_teacher_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    teachers: Mapped[list[User]] = relationship(
        secondary=class_teachers, back_populates="classes"
    )
    class_teacher: Mapped[User | None] = relationship(foreign_keys=[class_teacher_id])
    students: Mapped[list["Student"]] = relationship(back_populates="school_class")
    subjects: Mapped[list["Subject"]] = relationship(
        secondary=class_subjects, order_by="[Subject.position, Subject.name]"
    )


class Student(Base):
    __tablename__ = "students"

    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120))
    admission_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    parent_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    class_id: Mapped[int | None] = mapped_column(
        ForeignKey("school_classes.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # A student who has left keeps their records for the school's retention periods
    # (see retention.py), then they are deleted. They are in no class meanwhile.
    left_on: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    leaving_reason: Mapped[str] = mapped_column(String(40), default="")
    last_class: Mapped[str] = mapped_column(String(80), default="")

    parent: Mapped[User] = relationship(back_populates="children")
    school_class: Mapped[SchoolClass | None] = relationship(back_populates="students")
    records: Mapped[list["AttendanceRecord"]] = relationship(
        back_populates="student", cascade="all, delete-orphan"
    )


class AttendanceRecord(Base):
    __tablename__ = "attendance_records"
    __table_args__ = (UniqueConstraint("client_id", name="uq_attendance_client_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # Generated on the phone when the tick is made. Lets the server accept the
    # same record twice (a retried sync) without creating a duplicate.
    client_id: Mapped[str] = mapped_column(String(36))
    student_id: Mapped[int] = mapped_column(
        ForeignKey("students.id", ondelete="CASCADE"), index=True
    )
    class_id: Mapped[int | None] = mapped_column(
        ForeignKey("school_classes.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(3))  # "in" | "out"
    # When the tick happened on the device (may be offline), and when we got it.
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    source: Mapped[str] = mapped_column(String(10), default="tick")
    recorded_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    student: Mapped[Student] = relationship(back_populates="records")


# ------------------------------------------------------------ report cards


class SchoolProfile(Base):
    """The school's details printed on report cards. There is only ever one row."""

    __tablename__ = "school_profile"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    address: Mapped[str] = mapped_column(String(200), default="")
    tagline: Mapped[str] = mapped_column(String(200), default="")  # e.g. accreditations
    head_name: Mapped[str] = mapped_column(String(120), default="")
    head_title: Mapped[str] = mapped_column(String(60), default="Head Teacher")
    # Graded subjects: the class score is out of this, the exam out of the rest of 100.
    class_score_max: Mapped[int] = mapped_column(Integer, default=30)
    # Shown before amounts on bills and receipts.
    currency: Mapped[str] = mapped_column(String(8), default="GHS")
    # Staff arriving after this time (school time, HH:MM) plus the grace minutes are late.
    staff_start_time: Mapped[str] = mapped_column(String(5), default="07:30")
    staff_late_grace: Mapped[int] = mapped_column(Integer, default=0)
    # How long records are kept after a student leaves, in years (see retention.py).
    keep_attendance_years: Mapped[int] = mapped_column(Integer, default=2)
    keep_results_years: Mapped[int] = mapped_column(Integer, default=2)
    keep_fees_years: Mapped[int] = mapped_column(Integer, default=6)
    keep_audit_years: Mapped[int] = mapped_column(Integer, default=6)
    last_purge_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_purge_summary: Mapped[str] = mapped_column(String(500), default="")


class Term(Base):
    __tablename__ = "terms"
    __table_args__ = (UniqueConstraint("academic_year", "name", name="uq_term_year_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    academic_year: Mapped[str] = mapped_column(String(20))  # "2026 - 2027"
    name: Mapped[str] = mapped_column(String(40))  # "Term 1"
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)

    holidays: Mapped[list["Holiday"]] = relationship(
        back_populates="term", cascade="all, delete-orphan", order_by="Holiday.day"
    )


class Holiday(Base):
    """A weekday inside a term with no school (public holiday, mid-term break)."""

    __tablename__ = "holidays"
    __table_args__ = (UniqueConstraint("term_id", "day", name="uq_holiday_term_day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date)
    description: Mapped[str] = mapped_column(String(80), default="")

    term: Mapped[Term] = relationship(back_populates="holidays")


class Subject(Base):
    __tablename__ = "subjects"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    # Descriptive learning areas can list what they cover, e.g. "Phonics, Storytelling".
    detail: Mapped[str] = mapped_column(String(120), default="")
    kind: Mapped[str] = mapped_column(String(12), default=ReportType.GRADED)
    position: Mapped[int] = mapped_column(Integer, default=0)  # order on the report card


class GradeBand(Base):
    """A total of at least min_score (out of 100) earns this grade."""

    __tablename__ = "grade_bands"

    id: Mapped[int] = mapped_column(primary_key=True)
    min_score: Mapped[int] = mapped_column(Integer, unique=True)
    grade: Mapped[str] = mapped_column(String(8))
    label: Mapped[str] = mapped_column(String(60), default="")


class Assessment(Base):
    """One student's result in one subject for one term."""

    __tablename__ = "assessments"
    __table_args__ = (
        UniqueConstraint("student_id", "term_id", "subject_id", name="uq_assessment"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(
        ForeignKey("students.id", ondelete="CASCADE"), index=True
    )
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"), index=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"))
    class_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    exam_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    level: Mapped[str | None] = mapped_column(String(4), nullable=True)  # descriptive subjects
    remark: Mapped[str] = mapped_column(String(200), default="")
    updated_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    subject: Mapped[Subject] = relationship()


class ReportCard(Base):
    """The remarks on one student's report for one term, and whether parents can see it.

    The class is remembered here so an old report still shows the class the student
    was in that term, even after they move up."""

    __tablename__ = "report_cards"
    __table_args__ = (UniqueConstraint("student_id", "term_id", name="uq_report_card"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(
        ForeignKey("students.id", ondelete="CASCADE"), index=True
    )
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"), index=True)
    class_id: Mapped[int | None] = mapped_column(
        ForeignKey("school_classes.id", ondelete="SET NULL"), nullable=True, index=True
    )
    teacher_remark: Mapped[str] = mapped_column(Text, default="")
    head_remark: Mapped[str] = mapped_column(Text, default="")
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    school_class: Mapped[SchoolClass | None] = relationship()
    term: Mapped[Term] = relationship()


# -------------------------------------------------------------- school fees
# Money is stored in the smallest unit (pesewas), as whole numbers, so sums are exact.


class PaymentMethod:
    CASH = "cash"
    BANK = "bank"
    MOMO = "momo"
    CHEQUE = "cheque"
    OTHER = "other"


class FeeItem(Base):
    """One line of a class's fees for a term, e.g. "Tuition" or "PTA dues"."""

    __tablename__ = "fee_items"
    __table_args__ = (UniqueConstraint("term_id", "class_id", "name", name="uq_fee_item"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"), index=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("school_classes.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    amount: Mapped[int] = mapped_column(Integer)  # pesewas
    position: Mapped[int] = mapped_column(Integer, default=0)


class TermBill(Base):
    """A student owes the fees of this class for this term.

    The class is remembered so the bill stays the same after the student moves up."""

    __tablename__ = "term_bills"
    __table_args__ = (UniqueConstraint("student_id", "term_id", name="uq_term_bill"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), index=True)
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"), index=True)
    class_id: Mapped[int | None] = mapped_column(
        ForeignKey("school_classes.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    school_class: Mapped[SchoolClass | None] = relationship()
    term: Mapped[Term] = relationship()


class FeeAdjustment(Base):
    """A charge or discount for one student in one term (negative amount = discount)."""

    __tablename__ = "fee_adjustments"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), index=True)
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"), index=True)
    description: Mapped[str] = mapped_column(String(120))
    amount: Mapped[int] = mapped_column(Integer)  # pesewas, negative for a discount
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Payment(Base):
    """Money received for a student's fees. Never deleted: a mistake is voided, with a reason."""

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)  # also the receipt number
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), index=True)
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="RESTRICT"), index=True)
    amount: Mapped[int] = mapped_column(Integer)  # pesewas, always more than 0
    method: Mapped[str] = mapped_column(String(10))
    reference: Mapped[str] = mapped_column(String(80), default="")  # MoMo or bank reference
    payer: Mapped[str] = mapped_column(String(120), default="")
    paid_on: Mapped[date] = mapped_column(Date)
    received_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    voided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    voided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    void_reason: Mapped[str] = mapped_column(String(200), default="")

    student: Mapped[Student] = relationship()
    term: Mapped[Term] = relationship()
    receiver: Mapped[User | None] = relationship(foreign_keys=[received_by])


# ---------------------------------------------------------- staff attendance
# Clock-ins come from biometric devices at the school (ZKTeco-style "push"), or are
# added by the office. Fingerprints and faces stay on the device: the server only
# receives the staff member's number on the device and the time.


class Device(Base):
    """A clock-in terminal. Only approved devices may send clock-ins."""

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    serial: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80), default="")  # e.g. "Main gate"
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_ip: Mapped[str] = mapped_column(String(45), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class StaffMember(Base):
    """Someone who clocks in: a teacher (linked to their login) or other staff."""

    __tablename__ = "staff_members"

    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120))
    job_title: Mapped[str] = mapped_column(String(80), default="")
    # The user ID the person is enrolled under on the device(s).
    device_pin: Mapped[str | None] = mapped_column(String(20), unique=True, nullable=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), unique=True, nullable=True
    )
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    user: Mapped[User | None] = relationship()


class StaffClock(Base):
    """One scan on a device, or one entry added by the office."""

    __tablename__ = "staff_clocks"
    # A device sends the same scan again if it missed the server's reply.
    __table_args__ = (UniqueConstraint("device_id", "pin", "occurred_at", name="uq_staff_clock"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    staff_id: Mapped[int | None] = mapped_column(
        ForeignKey("staff_members.id", ondelete="SET NULL"), nullable=True, index=True
    )
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    pin: Mapped[str] = mapped_column(String(20), default="", index=True)
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    source: Mapped[str] = mapped_column(String(10))  # "device" | "manual"
    # Manual entries say which they are; device scans are worked out from the day's order.
    kind: Mapped[str | None] = mapped_column(String(3), nullable=True)  # "in" | "out"
    status: Mapped[int | None] = mapped_column(Integer, nullable=True)  # as sent by the device
    verify: Mapped[int | None] = mapped_column(Integer, nullable=True)  # fingerprint, face, card...
    note: Mapped[str] = mapped_column(String(200), default="")
    entered_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    staff: Mapped[StaffMember | None] = relationship()
    device: Mapped[Device | None] = relationship()


# ---------------------------------------------------------------- audit log


class AuditEvent(Base):
    """Who changed what, and when. Written automatically for every change made by a
    signed-in user (see audit.py); never changed or deleted from the portal."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor: Mapped[str] = mapped_column(String(200))  # name and email, kept if the account goes
    ip: Mapped[str] = mapped_column(String(45), default="")
    action: Mapped[str] = mapped_column(String(10))  # "added" | "changed" | "removed"
    kind: Mapped[str] = mapped_column(String(40), index=True)  # "payment", "student"...
    summary: Mapped[str] = mapped_column(String(500))
    details: Mapped[str] = mapped_column(Text, default="")


class LoginFailure(Base):
    """A wrong password from an internet address, to slow down someone trying many accounts."""

    __tablename__ = "login_failures"

    id: Mapped[int] = mapped_column(primary_key=True)
    ip: Mapped[str] = mapped_column(String(45), index=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class AssistantMessage(Base):
    """One turn of a conversation with the Help assistant. Kept for a day, then deleted."""

    __tablename__ = "assistant_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(10))  # "user" | "assistant"
    content: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
