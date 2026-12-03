"""Report cards: calendar, grading, score entry, remarks, publishing and the printed card."""

import re
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import reports, services
from app.main import app
from app.models import Assessment, AttendanceRecord, ReportCard, ReportType, Term
from tests.test_web import page_csrf, web_login


def monday_weeks_ago(weeks: int) -> date:
    today = reports.today()
    return today - timedelta(days=today.weekday()) - timedelta(weeks=weeks)


@pytest.fixture
def setup(db, school):
    """A term that started three weeks ago, two graded subjects for Basic 4A, and
    a descriptive learning area for Basic 5B. Teacher One is Basic 4A's class teacher."""
    start = monday_weeks_ago(3)
    term = reports.save_term(db, academic_year="2026 - 2027", name="Term 1",
                             starts_on=start, ends_on=start + timedelta(weeks=12))
    maths = reports.create_subject(db, name="Mathematics", detail="", kind=ReportType.GRADED, position=2)
    english = reports.create_subject(db, name="English Language", detail="", kind=ReportType.GRADED, position=1)
    literacy = reports.create_subject(db, name="Language and Literacy", detail="Phonics, Storytelling",
                                      kind=ReportType.DESCRIPTIVE, position=1)
    reports.save_class_settings(db, school.class_a, report_type=ReportType.GRADED,
                                class_teacher_id=school.t1.id, subject_ids=[maths.id, english.id])
    reports.save_class_settings(db, school.class_b, report_type=ReportType.DESCRIPTIVE,
                                class_teacher_id=None, subject_ids=[literacy.id])
    db.commit()
    return SimpleNamespace(term=term, maths=maths, english=english, literacy=literacy)


def sheet(cls, setup, subject):
    return f"/portal/reports/{setup.term.id}/{cls.id}/subjects/{subject.id}"


def fill_class_a(db, school, setup):
    for subject, scores in ((setup.maths, (24, 58.8)), (setup.english, (26.5, 63))):
        problems = reports.save_subject_sheet(db, school.admin, school.class_a, setup.term, subject, {
            school.s1.id: {"class_score": str(scores[0]), "exam_score": str(scores[1]), "remark": "Well done."},
            school.s2.id: {"class_score": "10", "exam_score": "20", "remark": ""},
        })
        assert problems == {}
    db.commit()


# ------------------------------------------------------------------ grading


def test_default_scale_gives_the_expected_grades():
    bands = reports.DEFAULT_BANDS
    assert reports.grade_for(89.5, bands).grade == "A1"
    assert reports.grade_for(80, bands).grade == "A1"
    assert reports.grade_for(79.9, bands).grade == "B2"
    assert reports.grade_for(72.5, bands).grade == "B3"
    assert reports.grade_for(49.9, bands).grade == "F9"
    assert reports.grade_for(0, bands).grade == "F9"
    assert reports.grade_for(None, bands) is None
    ranges = reports.band_ranges(bands)
    assert ranges[0] == {"low": 80, "high": 100, "grade": "A1", "label": "Outstanding"}
    assert ranges[-1]["low"] == 0 and ranges[-1]["high"] == 49


def test_the_school_can_replace_the_scale_but_every_total_must_get_a_grade(db):
    with pytest.raises(services.ServiceError, match="start at 0"):
        reports.save_grade_bands(db, [reports.Band(50, "P", "Pass")])
    with pytest.raises(services.ServiceError, match="same score"):
        reports.save_grade_bands(db, [reports.Band(0, "F", ""), reports.Band(0, "E", "")])
    reports.save_grade_bands(db, [reports.Band(0, "F", "Fail"), reports.Band(50, "P", "Pass")])
    db.commit()
    assert [b.grade for b in reports.grade_bands(db)] == ["P", "F"]


def test_the_score_split_is_fixed_once_scores_exist(db, school, setup):
    reports.save_profile(db, name="", address="", tagline="", head_name="", head_title="",
                         class_score_max=35)  # changing it is fine while nothing is entered
    fill_class_a(db, school, setup)
    with pytest.raises(services.ServiceError, match="can no longer be changed"):
        reports.save_profile(db, name="Our School", address="", tagline="", head_name="",
                             head_title="", class_score_max=30)


# ----------------------------------------------------------------- calendar


