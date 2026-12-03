"""School fees: fee items per class and term, bills, discounts, payments and balances.

Amounts are whole numbers of pesewas (1/100 of a cedi), so totals are always exact."""

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import reports
from .models import (
    FeeAdjustment,
    FeeItem,
    Payment,
    PaymentMethod,
    SchoolClass,
    Student,
    Term,
    TermBill,
    User,
    utcnow,
)
from .services import ServiceError

METHODS = {
    PaymentMethod.CASH: "Cash",
    PaymentMethod.MOMO: "Mobile Money",
    PaymentMethod.BANK: "Bank",
    PaymentMethod.CHEQUE: "Cheque",
    PaymentMethod.OTHER: "Other",
}

MAX_AMOUNT = 100_000_000_00  # 100 million: far above any fee, catches a slipped key


# --------------------------------------------------------------------- money


def parse_money(raw: str, what: str = "Amount", allow_negative: bool = False) -> int:
    """ "1,250.50" -> 125050 pesewas. Refuses anything that is not a plain amount."""
    text = (raw or "").strip().replace(",", "").replace(" ", "")
    for prefix in ("GHS", "GH₵", "₵"):
        text = text.removeprefix(prefix)
    if not re.fullmatch(r"-?\d+(\.\d{1,2})?", text):
        raise ServiceError(f"{what} must be an amount such as 250 or 1,250.50.", 422)
    negative = text.startswith("-")
    whole, _, cents = text.lstrip("-").partition(".")
    value = int(whole) * 100 + int(cents.ljust(2, "0") or 0)
    if negative:
        if not allow_negative:
            raise ServiceError(f"{what} cannot be negative.", 422)
        value = -value
    if abs(value) > MAX_AMOUNT:
        raise ServiceError(f"{what} is too large.", 422)
    return value


def money(pesewas: int, currency: str = "") -> str:
    """125050 -> "1,250.50" (or "GHS 1,250.50"). Negative amounts get a minus sign."""
    sign = "-" if pesewas < 0 else ""
    whole, cents = divmod(abs(pesewas), 100)
    text = f"{sign}{whole:,}.{cents:02d}"
    return f"{currency} {text}" if currency else text


def receipt_no(payment: Payment) -> str:
    return f"{payment.id:06d}"


# ----------------------------------------------------------------- fee items


def fee_items(db: Session, term: Term, cls: SchoolClass) -> list[FeeItem]:
    return list(db.scalars(
        select(FeeItem).where(FeeItem.term_id == term.id, FeeItem.class_id == cls.id)
        .order_by(FeeItem.position, FeeItem.name)
    ))


def add_fee_item(db: Session, term: Term, cls: SchoolClass, *, name: str, amount: str, position: int) -> FeeItem:
    name = name.strip()
    if not name:
        raise ServiceError("Give the fee a name, such as Tuition.", 422)
    value = parse_money(amount)
    if value == 0:
        raise ServiceError("A fee must be more than 0.", 422)
    if db.scalar(select(FeeItem.id).where(
        FeeItem.term_id == term.id, FeeItem.class_id == cls.id, func.lower(FeeItem.name) == name.lower()
    )):
        raise ServiceError(f"{cls.name} already has a fee called {name} this term.", 409)
    item = FeeItem(term_id=term.id, class_id=cls.id, name=name, amount=value, position=position)
    db.add(item)
    db.flush()
    return item


def update_fee_item(db: Session, item: FeeItem, *, name: str, amount: str, position: int) -> None:
    name = name.strip()
    if not name:
        raise ServiceError("Give the fee a name, such as Tuition.", 422)
    value = parse_money(amount)
    if value == 0:
        raise ServiceError("A fee must be more than 0.", 422)
    clash = db.scalar(select(FeeItem.id).where(
        FeeItem.term_id == item.term_id, FeeItem.class_id == item.class_id,
        func.lower(FeeItem.name) == name.lower(), FeeItem.id != item.id,
    ))
    if clash:
        raise ServiceError("Another fee in this class already has that name.", 409)
    item.name, item.amount, item.position = name, value, position


