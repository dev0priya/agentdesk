# AgentDesk — API Reference

This document provides the complete, codebase-verified REST and Server-Sent Events (SSE) API reference for **AgentDesk**, covering all **29** registered FastAPI endpoints, request/response schemas, authentication and CSRF requirements, streaming event payloads, error formats, and Next.js frontend integration.

---

## Table of Contents

1. [API Overview](#1-api-overview)
2. [Authentication & Security Requirements](#2-authentication--security-requirements)
3. [Health & System Endpoints](#3-health--system-endpoints)
4. [Authentication Endpoints (`/auth/*`)](#4-authentication-endpoints-auth)
5. [Conversations & Chat Endpoints](#5-conversations--chat-endpoints)
6. [Streaming API (SSE)](#6-streaming-api-sse)
7. [Document Upload & RAG Endpoints](#7-document-upload--rag-endpoints)
8. [Human-in-the-Loop (HITL) Approvals & Audit Logs](#8-human-in-the-loop-hitl-approvals--audit-logs)
9. [Error Handling](#9-error-handling)
10. [Frontend Integration Mapping](#10-frontend-integration-mapping)
11. [API Workflow Diagrams](#11-api-workflow-diagrams)

---

## 1. API Overview

- **Backend Framework**: FastAPI (`0.165.0`) served via Uvicorn ASGI ([api.py](../api.py)).
- **Local Base URL**: `http://127.0.0.1:8000` (or `http://localhost:8000`, configured in [frontend/src/lib/auth.ts](../frontend/src/lib/auth.ts)).
- **Router Organization**:
  - System route mounted on `app` in [api.py](../api.py): `/health`.
  - Authentication router mounted with prefix `/auth` in [app/auth/routes.py](../app/auth/routes.py).
  - Application router mounted at root `/` in [app/api/routes.py](../app/api/routes.py).
- **Request & Response Formats**:
  - Standard endpoints accept and return `application/json`.
  - File upload (`POST /documents/upload`) accepts `multipart/form-data`.
  - Streaming endpoints return `text/event-stream` (Server-Sent Events).
- **CORS Configuration**: Configured in [api.py](../api.py) with `allow_credentials=True`, `allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"]`, `allow_headers=["Content-Type", "X-CSRF-Token"]`, and `expose_headers=["X-CSRF-Token"]`.

---

## 2. Authentication & Security Requirements

### 2.1 Cookie-Based Authentication
- **`agentdesk_access`**: HttpOnly JWT access cookie (`15` minutes default), validated by `get_current_user` ([app/auth/dependencies.py](../app/auth/dependencies.py)).
- **`agentdesk_refresh`**: HttpOnly opaque refresh token (`7` days default), stored as a SHA-256 hash in `user_sessions` and rotated on every `POST /auth/refresh`.
- **Clients must send `credentials: "include"`** so browsers transmit cookies cross-origin.

### 2.2 CSRF & Origin Validation
- `verify_csrf_and_origin()` ([app/core/security.py](../app/core/security.py)) is enforced on all state-changing endpoints (`POST`, `PATCH`, `DELETE`):
  1. Validates `Origin` (or `Referer` origin) against `settings.CORS_ORIGINS`.
  2. Compares the `X-CSRF-Token` request header against the `agentdesk_csrf` cookie using `hmac.compare_digest`.
- Obtain the CSRF token first via `GET /auth/csrf` (returned in both the `agentdesk_csrf` cookie and the `X-CSRF-Token` response header).

### 2.3 Ownership, Rate Limiting & Upload Limits
- **User Ownership**: Every conversation, document, approval, and action log is filtered by `current_user.id`. Unauthorized `thread_id` access returns `404 Conversation not found` via `_require_owned_thread()`.
- **Rate Limiting**: In-memory `SlidingWindowRateLimiter` ([app/core/rate_limit.py](../app/core/rate_limit.py)) enforces per-user and per-IP limits on auth, chat, upload, and search endpoints, returning `429` with `Retry-After`.
- **Upload Limits**: `POST /documents/upload` rejects files larger than `MAX_UPLOAD_BYTES` (`10 MiB` -> `413`), encrypted/malformed PDFs (`400`), and PDFs exceeding `MAX_PDF_PAGES` (`100` -> `400`).

---

## 3. Health & System Endpoints

### `GET /health`
- **Purpose**: Lightweight liveness/readiness check without exposing database or internal configuration details.
- **Auth / CSRF**: Public (no auth or CSRF required).
- **Source**: [api.py](../api.py#L54)
- **Response (`200 OK`)**:
```json
{
  "status": "ok"
}
```

---

## 4. Authentication Endpoints (`/auth/*`)

All auth endpoints are defined in [app/auth/routes.py](../app/auth/routes.py) with schemas in [app/auth/schemas.py](../app/auth/schemas.py).

| Method | Route | Purpose | Auth | Required Headers |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/auth/csrf` | Issue/return CSRF token | Public | None |
| `POST` | `/auth/signup` | Register user account | Public | `Content-Type`, `Origin`, `X-CSRF-Token` (when enforcing) |
| `POST` | `/auth/login` | Authenticate & set cookies | Public | `Content-Type`, `Origin`, `X-CSRF-Token` |
| `POST` | `/auth/refresh` | Rotate refresh session | `agentdesk_refresh` cookie | `Origin`, `X-CSRF-Token` |
| `POST` | `/auth/logout` | Revoke session & clear cookies | Optional refresh cookie | `Origin`, `X-CSRF-Token` |
| `GET` | `/auth/me` | Get current user profile | `get_current_user` | Cookie `agentdesk_access` |
| `GET` | `/auth/sessions` | List active sessions | `get_current_user` | Cookie `agentdesk_access` |
| `DELETE` | `/auth/sessions/{session_id}` | Revoke specific session | `get_current_user` | `Origin`, `X-CSRF-Token` |
| `POST` | `/auth/password-reset/request` | Create reset token | Public | `Content-Type`, `Origin`, `X-CSRF-Token` |
| `POST` | `/auth/password-reset/confirm` | Reset password with token | Public | `Content-Type`, `Origin`, `X-CSRF-Token` |

### `GET /auth/csrf`
- **Response (`200 OK`)**: Sets `agentdesk_csrf` cookie and `X-CSRF-Token` header, returning `{"csrf_token": "<opaque_token>"}`.

### `POST /auth/signup`
- **Request Body (`SignupRequest`)**:
```json
{
  "email": "student@example.com",
  "password": "StrongPassword123!",
  "full_name": "Alex Student"
}
```
- **Response (`201 Created`, `UserResponse`)**:
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "email": "student@example.com",
  "full_name": "Alex Student",
  "is_active": true,
  "is_verified": false,
  "created_at": "2026-12-04T06:00:00Z"
}
```
- **Errors**: `400` (weak password policy failure), `409` (email already registered), `422` (invalid email/length), `429` (rate limit).

### `POST /auth/login`
- **Request Body (`LoginRequest`)**:
```json
{
  "email": "student@example.com",
  "password": "StrongPassword123!"
}
```
- **Response (`200 OK`)**: Sets `agentdesk_access` and `agentdesk_refresh` HttpOnly cookies and returns:
```json
{
  "user": {
    "id": "550e8400-e29b-41d4-a716-446655440000",
    "email": "student@example.com",
    "full_name": "Alex Student",
    "is_active": true,
    "is_verified": false,
    "created_at": "2026-12-04T06:00:00Z"
  }
}
```
- **Errors**: `401` (invalid credentials), `403` (inactive user), `429` (rate limit).

### `POST /auth/refresh`
- **Request Body**: None (reads `agentdesk_refresh` cookie).
- **Response (`200 OK`)**: Rotates refresh token in `user_sessions`, sets new auth cookies, and returns `{"status": "refreshed"}`.
- **Errors**: `401` (missing, invalid, expired, or reused refresh token), `403` (CSRF/Origin failure), `429` (rate limit).

### `POST /auth/logout`
- **Request Body**: None.
- **Response (`200 OK`)**: Revokes current session (if present) and clears auth cookies: `{"status": "logged_out"}`.

### `GET /auth/me`
- **Response (`200 OK`, `UserResponse`)**: Returns authenticated user's profile JSON.
- **Errors**: `401` (missing/expired/invalid token or revoked session).

### `GET /auth/sessions`
- **Response (`200 OK`, `list[SessionResponse]`)**:
```json
[
  {
    "id": "8a1b2c3d-0000-4000-8000-000000000001",
    "created_at": "2026-12-04T06:00:00Z",
    "expires_at": "2026-12-11T06:00:00Z",
    "user_agent": "Mozilla/5.0",
    "is_current": true
  }
]
```

### `DELETE /auth/sessions/{session_id}`
- **Path Parameter**: `session_id` (UUID string).
- **Response (`200 OK`)**: `{"status": "revoked"}`.
- **Errors**: `404` (session not found for current user), `403` (CSRF/Origin failure).

### `POST /auth/password-reset/request`
- **Request Body (`PasswordResetRequest`)**: `{"email": "student@example.com"}`.
- **Response (`200 OK`)**: Generic anti-enumeration message `{"message": "If an account with that email exists, password reset instructions have been sent."}`.

### `POST /auth/password-reset/confirm`
- **Request Body (`PasswordResetConfirmRequest`)**:
```json
{
  "token": "<reset_token_from_delivery>",
  "new_password": "NewStrongPassword456!"
}
```
- **Response (`200 OK`)**: Updates password hash, marks token used, revokes active sessions, and returns `{"message": "Password has been reset. Please log in again."}`.
- **Errors**: `400` (invalid/expired/used token or weak password).

---

## 5. Conversations & Chat Endpoints

Defined in [app/api/routes.py](../app/api/routes.py) with schemas in [app/api/schemas.py](../app/api/schemas.py). All endpoints require `get_current_user`; all mutating endpoints require `verify_csrf_and_origin`.

### `POST /conversations`
- **Purpose**: Create a new conversation thread owned by the current user.
- **Request Body**: None.
- **Response (`200 OK`)**:
```json
{
  "thread_id": "11111111-2222-3333-4444-555555555555",
  "title": "New Chat"
}
```

### `GET /conversations`
- **Query Parameters**: `sort` (`"recent"` default, or `"oldest"`).
- **Response (`200 OK`)**:
```json
{
  "conversations": [
    {
      "thread_id": "11111111-2222-3333-4444-555555555555",
      "title": "Project Architecture Notes",
      "created_at": "2026-12-04T11:00:00",
      "updated_at": "2026-12-04T11:05:00",
      "is_pinned": false
    }
  ]
}
```

### `GET /conversations/search`
- **Query Parameters**: `q` (search string, required).
- **Rate Limit**: `SEARCH_RATE_LIMIT_MAX` (`30` / `60s`).
- **Response (`200 OK`)**: `{"results": [{"thread_id": "...", "title": "...", "match_type": "title|message", "snippet": "...", "updated_at": "..."}]}`.

### `GET /conversations/{thread_id}`
- **Path Parameter**: `thread_id`.
- **Purpose**: Load persisted message history from LangGraph checkpoint state.
- **Response (`200 OK`)**:
```json
{
  "thread_id": "11111111-2222-3333-4444-555555555555",
  "messages": [
    {"role": "user", "content": "What is 25 * 4?"},
    {"role": "assistant", "content": "25 * 4 is 100."}
  ]
}
```
- **Errors**: `404` (conversation not found or owned by another user).

### `PATCH /conversations/{thread_id}`
- **Request Body (`RenameConversationRequest`)**: `{"title": "Updated Title"}` (`1`–`80` chars).
- **Response (`200 OK`)**: `{"status": "updated", "thread_id": "...", "title": "Updated Title"}`.

### `PATCH /conversations/{thread_id}/pin`
- **Request Body (`PinConversationRequest`)**: `{"is_pinned": true}`.
- **Response (`200 OK`)**: `{"status": "updated", "thread_id": "...", "is_pinned": true}`.

### `DELETE /conversations/{thread_id}`
- **Purpose**: Delete conversation metadata, associated documents/chunks, approvals, and LangGraph checkpoint rows for `thread_id`.
- **Response (`200 OK`)**: `{"status": "deleted", "thread_id": "..."}`.

### `POST /chat`
- **Purpose**: Synchronous (non-streaming) chat invocation.
- **Rate Limit**: `CHAT_RATE_LIMIT_MAX` (`30` / `60s`).
- **Request Body (`ChatRequest`)**:
```json
{
  "message": "Calculate (15 + 5) * 3",
  "thread_id": "11111111-2222-3333-4444-555555555555"
}
```
- **Response (`200 OK`, `ChatResponse`)**:
```json
{
  "response": "(15 + 5) * 3 equals 60.",
  "thread_id": "11111111-2222-3333-4444-555555555555"
}
```
- **Notes**: If `thread_id` is `null`, a new conversation is created automatically.

---

## 6. Streaming API (SSE)

### Streaming Endpoints
All streaming endpoints require `get_current_user`, `verify_csrf_and_origin`, and `CHAT_RATE_LIMIT_MAX`, returning `text/event-stream` (`Cache-Control: no-cache`, `X-Accel-Buffering: no`):

1. **`POST /chat/stream`**: Accepts `ChatRequest` (`{"message": "...", "thread_id": "..."}`) and streams a new turn.
2. **`POST /chat/edit/stream`**: Accepts `EditMessageRequest` (`{"thread_id": "...", "message_index": 0, "message": "...", "user_message_index": 0}`), removes subsequent messages from LangGraph state via `RemoveMessage`, and streams the new branch.
3. **`POST /chat/regenerate/stream`**: Accepts `RegenerateRequest` (`{"thread_id": "..."}`), removes the last assistant/tool messages, and re-streams from the last user prompt.
4. **`POST /approvals/{approval_id}/decision`**: Resumes an interrupted graph via `Command(resume=...)` and streams the continuation.

### Emitted SSE Event Payloads (`create_streaming_response`)
Each event is emitted as `data: <json>\n\n` ([app/api/routes.py](../app/api/routes.py#L122-L290)):

- **Token Event**:
```json
{"token": "Hello", "thread_id": "11111111-2222-3333-4444-555555555555"}
```
- **Custom Status / Progress Event** (from graph nodes):
```json
{"status": "searching", "message": "Searching the web...", "thread_id": "..."}
```
- **Tool Started / Completed Event**:
```json
{"status": "tool_started", "tool": "calculator", "message": "Running calculator...", "thread_id": "..."}
```
```json
{"status": "tool_completed", "tool": "calculator", "message": "calculator completed.", "thread_id": "..."}
```
- **HITL Approval Required Event**:
```json
{
  "status": "approval_required",
  "message": "Human approval required before executing action.",
  "thread_id": "...",
  "approval": {
    "id": "appr-uuid",
    "thread_id": "...",
    "tool_name": "execute_sensitive_action",
    "tool_call_id": "tc-1",
    "arguments": {"action_type": "send_email", "target": "ops@example.com"},
    "summary": "Send summary email",
    "status": "pending",
    "created_at": "2026-12-04T11:10:00"
  }
}
```
- **Completion Marker**: `data: [DONE]\n\n`
- **Streaming Error Event**:
```json
{"error": "Streaming response failed. Please try again.", "thread_id": "..."}
```

### Frontend Stream Consumption & Stop/Cancel
`streamResponse()` in [frontend/src/app/page.tsx](../frontend/src/app/page.tsx) uses `fetch` (`apiFetch`) with `AbortController` (`controllerRef.current`), reading chunks via `response.body.getReader()` and `TextDecoder`. Clicking Stop/canceling aborts the client `AbortController` (`controllerRef.current?.abort()`).

---

## 7. Document Upload & RAG Endpoints

### `POST /documents/upload`
- **Auth / CSRF**: `get_current_user` + `verify_csrf_and_origin` + `UPLOAD_RATE_LIMIT_MAX` (`10` / `60s`).
- **Request (`multipart/form-data`)**: `file` (`UploadFile`, `.pdf`/`.txt`/`.md`/`.markdown`), optional `thread_id` (`Form(None)`).
- **Response (`200 OK`)**:
```json
{
  "id": "doc-uuid",
  "user_id": "user-uuid",
  "thread_id": "thread-uuid",
  "filename": "architecture.pdf",
  "file_type": "pdf",
  "file_size": 24576,
  "chunk_count": 12,
  "status": "ready",
  "deduplicated": false
}
```
- **Errors**: `400` (unsupported type, encrypted/corrupted PDF, >100 pages, empty text), `404` (unowned `thread_id`), `413` (exceeds `MAX_UPLOAD_BYTES`), `429` (rate limit), `503` (embedding provider error).

### `GET /documents`
- **Query Parameters**: Optional `thread_id`.
- **Response (`200 OK`)**:
```json
{
  "documents": [
    {
      "id": "doc-uuid",
      "user_id": "user-uuid",
      "thread_id": "thread-uuid",
      "filename": "architecture.pdf",
      "file_type": "pdf",
      "file_size": 24576,
      "chunk_count": 12,
      "status": "ready",
      "error_message": null,
      "created_at": "2026-12-04T11:15:00"
    }
  ]
}
```

### `GET /documents/{document_id}`
- **Response (`200 OK`)**: `{"document": { ... }}` (`404` if not found or owned by another user).

### `DELETE /documents/{document_id}`
- **Query Parameters**: Optional `thread_id`.
- **Auth / CSRF**: `get_current_user` + `verify_csrf_and_origin`.
- **Response (`200 OK`)**: `{"status": "deleted", "document_id": "doc-uuid"}` (`404` if not found).

---

## 8. Human-in-the-Loop (HITL) Approvals & Audit Logs

### `GET /conversations/{thread_id}/pending-approval`
- **Auth**: `get_current_user` + `_require_owned_thread()`.
- **Response (`200 OK`)**: Returns `{"pending_approval": null}` or `{"pending_approval": { ... }}` with sanitized JSON `arguments`.

### `POST /approvals/{approval_id}/decision`
- **Auth / CSRF**: `get_current_user` + `verify_csrf_and_origin` + `_require_owned_thread()`.
- **Request Body (`ApprovalDecisionRequest`)**:
```json
{
  "thread_id": "11111111-2222-3333-4444-555555555555",
  "decision": "approved",
  "reason": "Verified recipient and summary"
}
```
- **Response (`200 OK`)**: Returns `text/event-stream` SSE response resuming the interrupted LangGraph execution via `Command(resume={"approval_id": ..., "decision": ..., "reason": ...})`.
- **Errors**: `403` (approval does not belong to `thread_id`), `404` (approval or thread not found), `409` (already approved/rejected).

### `GET /action-logs`
- **Query Parameters**: Optional `thread_id`.
- **Auth**: `get_current_user`.
- **Response (`200 OK`)**:
```json
{
  "action_logs": [
    {
      "id": "log-uuid",
      "user_id": "user-uuid",
      "thread_id": "thread-uuid",
      "approval_id": "appr-uuid",
      "action_type": "send_email",
      "target": "ops@example.com",
      "summary": "Send weekly report",
      "created_at": "2026-12-04T11:20:00"
    }
  ]
}
```

---

## 9. Error Handling

| HTTP Status | Trigger | Example Response |
| :--- | :--- | :--- |
| `400 Bad Request` | Invalid document/PDF, weak password, invalid reset token, invalid edit index | `{"detail": "Encrypted or password-protected PDF files are not supported."}` |
| `401 Unauthorized` | Missing/expired/invalid `agentdesk_access` or `agentdesk_refresh` cookie, bad login | `{"detail": "Not authenticated."}` |
| `403 Forbidden` | CSRF token mismatch, invalid `Origin`, inactive account, thread/approval mismatch | `{"detail": "CSRF validation failed."}` |
| `404 Not Found` | Unowned or nonexistent conversation, document, session, or approval | `{"detail": "Conversation not found"}` |
| `409 Conflict` | Duplicate signup email or already-resolved HITL approval | `{"detail": "Approval request has already been approved."}` |
| `413 Content Too Large` | Uploaded file exceeds `MAX_UPLOAD_BYTES` | `{"detail": "File exceeds maximum allowed size of 10 MB."}` |
| `422 Unprocessable Entity` | Pydantic schema validation error | Standard FastAPI validation JSON (`{"detail": [...]}`) |
| `429 Too Many Requests` | Sliding-window rate limit exceeded (includes `Retry-After` header) | `{"detail": "Rate limit exceeded. Please try again later."}` |
| `503 Service Unavailable` | Embedding provider failure during upload | `{"detail": "Failed to generate document embeddings..."}` |

---

## 10. Frontend Integration Mapping

All frontend HTTP requests flow through `apiFetch()` in [frontend/src/lib/auth.ts](../frontend/src/lib/auth.ts), which injects `credentials: "include"`, `X-CSRF-Token`, and single-flight `401` refresh retries.

| Frontend Action | Frontend Source | Backend Endpoint |
| :--- | :--- | :--- |
| Login / Signup / Logout | `loginUser`, `signupUser`, `logoutUser` ([auth.ts](../frontend/src/lib/auth.ts)) | `POST /auth/login`, `/auth/signup`, `/auth/logout` |
| Session Check & Refresh | `getCurrentUser`, `refreshSession` ([auth.ts](../frontend/src/lib/auth.ts)) | `GET /auth/me`, `POST /auth/refresh` |
| Password Reset | `requestPasswordReset`, `confirmPasswordReset` ([auth.ts](../frontend/src/lib/auth.ts)) | `POST /auth/password-reset/request`, `/confirm` |
| Stream Chat / Edit / Regenerate | `streamResponse` ([page.tsx](../frontend/src/app/page.tsx)) | `POST /chat/stream`, `/chat/edit/stream`, `/chat/regenerate/stream` |
| Upload / List / Delete Docs | `handleFileUpload`, `apiFetch` ([page.tsx](../frontend/src/app/page.tsx)) | `POST /documents/upload`, `GET /documents`, `DELETE /documents/{id}` |
| HITL Approval Decision | `streamResponse` ([page.tsx](../frontend/src/app/page.tsx)) | `GET /conversations/{id}/pending-approval`, `POST /approvals/{id}/decision` |

---

## 11. API Workflow Diagrams

### Authentication Flow

```mermaid
sequenceDiagram
    participant FE as "Next.js Frontend"
    participant API as "FastAPI (/auth/*)"
    participant DB as "PostgreSQL / SQLite"
    FE->>API: "GET /auth/csrf"
    API-->>FE: "Set-Cookie agentdesk_csrf + X-CSRF-Token"
    FE->>API: "POST /auth/login (X-CSRF-Token)"
    API->>DB: "Verify Argon2id + insert user_sessions"
    API-->>FE: "Set-Cookie agentdesk_access, agentdesk_refresh"
    FE->>API: "GET /conversations"
    API-->>FE: "401 Unauthorized (expired access JWT)"
    FE->>API: "POST /auth/refresh (X-CSRF-Token + refresh cookie)"
    API->>DB: "Rotate refresh_token_hash in user_sessions"
    API-->>FE: "200 OK + rotated cookies"
```

### Chat, RAG Upload & HITL Streaming Flows

```mermaid
sequenceDiagram
    participant FE as "Next.js Frontend"
    participant API as "FastAPI (/chat/stream, /documents, /approvals)"
    participant LG as "LangGraph + Checkpointer"
    FE->>API: "POST /documents/upload (multipart + X-CSRF-Token)"
    API-->>FE: "200 OK (status=ready, chunk_count)"
    FE->>API: "POST /chat/stream (message, thread_id, X-CSRF-Token)"
    API->>LG: "graph.stream(messages, config)"
    LG-->>API: "custom: approval_required (interrupt)"
    API-->>FE: "SSE data: {status: approval_required, approval}"
    FE->>API: "POST /approvals/{id}/decision (approved, X-CSRF-Token)"
    API->>LG: "graph.stream(Command(resume=approved), config)"
    LG-->>API: "ToolNode executes + AI final tokens"
    API-->>FE: "SSE tokens + data: [DONE]"
```
