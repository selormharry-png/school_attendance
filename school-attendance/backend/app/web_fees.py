"""Portal pages for school fees: the office sets fees, bills classes and records payments;
parents see each child's statement and download receipts."""

import re
from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select

from . import fees, fees_pdf, reports, services
from .deps import DB
from .models import FeeAdjustment, FeeItem, Payment, Role, SchoolClass, Student, Term, TermBill, User
from .web import AdminUser, check_csrf, render, web_user

router = APIRouter(prefix="/portal", include_in_schema=False)

AdminOrParent = Annotated[User, Depends(web_user(Role.ADMIN, Role.PARENT))]
ParentUser = Annotated[User, Depends(web_user(Role.PARENT))]


def not_found(request: Request, user: User):
    return render(request, "not_found.html", status_code=404, user=user)


def _date(value: str) -> date | None:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _pdf(body: bytes, name: str) -> Response:
    safe = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower()
    return Response(body, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{safe}.pdf"',
        "Cache-Control": "no-store",
    })


def _pick_term(db, term_id: int | None) -> tuple[list[Term], Term | None]:
    terms = reports.terms(db)
    return terms, next((t for t in terms if t.id == term_id), None) or reports.current_term(db)


# ------------------------------------------------------- fees for a class


def _fees_page(request, user, db, term_id=None, class_id=None, status_code=200, error=None):
    terms, term = _pick_term(db, term_id)
    classes = list(db.scalars(select(SchoolClass).order_by(SchoolClass.name)))
    cls = next((c for c in classes if c.id == class_id), classes[0] if classes else None)
    items = fees.fee_items(db, term, cls) if term and cls else []
    overview = fees.class_overview(db, cls, term) if term and cls else []
    earlier = [t for t in terms if term and t.starts_on < term.starts_on]
    return render(
        request, "admin_fees.html", status_code=status_code, user=user, terms=terms, term=term,
        classes=classes, cls=cls, items=items, overview=overview, earlier=earlier,
        unbilled=[st for st in overview if not st.billed and st.student.class_id == (cls.id if cls else None)],
        total_fees=sum(i.amount for i in items), money=fees.money, currency=reports.profile(db).currency,
        error=error,
    )


def _back(term: Term, cls: SchoolClass, ok: str) -> RedirectResponse:
    return RedirectResponse(f"/portal/admin/fees?term_id={term.id}&class_id={cls.id}&ok={ok}", 303)


@router.get("/admin/fees", response_class=HTMLResponse)
def fees_home(request: Request, user: AdminUser, db: DB, term_id: int | None = None, class_id: int | None = None):
    return _fees_page(request, user, db, term_id, class_id)


def _term_class(db, term_id, class_id):
    term, cls = db.get(Term, term_id), db.get(SchoolClass, class_id)
    return (term, cls) if term and cls else (None, None)


@router.post("/admin/fees/{term_id}/{class_id}/items")
async def fee_item_add(
    request: Request, term_id: int, class_id: int, user: AdminUser, db: DB,
    name: Annotated[str, Form()], amount: Annotated[str, Form()], csrf: Annotated[str, Form()],
    position: Annotated[str, Form()] = "",
):
    await check_csrf(request, csrf)
    term, cls = _term_class(db, term_id, class_id)
    if term is None:
        return not_found(request, user)
    try:
        fees.add_fee_item(db, term, cls, name=name[:80], amount=amount[:20], position=_int(position))
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _fees_page(request, user, db, term_id, class_id, exc.status, exc.message)
    return _back(term, cls, "fee_added")


@router.post("/admin/fees/{term_id}/{class_id}/items/{item_id}")
async def fee_item_save(
    request: Request, term_id: int, class_id: int, item_id: int, user: AdminUser, db: DB,
    name: Annotated[str, Form()], amount: Annotated[str, Form()], csrf: Annotated[str, Form()],
    position: Annotated[str, Form()] = "",
):
    await check_csrf(request, csrf)
    term, cls = _term_class(db, term_id, class_id)
    item = db.get(FeeItem, item_id)
    if term is None or item is None or item.term_id != term.id or item.class_id != cls.id:
        return not_found(request, user)
    try:
        fees.update_fee_item(db, item, name=name[:80], amount=amount[:20], position=_int(position))
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _fees_page(request, user, db, term_id, class_id, exc.status, exc.message)
    return _back(term, cls, "fee_saved")


