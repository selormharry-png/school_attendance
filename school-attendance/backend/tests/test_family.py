"""Families (one parent login for children in different classes) and the bill attached
to the report card."""

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import fees, reports, services
from app.main import app
from app.models import ReportType, Student, User
from tests.test_web import page_csrf, web_login


def pdf_pages(body: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page[^s]", body))


# ------------------------------------------------------------------ families


def test_a_child_can_be_registered_under_an_existing_parent(db, school):
    student, parent, temp = services.register_student(
        db, full_name="Esi Test", admission_no="B-2", class_id=school.class_b.id, parent_id=school.p2.id,
    )
    db.commit()
    assert parent.id == school.p2.id and temp is None
    assert {c.full_name for c in school.p2.children} == {"Abena Test", "Esi Test"}
    with pytest.raises(services.ServiceError, match="Choose a parent"):
        services.register_student(db, full_name="X", admission_no="B-3", class_id=school.class_b.id,
                                  parent_id=school.t1.id)  # a teacher is not a parent
    with pytest.raises(services.ServiceError, match="new parent"):
        services.register_student(db, full_name="X", admission_no="B-4", class_id=school.class_b.id)


def test_moving_a_child_to_their_siblings_parent_removes_the_empty_login(db, school):
    student, extra, _ = services.register_student(
        db, full_name="Ama Test", admission_no="B-9", parent_name="Parent One Again",
        parent_email="parent.one.work@school.example.com", class_id=school.class_b.id,
    )
    db.commit()
    removed = services.change_parent(db, student, school.p1)
    db.commit()
    assert removed is not None and removed.email == "parent.one.work@school.example.com"
    assert db.scalar(select(User).where(User.email == "parent.one.work@school.example.com")) is None
    db.refresh(school.p1)
    assert {c.full_name for c in school.p1.children} == {"Kofi Test", "Yaw Test", "Ama Test"}
    # Moving a child away from a parent who still has others keeps that login.
    assert services.change_parent(db, school.s3, school.p2) is None
    db.commit()
    assert db.get(User, school.p1.id) is not None


def test_parents_can_be_found_by_their_name_email_or_a_childs_name(db, school):
    assert [p.email for p in services.parents(db, "parent one")] == ["p1@school.example.com"]
    assert [p.email for p in services.parents(db, "P2@")] == ["p2@school.example.com"]
    assert [p.email for p in services.parents(db, "yaw")] == ["p1@school.example.com"]
    assert len(services.parents(db)) == 2


def test_the_office_registers_a_sibling_and_fixes_a_wrong_parent_in_the_portal(client, db, school):
    web_login(client, "admin@school.example.com")
    token = page_csrf(client, "/portal/admin/students")
    page = client.get(f"/portal/admin/students?parent_id={school.p1.id}").text
    assert f'<option value="{school.p1.id}" selected>Parent One (p1@school.example.com): ' in page
    r = client.post("/portal/admin/students", data={
        "csrf": token, "full_name": "Efua Test", "admission_no": "B-5", "class_id": school.class_b.id,
        "parent_id": str(school.p1.id), "parent_name": "", "parent_email": "",
    })
    assert r.headers["location"] == "/portal/admin/students?ok=student_added_existing"
    efua = db.scalar(select(Student).where(Student.admission_no == "B-5"))
    assert efua.parent_id == school.p1.id

    r = client.post("/portal/admin/students", data={
        "csrf": token, "full_name": "No Parent", "admission_no": "B-6", "class_id": school.class_b.id,
    })
    assert r.status_code == 422 and 'value="No Parent"' in r.text  # what was typed is kept

    assert client.get(f"/portal/admin/students/{efua.id}/parent").status_code == 200
    r = client.post(f"/portal/admin/students/{efua.id}/parent", data={"csrf": token, "parent_id": school.p2.id})
    assert r.status_code == 303 and "ok=parent_changed" in r.headers["location"]
    db.expire_all()
    assert db.get(Student, efua.id).parent_id == school.p2.id

    page = client.get("/portal/admin/parents").text
    assert "Parent One" in page and "Kofi Test" in page and "Basic 5B" in page and "with more than one child" in page
    assert "Yaw Test" in client.get("/portal/admin/parents?q=yaw").text


def test_a_parent_sees_every_child_with_their_class_and_can_switch(client, db, school):
    web_login(client, "p1@school.example.com")
    home = client.get("/portal").text
    assert "Kofi Test" in home and "Yaw Test" in home and "Basic 4A" in home and "Basic 5B" in home
    assert "Abena Test" not in home
    child = client.get(f"/portal/children/{school.s1.id}").text
    nav = child.split('class="children-nav"')[1].split("</nav>")[0]
    assert f'href="/portal/children/{school.s3.id}"' in nav and "Yaw Test" in nav and "Basic 5B" in nav
    assert f'href="/portal/children/{school.s1.id}" aria-current="page"' in nav
    fees_page = client.get(f"/portal/children/{school.s3.id}/fees").text
    assert f'href="/portal/children/{school.s1.id}/fees"' in fees_page  # the switcher stays on fees

    only_child = TestClient(app, follow_redirects=False)
    web_login(only_child, "p2@school.example.com")
    assert 'class="children-nav"' not in only_child.get(f"/portal/children/{school.s2.id}").text


# --------------------------------------------------------- bill on the report card


@pytest.fixture
def term_with_fees(db, school):
    start = reports.today() - timedelta(days=reports.today().weekday(), weeks=2)
    term = reports.save_term(db, academic_year="2026 - 2027", name="Term 1", starts_on=start,
                             ends_on=start + timedelta(weeks=12))
    maths = reports.create_subject(db, name="Mathematics", detail="", kind=ReportType.GRADED, position=0)
    reports.save_class_settings(db, school.class_a, report_type=ReportType.GRADED, class_teacher_id=None,
                                subject_ids=[maths.id])
    reports.save_subject_sheet(db, school.admin, school.class_a, term, maths, {
        school.s1.id: {"class_score": "20", "exam_score": "50"}, school.s2.id: {"class_score": "25", "exam_score": "60"},
    })
    fees.add_fee_item(db, term, school.class_a, name="Tuition", amount="1,000", position=0)
    fees.bill_class(db, school.class_a, term)
    fees.record_payment(db, school.admin, school.s1, term, amount="400", method="cash",
                        paid_on=reports.today(), reference="", payer="")
    db.commit()
    return term


def test_the_report_card_shows_the_fees_and_its_pdf_carries_the_bill(client, db, school, term_with_fees):
    web_login(client, "admin@school.example.com")
    base = f"/portal/reports/{term_with_fees.id}/{school.class_a.id}"
    page = client.get(f"{base}/students/{school.s1.id}").text
    assert "Fees for the term" in page and "GHS 1,000.00" in page and "GHS 600.00 to pay" in page
    assert "Download report card and bill (PDF)" in page and f"{base}/students/{school.s1.id}.pdf?bill=0" in page

    with_bill = client.get(f"{base}/students/{school.s1.id}.pdf")
    assert pdf_pages(with_bill.content) == 2
    assert pdf_pages(client.get(f"{base}/students/{school.s1.id}.pdf?bill=0").content) == 1
    assert pdf_pages(client.get(f"{base}/print.pdf").content) == 4  # each student's card, then bill
    assert pdf_pages(client.get(f"{base}/print.pdf?bill=0").content) == 2


def test_a_card_without_a_bill_has_no_fees_line(client, db, school, term_with_fees):
    fees.remove_bill(db, school.s2, term_with_fees)
    db.commit()
    web_login(client, "admin@school.example.com")
    base = f"/portal/reports/{term_with_fees.id}/{school.class_a.id}"
    page = client.get(f"{base}/students/{school.s2.id}").text
    assert "Fees for the term" not in page and "Report card only" not in page
    assert pdf_pages(client.get(f"{base}/students/{school.s2.id}.pdf").content) == 1


def test_parents_download_the_card_with_its_bill_from_the_childs_page(client, db, school, term_with_fees):
    reports.publish_class(db, school.class_a, term_with_fees)
    db.commit()
    web_login(client, "p1@school.example.com")
    child = client.get(f"/portal/children/{school.s1.id}").text
    card_url = f"/portal/children/{school.s1.id}/reports/{term_with_fees.id}.pdf"
    bill_url = f"/portal/fees/statements/{school.s1.id}/{term_with_fees.id}.pdf"
    assert card_url in child and bill_url in child
    assert pdf_pages(client.get(card_url).content) == 2
    assert pdf_pages(client.get(bill_url).content) == 1
    home = client.get("/portal").text
    assert "GHS 600.00" in home and f"/portal/children/{school.s1.id}/reports/{term_with_fees.id}" in home
