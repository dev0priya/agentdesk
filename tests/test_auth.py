from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth.routes import router as auth_router
from app.core.config import settings
from app.core.rate_limit import auth_rate_limiter
from app.core.security import create_access_token, hash_opaque_token, utcnow
from app.database.db import initialize_database
from app.database.models import PasswordResetToken, User, UserSession
from app.database.session import create_db_engine
from app.services.email import email_provider
from sqlalchemy.orm import sessionmaker


@pytest.fixture
def auth_env(tmp_path, monkeypatch):
    db_file = tmp_path / "auth_test.db"
    monkeypatch.setattr("app.database.db.DB_PATH", str(db_file))
    monkeypatch.setattr(settings, "APP_ENV", "test")
    monkeypatch.setattr(settings, "JWT_SECRET", "test-jwt-secret-key-at-least-32-chars-long")
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["http://localhost:3000"])
    monkeypatch.setattr(settings, "AUTH_RATE_LIMIT_MAX", 20)
    monkeypatch.setattr(settings, "AUTH_RATE_LIMIT_WINDOW_SECONDS", 60)
    auth_rate_limiter.reset()
    email_provider.last_dev_reset = None

    initialize_database()

    app = FastAPI()
    app.include_router(auth_router)
    client = TestClient(app)

    engine = create_db_engine(f"sqlite:///{db_file.as_posix()}")
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    try:
        yield client, SessionLocal
    finally:
        engine.dispose()


def _csrf_headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(settings.CSRF_COOKIE_NAME) or ""
    return {"X-CSRF-Token": token}


def _signup_and_login(client: TestClient, email: str, password: str = "StrongPass123", full_name: str = "Test User"):
    r1 = client.post(
        "/auth/signup",
        json={"email": email, "password": password, "full_name": full_name},
    )
    assert r1.status_code == 201, r1.text
    r2 = client.post("/auth/login", json={"email": email, "password": password})
    assert r2.status_code == 200, r2.text
    return r2


# =====================================================
# SIGNUP TESTS
# =====================================================


