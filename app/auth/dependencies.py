from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import (
    TokenValidationError,
    decode_access_token,
    ensure_utc,
    utcnow,
)
from app.database.models import User, UserSession
from app.database.session import get_db_session


def get_current_user_and_session(
    request: Request,
    db: Session = Depends(get_db_session),
) -> tuple[User, UserSession]:
    """Authenticate request via HttpOnly access cookie and verify active DB session."""
    token = request.cookies.get(settings.ACCESS_COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated.")

    try:
        payload = decode_access_token(token)
    except TokenValidationError as error:
        raise HTTPException(status_code=401, detail=str(error)) from error

    user_id = payload["sub"]
    session_id = payload["sid"]

    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Authentication invalid.")

    user_session = db.get(UserSession, session_id)
    if (
        not user_session
        or user_session.user_id != user.id
        or user_session.revoked_at is not None
        or ensure_utc(user_session.expires_at) <= utcnow()
    ):
        raise HTTPException(status_code=401, detail="Session expired or revoked.")

    return user, user_session


def get_current_user(
    auth: tuple[User, UserSession] = Depends(get_current_user_and_session),
) -> User:
    return auth[0]