def copy_fee_items(db: Session, source: Term, target: Term, cls: SchoolClass) -> int:
    """Start a new term with last term's fees. Items that already exist are left alone."""
    existing = {i.name.lower() for i in fee_items(db, target, cls)}
    added = 0
    for item in fee_items(db, source, cls):
        if item.name.lower() not in existing:
            db.add(FeeItem(term_id=target.id, class_id=cls.id, name=item.name, amount=item.amount,
                           position=item.position))
            added += 1
    db.flush()
    return added


# --------------------------------------------------------------------- bills


def bill(db: Session, student: Student, term: Term) -> TermBill | None:
    return db.scalar(select(TermBill).where(TermBill.student_id == student.id, TermBill.term_id == term.id))


def bill_class(db: Session, cls: SchoolClass, term: Term) -> int:
    """Bill every student now in the class who has no bill for the term yet. Returns how many."""
    if not fee_items(db, term, cls):
        raise ServiceError("Add the class's fees for this term first.", 422)
    billed = set(db.scalars(select(TermBill.student_id).where(TermBill.term_id == term.id)))
    count = 0
    for s in reports.class_students(db, cls):
        if s.id not in billed:
            db.add(TermBill(student_id=s.id, term_id=term.id, class_id=cls.id))
            count += 1
    db.flush()
    return count


def remove_bill(db: Session, student: Student, term: Term) -> None:
    """Take a student off a term's fees (e.g. billed in the wrong class). Payments stay."""
    row = bill(db, student, term)
    if row is not None:
        db.delete(row)
        db.flush()


def add_adjustment(db: Session, user: User, student: Student, term: Term, *, description: str,
                   amount: str, kind: str) -> FeeAdjustment:
    description = description.strip()
    if not description:
        raise ServiceError("Say what the charge or discount is for.", 422)
    value = parse_money(amount)
    if value == 0:
        raise ServiceError("The amount must be more than 0.", 422)
    if kind not in ("charge", "discount"):
        raise ServiceError("Choose extra charge or discount.", 422)
    row = FeeAdjustment(student_id=student.id, term_id=term.id, description=description[:120],
                        amount=-value if kind == "discount" else value, created_by=user.id)
    db.add(row)
    db.flush()
    return row


# ------------------------------------------------------------------ payments


def record_payment(db: Session, user: User, student: Student, term: Term, *, amount: str, method: str,
                   paid_on: date | None, reference: str, payer: str) -> Payment:
    value = parse_money(amount)
    if value <= 0:
        raise ServiceError("The amount paid must be more than 0.", 422)
    if method not in METHODS:
        raise ServiceError("Choose how it was paid.", 422)
    if paid_on is None:
        raise ServiceError("Give the date it was paid.", 422)
    if paid_on > reports.today():
        raise ServiceError("The payment date cannot be in the future.", 422)
    if paid_on < reports.today() - timedelta(days=3 * 366):
        raise ServiceError("That date is more than three years ago. Check the year.", 422)
    if method in (PaymentMethod.MOMO, PaymentMethod.BANK, PaymentMethod.CHEQUE) and not reference.strip():
        raise ServiceError(f"Give the {METHODS[method]} reference, so the payment can be traced.", 422)
    payment = Payment(student_id=student.id, term_id=term.id, amount=value, method=method,
                      reference=reference.strip()[:80], payer=payer.strip()[:120], paid_on=paid_on,
                      received_by=user.id, void_reason="")
    db.add(payment)
    db.flush()
    return payment


def void_payment(db: Session, user: User, payment: Payment, reason: str) -> None:
    reason = reason.strip()
    if payment.voided_at is not None:
        raise ServiceError("This payment was already voided.", 409)
    if len(reason) < 3:
        raise ServiceError("Give the reason for voiding the payment.", 422)
    payment.voided_at = utcnow()
    payment.voided_by = user.id
    payment.void_reason = reason[:200]