def test_school_days_skip_weekends_and_holidays(db):
    monday = date(2026, 9, 7)
    term = reports.save_term(db, academic_year="2026 - 2027", name="Term 1",
                             starts_on=monday, ends_on=monday + timedelta(days=13))
    assert len(reports.school_days(term)) == 10
    # A break from Friday to the next Tuesday covers three weekdays, not five days.
    assert reports.add_holiday(db, term, monday + timedelta(days=4), monday + timedelta(days=8), "Break") == 3
    assert len(reports.school_days(term)) == 7
    with pytest.raises(services.ServiceError, match="weekend"):
        reports.add_holiday(db, term, monday + timedelta(days=5), None, "")
    with pytest.raises(services.ServiceError, match="inside the term"):
        reports.add_holiday(db, term, monday - timedelta(days=1), None, "")


def test_terms_cannot_overlap_or_end_before_they_start(db):
    reports.save_term(db, academic_year="2026 - 2027", name="Term 1",
                      starts_on=date(2026, 9, 7), ends_on=date(2026, 12, 11))
    with pytest.raises(services.ServiceError, match="overlap"):
        reports.save_term(db, academic_year="2026 - 2027", name="Term 2",
                          starts_on=date(2026, 12, 1), ends_on=date(2027, 3, 1))
    with pytest.raises(services.ServiceError, match="end after"):
        reports.save_term(db, academic_year="2026 - 2027", name="Term 2",
                          starts_on=date(2027, 1, 10), ends_on=date(2027, 1, 5))


def test_attendance_counts_arrivals_on_school_days_so_far(db, school, setup):
    term = setup.term
    first, second = term.starts_on, term.starts_on + timedelta(days=1)
    reports.add_holiday(db, term, term.starts_on + timedelta(days=2), None, "Holiday")
    tz = services.school_tz()
    for day in (first, second, term.starts_on + timedelta(days=2), term.starts_on + timedelta(days=5)):
        # Arrivals on the holiday and on the Saturday do not count.
        db.add(AttendanceRecord(
            client_id=str(uuid4()), student_id=school.s1.id, class_id=school.class_a.id, kind="in",
            occurred_at=datetime.combine(day, time(7, 30), tzinfo=tz).astimezone(timezone.utc),
        ))
    db.commit()
    att = reports.attendance_in_term(db, school.s1.id, term)
    expected_total = len(reports.school_days(term, until=reports.today()))
    assert att["present"] == 2 and att["total"] == expected_total
    assert att["percent"] == round(200 / expected_total, 1)


# ------------------------------------------------------------ score entry


def test_results_are_saved_and_totals_and_grades_worked_out(db, school, setup):
    fill_class_a(db, school, setup)
    card = reports.build_report(db, school.s1, setup.term)
    assert [r["subject"].name for r in card["rows"]] == ["English Language", "Mathematics"]
    english, maths = card["rows"]
    assert (english["total"], english["grade"]) == (89.5, "A1")
    assert (maths["total"], maths["grade"]) == (82.8, "A1")
    assert card["class_teacher"].id == school.t1.id
    assert card["class_max"] == 30 and card["exam_max"] == 70


def test_a_wrong_row_saves_nothing_and_says_which_row(db, school, setup):
    problems = reports.save_subject_sheet(db, school.admin, school.class_a, setup.term, setup.maths, {
        school.s1.id: {"class_score": "25", "exam_score": "60"},
        school.s2.id: {"class_score": "31", "exam_score": "60"},  # out of 30
    })
    assert school.s2.id in problems and "between 0 and 30" in problems[school.s2.id]
    db.rollback()
    assert db.scalar(select(func.count()).select_from(Assessment)) == 0
    for bad in ("abc", "-1", "12.25"):
        problems = reports.save_subject_sheet(db, school.admin, school.class_a, setup.term, setup.maths,
                                              {school.s1.id: {"class_score": bad, "exam_score": ""}})
        assert school.s1.id in problems, bad


def test_a_score_of_zero_is_a_real_score(db, school, setup):
    assert reports.save_subject_sheet(db, school.admin, school.class_a, setup.term, setup.maths, {
        school.s1.id: {"class_score": "0", "exam_score": "0", "remark": ""},
    }) == {}
    db.commit()
    row = reports.build_report(db, school.s1, setup.term)["rows"][1]
    assert (row["total"], row["grade"]) == (0, "F9")


