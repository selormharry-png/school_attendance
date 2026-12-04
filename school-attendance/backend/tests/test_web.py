import re
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import services
from app.main import app
from app.models import AttendanceRecord, Role, SchoolClass, Student, User
from app.security import hash_password
from tests.conftest import PASSWORD, login, tick

CSRF = re.compile(r'name="csrf" value="([^"]+)"')
TEMPLATES = Path(__file__).parent.parent / "app" / "templates"


def csrf_from(html: str) -> str:
    return CSRF.search(html).group(1)


def web_login(client, email, password=PASSWORD):
    page = client.get("/portal/login")
    return client.post(
        "/portal/login", data={"email": email, "password": password, "csrf": csrf_from(page.text)}
    )


def page_csrf(client, url="/portal") -> str:
    """The CSRF token of the signed-in session (it is in the sign-out form on every page)."""
    return csrf_from(client.get(url).text)


# ------------------------------------------------------------- the basics


def test_sign_in_page_and_security_headers(client):
    r = client.get("/portal/login")
    assert r.status_code == 200
    assert "<script" not in r.text.lower()
    csp = r.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "font-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-store"


def test_sign_in_page_has_the_portal_tour_video(client):
    r = client.get("/portal/login")
    assert "media-src 'self'" in r.headers["content-security-policy"]  # else browsers block it
    # Plays by itself on a loop; browsers only autoplay muted video, and iPhones need playsinline.
    video_tag = re.search(r"<video[^>]*>", r.text).group(0)
    for attr in ("autoplay", "loop", "muted", "playsinline"):
        assert attr in video_tag, attr
    for url in ("/static/video/portal-tour.mp4", "/static/video/portal-tour-poster.jpg"):
        assert client.get(url).status_code == 200, url
    # Phones (Safari especially) fetch video in pieces and need range requests to work.
    part = client.get("/static/video/portal-tour.mp4", headers={"Range": "bytes=0-1023"})
    assert part.status_code == 206 and len(part.content) == 1024


def test_stylesheet_and_fonts_are_served(client):
    css = client.get("/static/style.css")
    assert css.status_code == 200 and "text/css" in css.headers["content-type"]
    for name in ("atkinson-hyperlegible-latin-400-normal", "atkinson-hyperlegible-latin-700-normal",
                 "young-serif-latin-400-normal"):
        font = client.get(f"/static/fonts/{name}.woff2")
        assert font.status_code == 200 and "woff2" in font.headers["content-type"]
    # Every font the stylesheet asks for really exists.
    for url in re.findall(r'url\("([^"]+)"\)', css.text):
        assert client.get(url).status_code == 200, url


def test_templates_use_no_inline_style_or_script():
    """The content security policy blocks both, so they must never creep in."""
    for path in TEMPLATES.glob("*.html"):
        text = path.read_text()
        assert not re.search(r"\sstyle\s*=|<script|\son[a-z]+\s*=", text, re.I), path.name


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/").headers["location"] == "/portal"


def test_api_docs_are_off_by_default(client):
    assert client.get("/api/docs").status_code == 404
    assert client.get("/api/openapi.json").status_code == 404


# ----------------------------------------------------------------- sign-in


def test_sign_in_without_the_csrf_cookie_is_refused(client, school):
    r = client.post("/portal/login", data={"email": "p1@school.example.com", "password": PASSWORD, "csrf": "x"})
    assert r.status_code == 303 and r.headers["location"] == "/portal/login"
    assert "session" not in client.cookies


def test_wrong_password_shows_a_clear_error(client, school):
    r = web_login(client, "p1@school.example.com", "wrong-wrong")
    assert r.status_code == 401
    assert "Invalid email or password" in r.text
    assert "session" not in client.cookies


def test_session_cookie_flags(client, school):
    r = web_login(client, "p1@school.example.com")
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/portal" in cookie