@router.post("/admin/fees/{term_id}/{class_id}/items/{item_id}/delete")
async def fee_item_delete(
    request: Request, term_id: int, class_id: int, item_id: int, user: AdminUser, db: DB,
    csrf: Annotated[str, Form()],
):
    await check_csrf(request, csrf)
    term, cls = _term_class(db, term_id, class_id)
    item = db.get(FeeItem, item_id)
    if term is None or item is None or item.term_id != term.id or item.class_id != cls.id:
        return not_found(request, user)
    db.delete(item)
    db.commit()
    return _back(term, cls, "fee_removed")


@router.post("/admin/fees/{term_id}/{class_id}/copy")
async def fee_items_copy(
    request: Request, term_id: int, class_id: int, user: AdminUser, db: DB,
    from_term_id: Annotated[int, Form()], csrf: Annotated[str, Form()],
):
    await check_csrf(request, csrf)
    term, cls = _term_class(db, term_id, class_id)
    source = db.get(Term, from_term_id)
    if term is None or source is None:
        return not_found(request, user)
    fees.copy_fee_items(db, source, term, cls)
    db.commit()
    return _back(term, cls, "fees_copied")


@router.post("/admin/fees/{term_id}/{class_id}/bill")
async def bill_class(
    request: Request, term_id: int, class_id: int, user: AdminUser, db: DB, csrf: Annotated[str, Form()],
):
    await check_csrf(request, csrf)
    term, cls = _term_class(db, term_id, class_id)
    if term is None:
        return not_found(request, user)
    try:
        fees.bill_class(db, cls, term)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _fees_page(request, user, db, term_id, class_id, exc.status, exc.message)
    return _back(term, cls, "class_billed")


# ------------------------------------------------------- a student's account


def _account_page(request, user, db, student, term_id=None, status_code=200, error=None, form=None):
    terms, term = _pick_term(db, term_id)
    st = fees.statement(db, student, term) if term else None
    names = {u.id: u.full_name for u in db.scalars(select(User).where(User.role == Role.ADMIN))}
    return render(
        request, "admin_fee_account.html", status_code=status_code, user=user, student=student,
        terms=terms, term=term, st=st, history=fees.account(db, student), money=fees.money,
        currency=reports.profile(db).currency, methods=fees.METHODS, staff_names=names,
        receipt_no=fees.receipt_no, today=reports.today(), form=form or {}, error=error,
    )


@router.get("/admin/fees/students/{student_id}", response_class=HTMLResponse)
def account_page(request: Request, student_id: int, user: AdminUser, db: DB, term_id: int | None = None):
    student = db.get(Student, student_id)
    return _account_page(request, user, db, student, term_id) if student else not_found(request, user)


def _student_term(db, student_id, term_id):
    student, term = db.get(Student, student_id), db.get(Term, term_id)
    return (student, term) if student and term else (None, None)


def _to_account(student: Student, term: Term, ok: str, extra: str = "") -> RedirectResponse:
    return RedirectResponse(f"/portal/admin/fees/students/{student.id}?term_id={term.id}&ok={ok}{extra}", 303)


@router.post("/admin/fees/students/{student_id}/{term_id}/payments")
async def payment_add(request: Request, student_id: int, term_id: int, user: AdminUser, db: DB):
    form = await request.form()
    await check_csrf(request, str(form.get("csrf", "")))
    student, term = _student_term(db, student_id, term_id)
    if student is None:
        return not_found(request, user)
    fields = {k: str(form.get(k, ""))[:120] for k in ("amount", "method", "paid_on", "reference", "payer")}
    try:
        payment = fees.record_payment(
            db, user, student, term, amount=fields["amount"][:20], method=fields["method"],
            paid_on=_date(fields["paid_on"]), reference=fields["reference"], payer=fields["payer"],
        )
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _account_page(request, user, db, student, term_id, exc.status, exc.message, form=fields)
    return _to_account(student, term, "payment_recorded", f"&receipt={payment.id}")


