import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user, get_current_user_and_session
from app.auth.schemas import (
    LoginRequest,
    PasswordResetConfirmRequest,
    PasswordResetRequest,
    SessionResponse,
    SignupRequest,
    UserResponse,
)
from app.core.config import settings
from app.core.rate_limit import rate_limit_auth
from app.core.security import (
    TokenValidationError,
    clear_auth_cookies,
    create_access_token,
    decode_access_token,
    ensure_utc,
    generate_opaque_token,
    hash_opaque_token,
    hash_password,
    normalize_email,
    set_auth_cookies,
    utcnow,
    validate_password_policy,
    verify_csrf_and_origin,
    verify_password,
)
from app.database.models import PasswordResetToken, User, UserSession
from app.database.session import get_db_session
from app.services.email import email_provider

router = APIRouter(prefix="/auth", tags=["auth"])


def _to_user_response(user: User) -> UserResponse:
    return UserResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        is_active=user.is_active,
        is_verified=user.is_verified,
        created_at=ensure_utc(user.created_at),
    )


@router.get("/csrf")
def get_csrf_token(request: Request, response: Response):
    """Issue or return a double-submit CSRF token for cookie-authenticated requests."""
    token = request.cookies.get(settings.CSRF_COOKIE_NAME) or generate_opaque_token()
    cookie_kwargs: dict = {
        "secure": settings.COOKIE_SECURE,
        "samesite": settings.COOKIE_SAMESITE,
        "path": "/",
        "httponly": False,
        "max_age": settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
    }
    if settings.COOKIE_DOMAIN:
        cookie_kwargs["domain"] = settings.COOKIE_DOMAIN
    response.set_cookie(key=settings.CSRF_COOKIE_NAME, value=token, **cookie_kwargs)
    response.headers["X-CSRF-Token"] = token
    return {"csrf_ready": True}


@router.post("/signup", response_model=UserResponse, status_code=201)
def signup(
    payload: SignupRequest,
    _: None = Depends(rate_limit_auth("signup")),
    db: Session = Depends(get_db_session),
):
    email = normalize_email(payload.email)
    try:
        validate_password_policy(payload.password)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    existing = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    now = utcnow()
    user = User(
        id=str(uuid.uuid4()),
        email=email,
        password_hash=hash_password(payload.password),
        full_name=(payload.full_name or "").strip() or None,
        is_active=True,
        is_verified=False,
        created_at=now,
        updated_at=now,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="An account with this email already exists.",
        ) from error

    db.refresh(user)
    return _to_user_response(user)


@router.post("/login")
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    _: None = Depends(rate_limit_auth("login")),
    db: Session = Depends(get_db_session),
):
    email = normalize_email(payload.email)
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()

    if not user or not verify_password(payload.password, user.password_hash) or not user.is_active:
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    now = utcnow()
    session_id = str(uuid.uuid4())
    raw_refresh = generate_opaque_token()
    refresh_hash = hash_opaque_token(raw_refresh)

    user_session = UserSession(
        id=session_id,
        user_id=user.id,
        refresh_token_hash=refresh_hash,
        expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        revoked_at=None,
        user_agent=(request.headers.get("user-agent") or "")[:255] or None,
        ip_address=request.client.host if request.client else None,
        created_at=now,
    )
    db.add(user_session)
    db.commit()

    access_token = create_access_token(user_id=user.id, session_id=session_id)
    csrf_token = generate_opaque_token()
    set_auth_cookies(response, access_token, raw_refresh, csrf_token)

    return {
        "user": _to_user_response(user),
        "message": "Logged in successfully.",
    }