def test_teachers_only_enter_results_for_their_own_classes(db, school, setup):
    with pytest.raises(services.ServiceError):
        reports.save_subject_sheet(db, school.t2, school.class_a, setup.term, setup.maths, {})
    with pytest.raises(services.ServiceError, match="does not take"):
        reports.save_subject_sheet(db, school.t1, school.class_a, setup.term, setup.literacy, {})


def test_descriptive_classes_record_a_level(db, school, setup):
    assert reports.save_subject_sheet(db, school.t2, school.class_b, setup.term, setup.literacy, {
        school.s3.id: {"level": "CD", "remark": "Recognises all letter sounds."},
    }) == {}
    assert reports.save_subject_sheet(db, school.t2, school.class_b, setup.term, setup.literacy, {
        school.s3.id: {"level": "XX"},
    })
    db.commit()
    card = reports.build_report(db, school.s3, setup.term)
    assert card["report_type"] == ReportType.DESCRIPTIVE
    assert card["rows"][0]["level_label"] == "Consistently demonstrating"


def test_a_graded_class_cannot_take_a_descriptive_subject(db, school, setup):
    with pytest.raises(services.ServiceError, match="graded class"):
        reports.save_class_settings(db, school.class_a, report_type=ReportType.GRADED,
                                    class_teacher_id=None, subject_ids=[setup.literacy.id])


# ------------------------------------------------------- remarks, publishing


def test_only_the_class_teacher_writes_the_class_teachers_remark(db, school, setup):
    cls = school.class_a
    assert reports.can_write_teacher_remark(school.t1, cls)
    school.t2.classes.append(cls)  # takes the class, but is not its class teacher
    assert not reports.can_write_teacher_remark(school.t2, cls)
    reports.save_remarks(db, school.t1, cls, setup.term, {
        school.s1.id: {"teacher_remark": "Attentive and kind.", "head_remark": "Not allowed"},
    })
    db.commit()
    card = db.scalar(select(ReportCard).where(ReportCard.student_id == school.s1.id))
    assert card.teacher_remark == "Attentive and kind." and card.head_remark == ""


def test_publishing_needs_every_result_and_then_locks_the_card(db, school, setup):
    with pytest.raises(services.ServiceError, match="still missing"):
        reports.publish_class(db, school.class_a, setup.term)
    fill_class_a(db, school, setup)
    assert reports.publish_class(db, school.class_a, setup.term) == 2
    db.commit()
    problems = reports.save_subject_sheet(db, school.admin, school.class_a, setup.term, setup.maths, {
        school.s1.id: {"class_score": "1", "exam_score": "1"},
    })
    assert "published" in problems[school.s1.id]
    # Sending the same values back (an unchanged form) is fine.
    assert reports.save_subject_sheet(db, school.admin, school.class_a, setup.term, setup.maths, {
        school.s1.id: {"class_score": "24", "exam_score": "58.8", "remark": "Well done."},
    }) == {}
    reports.unpublish_class(db, school.class_a, setup.term)
    assert reports.save_subject_sheet(db, school.admin, school.class_a, setup.term, setup.maths, {
        school.s1.id: {"class_score": "1", "exam_score": "1"},
    }) == {}


def test_a_published_card_keeps_the_class_of_that_term(db, school, setup):
    fill_class_a(db, school, setup)
    reports.publish_class(db, school.class_a, setup.term)
    school.s1.class_id = school.class_b.id  # moves up
    db.commit()
    db.refresh(school.s1)
    card = reports.build_report(db, school.s1, setup.term)
    assert card["school_class"].id == school.class_a.id and card["rows"][0]["total"] == 89.5


def test_removing_a_student_removes_their_results(db, school, setup):
    fill_class_a(db, school, setup)
    reports.save_remarks(db, school.admin, school.class_a, setup.term, {school.s2.id: {"head_remark": "Good"}})
    db.commit()
    services.delete_student(db, school.s2)
    db.commit()
    assert db.scalar(select(func.count()).select_from(Assessment).where(Assessment.student_id == school.s2.id)) == 0
    assert db.scalar(select(func.count()).select_from(ReportCard).where(ReportCard.student_id == school.s2.id)) == 0


