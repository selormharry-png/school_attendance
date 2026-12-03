import hmac
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from .config import get_settings
from .models import User

ALGORITHM = "HS256"
MAX_PASSWORD_BYTES = 72  # bcrypt limit

# Readable characters only (no 0/O, 1/l/I) so temporary passwords are easy to read out.
_TEMP_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()


# Used to keep login timing the same whether or not the email exists.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), (password_hash or _DUMMY_HASH).encode())
    except ValueError:
        return False


def password_problem(password: str) -> str | None:
    if len(password) < 8:
        return "Password must be at least 8 characters."
    if len(password.encode()) > MAX_PASSWORD_BYTES:
        return "Password is too long (72 bytes maximum)."
    if password.isdigit():
        return "Password cannot be only digits."
    return None


def generate_temp_password(length: int = 10) -> str:
    return "".join(secrets.choice(_TEMP_ALPHABET) for _ in range(length))


def create_token(user: User) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "tv": user.token_version,
        "iat": now,
        "exp": now + timedelta(minutes=settings.token_minutes),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def decode_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, get_settings().secret_key, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None


def csrf_token(session_value: str) -> str:
    """CSRF token tied to the logged-in session (for the web portal forms)."""
    key = get_settings().secret_key.encode()
    return hmac.new(key, b"csrf:" + session_value.encode(), hashlib.sha256).hexdigest()