def test_signup_success_normalization_and_argon2_hash(auth_env):
    client, SessionLocal = auth_env
    resp = client.post(
        "/auth/signup",
        json={
            "email": "  Alice.Example@Example.COM  ",
            "password": "Password123",
            "full_name": "Alice",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["email"] == "alice.example@example.com"
    assert data["is_active"] is True
    assert data["is_verified"] is False
    assert "password" not in data
    assert "password_hash" not in data

    with SessionLocal() as db:
        user = db.get(User, data["id"])
        assert user is not None
        assert user.password_hash.startswith("$argon2id$")
        assert "Password123" not in user.password_hash


def test_signup_duplicate_email_invalid_email_and_weak_password(auth_env):
    client, _ = auth_env
    client.post("/auth/signup", json={"email": "bob@example.com", "password": "Password123"})

    dup = client.post("/auth/signup", json={"email": "BOB@example.com", "password": "Password123"})
    assert dup.status_code == 409

    bad_email = client.post("/auth/signup", json={"email": "not-an-email", "password": "Password123"})
    assert bad_email.status_code == 422

    for weak in ("short1", "NoNumbersHere", "12345678"):
        r = client.post("/auth/signup", json={"email": "x@example.com", "password": weak})
        assert r.status_code in (400, 422)


# =====================================================
# LOGIN TESTS
# =====================================================


def test_login_success_cookies_and_no_tokens_in_json(auth_env):
    client, _ = auth_env
    resp = _signup_and_login(client, "login@example.com")
    body = resp.json()
    assert "access_token" not in body
    assert "refresh_token" not in body
    assert body["user"]["email"] == "login@example.com"

    set_cookies = resp.headers.get_list("set-cookie")
    joined = "\n".join(set_cookies).lower()
    assert f"{settings.ACCESS_COOKIE_NAME}=" in joined
    assert f"{settings.REFRESH_COOKIE_NAME}=" in joined
    assert "httponly" in joined
    assert "samesite=lax" in joined


def test_login_failures_and_inactive_user(auth_env):
    client, SessionLocal = auth_env
    client.post("/auth/signup", json={"email": "user@example.com", "password": "Password123"})

    wrong_pw = client.post("/auth/login", json={"email": "user@example.com", "password": "WrongPassword1"})
    unknown = client.post("/auth/login", json={"email": "nobody@example.com", "password": "Password123"})
    assert wrong_pw.status_code == 401
    assert unknown.status_code == 401
    assert wrong_pw.json()["detail"] == unknown.json()["detail"]

    with SessionLocal() as db:
        u = db.query(User).filter(User.email == "user@example.com").one()
        u.is_active = False
        db.commit()

    inactive = client.post("/auth/login", json={"email": "user@example.com", "password": "Password123"})
    assert inactive.status_code == 401


# =====================================================
# AUTHENTICATION DEPENDENCY (/auth/me) TESTS
# =====================================================


def test_auth_me_valid_missing_expired_bad_sig_wrong_type(auth_env):
    client, SessionLocal = auth_env
    assert client.get("/auth/me").status_code == 401

    login_resp = _signup_and_login(client, "me@example.com")
    user_id = login_resp.json()["user"]["id"]
    assert client.get("/auth/me").status_code == 200

    with SessionLocal() as db:
        sess = db.query(UserSession).filter(UserSession.user_id == user_id).one()
        sid = sess.id

    # Expired JWT
    expired = create_access_token(user_id, sid, expires_delta=timedelta(seconds=-10))
    assert (
        TestClient(client.app)
        .get("/auth/me", cookies={settings.ACCESS_COOKIE_NAME: expired})
        .status_code
        == 401
    )

    # Invalid signature
    bad_sig = jwt.encode(
        {"sub": user_id, "sid": sid, "iat": 1, "exp": 9999999999, "type": "access"},
        "wrong-secret-key-32-chars-minimum!!",
        algorithm="HS256",
    )
    assert (
        TestClient(client.app)
        .get("/auth/me", cookies={settings.ACCESS_COOKIE_NAME: bad_sig})
        .status_code
        == 401
    )

    # Wrong token type
    wrong_type = jwt.encode(
        {"sub": user_id, "sid": sid, "iat": 1, "exp": 9999999999, "type": "refresh"},
        settings.get_jwt_secret(),
        algorithm="HS256",
    )
    assert (
        TestClient(client.app)
        .get("/auth/me", cookies={settings.ACCESS_COOKIE_NAME: wrong_type})
        .status_code
        == 401
    )


def test_auth_me_revoked_expired_session_and_inactive_user(auth_env):
    client, SessionLocal = auth_env
    login_resp = _signup_and_login(client, "sesscheck@example.com")
    user_id = login_resp.json()["user"]["id"]

    # Expired session in DB
    with SessionLocal() as db:
        sess = db.query(UserSession).filter(UserSession.user_id == user_id).one()
        sess.expires_at = utcnow() - timedelta(minutes=1)
        db.commit()
    assert client.get("/auth/me").status_code == 401

    # Restore expiry, revoke session
    with SessionLocal() as db:
        sess = db.query(UserSession).filter(UserSession.user_id == user_id).one()
        sess.expires_at = utcnow() + timedelta(days=1)
        sess.revoked_at = utcnow()
        db.commit()
    assert client.get("/auth/me").status_code == 401

    # Unrevoke session, deactivate user
    with SessionLocal() as db:
        sess = db.query(UserSession).filter(UserSession.user_id == user_id).one()
        sess.revoked_at = None
        user = db.get(User, user_id)
        user.is_active = False
        db.commit()
    assert client.get("/auth/me").status_code == 401


# =====================================================
# REFRESH & ROTATION TESTS
# =====================================================


def test_refresh_rotation_reuse_revoked_expired_and_concurrent(auth_env):
    client, SessionLocal = auth_env
    _signup_and_login(client, "refresh@example.com")

    old_refresh = client.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert old_refresh

    r = client.post("/auth/refresh", headers=_csrf_headers(client))
    assert r.status_code == 200
    assert "access_token" not in r.json()
    new_refresh = client.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert new_refresh and new_refresh != old_refresh

    # Old refresh token reuse must fail
    csrf = client.cookies.get(settings.CSRF_COOKIE_NAME)
    reuse_client = TestClient(client.app)
    reuse = reuse_client.post(
        "/auth/refresh",
        cookies={
            settings.REFRESH_COOKIE_NAME: old_refresh,
            settings.CSRF_COOKIE_NAME: csrf,
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert reuse.status_code == 401

    # Re-login and test expired refresh token
    _signup_and_login(client, "refresh2@example.com")
    with SessionLocal() as db:
        sess = (
            db.query(UserSession)
            .join(User, User.id == UserSession.user_id)
            .filter(User.email == "refresh2@example.com")
            .one()
        )
        sess.expires_at = utcnow() - timedelta(minutes=5)
        db.commit()
    assert client.post("/auth/refresh", headers=_csrf_headers(client)).status_code == 401

    # Re-login and test concurrent refresh attempts (at most 1 succeeds)
    _signup_and_login(client, "concurrent@example.com")
    refresh_cookie = client.cookies.get(settings.REFRESH_COOKIE_NAME)
    csrf_cookie = client.cookies.get(settings.CSRF_COOKIE_NAME)

    def _do_refresh():
        c = TestClient(client.app)
        c.cookies.set(settings.REFRESH_COOKIE_NAME, refresh_cookie)
        c.cookies.set(settings.CSRF_COOKIE_NAME, csrf_cookie)
        return c.post("/auth/refresh", headers={"X-CSRF-Token": csrf_cookie}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(lambda _: _do_refresh(), range(2)))
    assert sorted(codes) in ([200, 401], [401, 401])


# =====================================================
# LOGOUT & SESSION MANAGEMENT TESTS
# =====================================================


def test_logout_idempotent_and_session_revocation_ownership(auth_env):
    client_a, _ = auth_env
    _signup_and_login(client_a, "alice@example.com")

    sessions_resp = client_a.get("/auth/sessions")
    assert sessions_resp.status_code == 200
    sessions_a = sessions_resp.json()
    assert len(sessions_a) == 1
    assert sessions_a[0]["is_current"] is True
    assert "refresh_token_hash" not in sessions_a[0]
    sid_a = sessions_a[0]["id"]

    # User B cannot revoke User A's session
    client_b = TestClient(client_a.app)
    _signup_and_login(client_b, "bob@example.com")
    cross_revoke = client_b.delete(f"/auth/sessions/{sid_a}", headers=_csrf_headers(client_b))
    assert cross_revoke.status_code == 404

    # User A revokes own session -> clears cookies & invalidates /auth/me
    own_revoke = client_a.delete(f"/auth/sessions/{sid_a}", headers=_csrf_headers(client_a))
    assert own_revoke.status_code == 200
    assert client_a.get("/auth/me").status_code == 401

    # Logout when already logged out is safe
    assert client_a.post("/auth/logout").status_code == 200
    assert client_a.post("/auth/logout").status_code == 200


# =====================================================
# PASSWORD RESET TESTS
# =====================================================


def test_password_reset_flow_expiry_reuse_and_session_revocation(auth_env):
    client, SessionLocal = auth_env
    _signup_and_login(client, "reset@example.com", password="OldPassword1")

    # Generic response for unknown email
    unknown_req = client.post("/auth/password-reset/request", json={"email": "unknown@example.com"})
    assert unknown_req.status_code == 200

    req = client.post("/auth/password-reset/request", json={"email": "reset@example.com"})
    assert req.status_code == 200
    assert "token" not in req.json()
    raw_token = email_provider.last_dev_reset["token"]

    # Invalid token rejected
    assert (
        client.post(
            "/auth/password-reset/confirm",
            json={"token": "invalid-token-1234567890", "new_password": "NewPassword1"},
        ).status_code
        == 400
    )

    # Valid reset succeeds and revokes existing sessions
    confirm = client.post(
        "/auth/password-reset/confirm",
        json={"token": raw_token, "new_password": "NewPassword1"},
    )
    assert confirm.status_code == 200
    assert client.get("/auth/me").status_code == 401

    # Reused token rejected
    reuse = client.post(
        "/auth/password-reset/confirm",
        json={"token": raw_token, "new_password": "NewPassword2"},
    )
    assert reuse.status_code == 400

    # New password works, old fails
    assert client.post("/auth/login", json={"email": "reset@example.com", "password": "OldPassword1"}).status_code == 401
    assert client.post("/auth/login", json={"email": "reset@example.com", "password": "NewPassword1"}).status_code == 200

    # Expired reset token rejected
    client.post("/auth/password-reset/request", json={"email": "reset@example.com"})
    exp_token = email_provider.last_dev_reset["token"]
    with SessionLocal() as db:
        rec = (
            db.query(PasswordResetToken)
            .filter(PasswordResetToken.token_hash == hash_opaque_token(exp_token))
            .one()
        )
        rec.expires_at = utcnow() - timedelta(minutes=1)
        db.commit()
    assert (
        client.post(
            "/auth/password-reset/confirm",
            json={"token": exp_token, "new_password": "NewPassword3"},
        ).status_code
        == 400
    )


# =====================================================
# SECURITY: CSRF, ORIGIN & RATE LIMITING TESTS
# =====================================================


def test_csrf_origin_and_rate_limiting(auth_env, monkeypatch):
    client, _ = auth_env
    _signup_and_login(client, "sec@example.com")

    # Missing CSRF header rejected
    assert client.post("/auth/refresh").status_code == 403
    # Mismatched CSRF header rejected
    assert client.post("/auth/refresh", headers={"X-CSRF-Token": "wrong"}).status_code == 403
    # Untrusted Origin rejected
    assert (
        client.post(
            "/auth/refresh",
            headers={**_csrf_headers(client), "Origin": "https://evil.example.com"},
        ).status_code
        == 403
    )

    # Rate limiting enforces 429
    monkeypatch.setattr(settings, "AUTH_RATE_LIMIT_MAX", 2)
    auth_rate_limiter.reset()
    assert client.post("/auth/login", json={"email": "sec@example.com", "password": "bad"}).status_code == 401
    assert client.post("/auth/login", json={"email": "sec@example.com", "password": "bad"}).status_code == 401
    assert client.post("/auth/login", json={"email": "sec@example.com", "password": "bad"}).status_code == 429


def test_csrf_endpoint_and_localhost_refresh_flow(auth_env):
    client, _ = auth_env

    # 1. /auth/csrf creates agentdesk_csrf cookie and exposes X-CSRF-Token header
    csrf_resp = client.get("/auth/csrf", headers={"Origin": "http://localhost:3000"})
    assert csrf_resp.status_code == 200
    csrf_header = csrf_resp.headers.get("X-CSRF-Token")
    csrf_cookie = client.cookies.get(settings.CSRF_COOKIE_NAME)
    assert csrf_header
    assert csrf_cookie == csrf_header

    # 2. Login from localhost:3000 sets access, refresh, and csrf cookies
    login_resp = _signup_and_login(client, "localdev@example.com")
    assert login_resp.status_code == 200
    old_refresh = client.cookies.get(settings.REFRESH_COOKIE_NAME)
    new_csrf = client.cookies.get(settings.CSRF_COOKIE_NAME)
    assert old_refresh and new_csrf

    # 3. Valid refresh with localhost:3000 Origin and matching CSRF cookie/header succeeds and rotates tokens
    refresh_resp = client.post(
        "/auth/refresh",
        headers={
            "Origin": "http://localhost:3000",
            "X-CSRF-Token": new_csrf,
        },
    )
    assert refresh_resp.status_code == 200
    rotated_refresh = client.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert rotated_refresh and rotated_refresh != old_refresh

    # 4. /auth/me succeeds with rotated access cookie
    assert client.get("/auth/me", headers={"Origin": "http://localhost:3000"}).status_code == 200
