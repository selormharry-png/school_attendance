"""The Help assistant: answers questions about using the portal, for the person's role.

It knows only the written guides in app/help/ (one per role): it is never given any
student, fee or attendance record, nor the person's name or email. Only the question,
the conversation so far and the guide for their role go to the AI provider.

Any provider with the common OpenAI-style chat API works (OpenAI, Google Gemini,
Mistral, Groq, DeepSeek, OpenRouter, a local Ollama...): set ASSISTANT_API_URL,
ASSISTANT_MODEL and ASSISTANT_API_KEY. Without a key the Help page shows the guide only.
"""

import html
import json
import logging
import re
import urllib.error
import urllib.request
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from markupsafe import Markup
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import reports, services
from .config import get_settings
from .models import AssistantMessage, Role, User, utcnow

log = logging.getLogger(__name__)

HELP_DIR = Path(__file__).parent / "help"
GUIDES = {Role.ADMIN: "admin.md", Role.TEACHER: "teacher.md", Role.PARENT: "parent.md"}
ROLE_NAMES = {Role.ADMIN: "a member of the school office", Role.TEACHER: "a teacher", Role.PARENT: "a parent"}
MAX_QUESTION = 500
HISTORY_TURNS = 6  # earlier questions and answers sent along, for follow-up questions
KEEP_FOR = timedelta(days=1)

SUGGESTIONS = {
    Role.ADMIN: ["How do I set up report cards?", "How do I record a fee payment?",
                 "How do I connect the clock-in device?", "A student is leaving. What do I do?"],
    Role.TEACHER: ["How do I enter exam scores?", "What if there is no internet when I take attendance?",
                   "I ticked the wrong student. How do I fix it?", "Where are my clock-ins?"],
    Role.PARENT: ["Where is my child's report card?", "How do I pay school fees?",
                  "What does A on the register mean?", "How do I put the portal on my phone?"],
}


class AssistantError(Exception):
    """Something the person should be told in plain words (not set up, busy, over the limit)."""


def enabled() -> bool:
    s = get_settings()
    return bool(s.assistant_api_key and s.assistant_api_url and s.assistant_model)


@lru_cache
def guide(role: str) -> str:
    return (HELP_DIR / GUIDES[role]).read_text(encoding="utf-8")


def system_prompt(role: str) -> str:
    school = get_settings().school_name
    return f"""You are the Help assistant in the web portal of {school}, used by the school office, teachers and parents.
You are talking with {ROLE_NAMES[role]}. Help them use the portal: say where to go and what to press, in short steps.

Rules:
- Answer only from the guide below. If the guide does not cover it, say you are not sure and suggest asking the school office. Never invent pages, buttons or features.
- You cannot see any student, attendance, results or fee records, and you cannot change anything. If asked about someone's data (for example "is my child present today?" or "how much do I owe?"), explain where in the portal they can see it.
- Only help with this portal and school matters it covers. Politely decline anything else.
- Never ask for or repeat passwords. If someone shares a password or private details, tell them not to and do not repeat them.
- Link to pages with Markdown links, using only the /portal/... addresses that appear in the guide.
- Be brief and friendly: a short answer or a few numbered steps. Use plain words. Reply in the language the person writes in.

The guide for {ROLE_NAMES[role]}:

{guide(role)}"""


# --------------------------------------------------------------- the provider


def _call_provider(messages: list[dict]) -> str:
    """One request to the OpenAI-style chat API. Raises AssistantError with a plain message."""
    s = get_settings()
    url = s.assistant_api_url.rstrip("/") + "/chat/completions"
    if not url.startswith(("https://", "http://")):  # never file:// or other schemes
        log.warning("ASSISTANT_API_URL must start with https:// or http://")
        raise AssistantError("The Help assistant is not set up correctly. Please tell the school office.")
    body = json.dumps({"model": s.assistant_model, "messages": messages, "temperature": 0.2,
                       "max_tokens": 600}).encode()
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {s.assistant_api_key}"})
    try:
        # Bandit B310 is a false alarm: the URL comes from the admin's .env, scheme checked above.
        with urllib.request.urlopen(request, timeout=s.assistant_timeout_seconds) as response:  # nosec B310
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        log.warning("assistant provider answered %s: %s", exc.code, exc.read()[:300])
        if exc.code in (401, 403):
            raise AssistantError("The Help assistant is not set up correctly. Please tell the school office.") from None
        if exc.code == 429:
            raise AssistantError("The Help assistant is busy. Please try again in a minute.") from None
        raise AssistantError("The Help assistant could not answer just now. Please try again later.") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.warning("assistant provider unreachable: %s", exc)
        raise AssistantError("The Help assistant could not be reached. Please try again later.") from None
    except json.JSONDecodeError:
        raise AssistantError("The Help assistant gave an answer that could not be read.") from None
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise AssistantError("The Help assistant gave an answer that could not be read.") from None
    return (text or "").strip()[:4000]