@router.get("/admin/fees/payments/{payment_id}/void", response_class=HTMLResponse)
def payment_void_page(request: Request, payment_id: int, user: AdminUser, db: DB):
    payment = db.get(Payment, payment_id)
    if payment is None:
        return not_found(request, user)
    return render(request, "admin_payment_void.html", user=user, payment=payment, money=fees.money,
                  currency=reports.profile(db).currency, receipt_no=fees.receipt_no, methods=fees.METHODS)


@router.post("/admin/fees/payments/{payment_id}/void")
async def payment_void(
    request: Request, payment_id: int, user: AdminUser, db: DB,
    reason: Annotated[str, Form()], csrf: Annotated[str, Form()],
):
    await check_csrf(request, csrf)
    payment = db.get(Payment, payment_id)
    if payment is None:
        return not_found(request, user)
    try:
        fees.void_payment(db, user, payment, reason)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return render(request, "admin_payment_void.html", status_code=exc.status, user=user, payment=payment,
                      money=fees.money, currency=reports.profile(db).currency, receipt_no=fees.receipt_no,
                      methods=fees.METHODS, error=exc.message)
    return _to_account(payment.student, payment.term, "payment_voided")


@router.post("/admin/fees/students/{student_id}/{term_id}/adjustments")
async def adjustment_add(
    request: Request, student_id: int, term_id: int, user: AdminUser, db: DB,
    description: Annotated[str, Form()], amount: Annotated[str, Form()], kind: Annotated[str, Form()],
    csrf: Annotated[str, Form()],
):
    await check_csrf(request, csrf)
    student, term = _student_term(db, student_id, term_id)
    if student is None:
        return not_found(request, user)
    try:
        fees.add_adjustment(db, user, student, term, description=description, amount=amount[:20], kind=kind)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _account_page(request, user, db, student, term_id, exc.status, exc.message)
    return _to_account(student, term, "adjustment_added")


@router.post("/admin/fees/students/{student_id}/{term_id}/adjustments/{adjustment_id}/delete")
async def adjustment_delete(
    request: Request, student_id: int, term_id: int, adjustment_id: int, user: AdminUser, db: DB,
    csrf: Annotated[str, Form()],
):
    await check_csrf(request, csrf)
    student, term = _student_term(db, student_id, term_id)
    adj = db.get(FeeAdjustment, adjustment_id)
    if student is None or adj is None or adj.student_id != student.id or adj.term_id != term.id:
        return not_found(request, user)
    db.delete(adj)
    db.commit()
    return _to_account(student, term, "adjustment_removed")


@router.post("/admin/fees/students/{student_id}/{term_id}/bill")
async def bill_student(
    request: Request, student_id: int, term_id: int, user: AdminUser, db: DB, csrf: Annotated[str, Form()],
):
    await check_csrf(request, csrf)
    student, term = _student_term(db, student_id, term_id)
    if student is None:
        return not_found(request, user)
    if student.school_class is None:
        return _account_page(request, user, db, student, term_id, 422, "Put the student in a class first.")
    if fees.bill(db, student, term) is None:
        db.add(TermBill(student_id=student.id, term_id=term.id, class_id=student.class_id))
        db.commit()
    return _to_account(student, term, "student_billed")


@router.post("/admin/fees/students/{student_id}/{term_id}/unbill")
async def unbill_student(
    request: Request, student_id: int, term_id: int, user: AdminUser, db: DB, csrf: Annotated[str, Form()],
):
    await check_csrf(request, csrf)
    student, term = _student_term(db, student_id, term_id)
    if student is None:
        return not_found(request, user)
    fees.remove_bill(db, student, term)
    db.commit()
    return _to_account(student, term, "student_unbilled")


# --------------------------------------------------- arrears and takings


