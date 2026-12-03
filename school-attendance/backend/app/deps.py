from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from . import audit
from .database import get_db
from .models import User
from .security import decode_token

bearer = HTTPBearer(auto_error=False)

DB = Annotated[Session, Depends(get_db)]


def user_from_token(db: Session, token: str | None) -> User | None:
    """Resolve a login token to an active user, or None if it is not valid."""
    if not token:
        return None
    payload = decode_token(token)
    if not payload:
        return None
    try:
        user = db.get(User, int(payload["sub"]))
    except (KeyError, ValueError, TypeError):
        return None
    if user is None or not user.is_active or user.token_version != payload.get("tv"):
        return None
    return user


def auth(*roles: str, allow_password_change: bool = False):
    """Dependency factory: require a logged-in user with one of the given roles."""

    def dependency(
        request: Request,
        db: DB,
        creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> User:
        user = user_from_token(db, creds.credentials if creds else None)
        if user is None:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Not signed in.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if user.must_change_password and not allow_password_change:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "password_change_required")
        if roles and user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have access to this.")
        audit.act_as(db, user, request.client.host if request.client else "")
        return user

    return dependency