def test_signed_out_visitors_are_sent_to_sign_in(client, school):
    for url in ("/portal", "/portal/admin", f"/portal/children/{school.s1.id}"):
        r = client.get(url)
        assert r.status_code == 303 and r.headers["location"] == "/portal/login", url


# ------------------------------------------------------------------ parents


def test_parent_sees_their_children_and_the_register(client, school):
    assert web_login(client, "p1@school.example.com").headers["location"] == "/portal"
    home = client.get("/portal")
    assert home.status_code == 200
    assert "Kofi Test" in home.text and "Yaw Test" in home.text
    assert "Abena Test" not in home.text

    child = client.get(f"/portal/children/{school.s1.id}")
    assert child.status_code == 200
    assert "Last four weeks" in child.text and 'class="register"' in child.text
    assert "No attendance has been recorded" in child.text
    assert "<script" not in child.text.lower()


def test_parent_cannot_open_another_familys_child_page(client, school):
    web_login(client, "p2@school.example.com")
    r = client.get(f"/portal/children/{school.s1.id}")
    assert r.status_code == 404
    assert "Kofi Test" not in r.text
    assert client.get("/portal/children/999999").status_code == 404


def test_register_grid_and_list_show_recorded_attendance(client, school):
    teacher = login(client, "t1@school.example.com")
    client.post("/api/attendance/sync", headers=teacher, json={"records": [
        tick(school.s1, school.class_a, "in"), tick(school.s1, school.class_a, "out"),
    ]})
    web = TestClient(app, follow_redirects=False)
    web_login(web, "p1@school.example.com")
    home = web.get("/portal").text
    assert "Left school at" in home
    child = web.get(f"/portal/children/{school.s1.id}").text
    if datetime.now(services.school_tz()).weekday() < 5:  # the grid shows Monday to Friday only
        assert 'class="present today"' in child
    assert "Arrived on <strong>1</strong> day" in child


def test_first_sign_in_forces_a_password_change(client, school):
    admin = login(client, "admin@school.example.com")
    temp = client.post(
        "/api/admin/students", headers=admin,
        json={"full_name": "Kojo New", "admission_no": "N-1", "parent_name": "New Parent",
              "parent_email": "newparent@school.example.com", "class_id": school.class_a.id},
    ).json()["parent_credentials"]["temporary_password"]

    web = TestClient(app, follow_redirects=False)
    r = web_login(web, "newparent@school.example.com", temp)
    assert r.headers["location"] == "/portal/change-password"
    assert web.get("/portal").headers["location"] == "/portal/change-password"

    token = csrf_from(web.get("/portal/change-password").text)
    form = {"current_password": temp, "new_password": "A-better-pass-9", "csrf": token}
    mismatch = web.post("/portal/change-password", data={**form, "confirm_password": "different-pass-1"})
    assert mismatch.status_code == 400 and "do not match" in mismatch.text
    weak = web.post("/portal/change-password", data={**form, "new_password": "12345678", "confirm_password": "12345678"})
    assert weak.status_code == 422 or weak.status_code == 400
    ok = web.post("/portal/change-password", data={**form, "confirm_password": "A-better-pass-9"})
    assert ok.status_code == 303 and "password_changed" in ok.headers["location"]
    assert web.get("/portal").status_code == 200


def test_sign_out_needs_the_right_token_and_ends_the_session(client, school):
    web_login(client, "p1@school.example.com")
    token = page_csrf(client)
    bad = client.post("/portal/logout", data={"csrf": "wrong"})
    assert bad.status_code == 303
    assert client.get("/portal").status_code == 200  # still signed in
    good = client.post("/portal/logout", data={"csrf": token})
    assert good.status_code == 303 and good.headers["location"] == "/portal/login"
    assert client.get("/portal").status_code == 303


def test_an_old_session_stops_working_after_an_admin_reset(client, school):
    web_login(client, "p1@school.example.com")
    assert client.get("/portal").status_code == 200
    api = TestClient(app, follow_redirects=False)
    admin = login(api, "admin@school.example.com")
    api.post(f"/api/admin/users/{school.p1.id}/reset-password", headers=admin)
    assert client.get("/portal").status_code == 303