@router.get("/admin/fees/arrears", response_class=HTMLResponse)
def arrears_page(request: Request, user: AdminUser, db: DB, term_id: int | None = None):
    terms, term = _pick_term(db, term_id)
    groups = fees.arrears(db, term) if term else []
    return render(request, "admin_arrears.html", user=user, terms=terms, term=term, groups=groups,
                  grand_total=sum(g["total"] for g in groups), money=fees.money,
                  currency=reports.profile(db).currency)


@router.get("/admin/fees/arrears/{term_id}.pdf")
def arrears_pdf(request: Request, term_id: int, user: AdminUser, db: DB):
    term = db.get(Term, term_id)
    if term is None:
        return not_found(request, user)
    body = fees_pdf.arrears(fees.arrears(db, term), term, reports.profile(db))
    return _pdf(body, f"fees-owed-{term.name}-{term.academic_year}")


@router.get("/admin/fees/payments", response_class=HTMLResponse)
def payments_page(request: Request, user: AdminUser, db: DB, first: str = "", last: str = ""):
    today = reports.today()
    last_day = _date(last) or today
    first_day = _date(first) or last_day
    if first_day > last_day:
        first_day, last_day = last_day, first_day
    if (last_day - first_day).days > 366:
        first_day = last_day - timedelta(days=366)
    rows = fees.payments_between(db, first_day, last_day)
    totals: dict[str, int] = {}
    for p in rows:
        if p.voided_at is None:
            totals[p.method] = totals.get(p.method, 0) + p.amount
    return render(request, "admin_payments.html", user=user, rows=rows, first=first_day, last=last_day,
                  totals=totals, total=sum(totals.values()), money=fees.money, methods=fees.METHODS,
                  currency=reports.profile(db).currency, receipt_no=fees.receipt_no)


# ------------------------------------------------------- PDFs and parents


def _may_see(user: User, student: Student) -> bool:
    return user.role == Role.ADMIN or student.parent_id == user.id


@router.get("/fees/receipts/{payment_id}.pdf")
def receipt_pdf(request: Request, payment_id: int, user: AdminOrParent, db: DB):
    payment = db.get(Payment, payment_id)
    if payment is None or not _may_see(user, payment.student):
        return not_found(request, user)
    st = fees.statement(db, payment.student, payment.term)
    body = fees_pdf.receipt(payment, st, reports.profile(db),
                            payment.receiver.full_name if payment.receiver else "")
    return _pdf(body, f"receipt-{fees.receipt_no(payment)}")


@router.get("/fees/statements/{student_id}/{term_id}.pdf")
def statement_pdf(request: Request, student_id: int, term_id: int, user: AdminOrParent, db: DB):
    student, term = _student_term(db, student_id, term_id)
    if student is None or not _may_see(user, student):
        return not_found(request, user)
    body = fees_pdf.statements([fees.statement(db, student, term)], reports.profile(db))
    return _pdf(body, f"fees-{student.full_name}-{term.name}-{term.academic_year}")


@router.get("/admin/fees/{term_id}/{class_id}/statements.pdf")
def class_statements_pdf(request: Request, term_id: int, class_id: int, user: AdminUser, db: DB):
    term, cls = _term_class(db, term_id, class_id)
    if term is None:
        return not_found(request, user)
    sts = [st for st in fees.class_overview(db, cls, term) if st.billed]
    return _pdf(fees_pdf.statements(sts, reports.profile(db)), f"fees-{cls.name}-{term.name}-{term.academic_year}")


@router.get("/children/{student_id}/fees", response_class=HTMLResponse)
def child_fees(request: Request, student_id: int, user: ParentUser, db: DB):
    student = db.get(Student, student_id)
    if student is None or student.parent_id != user.id:
        return not_found(request, user)
    siblings = sorted(user.children, key=lambda s: s.full_name.lower())
    return render(request, "child_fees.html", user=user, student=student, history=fees.account(db, student),
                  siblings=siblings,
                  money=fees.money, currency=reports.profile(db).currency, methods=fees.METHODS,
                  receipt_no=fees.receipt_no)
