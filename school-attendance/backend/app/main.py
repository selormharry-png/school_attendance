"""Application entry point: `uvicorn app.main:app`."""

import asyncio
import logging
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from . import api, iclock, retention, web, web_fees, web_help, web_reports, web_retention, web_staff
from .config import get_settings
from .database import SessionLocal
from .services import ServiceError

BASE_DIR = Path(__file__).parent
log = logging.getLogger(__name__)

# Python only knows .woff2 from 3.13 on; without this, 3.12 serves the portal fonts
# as application/octet-stream.
mimetypes.add_type("font/woff2", ".woff2")

# The portal uses no JavaScript, so scripts can be switched off completely.
# manifest-src lets phones read the home-screen icon and name; media-src lets the
# sign-in page play the portal tour video.
PORTAL_CSP = (
    "default-src 'none'; style-src 'self'; font-src 'self'; img-src 'self' data:; media-src 'self'; "
    "manifest-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)


async def _retention_loop() -> None:
    """Deletes former students' records past their keeping period, once a day."""
    while True:
        try:
            await asyncio.to_thread(retention.run_daily, SessionLocal)
        except Exception:  # never let one bad run stop the next ones
            log.exception("data retention run failed")
        await asyncio.sleep(3600)  # checks hourly; does the work once a day


@asynccontextmanager
async def lifespan(_: FastAPI):
    task = asyncio.create_task(_retention_loop()) if get_settings().retention_auto else None
    yield
    if task:
        task.cancel()


def create_app() -> FastAPI:
    settings = get_settings()
    docs = settings.enable_docs
    app = FastAPI(
        title="School Attendance",
        lifespan=lifespan,
        docs_url="/api/docs" if docs else None,
        openapi_url="/api/openapi.json" if docs else None,
        redoc_url=None,
    )

    app.include_router(api.router)
    app.include_router(web.router)
    app.include_router(web_reports.router)
    app.include_router(web_fees.router)
    app.include_router(web_staff.router)
    app.include_router(web_retention.router)
    app.include_router(web_help.router)
    app.include_router(iclock.router)
    app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

    @app.exception_handler(web.RedirectTo)
    async def _redirect(_: Request, exc: web.RedirectTo):
        return RedirectResponse(exc.url, 303)

    @app.exception_handler(ServiceError)
    async def _service_error(_: Request, exc: ServiceError):
        return JSONResponse({"detail": exc.message}, status_code=exc.status)

    @app.middleware("http")
    async def _security_headers(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        headers = response.headers
        headers["X-Content-Type-Options"] = "nosniff"
        headers["Referrer-Policy"] = "same-origin"
        headers["X-Frame-Options"] = "DENY"
        headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if settings.cookie_secure:
            headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if path.startswith("/portal") or path.startswith("/static"):
            headers["Content-Security-Policy"] = PORTAL_CSP
        if path.startswith("/portal") or path.startswith("/api") or path.startswith("/iclock"):
            # Pages and data about children must never be kept in a shared cache.
            headers.setdefault("Cache-Control", "no-store")
        return response

    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse("/portal", 303)

    @app.get("/health", include_in_schema=False)
    def health():
        try:
            with SessionLocal() as db:
                db.execute(text("SELECT 1"))
        except Exception:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ok"}

    return app


app = create_app()
