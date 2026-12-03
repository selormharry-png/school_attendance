"""Application settings, read from environment variables (or a local .env file)."""

import logging
import secrets
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger(__name__)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Database. SQLite for development; use PostgreSQL in production, e.g.
    # postgresql+psycopg://user:pass@host:5432/school
    database_url: str = "sqlite:///./school.db"

    # Signs login tokens. MUST be set in production, otherwise a random key is
    # generated on every start and everyone is logged out on restart.
    secret_key: str = ""
    token_minutes: int = 60 * 12

    # Set COOKIE_SECURE=false only for local http:// development.
    cookie_secure: bool = True
    enable_docs: bool = False

    school_timezone: str = "Africa/Accra"
    # Shown in the portal header and sign-in page.
    school_name: str = "School Attendance"

    # Delete former students' records past the school's keeping periods, once a day.
    retention_auto: bool = True

    # The Help assistant: any AI provider with the common OpenAI-style chat API.
    # Empty key = no assistant; the Help page then shows the written guide only.
    assistant_api_url: str = ""  # e.g. https://api.openai.com/v1
    assistant_model: str = ""
    assistant_api_key: str = ""
    assistant_timeout_seconds: int = 30
    assistant_daily_questions: int = 30  # per person, to keep the bill predictable

    # Offline entries older than this are rejected by the sync endpoint.
    max_offline_days: int = 14

    # Account lockout after repeated failed logins.
    login_max_failures: int = 5
    login_lock_minutes: int = 15
    # Wrong passwords from one internet address, across all accounts, before it must wait.
    # Generous on purpose: many phones on a mobile network can share one address.
    login_ip_max_failures: int = 30
    login_ip_window_minutes: int = 15

    # Optional: emails new accounts their temporary password.
    portal_url: str = "http://localhost:8000/portal"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "no-reply@school.local"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if not settings.secret_key:
        settings.secret_key = secrets.token_urlsafe(48)
        log.warning(
            "SECRET_KEY is not set: using a random key for this process only. "
            "Set SECRET_KEY in production."
        )
    return settings