# ------------------------------------------------------------------- portal


def test_every_report_page_renders_for_the_office(client, school, setup):
    web_login(client, "admin@school.example.com")
    t, a = setup.term.id, school.class_a.id
    for url in ("/portal/reports", f"/portal/reports?term_id={t}&class_id={a}", "/portal/admin/terms",
                f"/portal/admin/terms/{t}", "/portal/admin/subjects", f"/portal/admin/subjects/{setup.maths.id}",
                f"/portal/admin/classes/{a}", "/portal/admin/grading", "/portal/admin/school",
                f"/portal/reports/{t}/{a}/subjects/{setup.maths.id}", f"/portal/reports/{t}/{a}/remarks",
                f"/portal/reports/{t}/{a}/print", f"/portal/reports/{t}/{a}/students/{school.s1.id}"):
        r = client.get(url)
        assert r.status_code == 200, url
        assert "<script" not in r.text.lower(), url


def test_report_pages_work_before_anything_is_set_up(client, db, school):
    web_login(client, "admin@school.example.com")
    r = client.get("/portal/reports")
    assert r.status_code == 200 and "Start by adding a" in r.text


def test_a_teacher_enters_scores_through_the_portal(client, school, setup, db):
    web_login(client, "t1@school.example.com")
    assert "Basic 4A" in client.get("/portal").text
    url = sheet(school.class_a, setup, setup.maths)
    token = page_csrf(client, url)
    r = client.post(url, data={
        "csrf": token,
        f"class_score-{school.s1.id}": "24", f"exam_score-{school.s1.id}": "58,8",  # comma decimals work
        f"remark-{school.s1.id}": "Strong reasoning.",
        f"class_score-{school.s2.id}": "", f"exam_score-{school.s2.id}": "", f"remark-{school.s2.id}": "",
    })
    assert r.status_code == 303 and "ok=scores_saved" in r.headers["location"]
    assert "82.8 <strong>A1</strong>" in client.get(url).text
    a = db.scalar(select(Assessment).where(Assessment.student_id == school.s1.id))
    assert (a.class_score, a.exam_score, a.remark, a.updated_by) == (24, 58.8, "Strong reasoning.", school.t1.id)
    assert db.scalar(select(func.count()).select_from(Assessment).where(Assessment.student_id == school.s2.id)) == 0

    r = client.post(url, data={"csrf": token, f"class_score-{school.s1.id}": "45", f"exam_score-{school.s1.id}": "1"})
    assert r.status_code == 422 and "Nothing was saved" in r.text and 'value="45"' in r.text


def test_teachers_are_kept_to_their_classes_and_out_of_publishing(client, school, setup):
    web_login(client, "t2@school.example.com")
    assert client.get(sheet(school.class_a, setup, setup.maths)).status_code == 404
    assert client.get(f"/portal/reports/{setup.term.id}/{school.class_a.id}/print").status_code == 404
    token = page_csrf(client, "/portal/reports")
    r = client.post(f"/portal/reports/{setup.term.id}/{school.class_b.id}/publish", data={"csrf": token})
    assert r.status_code == 303 and r.headers["location"] == "/portal"
    assert client.get("/portal/admin/grading").headers["location"] == "/portal"


def test_score_forms_need_the_csrf_token(client, school, setup, db):
    web_login(client, "t1@school.example.com")
    r = client.post(sheet(school.class_a, setup, setup.maths),
                    data={"csrf": "wrong", f"class_score-{school.s1.id}": "20"})
    assert r.status_code == 303 and r.headers["location"] == "/portal/login"
    assert db.scalar(select(func.count()).select_from(Assessment)) == 0