# -------------------------------------------------------------------- admin


def test_every_admin_page_renders(client, school):
    web_login(client, "admin@school.example.com")
    urls = [
        "/portal/admin", "/portal/admin/attendance", f"/portal/admin/attendance?class_id={school.class_a.id}&day=2026-10-12",
        "/portal/admin/students", "/portal/admin/students?q=kofi", "/portal/admin/teachers", "/portal/admin/classes",
        f"/portal/admin/teachers/{school.t1.id}/classes", f"/portal/admin/teachers/{school.t1.id}/delete",
        f"/portal/admin/students/{school.s1.id}/delete",
    ]
    for url in urls:
        r = client.get(url)
        assert r.status_code == 200, url
        assert "<h1>" in r.text and "<script" not in r.text.lower(), url
    results = client.get("/portal/admin/students?q=kofi").text.split("<h2>Register a student")[0]
    assert "Kofi Test" in results and "Abena Test" not in results  # the parent list below names everyone
    assert "No students match" in client.get("/portal/admin/students?q=zzz").text
    # A bad date falls back to today instead of failing.
    assert client.get("/portal/admin/attendance?day=not-a-date").status_code == 200


def test_admin_pages_work_on_an_empty_school(client, db):
    db.add(User(email="admin@school.example.com", full_name="Head", role=Role.ADMIN,
                password_hash=hash_password(PASSWORD), must_change_password=False))
    db.commit()
    web_login(client, "admin@school.example.com")
    home = client.get("/portal/admin")
    assert "Getting set up" in home.text
    for url in ("/portal/admin/attendance", "/portal/admin/students", "/portal/admin/teachers", "/portal/admin/classes"):
        assert client.get(url).status_code == 200, url


def test_other_roles_are_kept_out_of_admin_pages(client, school):
    assert client.get("/portal/admin").headers["location"] == "/portal/login"
    web_login(client, "p1@school.example.com")
    assert client.get("/portal/admin").headers["location"] == "/portal"
    assert client.get("/portal/admin/students").headers["location"] == "/portal"
    teacher = TestClient(app, follow_redirects=False)
    web_login(teacher, "t1@school.example.com")
    assert teacher.get("/portal/admin/attendance").headers["location"] == "/portal"
    assert "Attendance is taken in the app" in teacher.get("/portal").text


def test_admin_actions_without_a_valid_csrf_token_do_nothing(client, school, db):
    web_login(client, "admin@school.example.com")
    r = client.post("/portal/admin/classes", data={"name": "Sneaky", "csrf": "wrong"})
    assert r.status_code == 303 and r.headers["location"] == "/portal/login"
    r = client.post(f"/portal/admin/students/{school.s1.id}/delete", data={"csrf": "wrong"})
    assert r.status_code == 303
    db.expunge_all()
    assert db.scalar(select(SchoolClass).where(SchoolClass.name == "Sneaky")) is None
    assert db.get(Student, school.s1.id) is not None


def test_admin_registers_students_through_the_portal(client, school):
    web_login(client, "admin@school.example.com")
    token = page_csrf(client, "/portal/admin/students")
    form = {"full_name": "Esi Portal", "admission_no": "P-1", "parent_name": "Portal Parent",
            "parent_email": "portalparent@school.example.com", "class_id": school.class_a.id, "csrf": token}
    r = client.post("/portal/admin/students", data=form)
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    temp = re.search(r'<p class="secret">([^<]+)</p>', r.text).group(1)
    api = TestClient(app, follow_redirects=False)
    assert api.post("/api/auth/login", json={"email": "portalparent@school.example.com", "password": temp}).status_code == 200

    # Same parent, second child: no new password is created.
    second = client.post("/portal/admin/students", data={**form, "full_name": "Kojo Portal", "admission_no": "P-2"})
    assert second.status_code == 303 and "student_added_existing" in second.headers["location"]

    dup = client.post("/portal/admin/students", data=form)
    assert dup.status_code == 409 and "already exists" in dup.text


