"""Portal pages for report cards: setup by the office, scores and remarks by teachers,
publishing, and the printable card for staff and parents."""

import re
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select

from . import fees, fees_pdf, report_pdf, reports, services
from .deps import DB
from .models import ReportType, Role, SchoolClass, Student, Subject, Term, User
from .web import AdminUser, ParentUser, check_csrf, render, web_user

router = APIRouter(prefix="/portal", include_in_schema=False)

StaffUser = Annotated[User, Depends(web_user(Role.ADMIN, Role.TEACHER))]


def not_found(request: Request, user: User):
    return render(request, "not_found.html", status_code=404, user=user)


def _date(value: str) -> date | None:
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def _int(value: str | None, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _staff_class(db, user: User, class_id: int) -> SchoolClass | None:
    cls = db.get(SchoolClass, class_id)
    return cls if cls is not None and reports.can_enter_scores(user, cls) else None


async def _form(request: Request) -> dict:
    """The submitted form, after its CSRF token is checked."""
    form = await request.form()
    await check_csrf(request, str(form.get("csrf", "")))
    return form


def _rows_from(form, prefix_fields: tuple[str, ...]) -> dict[int, dict]:
    """Collect fields named like "class_score-12" into {12: {"class_score": ...}}."""
    rows: dict[int, dict] = {}
    for key, value in form.multi_items():
        name, _, sid = key.rpartition("-")
        if name in prefix_fields and sid.isdigit():
            rows.setdefault(int(sid), {})[name] = str(value)
    return rows


# ------------------------------------------------------------ office setup


@router.get("/admin/school", response_class=HTMLResponse)
def school_page(request: Request, user: AdminUser, db: DB):
    school = reports.profile(db)
    db.commit()
    return render(request, "admin_school.html", user=user, school=school)


@router.post("/admin/school")
async def school_save(request: Request, user: AdminUser, db: DB):
    form = await _form(request)
    try:
        reports.save_profile(
            db,
            name=str(form.get("name", ""))[:120],
            address=str(form.get("address", ""))[:200],
            tagline=str(form.get("tagline", ""))[:200],
            head_name=str(form.get("head_name", ""))[:120],
            head_title=str(form.get("head_title", ""))[:60],
            class_score_max=_int(form.get("class_score_max"), -1),
            currency=str(form["currency"])[:8] if "currency" in form else None,
        )
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return render(request, "admin_school.html", status_code=exc.status, user=user,
                      school=reports.profile(db), error=exc.message)
    return RedirectResponse("/portal/admin/school?ok=school_saved", 303)


@router.get("/admin/terms", response_class=HTMLResponse)
def terms_page(request: Request, user: AdminUser, db: DB):
    return render(request, "admin_terms.html", user=user, terms=reports.terms(db),
                  school_days=reports.school_days)


@router.post("/admin/terms")
async def terms_add(
    request: Request, user: AdminUser, db: DB,
    academic_year: Annotated[str, Form()], name: Annotated[str, Form()],
    starts_on: Annotated[str, Form()], ends_on: Annotated[str, Form()], csrf: Annotated[str, Form()],
):
    await check_csrf(request, csrf)
    start, end = _date(starts_on), _date(ends_on)
    try:
        if not start or not end:
            raise services.ServiceError("Give the first and last day of the term.", 422)
        term = reports.save_term(db, academic_year=academic_year[:20], name=name[:40], starts_on=start, ends_on=end)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return render(request, "admin_terms.html", status_code=exc.status, user=user,
                      terms=reports.terms(db), school_days=reports.school_days, error=exc.message)
    return RedirectResponse(f"/portal/admin/terms/{term.id}?ok=term_saved", 303)


def _term_page(request, user, db, term, status_code=200, error=None):
    return render(request, "admin_term.html", status_code=status_code, user=user, term=term,
                  days=len(reports.school_days(term)), error=error)


@router.get("/admin/terms/{term_id}", response_class=HTMLResponse)
def term_page(request: Request, term_id: int, user: AdminUser, db: DB):
    term = db.get(Term, term_id)
    return _term_page(request, user, db, term) if term else not_found(request, user)


@router.post("/admin/terms/{term_id}")
async def term_save(
    request: Request, term_id: int, user: AdminUser, db: DB,
    academic_year: Annotated[str, Form()], name: Annotated[str, Form()],
    starts_on: Annotated[str, Form()], ends_on: Annotated[str, Form()], csrf: Annotated[str, Form()],
):
    await check_csrf(request, csrf)
    term = db.get(Term, term_id)
    if term is None:
        return not_found(request, user)
    start, end = _date(starts_on), _date(ends_on)
    try:
        if not start or not end:
            raise services.ServiceError("Give the first and last day of the term.", 422)
        reports.save_term(db, academic_year=academic_year[:20], name=name[:40], starts_on=start,
                          ends_on=end, term=term)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _term_page(request, user, db, db.get(Term, term_id), exc.status, exc.message)
    return RedirectResponse(f"/portal/admin/terms/{term.id}?ok=term_saved", 303)


@router.post("/admin/terms/{term_id}/holidays")
async def holiday_add(
    request: Request, term_id: int, user: AdminUser, db: DB,
    first_day: Annotated[str, Form()], csrf: Annotated[str, Form()],
    last_day: Annotated[str, Form()] = "", description: Annotated[str, Form()] = "",
):
    await check_csrf(request, csrf)
    term = db.get(Term, term_id)
    if term is None:
        return not_found(request, user)
    first = _date(first_day)
    last = _date(last_day) if last_day.strip() else None
    try:
        if not first or (last_day.strip() and not last):
            raise services.ServiceError("Give the day (or first and last day) with no school.", 422)
        reports.add_holiday(db, term, first, last, description)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _term_page(request, user, db, db.get(Term, term_id), exc.status, exc.message)
    return RedirectResponse(f"/portal/admin/terms/{term.id}?ok=holiday_added", 303)


@router.post("/admin/terms/{term_id}/holidays/{holiday_id}/delete")
async def holiday_delete(
    request: Request, term_id: int, holiday_id: int, user: AdminUser, db: DB, csrf: Annotated[str, Form()]
):
    await check_csrf(request, csrf)
    term = db.get(Term, term_id)
    if term is None:
        return not_found(request, user)
    for h in list(term.holidays):
        if h.id == holiday_id:
            term.holidays.remove(h)
    db.commit()
    return RedirectResponse(f"/portal/admin/terms/{term.id}?ok=holiday_removed", 303)


@router.get("/admin/subjects", response_class=HTMLResponse)
def subjects_page(request: Request, user: AdminUser, db: DB):
    return render(request, "admin_subjects.html", user=user, subjects=reports.subjects(db),
                  report_types=reports.REPORT_TYPES)


@router.post("/admin/subjects")
async def subjects_add(
    request: Request, user: AdminUser, db: DB,
    name: Annotated[str, Form()], kind: Annotated[str, Form()], csrf: Annotated[str, Form()],
    detail: Annotated[str, Form()] = "", position: Annotated[str, Form()] = "",
):
    await check_csrf(request, csrf)
    try:
        reports.create_subject(db, name=name[:80], detail=detail[:120], kind=kind, position=_int(position))
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return render(request, "admin_subjects.html", status_code=exc.status, user=user,
                      subjects=reports.subjects(db), report_types=reports.REPORT_TYPES, error=exc.message)
    return RedirectResponse("/portal/admin/subjects?ok=subject_added", 303)


@router.get("/admin/subjects/{subject_id}", response_class=HTMLResponse)
def subject_page(request: Request, subject_id: int, user: AdminUser, db: DB):
    subject = db.get(Subject, subject_id)
    if subject is None:
        return not_found(request, user)
    return render(request, "admin_subject.html", user=user, subject=subject, report_types=reports.REPORT_TYPES)


@router.post("/admin/subjects/{subject_id}")
async def subject_save(
    request: Request, subject_id: int, user: AdminUser, db: DB,
    name: Annotated[str, Form()], csrf: Annotated[str, Form()],
    detail: Annotated[str, Form()] = "", position: Annotated[str, Form()] = "",
):
    await check_csrf(request, csrf)
    subject = db.get(Subject, subject_id)
    if subject is None:
        return not_found(request, user)
    try:
        reports.update_subject(db, subject, name=name[:80], detail=detail[:120], position=_int(position))
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return render(request, "admin_subject.html", status_code=exc.status, user=user,
                      subject=db.get(Subject, subject_id), report_types=reports.REPORT_TYPES, error=exc.message)
    return RedirectResponse("/portal/admin/subjects?ok=subject_saved", 303)


def _class_page(request, user, db, cls, status_code=200, error=None):
    teachers = list(db.scalars(select(User).where(User.role == Role.TEACHER).order_by(User.full_name)))
    return render(
        request, "admin_class.html", status_code=status_code, user=user, cls=cls,
        teachers=teachers, subjects=reports.subjects(db), selected={s.id for s in cls.subjects},
        report_types=reports.REPORT_TYPES, error=error,
    )


@router.get("/admin/classes/{class_id}", response_class=HTMLResponse)
def class_page(request: Request, class_id: int, user: AdminUser, db: DB):
    cls = db.get(SchoolClass, class_id)
    return _class_page(request, user, db, cls) if cls else not_found(request, user)


@router.post("/admin/classes/{class_id}")
async def class_save(request: Request, class_id: int, user: AdminUser, db: DB):
    form = await _form(request)
    cls = db.get(SchoolClass, class_id)
    if cls is None:
        return not_found(request, user)
    report_type = str(form.get("report_type", ""))
    # Only the subjects of the chosen kind count; ticks left on the other list are ignored.
    kinds = {s.id: s.kind for s in reports.subjects(db)}
    subject_ids = [i for i in (_int(v, -1) for v in form.getlist("subject_ids")) if kinds.get(i) == report_type]
    try:
        reports.save_class_settings(
            db, cls, report_type=report_type,
            class_teacher_id=_int(form.get("class_teacher_id")) or None,
            subject_ids=subject_ids,
        )
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _class_page(request, user, db, db.get(SchoolClass, class_id), exc.status, exc.message)
    return RedirectResponse(f"/portal/admin/classes/{cls.id}?ok=class_saved", 303)


GRADING_ROWS = 10


def _grading_page(request, user, db, rows, status_code=200, error=None):
    rows = list(rows) + [None] * max(0, GRADING_ROWS - len(rows))
    return render(request, "admin_grading.html", status_code=status_code, user=user, rows=rows,
                  error=error, using_default=not db.scalar(select(reports.GradeBand.id)))


@router.get("/admin/grading", response_class=HTMLResponse)
def grading_page(request: Request, user: AdminUser, db: DB):
    return _grading_page(request, user, db, reports.grade_bands(db))


@router.post("/admin/grading")
async def grading_save(request: Request, user: AdminUser, db: DB):
    form = await _form(request)
    bands, bad = [], False
    for i in range(GRADING_ROWS):
        grade = str(form.get(f"grade-{i}", ""))[:8]
        label = str(form.get(f"label-{i}", ""))[:60]
        raw_min = str(form.get(f"min-{i}", "")).strip()
        if not (grade.strip() or label.strip() or raw_min):
            continue
        if not raw_min.isdigit():
            bad = True
        bands.append(reports.Band(_int(raw_min, -1), grade, label))
    try:
        if bad:
            raise services.ServiceError("Every grade needs its lowest score, a whole number from 0 to 100.", 422)
        reports.save_grade_bands(db, bands)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return _grading_page(request, user, db, bands, exc.status, exc.message)
    return RedirectResponse("/portal/admin/grading?ok=grading_saved", 303)


# ------------------------------------------------- report cards (office and teachers)


@router.get("/reports", response_class=HTMLResponse)
def reports_home(
    request: Request, user: StaffUser, db: DB, term_id: int | None = None, class_id: int | None = None
):
    terms = reports.terms(db)
    term = next((t for t in terms if t.id == term_id), None) or reports.current_term(db)
    classes = reports.classes_for(db, user)
    cls = next((c for c in classes if c.id == class_id), classes[0] if classes else None)
    progress = reports.class_progress(db, cls, term) if cls and term else []
    return render(
        request, "reports_home.html", user=user, terms=terms, term=term, classes=classes, cls=cls,
        progress=progress, subjects=reports.class_subjects(cls) if cls else [],
        complete=bool(progress) and all(r["done"] == r["total"] for r in progress) and bool(cls.subjects),
        published=sum(1 for r in progress if r["published"]),
        can_remark=bool(cls) and reports.can_write_teacher_remark(user, cls),
    )


def _sheet_context(db, cls, term, subject):
    students = reports.class_students(db, cls)
    ids = [s.id for s in students]
    marks = reports.assessments_for(db, term, ids)
    cards = reports.cards_for(db, term, ids)
    school = reports.profile(db)
    bands = reports.grade_bands(db)

    def saved_result(m):
        if m is None or m.class_score is None or m.exam_score is None:
            return None
        total = round(m.class_score + m.exam_score, 1)
        band = reports.grade_for(total, bands)
        return {"total": total, "grade": band.grade if band else ""}

    return {
        "cls": cls, "term": term, "subject": subject, "levels": reports.LEVELS,
        "class_max": school.class_score_max, "exam_max": 100 - school.class_score_max,
        "rows": [
            {"student": s, "mark": marks.get((s.id, subject.id)),
             "saved": saved_result(marks.get((s.id, subject.id))),
             "locked": bool(cards.get(s.id) and cards[s.id].published_at)}
            for s in students
        ],
    }


def _sheet_target(db, user, term_id, class_id, subject_id):
    term, cls, subject = db.get(Term, term_id), _staff_class(db, user, class_id), db.get(Subject, subject_id)
    if term is None or cls is None or subject is None or subject not in cls.subjects:
        return None
    return term, cls, subject


@router.get("/reports/{term_id}/{class_id}/subjects/{subject_id}", response_class=HTMLResponse)
def score_sheet(request: Request, term_id: int, class_id: int, subject_id: int, user: StaffUser, db: DB):
    target = _sheet_target(db, user, term_id, class_id, subject_id)
    if target is None:
        return not_found(request, user)
    term, cls, subject = target
    return render(request, "reports_sheet.html", user=user, submitted={}, problems={},
                  **_sheet_context(db, cls, term, subject))


@router.post("/reports/{term_id}/{class_id}/subjects/{subject_id}")
async def score_sheet_save(request: Request, term_id: int, class_id: int, subject_id: int, user: StaffUser, db: DB):
    form = await _form(request)
    target = _sheet_target(db, user, term_id, class_id, subject_id)
    if target is None:
        return not_found(request, user)
    term, cls, subject = target
    entries = _rows_from(form, ("class_score", "exam_score", "level", "remark"))
    problems = reports.save_subject_sheet(db, user, cls, term, subject, entries)
    if problems:
        db.rollback()
        return render(
            request, "reports_sheet.html", status_code=422, user=user, submitted=entries, problems=problems,
            error="Nothing was saved. Fix the rows marked below and save again.",
            **_sheet_context(db, cls, term, subject),
        )
    db.commit()
    return RedirectResponse(f"/portal/reports?term_id={term.id}&class_id={cls.id}&ok=scores_saved", 303)


def _remarks_context(db, user, cls, term):
    students = reports.class_students(db, cls)
    cards = reports.cards_for(db, term, [s.id for s in students])
    return {
        "cls": cls, "term": term,
        "teacher_ok": reports.can_write_teacher_remark(user, cls),
        "head_ok": user.role == Role.ADMIN,
        "rows": [{"student": s, "card": cards.get(s.id)} for s in students],
    }


@router.get("/reports/{term_id}/{class_id}/remarks", response_class=HTMLResponse)
def remarks_page(request: Request, term_id: int, class_id: int, user: StaffUser, db: DB):
    term, cls = db.get(Term, term_id), _staff_class(db, user, class_id)
    if term is None or cls is None:
        return not_found(request, user)
    ctx = _remarks_context(db, user, cls, term)
    if not (ctx["teacher_ok"] or ctx["head_ok"]):
        return not_found(request, user)
    return render(request, "reports_remarks.html", user=user, submitted={}, problems={}, **ctx)


@router.post("/reports/{term_id}/{class_id}/remarks")
async def remarks_save(request: Request, term_id: int, class_id: int, user: StaffUser, db: DB):
    form = await _form(request)
    term, cls = db.get(Term, term_id), _staff_class(db, user, class_id)
    if term is None or cls is None:
        return not_found(request, user)
    entries = _rows_from(form, ("teacher_remark", "head_remark"))
    try:
        problems = reports.save_remarks(db, user, cls, term, entries)
    except services.ServiceError:
        return not_found(request, user)
    if problems:
        db.rollback()
        return render(
            request, "reports_remarks.html", status_code=422, user=user, submitted=entries,
            problems=problems, error="Nothing was saved. Fix the rows marked below and save again.",
            **_remarks_context(db, user, cls, term),
        )
    db.commit()
    return RedirectResponse(f"/portal/reports?term_id={term.id}&class_id={cls.id}&ok=remarks_saved", 303)


@router.post("/reports/{term_id}/{class_id}/publish")
async def publish(request: Request, term_id: int, class_id: int, user: AdminUser, db: DB,
                  csrf: Annotated[str, Form()]):
    await check_csrf(request, csrf)
    term, cls = db.get(Term, term_id), db.get(SchoolClass, class_id)
    if term is None or cls is None:
        return not_found(request, user)
    try:
        reports.publish_class(db, cls, term)
        db.commit()
    except services.ServiceError as exc:
        db.rollback()
        return render(request, "reports_home.html", status_code=exc.status, user=user,
                      terms=reports.terms(db), term=term, classes=reports.classes_for(db, user), cls=cls,
                      progress=reports.class_progress(db, cls, term), subjects=reports.class_subjects(cls),
                      complete=False, published=0,
                      can_remark=True, error=exc.message)
    return RedirectResponse(f"/portal/reports?term_id={term.id}&class_id={cls.id}&ok=published", 303)


@router.post("/reports/{term_id}/{class_id}/unpublish")
async def unpublish(request: Request, term_id: int, class_id: int, user: AdminUser, db: DB,
                    csrf: Annotated[str, Form()]):
    await check_csrf(request, csrf)
    term, cls = db.get(Term, term_id), db.get(SchoolClass, class_id)
    if term is None or cls is None:
        return not_found(request, user)
    reports.unpublish_class(db, cls, term)
    db.commit()
    return RedirectResponse(f"/portal/reports?term_id={term.id}&class_id={cls.id}&ok=unpublished", 303)


def _card(db, student: Student, term: Term) -> dict:
    """The report card, with the student's fees for the same term."""
    card = reports.build_report(db, student, term)
    st = fees.statement(db, student, term)
    cur = card["school"].currency
    card["fees"] = st if st.billed or st.payments else None
    if card["fees"] is not None:
        due = st.balance
        card["fees_text"] = {
            "charges": fees.money(st.charges, cur),
            "balance": (f"{fees.money(due, cur)} to pay" if due > 0
                        else "Paid in full" if due == 0 else f"{fees.money(-due, cur)} in credit"),
        }
    return card


def _print(request, user, cards, back, back_label, pdf_url):
    response = render(request, "report_print.html", user=user, cards=cards, back=back,
                      back_label=back_label, pdf_url=pdf_url)
    response.headers["Cache-Control"] = "no-store"
    return response


def _pdf(cards: list[dict], user: User, *parts: str, with_bill: bool = True) -> Response:
    """The cards as a PDF download, named after what is in it. Each card is followed by
    the student's bill for the term, unless with_bill is False."""
    name = "-".join(re.sub(r"[^A-Za-z0-9]+", "-", p).strip("-") for p in parts if p).lower()
    school = cards[0]["school"] if cards else None

    def bill_page(pdf, card):
        if with_bill and card.get("fees") is not None:
            fees_pdf.add_statement_page(pdf, card["fees"], school)

    body = report_pdf.render(cards, staff=user.role != Role.PARENT, after_card=bill_page)
    return Response(body, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="report-card-{name}.pdf"',
        "Cache-Control": "no-store",
    })


