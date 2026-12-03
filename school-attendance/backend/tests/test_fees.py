"""School fees: amounts, fee items, bills, discounts, payments, voiding, PDFs and access."""

import re
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import fees, fees_pdf, reports, services
from app.main import app
from app.models import Payment, TermBill
from tests.test_web import page_csrf, web_login


def pdf_pages(body: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page[^s]", body))


@pytest.fixture
def billed(db, school):
    """Term 1 with two fees for Basic 4A, and the class billed (Kofi Test and Abena Test)."""
    start = reports.today() - timedelta(days=reports.today().weekday(), weeks=2)
    term = reports.save_term(db, academic_year="2026 - 2027", name="Term 1", starts_on=start,
                             ends_on=start + timedelta(weeks=12))
    fees.add_fee_item(db, term, school.class_a, name="Tuition", amount="1,200", position=0)
    fees.add_fee_item(db, term, school.class_a, name="PTA dues", amount="50.50", position=1)
    assert fees.bill_class(db, school.class_a, term) == 2
    db.commit()
    return SimpleNamespace(term=term)


def pay(db, school, billed, amount="500", method="cash", reference="", student=None, **kw):
    p = fees.record_payment(db, school.admin, student or school.s1, billed.term, amount=amount, method=method,
                            paid_on=kw.get("paid_on", reports.today()), reference=reference, payer="Parent One")
    db.commit()
    return p


# ------------------------------------------------------------------ amounts


@pytest.mark.parametrize("raw, pesewas", [
    ("1200", 120000), ("1,200", 120000), ("1,250.50", 125050), ("0.5", 50), ("GHS 20", 2000), (" 7.05 ", 705),
])
def test_amounts_are_read_exactly(raw, pesewas):
    assert fees.parse_money(raw) == pesewas


@pytest.mark.parametrize("raw", ["", "abc", "1.234", "-5", "12,5.5.5", "1e3"])
def test_bad_amounts_are_refused(raw):
    with pytest.raises(services.ServiceError):
        fees.parse_money(raw)


def test_amounts_are_shown_with_two_decimals():
    assert fees.money(125050) == "1,250.50"
    assert fees.money(-2000, "GHS") == "GHS -20.00"
    assert fees.money(5) == "0.05"


# ------------------------------------------------------------- bills, items


def test_a_billed_student_owes_the_class_fees(db, school, billed):
    st = fees.statement(db, school.s1, billed.term)
    assert st.billed and st.charges == 125050 and st.paid == 0 and st.balance == 125050
    assert [i.name for i in st.items] == ["Tuition", "PTA dues"]
    # Billing again adds nobody twice.
    assert fees.bill_class(db, school.class_a, billed.term) == 0


def test_changing_a_fee_changes_every_bill_but_no_payment(db, school, billed):
    p = pay(db, school, billed, "200")
    item = fees.fee_items(db, billed.term, school.class_a)[0]
    fees.update_fee_item(db, item, name="Tuition", amount="1000", position=0)
    db.commit()
    st = fees.statement(db, school.s1, billed.term)
    assert st.charges == 105050 and st.paid == 20000 and p.amount == 20000


def test_fee_names_are_unique_per_class_and_term(db, school, billed):
    with pytest.raises(services.ServiceError, match="already has a fee"):
        fees.add_fee_item(db, billed.term, school.class_a, name="tuition", amount="1", position=0)
    with pytest.raises(services.ServiceError, match="more than 0"):
        fees.add_fee_item(db, billed.term, school.class_a, name="Books", amount="0", position=0)


def test_a_bill_keeps_its_class_after_the_student_moves_up(db, school, billed):
    school.s1.class_id = school.class_b.id
    db.commit()
    st = fees.statement(db, school.s1, billed.term)
    assert st.school_class.id == school.class_a.id and st.charges == 125050


def test_billing_needs_fees_first(db, school, billed):
    with pytest.raises(services.ServiceError, match="fees for this term first"):
        fees.bill_class(db, school.class_b, billed.term)


def test_copying_fees_from_an_earlier_term(db, school, billed):
    t2 = reports.save_term(db, academic_year="2026 - 2027", name="Term 2",
                           starts_on=billed.term.ends_on + timedelta(days=14),
                           ends_on=billed.term.ends_on + timedelta(days=90))
    assert fees.copy_fee_items(db, billed.term, t2, school.class_a) == 2
    assert fees.copy_fee_items(db, billed.term, t2, school.class_a) == 0
    assert sum(i.amount for i in fees.fee_items(db, t2, school.class_a)) == 125050


def test_discounts_and_extra_charges(db, school, billed):
    fees.add_adjustment(db, school.admin, school.s1, billed.term, description="Sibling discount", amount="100",
                        kind="discount")
    fees.add_adjustment(db, school.admin, school.s1, billed.term, description="Lost textbook", amount="25",
                        kind="charge")
    db.commit()
    assert fees.statement(db, school.s1, billed.term).charges == 125050 - 10000 + 2500
    assert fees.statement(db, school.s2, billed.term).charges == 125050  # only that student


# ------------------------------------------------------------------ payments


def test_payments_lower_the_balance_and_overpaying_gives_credit(db, school, billed):
    pay(db, school, billed, "1000")
    pay(db, school, billed, "300", method="momo", reference="MP240915.1234")
    st = fees.statement(db, school.s1, billed.term)
    assert st.paid == 130000 and st.balance == -4950


def test_payments_need_a_reference_for_momo_bank_and_cheque(db, school, billed):
    for method in ("momo", "bank", "cheque"):
        with pytest.raises(services.ServiceError, match="reference"):
            pay(db, school, billed, method=method)
    with pytest.raises(services.ServiceError, match="future"):
        pay(db, school, billed, paid_on=reports.today() + timedelta(days=1))
    with pytest.raises(services.ServiceError):
        pay(db, school, billed, amount="0")
    with pytest.raises(services.ServiceError):
        pay(db, school, billed, method="bitcoin")


def test_a_voided_payment_stays_on_record_but_does_not_count(db, school, billed):
    p = pay(db, school, billed, "500")
    with pytest.raises(services.ServiceError, match="reason"):
        fees.void_payment(db, school.admin, p, "")
    fees.void_payment(db, school.admin, p, "Entered twice")
    db.commit()
    st = fees.statement(db, school.s1, billed.term)
    assert st.paid == 0 and st.balance == 125050 and len(st.payments) == 1
    with pytest.raises(services.ServiceError, match="already"):
        fees.void_payment(db, school.admin, p, "Again")


def test_taking_a_student_off_a_term_keeps_payments(db, school, billed):
    pay(db, school, billed, "500")
    fees.remove_bill(db, school.s1, billed.term)
    db.commit()
    st = fees.statement(db, school.s1, billed.term)
    assert not st.billed and st.charges == 0 and st.paid == 50000 and st.balance == -50000


def test_arrears_list_who_owes_most_first(db, school, billed):
    pay(db, school, billed, "1250.50")  # Kofi pays in full
    pay(db, school, billed, "50", student=school.s2)
    groups = fees.arrears(db, billed.term)
    assert len(groups) == 1 and [st.student.full_name for st in groups[0]["rows"]] == ["Abena Test"]
    assert groups[0]["total"] == 120050


# ---------------------------------------------------------------------- PDFs


def test_receipt_statement_and_arrears_pdfs(db, school, billed):
    p = pay(db, school, billed, "500")
    school_profile = reports.profile(db)
    st = fees.statement(db, school.s1, billed.term)
    assert pdf_pages(fees_pdf.receipt(p, st, school_profile, "Head Admin")) == 1
    assert pdf_pages(fees_pdf.statements([st, fees.statement(db, school.s2, billed.term)], school_profile)) == 2
    assert pdf_pages(fees_pdf.arrears(fees.arrears(db, billed.term), billed.term, school_profile)) >= 1
    fees.void_payment(db, school.admin, p, "Wrong student – “sorry” 😀")
    assert pdf_pages(fees_pdf.receipt(p, st, school_profile, "")) == 1
    assert pdf_pages(fees_pdf.arrears([], billed.term, school_profile)) == 1


# -------------------------------------------------------------------- portal


def test_the_office_sets_fees_bills_and_records_a_payment_in_the_portal(client, db, school):
    start = reports.today() - timedelta(days=7)
    term = reports.save_term(db, academic_year="2026 - 2027", name="Term 1", starts_on=start,
                             ends_on=start + timedelta(weeks=12))
    db.commit()
    web_login(client, "admin@school.example.com")
    token = page_csrf(client, "/portal/admin/fees")
    base = f"/portal/admin/fees/{term.id}/{school.class_a.id}"
    r = client.post(f"{base}/items", data={"csrf": token, "name": "Tuition", "amount": "1,200.00", "position": "0"})
    assert r.headers["location"].endswith("ok=fee_added")
    page = client.get(f"/portal/admin/fees?term_id={term.id}&class_id={school.class_a.id}").text
    assert "Bill 2 students" in page and "1,200.00" in page
    assert client.post(f"{base}/bill", data={"csrf": token}).headers["location"].endswith("ok=class_billed")
    assert db.scalar(select(func.count()).select_from(TermBill)) == 2

    account = f"/portal/admin/fees/students/{school.s1.id}"
    r = client.post(f"{account}/{term.id}/payments", data={
        "csrf": token, "amount": "700", "method": "momo", "reference": "", "paid_on": reports.today().isoformat(),
        "payer": "Parent One",
    })
    assert r.status_code == 422 and "reference" in r.text and 'value="700"' in r.text  # form kept
    r = client.post(f"{account}/{term.id}/payments", data={
        "csrf": token, "amount": "700", "method": "momo", "reference": "MP1234", "paid_on": reports.today().isoformat(),
        "payer": "Parent One",
    })
    payment = db.scalar(select(Payment))
    assert r.headers["location"].endswith(f"ok=payment_recorded&receipt={payment.id}")
    page = client.get(r.headers["location"]).text
    assert f"/portal/fees/receipts/{payment.id}.pdf" in page and "500.00" in page  # 1,200 - 700 left

    receipt = client.get(f"/portal/fees/receipts/{payment.id}.pdf")
    assert receipt.status_code == 200 and receipt.content.startswith(b"%PDF")
    assert receipt.headers["content-disposition"] == f'attachment; filename="receipt-{payment.id:06d}.pdf"'

    assert client.get(f"/portal/admin/fees/payments/{payment.id}/void").status_code == 200
    r = client.post(f"/portal/admin/fees/payments/{payment.id}/void", data={"csrf": token, "reason": "Wrong child"})
    assert r.headers["location"].endswith("ok=payment_voided")
    db.expire_all()
    assert db.get(Payment, payment.id).voided_by == school.admin.id


def test_every_fees_page_renders(client, db, school, billed):
    p = pay(db, school, billed, "100", method="bank", reference="SLIP-9")
    web_login(client, "admin@school.example.com")
    t = billed.term.id
    for url in ("/portal/admin/fees", f"/portal/admin/fees?term_id={t}&class_id={school.class_b.id}",
                f"/portal/admin/fees/students/{school.s3.id}", f"/portal/admin/fees/arrears?term_id={t}",
                "/portal/admin/fees/payments", f"/portal/admin/fees/payments/{p.id}/void"):
        r = client.get(url)
        assert r.status_code == 200, url
        assert "<script" not in r.text.lower(), url
    for url in (f"/portal/admin/fees/arrears/{t}.pdf", f"/portal/admin/fees/{t}/{school.class_a.id}/statements.pdf",
                f"/portal/fees/statements/{school.s1.id}/{t}.pdf"):
        r = client.get(url)
        assert r.status_code == 200 and r.content.startswith(b"%PDF"), url
    assert "SLIP-9" in client.get("/portal/admin/fees/payments").text


def test_fees_pages_work_before_any_term_exists(client, school):
    web_login(client, "admin@school.example.com")
    for url in ("/portal/admin/fees", "/portal/admin/fees/arrears", f"/portal/admin/fees/students/{school.s1.id}"):
        r = client.get(url)
        assert r.status_code == 200 and "Add a term" in r.text, url


def test_parents_see_their_own_childs_fees_and_receipts_only(client, db, school, billed):
    p = pay(db, school, billed, "500")
    voided = pay(db, school, billed, "99")
    fees.void_payment(db, school.admin, voided, "Mistake")
    db.commit()
    web_login(client, "p1@school.example.com")
    child = client.get(f"/portal/children/{school.s1.id}").text
    assert "750.50" in child and f"/portal/children/{school.s1.id}/fees" in child
    page = client.get(f"/portal/children/{school.s1.id}/fees").text
    assert f"/portal/fees/receipts/{p.id}.pdf" in page and f"/portal/fees/receipts/{voided.id}.pdf" not in page
    assert client.get(f"/portal/fees/receipts/{p.id}.pdf").status_code == 200
    assert client.get(f"/portal/fees/statements/{school.s1.id}/{billed.term.id}.pdf").status_code == 200
    assert client.get("/portal/admin/fees").headers["location"] == "/portal"

    other = TestClient(app, follow_redirects=False)
    web_login(other, "p2@school.example.com")
    assert other.get(f"/portal/fees/receipts/{p.id}.pdf").status_code == 404
    assert other.get(f"/portal/fees/statements/{school.s1.id}/{billed.term.id}.pdf").status_code == 404
    assert other.get(f"/portal/children/{school.s1.id}/fees").status_code == 404


def test_teachers_have_no_access_to_fees(client, school, billed):
    web_login(client, "t1@school.example.com")
    assert client.get("/portal/admin/fees").headers["location"] == "/portal"
    assert client.get(f"/portal/fees/statements/{school.s1.id}/{billed.term.id}.pdf").headers["location"] == "/portal"


def test_fee_forms_need_the_csrf_token(client, db, school, billed):
    web_login(client, "admin@school.example.com")
    r = client.post(f"/portal/admin/fees/students/{school.s1.id}/{billed.term.id}/payments",
                    data={"csrf": "wrong", "amount": "100", "method": "cash", "paid_on": reports.today().isoformat()})
    assert r.status_code == 303 and r.headers["location"] == "/portal/login"
    assert db.scalar(select(func.count()).select_from(Payment)) == 0


def test_removing_a_student_warns_about_payments(client, db, school, billed):
    pay(db, school, billed, "100")
    web_login(client, "admin@school.example.com")
    page = client.get(f"/portal/admin/students/{school.s1.id}/delete").text
    assert "1 fee payment(s)" in page