def test_the_printed_card_matches_the_layout(client, db, school, setup):
    fill_class_a(db, school, setup)
    reports.save_remarks(db, school.admin, school.class_a, setup.term, {
        school.s1.id: {"teacher_remark": "Shows a commendable work ethic.", "head_remark": "Exemplary."},
    })
    db.commit()
    web_login(client, "admin@school.example.com")
    html = client.get(f"/portal/reports/{setup.term.id}/{school.class_a.id}/students/{school.s1.id}").text
    for text in ("Academic performance", "Grading scale", "Class score (30%)", "Exam score (70%)",
                 "26.5 / 30", "63.0 / 70", "89.5", "A1", "80 - 100", "Kofi Test", "A-1", "Teacher One",
                 "Shows a commendable work ethic.", "Exemplary.", "Parent / Guardian",
                 "Draft: not yet published", "Term 1 report card"):
        assert text in html, text
    # The school's name and address are not set yet, so the header lines are empty.
    assert re.search(r"<h1>\s*</h1>", html)
    assert 'href="/static/report.css"' in html


def test_parents_see_only_published_cards_of_their_own_children(client, db, school, setup):
    fill_class_a(db, school, setup)
    url = f"/portal/children/{school.s1.id}/reports/{setup.term.id}"
    web_login(client, "p1@school.example.com")
    assert client.get(url).status_code == 404
    assert "Report cards" not in client.get(f"/portal/children/{school.s1.id}").text

    reports.publish_class(db, school.class_a, setup.term)
    db.commit()
    child = client.get(f"/portal/children/{school.s1.id}").text
    assert url in child
    card = client.get(url)
    assert card.status_code == 200 and "89.5" in card.text and "Draft" not in card.text

    other = TestClient(app, follow_redirects=False)
    web_login(other, "p2@school.example.com")
    assert other.get(url).status_code == 404


def test_the_office_publishes_and_unpublishes_through_the_portal(client, db, school, setup):
    web_login(client, "admin@school.example.com")
    base = f"/portal/reports/{setup.term.id}/{school.class_a.id}"
    token = page_csrf(client, "/portal/reports")
    r = client.post(f"{base}/publish", data={"csrf": token})
    assert r.status_code == 409 and "still missing" in r.text
    fill_class_a(db, school, setup)
    assert "ok=published" in client.post(f"{base}/publish", data={"csrf": token}).headers["location"]
    assert db.scalar(select(func.count()).select_from(ReportCard).where(ReportCard.published_at.is_not(None))) == 2
    assert "ok=unpublished" in client.post(f"{base}/unpublish", data={"csrf": token}).headers["location"]
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(ReportCard).where(ReportCard.published_at.is_not(None))) == 0


def test_the_office_sets_up_terms_holidays_subjects_and_grading(client, db, school):
    web_login(client, "admin@school.example.com")
    token = page_csrf(client, "/portal/admin/terms")
    r = client.post("/portal/admin/terms", data={
        "csrf": token, "academic_year": "2026 - 2027", "name": "Term 1",
        "starts_on": "2026-09-07", "ends_on": "2026-12-11",
    })
    term = db.scalar(select(Term))
    assert r.headers["location"] == f"/portal/admin/terms/{term.id}?ok=term_saved"
    r = client.post(f"/portal/admin/terms/{term.id}/holidays",
                    data={"csrf": token, "first_day": "2026-10-19", "last_day": "2026-10-23", "description": "Mid-term"})
    assert r.status_code == 303
    assert "65</strong> school days" in client.get(f"/portal/admin/terms/{term.id}").text

    r = client.post("/portal/admin/subjects", data={"csrf": token, "name": "Science", "kind": "graded", "position": "3"})
    assert r.headers["location"] == "/portal/admin/subjects?ok=subject_added"
    r = client.post("/portal/admin/subjects", data={"csrf": token, "name": "science", "kind": "graded"})
    assert r.status_code == 409

    subject_id = reports.subjects(db)[0].id
    r = client.post(f"/portal/admin/classes/{school.class_a.id}", data={
        "csrf": token, "report_type": "graded", "class_teacher_id": str(school.t2.id), "subject_ids": [str(subject_id)],
    })
    assert r.status_code == 303
    db.expire_all()
    assert school.class_a.class_teacher_id == school.t2.id and [s.name for s in school.class_a.subjects] == ["Science"]
    assert school.class_a in school.t2.classes  # the class teacher takes the class

    form = {"csrf": token}
    for i, (low, grade) in enumerate([(0, "F"), (50, "P"), (75, "D")]):
        form |= {f"min-{i}": str(low), f"grade-{i}": grade, f"label-{i}": ""}
    assert client.post("/portal/admin/grading", data=form).headers["location"] == "/portal/admin/grading?ok=grading_saved"
    assert [b.grade for b in reports.grade_bands(db)] == ["D", "P", "F"]
    r = client.post("/portal/admin/grading", data={"csrf": token, "min-0": "x", "grade-0": "A"})
    assert r.status_code == 422