# ------------------------------------------------------------------ accounts


@dataclass
class Statement:
    """A student's fees for one term: what is owed, what was paid, what is left."""

    student: Student
    term: Term
    school_class: SchoolClass | None
    billed: bool
    items: list[FeeItem] = field(default_factory=list)
    adjustments: list[FeeAdjustment] = field(default_factory=list)
    payments: list[Payment] = field(default_factory=list)  # including voided ones

    @property
    def charges(self) -> int:
        return sum(i.amount for i in self.items) + sum(a.amount for a in self.adjustments)

    @property
    def paid(self) -> int:
        return sum(p.amount for p in self.payments if p.voided_at is None)

    @property
    def balance(self) -> int:
        """Positive: still owed. Negative: paid more than the bill (credit)."""
        return self.charges - self.paid


def statement(db: Session, student: Student, term: Term) -> Statement:
    row = bill(db, student, term)
    cls = row.school_class if row else None
    items = fee_items(db, term, cls) if cls else []
    adjustments = list(db.scalars(
        select(FeeAdjustment).where(FeeAdjustment.student_id == student.id, FeeAdjustment.term_id == term.id)
        .order_by(FeeAdjustment.created_at)
    ))
    payments = list(db.scalars(
        select(Payment).where(Payment.student_id == student.id, Payment.term_id == term.id)
        .order_by(Payment.paid_on, Payment.id)
    ))
    return Statement(student=student, term=term, school_class=cls, billed=row is not None,
                     items=items, adjustments=adjustments, payments=payments)


def student_terms(db: Session, student: Student) -> list[Term]:
    """Every term with a bill, a charge or a payment for the student, newest first."""
    ids = set(db.scalars(select(TermBill.term_id).where(TermBill.student_id == student.id)))
    ids |= set(db.scalars(select(FeeAdjustment.term_id).where(FeeAdjustment.student_id == student.id)))
    ids |= set(db.scalars(select(Payment.term_id).where(Payment.student_id == student.id)))
    if not ids:
        return []
    return list(db.scalars(select(Term).where(Term.id.in_(ids)).order_by(Term.starts_on.desc())))


def account(db: Session, student: Student) -> list[Statement]:
    return [statement(db, student, t) for t in student_terms(db, student)]


def class_overview(db: Session, cls: SchoolClass, term: Term) -> list[Statement]:
    """A statement for every student in the class now, and anyone billed in it this term."""
    billed_ids = set(db.scalars(select(TermBill.student_id).where(TermBill.term_id == term.id,
                                                                  TermBill.class_id == cls.id)))
    current = {s.id: s for s in reports.class_students(db, cls)}
    others = (list(db.scalars(select(Student).where(Student.id.in_(billed_ids - set(current)))))
              if billed_ids - set(current) else [])
    students = sorted(list(current.values()) + others, key=lambda s: s.full_name.lower())
    return [statement(db, s, term) for s in students]


def arrears(db: Session, term: Term) -> list[dict]:
    """Every class with the students who still owe for the term, largest debts first."""
    out = []
    for cls in db.scalars(select(SchoolClass).order_by(SchoolClass.name)):
        owing = [st for st in class_overview(db, cls, term) if st.billed and st.balance > 0]
        if owing:
            owing.sort(key=lambda st: (-st.balance, st.student.full_name.lower()))
            out.append({"school_class": cls, "rows": owing, "total": sum(st.balance for st in owing)})
    return out


def payments_between(db: Session, first: date, last: date) -> list[Payment]:
    """Payments received in a date range, for the office's daily takings."""
    return list(db.scalars(
        select(Payment).where(Payment.paid_on >= first, Payment.paid_on <= last)
        .order_by(Payment.paid_on, Payment.id)
    ))
