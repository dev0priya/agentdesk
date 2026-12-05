import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError
from fastapi import HTTPException, Request, Response

from app.core.config import settings


_password_hasher = PasswordHasher(type=Type.ID)


class TokenValidationError(Exception):
    """Raised when a JWT access token is invalid, expired, or malformed."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_password_policy(password: str) -> None:
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if len(password) > 128:
        raise ValueError("Password must be at most 128 characters long.")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise ValueError(
            "Password must contain at least one letter and one number."
        )


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def generate_opaque_token() -> str:
    return secrets.token_urlsafe(48)


def hash_opaque_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_access_token(
    user_id: str,
    session_id: str,
    expires_delta: timedelta | None = None,
) -> str:
    now = utcnow()
    exp = now + (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    payload = {
        "sub": user_id,
        "sid": session_id,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "type": "access",
    }
    return jwt.encode(payload, settings.get_jwt_secret(), algorithm="HS256")


def decode_access_token(token: str) -> dict:
    try:
        payload = jwt.decode(
            token,
            settings.get_jwt_secret(),
            algorithms=["HS256"],
            options={"require": ["sub", "sid", "iat", "exp", "type"]},
        )
    except jwt.PyJWTError as error:
        raise TokenValidationError("Invalid or expired access token.") from error

    if payload.get("type") != "access":
        raise TokenValidationError("Invalid token type.")

    if not payload.get("sub") or not payload.get("sid"):
        raise TokenValidationError("Token missing required subject or session claims.")

    return payload


def _cookie_kwargs() -> dict:
    kwargs: dict = {
        "secure": settings.COOKIE_SECURE,
        "samesite": settings.COOKIE_SAMESITE,
        "path": "/",
    }
    if settings.COOKIE_DOMAIN:
        kwargs["domain"] = settings.COOKIE_DOMAIN
    return kwargs


def set_auth_cookies(
    response: Response,
    access_token: str,
    refresh_token: str,
    csrf_token: str,
) -> None:
    base = _cookie_kwargs()
    response.set_cookie(
        key=settings.ACCESS_COOKIE_NAME,
        value=access_token,
        httponly=True,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        **base,
    )
    response.set_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        **base,
    )
    response.set_cookie(
        key=settings.CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        **base,
    )
    response.headers["X-CSRF-Token"] = csrf_token


def clear_auth_cookies(response: Response) -> None:
    base = _cookie_kwargs()
    for name in (
        settings.ACCESS_COOKIE_NAME,
        settings.REFRESH_COOKIE_NAME,
        settings.CSRF_COOKIE_NAME,
    ):
        response.delete_cookie(key=name, **base)


def _extract_origin(header_value: str) -> str:
    parsed = urlparse(header_value.strip())
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")


def verify_csrf_and_origin(request: Request) -> None:
    """Validate Origin/Referer (when provided) and double-submit CSRF token."""
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    allowed = {o.rstrip("/") for o in settings.CORS_ORIGINS}

    if origin:
        if _extract_origin(origin) not in allowed:
            raise HTTPException(status_code=403, detail="Untrusted request origin.")
    elif referer:
        if _extract_origin(referer) not in allowed:
            raise HTTPException(status_code=403, detail="Untrusted request referer.")

    cookie_csrf = request.cookies.get(settings.CSRF_COOKIE_NAME) or ""
    header_csrf = request.headers.get("x-csrf-token") or ""

    if not cookie_csrf or not header_csrf or not hmac.compare_digest(cookie_csrf, header_csrf):
        raise HTTPException(status_code=403, detail="CSRF validation failed.")