def test_school_details_are_saved_and_printed(client, db, school, setup):
    web_login(client, "admin@school.example.com")
    token = page_csrf(client, "/portal/admin/school")
    r = client.post("/portal/admin/school", data={
        "csrf": token, "name": "Example School", "address": "1 School Road", "tagline": "",
        "head_name": "Dr. Example", "head_title": "Principal", "class_score_max": "30",
    })
    assert r.headers["location"] == "/portal/admin/school?ok=school_saved"
    html = client.get(f"/portal/reports/{setup.term.id}/{school.class_a.id}/print").text
    for text in ("Example School", "1 School Road", "Dr. Example", "Principal's remark"):
        assert text in html, text
    assert html.count('class="card"') == 2


# ---------------------------------------------------------------------- PDF


def pdf_pages(body: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page[^s]", body))


def test_staff_download_a_card_or_the_whole_class_as_pdf(client, db, school, setup):
    fill_class_a(db, school, setup)
    web_login(client, "admin@school.example.com")
    base = f"/portal/reports/{setup.term.id}/{school.class_a.id}"
    page = client.get(f"{base}/students/{school.s1.id}").text
    assert f'href="{base}/students/{school.s1.id}.pdf"' in page and "Download PDF" in page
    assert f'href="{base}/print.pdf"' in client.get(f"/portal/reports?term_id={setup.term.id}&class_id={school.class_a.id}").text

    one = client.get(f"{base}/students/{school.s1.id}.pdf")
    assert one.status_code == 200 and one.headers["content-type"] == "application/pdf"
    assert one.content.startswith(b"%PDF") and pdf_pages(one.content) == 1
    assert one.headers["content-disposition"] == 'attachment; filename="report-card-kofi-test-term-1-2026-2027.pdf"'
    assert one.headers["cache-control"] == "no-store"

    whole = client.get(f"{base}/print.pdf")
    assert whole.status_code == 200 and pdf_pages(whole.content) == 2  # one page per student
    assert "basic-4a" in whole.headers["content-disposition"]


def test_pdf_handles_long_and_unusual_text(db, school, setup):
    from app import report_pdf

    fill_class_a(db, school, setup)
    reports.save_remarks(db, school.admin, school.class_a, setup.term, {
        school.s1.id: {"teacher_remark": "“Very good” – keep it up! Ɛ ɔ 😀 " * 20, "head_remark": "**not bold** --x--"},
    })
    db.commit()
    body = report_pdf.render([reports.build_report(db, school.s1, setup.term)], staff=False)
    assert body.startswith(b"%PDF") and pdf_pages(body) >= 1
    nursery = report_pdf.render([reports.build_report(db, school.s3, setup.term)], staff=True)
    assert pdf_pages(nursery) == 1
    assert pdf_pages(report_pdf.render([], staff=True)) == 1


def test_teachers_and_parents_only_download_what_they_may_see(client, db, school, setup):
    fill_class_a(db, school, setup)
    base = f"/portal/reports/{setup.term.id}/{school.class_a.id}"
    web_login(client, "t2@school.example.com")  # takes Basic 5B, not 4A
    assert client.get(f"{base}/print.pdf").status_code == 404
    assert client.get(f"{base}/students/{school.s1.id}.pdf").status_code == 404

    parent = TestClient(app, follow_redirects=False)
    web_login(parent, "p1@school.example.com")
    url = f"/portal/children/{school.s1.id}/reports/{setup.term.id}.pdf"
    assert parent.get(url).status_code == 404  # not published yet
    reports.publish_class(db, school.class_a, setup.term)
    db.commit()
    assert f'href="{url}"' in parent.get(f"/portal/children/{school.s1.id}").text
    r = parent.get(url)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert parent.get(f"{base}/students/{school.s1.id}.pdf").headers["location"] == "/portal"  # staff only

    other = TestClient(app, follow_redirects=False)
    web_login(other, "p2@school.example.com")
    assert other.get(url).status_code == 404
