# AgentDesk — Authentication Flow Diagram

## Purpose
This diagram illustrates the verified authentication, session, CSRF/Origin protection, token rotation, and logout flows implemented across [frontend/src/lib/auth.ts](../../frontend/src/lib/auth.ts), [app/auth/routes.py](../../app/auth/routes.py), [app/auth/dependencies.py](../../app/auth/dependencies.py), and [app/core/security.py](../../app/core/security.py).

## Diagram

```mermaid
sequenceDiagram
    participant FE as "Next.js Frontend (auth.ts)"
    participant API as "FastAPI Auth (/auth/*)"
    participant SEC as "Security (security.py)"
    participant DB as "PostgreSQL / SQLite (users, user_sessions)"

    Note over FE,API: "1. Signup & Login"
    FE->>API: "GET /auth/csrf"
    API-->>FE: "Set-Cookie agentdesk_csrf + X-CSRF-Token"
    FE->>API: "POST /auth/signup (email, password, full_name)"
    API->>SEC: "validate_password_policy() + hash_password() [Argon2id]"
    API->>DB: "Insert User row"
    API-->>FE: "201 Created (UserResponse)"

    FE->>API: "POST /auth/login (email, password)"
    API->>SEC: "verify_password() [Argon2id]"
    API->>DB: "Insert UserSession (SHA-256 refresh_token_hash, 7d TTL)"
    API->>SEC: "create_access_token() [HS256 JWT, 15m TTL]"
    API-->>FE: "200 OK + HttpOnly cookies (agentdesk_access, agentdesk_refresh) + agentdesk_csrf"

    Note over FE,API: "2. Authenticated Request & 401 Refresh Rotation"
    FE->>API: "POST /chat/stream (cookies + X-CSRF-Token + Origin)"
    API->>SEC: "verify_csrf_and_origin()"
    API->>DB: "get_current_user() -> decode JWT + verify UserSession"
    API-->>FE: "401 Unauthorized (if access JWT expired)"

    FE->>API: "POST /auth/refresh (agentdesk_refresh + X-CSRF-Token + Origin)"
    API->>SEC: "verify_csrf_and_origin()"
    API->>DB: "Verify & rotate refresh_token_hash in user_sessions"
    API-->>FE: "200 OK + rotated cookies"
    FE->>API: "Retry original request once"

    Note over FE,API: "3. Logout & Session Invalidation"
    FE->>API: "POST /auth/logout (X-CSRF-Token + Origin)"
    API->>SEC: "verify_csrf_and_origin()"
    API->>DB: "Set UserSession.revoked_at = utcnow()"
    API-->>FE: "200 OK + clear_auth_cookies()"
```

## Explanation
- **Token Lifetimes & Storage**: Access JWTs expire in `15` minutes (`ACCESS_TOKEN_EXPIRE_MINUTES`); opaque refresh tokens expire in `7` days (`REFRESH_TOKEN_EXPIRE_DAYS`) and are stored only as SHA-256 hashes in `user_sessions`.
- **CSRF & Origin**: Mutating session routes (`/auth/refresh`, `/auth/logout`, `/auth/sessions/{id}`) and all mutating app routes enforce `verify_csrf_and_origin()`, comparing `X-CSRF-Token` with `agentdesk_csrf` via `hmac.compare_digest` and validating `Origin`/`Referer` against `CORS_ORIGINS`.
- **Single-Flight Refresh**: `apiFetch()` in [frontend/src/lib/auth.ts](../../frontend/src/lib/auth.ts) shares one `refreshPromise` across concurrent `401` responses so rotating refresh tokens do not race.