@router.post("/refresh")
def refresh_session(
    request: Request,
    response: Response,
    _: None = Depends(rate_limit_auth("refresh")),
    db: Session = Depends(get_db_session),
):
    verify_csrf_and_origin(request)

    raw_refresh = request.cookies.get(settings.REFRESH_COOKIE_NAME)
    if not raw_refresh:
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Refresh token missing.")

    old_hash = hash_opaque_token(raw_refresh)
    user_session = db.execute(
        select(UserSession).where(UserSession.refresh_token_hash == old_hash)
    ).scalar_one_or_none()

    now = utcnow()
    if (
        not user_session
        or user_session.revoked_at is not None
        or ensure_utc(user_session.expires_at) <= now
    ):
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Refresh token invalid or expired.")

    user = db.get(User, user_session.user_id)
    if not user or not user.is_active:
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Account is inactive.")

    new_refresh = generate_opaque_token()
    new_hash = hash_opaque_token(new_refresh)
    new_expiry = now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)

    # Atomic conditional update prevents concurrent refresh races and token reuse.
    result = db.execute(
        update(UserSession)
        .where(
            UserSession.id == user_session.id,
            UserSession.refresh_token_hash == old_hash,
            UserSession.revoked_at.is_(None),
        )
        .values(refresh_token_hash=new_hash, expires_at=new_expiry)
    )
    if result.rowcount != 1:
        db.execute(
            update(UserSession)
            .where(UserSession.id == user_session.id)
            .values(revoked_at=now)
        )
        db.commit()
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Refresh token reuse detected.")

    db.commit()

    access_token = create_access_token(user_id=user.id, session_id=user_session.id)
    csrf_token = generate_opaque_token()
    set_auth_cookies(response, access_token, new_refresh, csrf_token)

    return {"message": "Session refreshed."}


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db_session),
):
    has_auth_cookie = bool(
        request.cookies.get(settings.ACCESS_COOKIE_NAME)
        or request.cookies.get(settings.REFRESH_COOKIE_NAME)
    )
    if has_auth_cookie:
        verify_csrf_and_origin(request)

    now = utcnow()
    session_id = None

    access_token = request.cookies.get(settings.ACCESS_COOKIE_NAME)
    if access_token:
        try:
            payload = decode_access_token(access_token)
            session_id = payload.get("sid")
        except TokenValidationError:
            session_id = None

    if session_id:
        db.execute(
            update(UserSession)
            .where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        db.commit()
    else:
        raw_refresh = request.cookies.get(settings.REFRESH_COOKIE_NAME)
        if raw_refresh:
            refresh_hash = hash_opaque_token(raw_refresh)
            db.execute(
                update(UserSession)
                .where(
                    UserSession.refresh_token_hash == refresh_hash,
                    UserSession.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
            db.commit()

    clear_auth_cookies(response)
    return {"message": "Logged out successfully."}


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    return _to_user_response(current_user)


@router.get("/sessions", response_model=list[SessionResponse])
def list_sessions(
    auth: tuple[User, UserSession] = Depends(get_current_user_and_session),
    db: Session = Depends(get_db_session),
):
    current_user, current_session = auth
    now = utcnow()

    rows = db.execute(
        select(UserSession)
        .where(
            UserSession.user_id == current_user.id,
            UserSession.revoked_at.is_(None),
        )
        .order_by(UserSession.created_at.desc())
    ).scalars().all()

    return [
        SessionResponse(
            id=row.id,
            created_at=ensure_utc(row.created_at),
            expires_at=ensure_utc(row.expires_at),
            user_agent=row.user_agent,
            is_current=(row.id == current_session.id),
        )
        for row in rows
        if ensure_utc(row.expires_at) > now
    ]


@router.delete("/sessions/{session_id}")
def revoke_session(
    session_id: str,
    request: Request,
    response: Response,
    auth: tuple[User, UserSession] = Depends(get_current_user_and_session),
    db: Session = Depends(get_db_session),
):
    verify_csrf_and_origin(request)
    current_user, current_session = auth

    target = db.execute(
        select(UserSession).where(
            UserSession.id == session_id,
            UserSession.user_id == current_user.id,
            UserSession.revoked_at.is_(None),
        )
    ).scalar_one_or_none()

    if not target:
        raise HTTPException(status_code=404, detail="Session not found.")

    target.revoked_at = utcnow()
    db.commit()

    if target.id == current_session.id:
        clear_auth_cookies(response)

    return {"session_id": session_id, "revoked": True}


@router.post("/password-reset/request")
def request_password_reset(
    payload: PasswordResetRequest,
    _: None = Depends(rate_limit_auth("password_reset_request")),
    db: Session = Depends(get_db_session),
):
    email = normalize_email(payload.email)
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()

    if user and user.is_active:
        now = utcnow()
        raw_token = generate_opaque_token()
        reset_record = PasswordResetToken(
            id=str(uuid.uuid4()),
            user_id=user.id,
            token_hash=hash_opaque_token(raw_token),
            expires_at=now + timedelta(minutes=settings.PASSWORD_RESET_EXPIRE_MINUTES),
            used_at=None,
            created_at=now,
        )
        db.add(reset_record)
        db.commit()
        email_provider.send_password_reset(user.email, raw_token)

    return {
        "message": "If an account with that email exists, password reset instructions have been sent."
    }


@router.post("/password-reset/confirm")
def confirm_password_reset(
    payload: PasswordResetConfirmRequest,
    _: None = Depends(rate_limit_auth("password_reset_confirm")),
    db: Session = Depends(get_db_session),
):
    try:
        validate_password_policy(payload.new_password)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    token_hash = hash_opaque_token(payload.token)
    reset_record = db.execute(
        select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash)
    ).scalar_one_or_none()

    now = utcnow()
    if (
        not reset_record
        or reset_record.used_at is not None
        or ensure_utc(reset_record.expires_at) <= now
    ):
        raise HTTPException(status_code=400, detail="Invalid or expired reset token.")

    user = db.get(User, reset_record.user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=400, detail="Invalid or expired reset token.")

    # Atomically mark token as used to prevent replay.
    result = db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.id == reset_record.id,
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=400, detail="Reset token has already been used.")

    user.password_hash = hash_password(payload.new_password)
    user.updated_at = now

    # Revoke all existing sessions for this user after password reset.
    db.execute(
        update(UserSession)
        .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    db.commit()

    return {"message": "Password has been reset successfully."}