def test_names_are_escaped_so_markup_cannot_run(client, school):
    web_login(client, "admin@school.example.com")
    token = page_csrf(client, "/portal/admin/students")
    client.post("/portal/admin/students", data={
        "full_name": "<img src=x onerror=alert(1)>", "admission_no": "X-1", "parent_name": "<b>P</b>",
        "parent_email": "xss@school.example.com", "class_id": school.class_a.id, "csrf": token,
    })
    listing = client.get("/portal/admin/students").text
    assert "<img src=x" not in listing
    assert "&lt;img src=x onerror=alert(1)&gt;" in listing


def test_admin_attendance_view_and_correction(client, school, db):
    teacher = login(client, "t1@school.example.com")
    client.post("/api/attendance/sync", headers=teacher, json={"records": [tick(school.s1, school.class_a, "in")]})
    web = TestClient(app, follow_redirects=False)
    web_login(web, "admin@school.example.com")
    url = f"/portal/admin/attendance?class_id={school.class_a.id}"
    page = web.get(url)
    assert "<strong>1</strong> of 2 arrived" in page.text and "Kofi Test" in page.text

    record = db.scalar(select(AttendanceRecord))
    token = csrf_from(page.text)
    day = re.search(r'name="day" value="([^"]+)"', page.text).group(1)
    r = web.post(f"/portal/admin/attendance/{record.id}/delete",
                 data={"csrf": token, "class_id": school.class_a.id, "day": day})
    assert r.status_code == 303 and "record_deleted" in r.headers["location"]
    assert "<strong>0</strong> of 2 arrived" in web.get(url).text


def test_admin_removes_a_student_through_the_portal(client, school, db):
    web_login(client, "admin@school.example.com")
    confirm = client.get(f"/portal/admin/students/{school.s2.id}/delete")
    assert "permanently" in confirm.text and "cannot be undone" in confirm.text
    r = client.post(f"/portal/admin/students/{school.s2.id}/delete", data={"csrf": csrf_from(confirm.text)})
    assert r.status_code == 303
    db.expunge_all()
    assert db.get(Student, school.s2.id) is None


def test_admin_can_create_a_teacher_and_choose_classes(client, school, db):
    web_login(client, "admin@school.example.com")
    token = page_csrf(client, "/portal/admin/teachers")
    r = client.post("/portal/admin/teachers", data={
        "full_name": "Teacher Three", "email": "t3@school.example.com", "csrf": token,
        "class_ids": [str(school.class_a.id), str(school.class_b.id)],
    })
    assert r.status_code == 200 and 'class="secret"' in r.text
    teacher = db.scalar(select(User).where(User.email == "t3@school.example.com"))
    assert {c.name for c in teacher.classes} == {"Basic 4A", "Basic 5B"}
    saved = client.post(f"/portal/admin/teachers/{teacher.id}/classes", data={"csrf": token, "class_ids": [str(school.class_a.id)]})
    assert saved.status_code == 303
    db.expire_all()
    assert [c.name for c in teacher.classes] == ["Basic 4A"]


def test_the_portal_can_be_added_to_a_phone_home_screen(client):
    login_page = client.get("/portal/login").text
    assert '<link rel="manifest" href="/portal/manifest.webmanifest">' in login_page
    assert 'rel="apple-touch-icon"' in login_page
    r = client.get("/portal/manifest.webmanifest")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/manifest+json")
    data = r.json()
    assert data["start_url"] == "/portal" and data["display"] == "standalone"
    for icon in data["icons"]:
        image = client.get(icon["src"])
        assert image.status_code == 200 and image.headers["content-type"] == "image/png", icon["src"]
        assert image.content.startswith(b"\x89PNG")
    assert client.get("/static/icons/apple-touch-icon.png").status_code == 200
    # The page's security policy must allow the manifest to load.
    assert "manifest-src 'self'" in client.get("/portal/login").headers["content-security-policy"]
