# AgentDesk — Frontend-Backend Communication Diagram

## Purpose
This diagram details how the Next.js frontend ([frontend/src/lib/auth.ts](../../frontend/src/lib/auth.ts), [frontend/src/app/page.tsx](../../frontend/src/app/page.tsx)) communicates with FastAPI ([app/auth/routes.py](../../app/auth/routes.py), [app/api/routes.py](../../app/api/routes.py)) using cookies, CSRF tokens, SSE streaming, document uploads, and HITL approvals.

## Diagram

```mermaid
sequenceDiagram
    participant UI as "Next.js UI (page.tsx)"
    participant LIB as "apiFetch() (lib/auth.ts)"
    participant FAST as "FastAPI (auth/routes.py, api/routes.py)"
    participant LG as "LangGraph (stream_mode=[messages, custom])"
    participant DB as "SQLAlchemy / Checkpointer"

    UI->>LIB: "Initial load -> getCurrentUser()"
    LIB->>FAST: "GET /auth/me (credentials: include)"
    FAST-->>LIB: "200 UserResponse (or 401 -> single-flight POST /auth/refresh)"

    UI->>LIB: "Create / list / load conversation"
    LIB->>FAST: "POST /conversations | GET /conversations | GET /conversations/{thread_id}"
    FAST->>DB: "Verify user_id ownership + load checkpoint state"
    FAST-->>UI: "200 JSON"

    UI->>LIB: "handleFileUpload() -> FormData"
    LIB->>FAST: "POST /documents/upload (X-CSRF-Token)"
    FAST->>DB: "Process, embed, store in app_documents + app_document_chunks"
    FAST-->>UI: "200 Document metadata"

    UI->>LIB: "streamResponse('/chat/stream', {message, thread_id})"
    LIB->>FAST: "POST /chat/stream (X-CSRF-Token + Origin + AbortController)"
    FAST->>LG: "graph.stream(..., stream_mode=[messages, custom])"
    LG-->>FAST: "custom: started / tool_started / tool_completed / approval_required"
    FAST-->>UI: "SSE data: {status, message, tool, approval, citations}"
    LG-->>FAST: "messages: AI text chunks"
    FAST-->>UI: "SSE data: {token, thread_id}"
    FAST-->>UI: "SSE data: [DONE] (or {error, thread_id})"

    opt "When approval_required received"
        UI->>LIB: "streamResponse('/approvals/{id}/decision', {thread_id, decision})"
        LIB->>FAST: "POST /approvals/{id}/decision (X-CSRF-Token)"
        FAST->>LG: "graph.stream(Command(resume=...), config)"
        FAST-->>UI: "SSE resumed tokens + data: [DONE]"
    end
```

## Explanation
- **Transport & Security**: `apiFetch()` always sets `credentials: "include"`, injects `X-CSRF-Token` (obtained from `agentdesk_csrf` cookie or `GET /auth/csrf`) on mutating methods, and performs a single-flight `POST /auth/refresh` on `401`.
- **SSE Streaming & Cancel**: `streamResponse()` reads `text/event-stream` chunks via `ReadableStream` and supports client-side cancellation via `AbortController` (`controllerRef.current?.abort()`).
- **Verified Event Payloads**: `create_streaming_response()` emits JSON events containing `token`, `status` (`started`, `completed`, `tool_started`, `tool_completed`, `approval_required`, `working`), `tool`, `approval`, `citations`, `error`, and the terminal `data: [DONE]\n\n` marker.
