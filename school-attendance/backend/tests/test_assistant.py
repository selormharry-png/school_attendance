"""The Help assistant: what it is told, what it is never told, and how answers are shown."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app import assistant
from app.config import get_settings
from app.models import AssistantMessage, AuditEvent
from tests.test_web import page_csrf, web_login


@pytest.fixture
def provider(monkeypatch):
    """Switch the assistant on with a fake provider that records what it is sent."""
    settings = get_settings()
    monkeypatch.setattr(settings, "assistant_api_url", "https://ai.example/v1")
    monkeypatch.setattr(settings, "assistant_model", "small-model")
    monkeypatch.setattr(settings, "assistant_api_key", "sk-test")
    sent = []

    def fake(messages):
        sent.append(messages)
        return fake.answer

    fake.answer = "Open [Report cards](/portal/reports), then choose the class.\n1. Pick a subject\n2. Save"
    monkeypatch.setattr(assistant, "_call_provider", fake)
    return fake, sent


# ------------------------------------------------------------ what is sent


def test_each_role_gets_its_own_guide(db, school):
    parent, teacher, office = (assistant.system_prompt(r) for r in ("parent", "teacher", "admin"))
    assert "Help for parents" in parent and "Record a payment" not in parent
    assert "Taking attendance (the mobile app)" in teacher and "Data retention" not in teacher
    assert "Data retention" in office and "Staff list" in office
    assert "cannot see any student" in parent and "Never ask for or repeat passwords" in parent


def test_no_personal_data_is_sent_only_the_question(client, db, school, provider):
    fake, sent = provider
    web_login(client, "p1@school.example.com")
    token = page_csrf(client, "/portal/help")
    r = client.post("/portal/help", data={"csrf": token, "question": "Where is the report card?"})
    assert r.status_code == 303 and r.headers["location"] == "/portal/help#latest"
    payload = json.dumps(sent[0])
    for private in ("Parent One", "p1@school.example.com", "Kofi Test", "Yaw Test", "A-1", "Basic 4A"):
        assert private not in payload, private
    assert sent[0][-1] == {"role": "user", "content": "Where is the report card?"}
    assert sent[0][0]["role"] == "system" and "a parent" in sent[0][0]["content"]


def test_follow_up_questions_carry_the_conversation(db, school, provider):
    fake, sent = provider
    assistant.ask(db, school.p1, "How do I pay fees?")
    fake.answer = "At the office."
    assistant.ask(db, school.p1, "And a receipt?")
    roles = [m["role"] for m in sent[1]]
    assert roles == ["system", "user", "assistant", "user"]
    assert sent[1][1]["content"] == "How do I pay fees?"


# ------------------------------------------------------------ limits and errors


def test_off_without_a_key_the_guide_is_shown(client, school):
    web_login(client, "p1@school.example.com")
    page = client.get("/portal/help").text
    assert "Help for parents" in page and "Your question" not in page and "<details class=\"guide\" open>" in page
    token = page_csrf(client, "/portal/help")
    r = client.post("/portal/help", data={"csrf": token, "question": "hello"})
    assert "not switched on" in r.text


def test_the_daily_limit_and_empty_questions(db, school, provider, monkeypatch):
    monkeypatch.setattr(get_settings(), "assistant_daily_questions", 2)
    assistant.ask(db, school.p1, "one")
    assistant.ask(db, school.p1, "two")
    with pytest.raises(assistant.AssistantError, match="daily limit"):
        assistant.ask(db, school.p1, "three")
    with pytest.raises(assistant.AssistantError, match="Type a question"):
        assistant.ask(db, school.p2, "   ")
    assistant.ask(db, school.p2, "x" * 2000)  # long questions are cut, not refused
    assert len(db.scalars(select(AssistantMessage.content).where(
        AssistantMessage.user_id == school.p2.id, AssistantMessage.role == "user")).first()) == 500


def test_provider_problems_become_plain_messages(db, school, monkeypatch):
    import urllib.error
    settings = get_settings()
    monkeypatch.setattr(settings, "assistant_api_url", "https://ai.example/v1")
    monkeypatch.setattr(settings, "assistant_model", "m")
    monkeypatch.setattr(settings, "assistant_api_key", "k")

    def refuse(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 401, "no", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    with pytest.raises(assistant.AssistantError, match="not set up correctly"):
        assistant.ask(db, school.p1, "hi")

    def unreachable(request, timeout):
        raise urllib.error.URLError("no route")

    monkeypatch.setattr("urllib.request.urlopen", unreachable)
    with pytest.raises(assistant.AssistantError, match="could not be reached"):
        assistant.ask(db, school.p1, "hi")
    assert db.scalar(select(func.count()).select_from(AssistantMessage)) == 0  # nothing kept on failure


def test_the_request_is_the_common_chat_format(db, school, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "assistant_api_url", "https://ai.example/v1/")
    monkeypatch.setattr(settings, "assistant_model", "small-model")
    monkeypatch.setattr(settings, "assistant_api_key", "sk-test")
    seen = {}

    class Reply:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps({"choices": [{"message": {"content": "Hello!"}}]}).encode()

    def capture(request, timeout):
        seen.update(url=request.full_url, auth=request.get_header("Authorization"),
                    body=json.loads(request.data), timeout=timeout)
        return Reply()

    monkeypatch.setattr("urllib.request.urlopen", capture)
    assert assistant.ask(db, school.p1, "hi").content == "Hello!"
    assert seen["url"] == "https://ai.example/v1/chat/completions" and seen["auth"] == "Bearer sk-test"
    assert seen["body"]["model"] == "small-model" and seen["body"]["messages"][-1]["content"] == "hi"


# ------------------------------------------------------------ showing answers


def test_answers_cannot_carry_html_or_links_to_other_sites():
    shown = str(assistant.render(
        "<script>alert(1)</script> **Fees** are on [Fees](/portal/admin/fees).\n"
        "- [Pay here](https://evil.example/pay)\n- [Trick](javascript:alert(1))\n"
        "1. [Report](/portal/children/12/reports/3)"))
    assert "<script>" not in shown and "&lt;script&gt;" in shown
    assert '<strong>Fees</strong>' in shown and '<a href="/portal/admin/fees">Fees</a>' in shown
    assert "evil.example" not in shown and "javascript:" not in shown
    assert "<li>Pay here</li>" in shown and '<a href="/portal/children/12/reports/3">Report</a>' in shown
    assert "<ul>" in shown and "<ol>" in shown


def test_the_conversation_page_and_starting_over(client, db, school, provider):
    web_login(client, "t1@school.example.com")
    token = page_csrf(client, "/portal/help")
    assert "How do I enter exam scores?" in client.get("/portal/help").text  # suggestions for teachers
    client.post("/portal/help", data={"csrf": token, "question": "How do I enter exam scores?"})
    page = client.get("/portal/help").text
    assert '<a href="/portal/reports">Report cards</a>' in page and 'id="latest"' in page
    assert "1 of 30 questions used today" in page
    client.post("/portal/help/forget", data={"csrf": token})
    assert db.scalar(select(func.count()).select_from(AssistantMessage)) == 0
    # Questions are not office decisions: nothing in the activity log.
    assert db.scalar(select(func.count()).select_from(AuditEvent)) == 0


def test_help_needs_signing_in_and_the_csrf_token(client, school, provider):
    assert client.get("/portal/help").headers["location"] == "/portal/login"
    web_login(client, "admin@school.example.com")
    r = client.post("/portal/help", data={"csrf": "wrong", "question": "hi"})
    assert r.status_code == 303 and r.headers["location"] == "/portal/login"
    assert 'href="/portal/help"' in client.get("/portal/admin").text  # in the header on every page


def test_conversations_are_deleted_after_a_day(db, school, provider):
    assistant.ask(db, school.p1, "old question")
    for m in db.scalars(select(AssistantMessage)):
        m.at = m.at - timedelta(days=2)
    db.commit()
    assert assistant.history(db, school.p1) == []
    assert assistant.delete_old(db) == 2
