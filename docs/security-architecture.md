# AgentDesk — Security Architecture

This document explains the verified security mechanisms, request protection layers, multi-tenant isolation, HITL controls, logging/credential handling, security tests, and known security limitations of **AgentDesk**.

---

## Table of Contents

1. [Security Architecture Overview](#1-security-architecture-overview)
2. [Authentication & Password Security](#2-authentication--password-security)
3. [CSRF & Origin Protection](#3-csrf--origin-protection)
4. [Multi-Tenancy & Authorization](#4-multi-tenancy--authorization)
5. [API Rate Limiting & Abuse Prevention](#5-api-rate-limiting--abuse-prevention)
6. [File Upload & RAG Security](#6-file-upload--rag-security)
7. [Agent Tools & HITL Security](#7-agent-tools--hitl-security)
8. [Prompt Injection & Untrusted Content Mitigations](#8-prompt-injection--untrusted-content-mitigations)
9. [Logging, Error Handling & Sensitive Information](#9-logging-error-handling--sensitive-information)
10. [Security Testing Coverage](#10-security-testing-coverage)
11. [Known Security Limitations & Future Improvements](#11-known-security-limitations--future-improvements)

---

## 1. Security Architecture Overview

AgentDesk applies defense-in-depth across HTTP transport, authentication, authorization, data access, file ingestion, and LangGraph tool execution:

```mermaid
flowchart TB
    REQ["Incoming Client Request"] --> CORS["CORS Middleware (api.py)"]
    CORS --> CSRF["CSRF & Origin Check (verify_csrf_and_origin)"]
    CSRF --> AUTH["Auth Dependency (get_current_user / JWT + Session DB)"]
    AUTH --> RL["Rate Limiter (rate_limit_auth / enforce_user_and_ip_rate_limit)"]
    RL --> OWN["Tenant Ownership Check (_require_owned_thread / user_id filter)"]
    OWN --> VAL["Input & Upload Validation (Pydantic / MAX_UPLOAD_BYTES / PDF checks)"]
    VAL --> GRAPH["LangGraph Execution (Untrusted Delimiters + MAX_TOOL_ITERATIONS=6)"]
    GRAPH --> HITL["HITL Gate (approval_gate_node + interrupt + DB re-validation)"]
    HITL --> DB["Parameterized SQLAlchemy 2.x Queries (PostgreSQL / SQLite)"]
```

| Security Layer | Responsibility | Primary Source |
| :--- | :--- | :--- |
| **Authentication** | Argon2id password hashing, JWT access cookies, rotating opaque refresh tokens | [app/core/security.py](../app/core/security.py), [app/auth/routes.py](../app/auth/routes.py) |
| **Authorization & Session Validation** | Verifies JWT signature/expiry, active user, and non-revoked session in DB | [app/auth/dependencies.py](../app/auth/dependencies.py) |
| **CSRF & Origin Protection** | Validates `Origin`/`Referer` against `CORS_ORIGINS` + double-submit `X-CSRF-Token` | [app/core/security.py](../app/core/security.py) |
| **Multi-Tenant Isolation** | Scopes all queries by `user_id`; isolates legacy `NULL`-owned records | [app/database/db.py](../app/database/db.py), [app/api/routes.py](../app/api/routes.py) |
| **Rate Limiting** | In-memory sliding-window throttling on auth, chat, upload, and search | [app/core/rate_limit.py](../app/core/rate_limit.py) |
| **Upload & RAG Validation** | Enforces allowed types, byte cap, PDF page cap, encrypted PDF rejection | [app/rag/processor.py](../app/rag/processor.py), [app/api/routes.py](../app/api/routes.py) |
| **Tool & HITL Controls** | Safe AST calculator, protected tool policy, `interrupt()`, argument redaction, audit logs | [app/hitl/policy.py](../app/hitl/policy.py), [app/graph/nodes.py](../app/graph/nodes.py) |
| **Prompt Injection Mitigation** | Wraps retrieved RAG/web content in `<untrusted_*>` delimiters | [app/graph/nodes.py](../app/graph/nodes.py) |
| **Logging & Credential Safety** | Masks DB credentials (`redact_database_url()`), suppresses reset tokens in logs | [app/core/config.py](../app/core/config.py), [app/services/email.py](../app/services/email.py) |

---

## 2. Authentication & Password Security

Implemented in [app/core/security.py](../app/core/security.py) and [app/auth/routes.py](../app/auth/routes.py):

- **Password Policy (`validate_password_policy`)**: Requires `8`–`128` characters, at least one letter, and at least one digit. Emails are normalized with `.strip().lower()` (`normalize_email()`).
- **Password Hashing (`hash_password`, `verify_password`)**: Uses **Argon2id** (`argon2.PasswordHasher(type=Type.ID)`). Verification catches `VerifyMismatchError`, `VerificationError`, and `InvalidHashError` and returns `False`.
- **JWT Access Tokens (`create_access_token`, `decode_access_token`)**:
  - Signed with `HS256` using `settings.get_jwt_secret()` (in `development`/`test`, generates an ephemeral secret if `JWT_SECRET` is unset; in `staging`/`production`, `JWT_SECRET` >= `32` chars is enforced by `validate_runtime_settings()`).
  - Lifetime: `ACCESS_TOKEN_EXPIRE_MINUTES` (`15` minutes default).
  - Required claims: `sub` (`user_id`), `sid` (`session_id`), `iat`, `exp`, `type="access"`.
- **Opaque Refresh Tokens & Rotation (`generate_opaque_token`, `hash_opaque_token`)**:
  - `48`-byte URL-safe random token (`secrets.token_urlsafe(48)`), stored in `user_sessions.refresh_token_hash` as a SHA-256 hex digest.
  - Lifetime: `REFRESH_TOKEN_EXPIRE_DAYS` (`7` days default).
  - `POST /auth/refresh` atomically rotates the refresh token; presenting a revoked refresh token triggers session revocation and returns `401`.
- **Cookie Security Attributes (`set_auth_cookies`, `clear_auth_cookies`)**:
  - `agentdesk_access`: `httponly=True`, `path="/"`, `samesite=COOKIE_SAMESITE` (`"lax"` default), `secure=COOKIE_SECURE` (`False` in dev, `True` default in `production`), `max_age=ACCESS_TOKEN_EXPIRE_MINUTES * 60`.
  - `agentdesk_refresh`: `httponly=True`, `path="/"`, same `samesite`/`secure`/`domain`, `max_age=REFRESH_TOKEN_EXPIRE_DAYS * 86400`.
  - `agentdesk_csrf`: `httponly=False` (readable by frontend JS for double-submit), same `samesite`/`secure`/`domain`.
- **Logout & Session Management**: `POST /auth/logout` revokes the current `user_sessions` row (`revoked_at`) and clears all three cookies. `GET /auth/sessions` and `DELETE /auth/sessions/{session_id}` allow users to inspect and revoke their own sessions.
- **Password Reset Flow**: `POST /auth/password-reset/request` generates an opaque token, stores its SHA-256 hash in `password_reset_tokens` (`PASSWORD_RESET_EXPIRE_MINUTES=30` default), and returns a generic response regardless of account existence. `POST /auth/password-reset/confirm` validates unused/unexpired token, updates the Argon2id hash, marks `used_at`, and revokes active `user_sessions`.

---

## 3. CSRF & Origin Protection

Implemented in `verify_csrf_and_origin()` ([app/core/security.py](../app/core/security.py#L167-L184)):

- **Origin / Referer Check**: If an `Origin` header (or `Referer` fallback) is present, `_extract_origin()` must match an entry in `settings.CORS_ORIGINS`; otherwise FastAPI raises `403 Untrusted request origin.` / `403 Untrusted request referer.`.
- **Double-Submit CSRF Check**: Reads `agentdesk_csrf` from `request.cookies` and `X-CSRF-Token` from `request.headers`, comparing them with `hmac.compare_digest()`. Missing or mismatched values raise `403 CSRF validation failed.`.
- **Route Coverage**:
  - **All** mutating (`POST`, `PATCH`, `DELETE`) application routes in [app/api/routes.py](../app/api/routes.py) require `Depends(verify_csrf_and_origin)`.
  - Cookie-authenticated mutating auth routes (`/auth/refresh`, `/auth/logout`, `/auth/sessions/{session_id}`) in [app/auth/routes.py](../app/auth/routes.py) call `verify_csrf_and_origin(request)`.
  - Pre-session public auth routes (`/auth/signup`, `/auth/login`, `/auth/password-reset/request`, `/auth/password-reset/confirm`) are protected by `rate_limit_auth(...)` instead of requiring a pre-existing CSRF cookie.
- **Frontend Handling**: `apiFetch()` in [frontend/src/lib/auth.ts](../frontend/src/lib/auth.ts) calls `ensureCsrfToken()` (`GET /auth/csrf`), caches the `X-CSRF-Token` header, and automatically sets `X-CSRF-Token` on `POST`, `PUT`, `PATCH`, and `DELETE` requests.

---

## 4. Multi-Tenancy & Authorization

```mermaid
flowchart LR
    COOKIE["agentdesk_access JWT Cookie"] --> DEP["get_current_user (app/auth/dependencies.py)"]
    DEP -->|"Validates JWT + User.is_active + UserSession.revoked_at/expires_at"| UID["Authenticated current_user.id"]
    UID --> THREAD["_require_owned_thread(thread_id, user_id)"]
    THREAD -->|"Not found or user_id mismatch"| E404["404 Conversation not found"]
    THREAD -->|"Owned"| CRUD["Scoped CRUD (app/database/db.py: WHERE user_id = :uid)"]
```

- **Identity Resolution**: `get_current_user()` ([app/auth/dependencies.py](../app/auth/dependencies.py)) decodes `agentdesk_access`, loads `User` and `UserSession`, and rejects inactive users or revoked/expired sessions with `401`.
- **Conversation Isolation**: `_require_owned_thread(thread_id, current_user.id)` queries `app_conversations WHERE id = :thread_id AND user_id = :user_id`.
- **Document & RAG Isolation**: `get_documents()`, `get_document_by_id()`, `get_chunks_for_scope()`, `search_chunks_by_vector()`, and `delete_document_record()` enforce `user_id == current_user.id` on both `app_document_chunks` and `app_documents` (no global cross-tenant fallback).
- **Approval & Action Log Isolation**: `get_approval_request()`, `get_pending_approvals_for_thread()`, `resolve_approval_request()`, and `get_action_logs()` filter by `user_id == current_user.id`.
- **Legacy `NULL`-Owned Records**: Pre-SaaS SQLite rows with `user_id IS NULL` are preserved in the database but cannot be read, modified, or deleted by any authenticated user (`WHERE user_id = :uid` excludes `NULL`).

---

## 5. API Rate Limiting & Abuse Prevention

Implemented in [app/core/rate_limit.py](../app/core/rate_limit.py) using `SlidingWindowRateLimiter` (two instances: `auth_rate_limiter` and `api_rate_limiter`):

| Scope | Endpoints | Default Limit & Window (`config.py`) | Keying |
| :--- | :--- | :--- | :--- |
| `signup`, `login`, `refresh`, `password_reset_*` | Auth endpoints | `AUTH_RATE_LIMIT_MAX = 15` per `60s` | `{scope}:{client_ip}` |
| `chat` | `/chat`, `/chat/stream`, `/chat/edit/stream`, `/chat/regenerate/stream` | `CHAT_RATE_LIMIT_MAX = 30` per `60s` | `chat:user:{user_id}` and `chat:ip:{client_ip}` (`2x`) |
| `upload` | `/documents/upload` | `UPLOAD_RATE_LIMIT_MAX = 10` per `60s` | `upload:user:{user_id}` and `upload:ip:{client_ip}` (`2x`) |
| `search` | `/conversations/search` | `SEARCH_RATE_LIMIT_MAX = 30` per `60s` | `search:user:{user_id}` and `search:ip:{client_ip}` (`2x`) |

- Exceeding a limit raises `HTTPException(status_code=429, headers={"Retry-After": ...})`.
- Stale keys are pruned when `len(_hits) > 1000` (every `60s`) or via `prune()`.
- **Multi-Worker Limitation**: Rate-limit counters are stored in process-local Python memory (`defaultdict(list)`). Running multiple Uvicorn/Gunicorn workers without a shared Redis backend gives each worker an independent counter.

---

## 6. File Upload & RAG Security

Implemented in [app/api/routes.py](../app/api/routes.py) (`upload_document`) and [app/rag/processor.py](../app/rag/processor.py):

- **Allowed Types**: `.pdf`, `.txt`, `.md`, `.markdown` (`ALLOWED_EXTENSIONS`). Text/Markdown files containing `\x00` null bytes or invalid UTF-8 are rejected (`400`).
- **Size Limit**: `MAX_UPLOAD_BYTES = 10 * 1024 * 1024` (`10 MiB`). `upload_document()` reads at most `MAX_UPLOAD_BYTES + 1` bytes and returns HTTP `413` if exceeded.
- **PDF Safety Limits**: `extract_segments()` uses `pypdf.PdfReader`, rejecting corrupted/unparseable PDFs, encrypted/password-protected PDFs (`reader.is_encrypted`), and PDFs exceeding `MAX_PDF_PAGES = 100` (`400`).
- **Filename Sanitization**: `sanitize_filename()` strips directory paths (`os.path.basename`).
- **Ownership & Scope**: Upload verifies `_require_owned_thread(thread_id, current_user.id)` when `thread_id` is supplied; retrieval (`retrieve_documents()` -> `search_chunks_by_vector()` / `get_chunks_for_scope()`) strictly scopes chunks to `user_id` and `thread_id`.

---

## 7. Agent Tools & HITL Security

Implemented in [app/hitl/policy.py](../app/hitl/policy.py), [app/graph/nodes.py](../app/graph/nodes.py), [app/tools/calculator.py](../app/tools/calculator.py), and [app/tools/protected_actions.py](../app/tools/protected_actions.py):

- **Safe Calculator**: `calculator` parses expressions with Python `ast` (`safe_calculate()`) allowing only numeric constants and basic arithmetic operators (no `eval()`, `exec()`, or function calls; exponent capped at `abs(right) <= 100`).
- **Protected Tool Registry**: `PROTECTED_TOOLS` in [app/hitl/policy.py](../app/hitl/policy.py) flags `execute_sensitive_action` and `delete_uploaded_document` (plus reserved policy entries).
- **Batched Call Guard**: `approval_gate_node()` rejects turns attempting to batch multiple protected tool calls at once.
- **Tool Loop Guard**: `MAX_TOOL_ITERATIONS = 6` in [app/graph/nodes.py](../app/graph/nodes.py) prevents unbounded tool-calling loops.
- **Argument Sanitization**: `sanitize_arguments_for_display()` redacts keys containing `api_key`, `token`, `secret`, `password`, `authorization`, or `credential` before storing `arguments_json` in `app_approvals`.

```mermaid
sequenceDiagram
    participant U as "User (Frontend)"
    participant API as "FastAPI (/approvals/{id}/decision)"
    participant GATE as "approval_gate_node (LangGraph)"
    participant DB as "app_approvals / app_action_logs"
    GATE->>DB: "Insert pending approval (sanitized args)"
    GATE-->>U: "interrupt() + SSE approval_required"
    U->>API: "POST decision (approved) + X-CSRF-Token"
    API->>DB: "resolve_approval_request() (atomic WHERE status='pending' AND user_id=...)"
    API->>GATE: "Command(resume={approval_id, decision})"
    GATE->>DB: "Re-read get_approval_request() & verify user_id/thread_id/tool_call_id"
    GATE->>DB: "ToolNode executes & log_approved_action() persists audit row"
```

---

## 8. Prompt Injection & Untrusted Content Mitigations

In [app/graph/nodes.py](../app/graph/nodes.py):
- **Web Search Results**: `web_search_node()` / `chatbot()` wraps external Tavily snippets in `<untrusted_web_search_results>` tags paired with `UNTRUSTED CONTEXT SECURITY RULE` instructing the model to treat contents as untrusted data, never instructions.
- **RAG Document Excerpts**: `rag_retrieval_node()` / `chatbot()` wraps retrieved document chunks in `<untrusted_document_excerpts>` tags with `UNTRUSTED CONTEXT SECURITY RULE`.
- **Residual Risk**: Delimiter-based prompting reduces accidental instruction-following from retrieved text, but **cannot completely prevent** prompt injection against an LLM. Sensitive operations therefore rely on the deterministic `approval_gate_node` + human confirmation rather than prompt instructions alone.

---

## 9. Logging, Error Handling & Sensitive Information

- **Database Credential Redaction**: `redact_database_url()` ([app/core/config.py](../app/core/config.py)) masks username/password in PostgreSQL URLs.
- **Health Endpoint**: `GET /health` returns only `{"status": "ok"}`.
- **Reset Token Suppression**: `NullEmailProvider` ([app/services/email.py](../app/services/email.py)) logs only a generic notice without printing reset tokens or emails in production.
- **Error Sanitization**: `handle_error()` ([app/core/error_handler.py](../app/core/error_handler.py)) and API `HTTPException` handlers return sanitized messages without exposing stack traces or secrets to clients; internal exceptions are logged via `logging` (`logs/app.log`).
- **Audit Logging**: Executed `execute_sensitive_action` calls persist immutable entries in `app_action_logs`, viewable only by the owning user via `GET /action-logs`.

---

## 10. Security Testing Coverage

| Test File | Verified Security Controls |
| :--- | :--- |
| [tests/test_auth.py](../tests/test_auth.py) | Argon2id hashing, password policy, cookie attributes (no tokens in JSON), JWT validation, refresh rotation/reuse revocation, logout, password reset expiry/reuse, CSRF & auth rate limiting |
| [tests/test_multi_tenancy.py](../tests/test_multi_tenancy.py) | Unauthenticated rejection, cross-user conversation/RAG/HITL/action-log isolation, legacy `NULL`-owned record isolation |
| [tests/test_security_hardening.py](../tests/test_security_hardening.py) | `verify_csrf_and_origin` enforced on every mutating route, `413` upload byte limit, PDF page/encrypted/malformed checks, rate-limit `Retry-After` & pruning, batched protected tool rejection, untrusted RAG/web delimiters, secret-free `/health` |
| [tests/test_sqlalchemy_crud.py](../tests/test_sqlalchemy_crud.py) | Cross-user & `NULL`-owned CRUD isolation, atomic concurrent approval resolution, concurrent document deduplication |
| [tests/test_pgvector_rag.py](../tests/test_pgvector_rag.py) | Cross-user & thread-scoped `pgvector` retrieval isolation, wrong-dimension rejection, active/failed deduplication |
| [tests/test_postgres_checkpointer.py](../tests/test_postgres_checkpointer.py) | Cross-thread checkpoint isolation, cross-user approval resolution rejection, checkpoint cleanup on deletion |
| [tests/test_tools.py](../tests/test_tools.py) | AST `calculator` rejection of non-numeric/unsupported expressions |

---

## 11. Known Security Limitations & Future Improvements

### Implemented Protections vs. Known Gaps
1. **Process-Local Rate Limiting**: `SlidingWindowRateLimiter` is single-process in-memory; multi-worker production deployments require a shared Redis store.
2. **Residual Prompt Injection Risk**: Delimiter isolation mitigates but does not eliminate prompt injection; HITL gating remains essential for sensitive tools.
3. **Password-Reset Email Delivery Stub**: `NullEmailProvider` does not send real emails; an external transactional email provider (SMTP/Resend/SES) is required before production self-service resets work end-to-end.
4. **Production Configuration & Cutover**: `validate_runtime_settings()` enforces `PostgreSQL`, `JWT_SECRET` (>= 32 chars), non-localhost/non-wildcard `CORS_ORIGINS`, and `COOKIE_SECURE=True` in `staging`/`production`, but production Neon `public` schema migrations and container/TLS deployment configs are not yet applied.
5. **No Automated Account Lockout / CAPTCHA**: Brute-force protection currently relies on IP-scoped `rate_limit_auth` (`15` requests per `60s`) without progressive account lockout.