@router.get("/reports/{term_id}/{class_id}/print", response_class=HTMLResponse)
def print_class(request: Request, term_id: int, class_id: int, user: StaffUser, db: DB):
    term, cls = db.get(Term, term_id), _staff_class(db, user, class_id)
    if term is None or cls is None:
        return not_found(request, user)
    cards = [_card(db, s, term) for s in reports.class_students(db, cls)]
    return _print(request, user, cards, f"/portal/reports?term_id={term.id}&class_id={cls.id}",
                  "Back to report cards", f"/portal/reports/{term.id}/{cls.id}/print.pdf")


@router.get("/reports/{term_id}/{class_id}/print.pdf")
def print_class_pdf(request: Request, term_id: int, class_id: int, user: StaffUser, db: DB, bill: int = 1):
    term, cls = db.get(Term, term_id), _staff_class(db, user, class_id)
    if term is None or cls is None:
        return not_found(request, user)
    cards = [_card(db, s, term) for s in reports.class_students(db, cls)]
    return _pdf(cards, user, cls.name, term.name, term.academic_year, with_bill=bool(bill))


def _staff_student(db, user, term_id, class_id, student_id):
    term, cls, student = db.get(Term, term_id), _staff_class(db, user, class_id), db.get(Student, student_id)
    if term is None or cls is None or student is None or student.class_id != cls.id:
        return None
    return term, cls, student