# ---------------------------------------------------------- the conversation


def history(db: Session, user: User) -> list[AssistantMessage]:
    since = utcnow() - KEEP_FOR
    return list(db.scalars(select(AssistantMessage).where(
        AssistantMessage.user_id == user.id, AssistantMessage.at >= since).order_by(AssistantMessage.id)))


def questions_today(db: Session, user: User) -> int:
    start = services.day_bounds(reports.today())[0]
    return db.scalar(select(func.count()).select_from(AssistantMessage).where(
        AssistantMessage.user_id == user.id, AssistantMessage.role == "user", AssistantMessage.at >= start))


def ask(db: Session, user: User, question: str) -> AssistantMessage:
    question = " ".join((question or "").split())[:MAX_QUESTION]
    if not question:
        raise AssistantError("Type a question first.")
    if not enabled():
        raise AssistantError("The Help assistant is not switched on. The guide below explains every page.")
    limit = get_settings().assistant_daily_questions
    if questions_today(db, user) >= limit:
        raise AssistantError(f"You have asked {limit} questions today, the daily limit. The guide below may help, "
                             "or try again tomorrow.")
    earlier = history(db, user)[-HISTORY_TURNS * 2:]
    messages = [{"role": "system", "content": system_prompt(user.role)}]
    messages += [{"role": m.role, "content": m.content} for m in earlier]
    messages.append({"role": "user", "content": question})
    answer = _call_provider(messages)
    if not answer:
        raise AssistantError("The Help assistant had no answer. Try asking in another way.")
    db.add(AssistantMessage(user_id=user.id, role="user", content=question))
    reply = AssistantMessage(user_id=user.id, role="assistant", content=answer)
    db.add(reply)
    db.flush()
    return reply


def forget(db: Session, user: User) -> None:
    db.execute(delete(AssistantMessage).where(AssistantMessage.user_id == user.id))


def delete_old(db: Session) -> int:
    """Conversations are kept for a day (run by the daily data retention job)."""
    return db.execute(delete(AssistantMessage).where(AssistantMessage.at < utcnow() - KEEP_FOR)).rowcount or 0


# ------------------------------------------------------------- showing text

_LINK = re.compile(r"\[([^\]\n]{1,120})\]\(([^)\s]{1,300})\)")
_BOLD = re.compile(r"\*\*([^*\n]{1,200})\*\*")
_SAFE_HREF = re.compile(r"^/portal(?:/[A-Za-z0-9._~%-]+)*/?(?:\?[A-Za-z0-9._~%&=+-]*)?(?:#[A-Za-z0-9_-]*)?$")


def _inline(text: str) -> str:
    """Escape everything, then allow **bold** and links to pages of this portal only."""
    out, last = [], 0
    for m in _LINK.finditer(text):
        out.append(_BOLD.sub(r"<strong>\1</strong>", html.escape(text[last:m.start()])))
        label, href = html.escape(m.group(1)), m.group(2)
        if _SAFE_HREF.match(href):
            out.append(f'<a href="{html.escape(href)}">{label}</a>')
        else:  # anything else (other sites, javascript:...) is shown as plain text
            out.append(label)
        last = m.end()
    out.append(_BOLD.sub(r"<strong>\1</strong>", html.escape(text[last:])))
    return "".join(out)


def render(text: str) -> Markup:
    """A small, safe subset of Markdown: paragraphs, headings, lists, bold, portal links."""
    blocks, items, kind = [], [], None

    def close():
        nonlocal items, kind
        if items:
            tag = "ol" if kind == "ol" else "ul"
            blocks.append(f"<{tag}>" + "".join(f"<li>{i}</li>" for i in items) + f"</{tag}>")
        items, kind = [], None

    for raw in text.replace("\r", "").split("\n"):
        line = raw.strip()
        bullet = re.match(r"^[-*•]\s+(.*)$", line)
        number = re.match(r"^\d{1,2}[.)]\s+(.*)$", line)
        if bullet or number:
            want = "ul" if bullet else "ol"
            if kind and kind != want:
                close()
            kind = want
            items.append(_inline((bullet or number).group(1)))
            continue
        close()
        if not line:
            continue
        heading = re.match(r"^#{1,6}\s+(.*)$", line)
        if heading:
            blocks.append(f"<p><strong>{_inline(heading.group(1))}</strong></p>")
        else:
            blocks.append(f"<p>{_inline(line)}</p>")
    close()
    # Bandit B704 is a false alarm: all text went through html.escape() in _inline();
    # only the tags added here and /portal/ links are left unescaped.
    return Markup("\n".join(blocks))  # nosec B704
