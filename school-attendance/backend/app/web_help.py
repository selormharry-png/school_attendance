"""The Help page: the written guide for the person's role, and the Help assistant."""

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import assistant
from .deps import DB
from .web import ActiveUser, check_csrf, render

router = APIRouter(prefix="/portal", include_in_schema=False)


def _page(request, user, db, status_code=200, error=None, asked=""):
    return render(
        request, "help.html", status_code=status_code, user=user, error=error, asked=asked,
        enabled=assistant.enabled(), conversation=assistant.history(db, user),
        suggestions=assistant.SUGGESTIONS.get(user.role, []), guide=assistant.render(assistant.guide(user.role)),
        show=assistant.render, limit=assistant.get_settings().assistant_daily_questions,
        used=assistant.questions_today(db, user),
    )


@router.get("/help", response_class=HTMLResponse)
def help_page(request: Request, user: ActiveUser, db: DB):
    return _page(request, user, db)


@router.post("/help")
async def help_ask(request: Request, user: ActiveUser, db: DB, csrf: Annotated[str, Form()],
                   question: Annotated[str, Form()] = ""):
    await check_csrf(request, csrf)
    try:
        assistant.ask(db, user, question)
        db.commit()
    except assistant.AssistantError as exc:
        db.rollback()
        return _page(request, user, db, 200 if "not switched on" in str(exc) else 422, str(exc), asked=question[:500])
    # The answer is at the end of the conversation; the anchor scrolls the page to it.
    return RedirectResponse("/portal/help#latest", 303)


@router.post("/help/forget")
async def help_forget(request: Request, user: ActiveUser, db: DB, csrf: Annotated[str, Form()]):
    await check_csrf(request, csrf)
    assistant.forget(db, user)
    db.commit()
    return RedirectResponse("/portal/help", 303)