@router.get("/reports/{term_id}/{class_id}/students/{student_id:int}", response_class=HTMLResponse)
def print_student(request: Request, term_id: int, class_id: int, student_id: int, user: StaffUser, db: DB):
    found = _staff_student(db, user, term_id, class_id, student_id)
    if found is None:
        return not_found(request, user)
    term, cls, student = found
    return _print(request, user, [_card(db, student, term)],
                  f"/portal/reports?term_id={term.id}&class_id={cls.id}", "Back to report cards",
                  f"/portal/reports/{term.id}/{cls.id}/students/{student.id}.pdf")


@router.get("/reports/{term_id}/{class_id}/students/{student_id}.pdf")
def print_student_pdf(request: Request, term_id: int, class_id: int, student_id: int, user: StaffUser, db: DB,
                      bill: int = 1):
    found = _staff_student(db, user, term_id, class_id, student_id)
    if found is None:
        return not_found(request, user)
    term, _, student = found
    return _pdf([_card(db, student, term)], user, student.full_name, term.name, term.academic_year,
                with_bill=bool(bill))


# ------------------------------------------------------------------ parents


def _parent_card(db, user, student_id, term_id):
    """The child and term, only for the parent's own child and a published card."""
    student, term = db.get(Student, student_id), db.get(Term, term_id)
    if student is None or student.parent_id != user.id or term is None:
        return None
    if not any(c.term_id == term.id for c in reports.published_cards(db, student)):
        return None
    return student, term


@router.get("/children/{student_id}/reports/{term_id:int}", response_class=HTMLResponse)
def parent_report(request: Request, student_id: int, term_id: int, user: ParentUser, db: DB):
    found = _parent_card(db, user, student_id, term_id)
    if found is None:
        return not_found(request, user)
    student, term = found
    return _print(request, user, [_card(db, student, term)],
                  f"/portal/children/{student.id}", f"Back to {student.full_name}",
                  f"/portal/children/{student.id}/reports/{term.id}.pdf")


@router.get("/children/{student_id}/reports/{term_id}.pdf")
def parent_report_pdf(request: Request, student_id: int, term_id: int, user: ParentUser, db: DB, bill: int = 1):
    found = _parent_card(db, user, student_id, term_id)
    if found is None:
        return not_found(request, user)
    student, term = found
    return _pdf([_card(db, student, term)], user, student.full_name, term.name, term.academic_year,
                with_bill=bool(bill))
