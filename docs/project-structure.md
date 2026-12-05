# AgentDesk — Project Structure & Module Architecture

This document provides a complete, codebase-verified guide to the **AgentDesk** directory layout, module responsibilities, component relationships, runtime execution flows, and engineering conventions.

---

## Table of Contents

1. [Complete Project Directory Tree](#1-complete-project-directory-tree)
2. [Root-Level Files](#2-root-level-files)
3. [Backend Module Responsibilities (`app/`)](#3-backend-module-responsibilities-app)
4. [Database Migrations (`alembic/`)](#4-database-migrations-alembic)
5. [Frontend Structure (`frontend/`)](#5-frontend-structure-frontend)
6. [Test Suite Structure (`tests/`)](#6-test-suite-structure-tests)
7. [Module Relationships](#7-module-relationships)
8. [Key Execution Flows](#8-key-execution-flows)
9. [Architecture & Codebase Conventions](#9-architecture--codebase-conventions)

---

## 1. Complete Project Directory Tree

The tree below excludes generated/environment directories (`.venv/`, `node_modules/`, `.next/`, `__pycache__/`, `.pytest_cache/`, `logs/`) and environment secret files (`.env*`).

```text
.
├── alembic/
│   ├── env.py
│   ├── script.py.mako
│   └── versions/
│       ├── 0001_phase3_saas_schema.py
│       └── 0002_pgvector_and_doc_dedup.py
├── alembic.ini
├── api.py
├── chatbot_memory.db
├── main.py
├── requirements.txt
├── app/
│   ├── api/
│   │   ├── _init_.py
│   │   ├── routes.py
│   │   └── schemas.py
│   ├── auth/
│   │   ├── __init__.py
│   │   ├── dependencies.py
│   │   ├── routes.py
│   │   └── schemas.py
│   ├── core/
│   │   ├── __init__.py
│   │   ├── config.py
│   │   ├── error_handler.py
│   │   ├── exceptions.py
│   │   ├── logging_config.py
│   │   ├── rate_limit.py
│   │   └── security.py
│   ├── database/
│   │   ├── db.py
│   │   ├── models.py
│   │   └── session.py
│   ├── features/
│   │   ├── commands.py
│   │   └── conversations.py
│   ├── graph/
│   │   ├── nodes.py
│   │   ├── state.py
│   │   └── workflow.py
│   ├── hitl/
│   │   ├── __init__.py
│   │   └── policy.py
│   ├── rag/
│   │   ├── __init__.py
│   │   ├── embeddings.py
│   │   ├── processor.py
│   │   └── retriever.py
│   ├── services/
│   │   ├── chat_service.py
│   │   ├── email.py
│   │   ├── llm.py
│   │   └── streaming.py
│   └── tools/
│       ├── __init__.py
│       ├── calculator.py
│       ├── protected_actions.py
│       ├── source_evaluator.py
│       ├── toolkit.py
│       └── web_search.py
├── frontend/
│   ├── eslint.config.mjs
│   ├── next-env.d.ts
│   ├── next.config.ts
│   ├── package.json
│   ├── package-lock.json
│   ├── README.md
│   ├── tsconfig.json
│   ├── public/
│   │   ├── agentdesk-logo.png
│   │   ├── file.svg
│   │   ├── globe.svg
│   │   ├── next.svg
│   │   ├── vercel.svg
│   │   └── window.svg
│   └── src/
│       ├── app/
│       │   ├── favicon.ico
│       │   ├── forgot-password/
│       │   │   └── page.tsx
│       │   ├── globals.css
│       │   ├── layout.tsx
│       │   ├── login/
│       │   │   └── page.tsx
│       │   ├── page.tsx
│       │   ├── reset-password/
│       │   │   └── page.tsx
│       │   └── signup/
│       │       └── page.tsx
│       └── lib/
│           └── auth.ts
└── tests/
    ├── _init_.py
    ├── test_auth.py
    ├── test_config.py
    ├── test_conversations.py
    ├── test_database.py
    ├── test_error_handler.py
    ├── test_graph_and_api.py
    ├── test_integration.py
    ├── test_multi_tenancy.py
    ├── test_pgvector_rag.py
    ├── test_phase3_foundation.py
    ├── test_postgres_checkpointer.py
    ├── test_rag_and_hitl.py
    ├── test_security_hardening.py
    ├── test_sqlalchemy_crud.py
    └── test_tools.py
```

---

## 2. Root-Level Files

| File | Purpose & Responsibility | Interacts With |
| :--- | :--- | :--- |
| [api.py](../api.py) | Primary FastAPI ASGI entry point. Defines `lifespan()` for startup validation, conditional SQLite schema initialization, checkpointer/pool setup, graph compilation (`app.state.graph`), CORS middleware, `/health`, and router mounting. | `app.core.config`, `app.database.db`, `app.database.session`, `app.graph.workflow`, `app.api.routes`, `app.auth.routes` |
| [main.py](../main.py) | Legacy terminal/CLI runner retained from early single-user development. Uses `SqliteSaver.from_conn_string(DB_PATH)` directly rather than the FastAPI auth/PostgreSQL lifecycle. | `app.core.*`, `app.database.db`, `app.features.*`, `app.graph.workflow`, `app.services.chat_service` |
| [requirements.txt](../requirements.txt) | Pinned Python dependencies for FastAPI, Uvicorn, LangGraph, LangChain, SQLAlchemy, Alembic, `psycopg`, `pgvector`, `argon2-cffi`, `PyJWT`, `tavily-python`, and `pypdf`. | `.venv` installation |
| [alembic.ini](../alembic.ini) | Alembic configuration specifying `script_location = alembic` and logging formatters. | `alembic/env.py` |
| [chatbot_memory.db](../chatbot_memory.db) | Local SQLite database file used during local SQLite development. | `app.database.db`, `SqliteSaver` |

---

## 3. Backend Module Responsibilities (`app/`)

### 3.1 API Layer (`app/api/`)
- **[app/api/routes.py](../app/api/routes.py)**: Defines all authenticated application endpoints (`/chat`, `/chat/stream`, `/chat/edit/stream`, `/chat/regenerate/stream`, `/conversations*`, `/documents*`, `/conversations/{thread_id}/pending-approval`, `/approvals/{approval_id}/decision`, `/action-logs`). Enforces `get_current_user`, `verify_csrf_and_origin` on mutating routes, `_require_owned_thread()`, rate limiting, and SSE streaming via `StreamingResponse`.
- **[app/api/schemas.py](../app/api/schemas.py)**: Pydantic request and response models (`ChatRequest`, `ChatResponse`, `RenameConversationRequest`, `PinConversationRequest`, `EditMessageRequest`, `RegenerateRequest`, `ApprovalDecisionRequest`) for input validation and serialization.
- **[app/api/_init_.py](../app/api/_init_.py)**: Package marker file (single-underscore legacy filename).

### 3.2 Authentication & Authorization (`app/auth/`)
- **[app/auth/routes.py](../app/auth/routes.py)**: Implements `/auth/csrf`, `/auth/signup`, `/auth/login`, `/auth/refresh` (with atomic refresh token rotation and reuse detection), `/auth/logout`, `/auth/me`, `/auth/sessions`, `/auth/sessions/{session_id}`, `/auth/password-reset/request`, and `/auth/password-reset/confirm`.
- **[app/auth/dependencies.py](../app/auth/dependencies.py)**: FastAPI dependencies `get_current_user` and `get_current_user_and_session`, validating the `agentdesk_access` JWT cookie and checking active user/session state in the database.
- **[app/auth/schemas.py](../app/auth/schemas.py)**: Pydantic schemas for signup, login, user responses, session responses, and password reset payloads.

### 3.3 Core Configuration, Security & Cross-Cutting Concerns (`app/core/`)
- **[app/core/config.py](../app/core/config.py)**: Loads environment variables via `python-dotenv`, defines `Settings` (LLM, embedding dimensions, RAG chunking/top-k, cookie/JWT, rate limits, DB pool settings, `POSTGRES_CHECKPOINT_SETUP`), implements `validate_runtime_settings()` for staging/production safety, and provides `redact_database_url()` to mask credentials.
- **[app/core/security.py](../app/core/security.py)**: Implements Argon2id password hashing/verification (`argon2-cffi`), password policy checks, HS256 JWT creation/decoding (`PyJWT`), opaque token generation/SHA-256 hashing, HttpOnly cookie helpers, and `verify_csrf_and_origin()`.
- **[app/core/rate_limit.py](../app/core/rate_limit.py)**: Implements in-memory `SlidingWindowRateLimiter` with stale-key pruning, `rate_limit_auth()`, and `enforce_user_and_ip_rate_limit()` returning HTTP `429` with `Retry-After`.
- **[app/core/exceptions.py](../app/core/exceptions.py)**: Defines `AppError`, `ChatError`, `ConversationError`, and `DatabaseError`.
- **[app/core/error_handler.py](../app/core/error_handler.py)**: Logs structured errors and formats user-safe error messages (`handle_error()`).
- **[app/core/logging_config.py](../app/core/logging_config.py)**: Configures rotating file logging (`logs/app.log`) and console stream logging (`setup_logging()`).

### 3.4 Database Layer (`app/database/`)
- **[app/database/models.py](../app/database/models.py)**: Defines SQLAlchemy 2.x ORM models (`Base`) for all 8 SaaS tables: `User`, `UserSession`, `PasswordResetToken`, `Conversation`, `Document`, `DocumentChunk`, `Approval`, and `ActionLog`.
- **[app/database/session.py](../app/database/session.py)**: Manages URL normalization (`to_sqlalchemy_url()`, `to_psycopg_url()`), thread-safe cached SQLAlchemy engine pooling (`get_db_engine()`, `dispose_db_engines()`), transactional `get_db_session()`, and LangGraph checkpointer lifecycle (`get_checkpointer()`, `initialize_postgres_checkpointer()`, `_ensure_postgres_checkpoint_schema()` with PostgreSQL advisory lock coordination).
- **[app/database/db.py](../app/database/db.py)**: Provides all dual-backend SQLAlchemy 2.x CRUD operations for conversations, documents, chunks, approvals, and action logs. Handles SQLite dev initialization (`initialize_database()`), PostgreSQL `pgvector` chunk insertion (`insert_document_chunks()`) and cosine similarity search (`search_chunks_by_vector()`), concurrency-safe document deduplication (`claim_document_for_ingestion()`), atomic approval resolution (`resolve_approval_request()`), and checkpoint cleanup on conversation deletion (`delete_conversation()`).

### 3.5 LangGraph Workflow (`app/graph/`)
- **[app/graph/state.py](../app/graph/state.py)**: Defines `ChatState(TypedDict)` holding `messages` (`add_messages` reducer), web search state, RAG state, `approval_decision`, `route`, and `route_reason`.
- **[app/graph/nodes.py](../app/graph/nodes.py)**: Implements `router_node()`, `web_search_node()`, `rag_retrieval_node()`, `chatbot()`, and `approval_gate_node()` (including HITL `interrupt()`, DB re-validation on resume, and prompt-injection delimiters for untrusted RAG/web data).
- **[app/graph/workflow.py](../app/graph/workflow.py)**: Wires nodes and conditional edges (`route_question`, `tools_condition`, `route_after_approval`) into `build_graph(checkpointer)` and compiles the `StateGraph`.

### 3.6 RAG Pipeline (`app/rag/`)
- **[app/rag/processor.py](../app/rag/processor.py)**: Validates uploaded filenames and bytes (`sanitize_filename()`, `validate_file_type()`), extracts text from PDF/TXT/MD (`extract_segments()` with `pypdf`, rejecting encrypted or oversized PDFs), chunks text (`chunk_segments()` using `RecursiveCharacterTextSplitter`), coordinates deduplication (`claim_document_for_ingestion()`), and stores embeddings (`process_and_store_document()`).
- **[app/rag/embeddings.py](../app/rag/embeddings.py)**: Configures `OpenAIEmbeddings` (`get_embedding_client()`), generates document/query vectors (`embed_texts()`, `embed_query()`), validates vector finiteness and length (`validate_embedding_dimensions()`), packs/unpacks float32 bytes for SQLite (`pack_embedding()`, `unpack_embedding()`), and provides Python `cosine_similarity()`.
- **[app/rag/retriever.py](../app/rag/retriever.py)**: Entry point `retrieve_documents()` routing to PostgreSQL `pgvector` (`search_chunks_by_vector()`) when on PostgreSQL or SQLite (`get_chunks_for_scope()` + Python cosine similarity) when on SQLite.

### 3.7 Human-in-the-Loop Policy (`app/hitl/`)
- **[app/hitl/policy.py](../app/hitl/policy.py)**: Maintains `PROTECTED_TOOLS` (`execute_sensitive_action`, `delete_uploaded_document`, and reserved policy entries), `is_protected_tool()`, and `sanitize_arguments_for_display()` to redact secret-like keys before persisting/displaying approval arguments.

### 3.8 Tools (`app/tools/`)
- **[app/tools/toolkit.py](../app/tools/toolkit.py)**: Registers all 4 active LangChain tools and exposes `tool_node = ToolNode(tools)`.
- **[app/tools/calculator.py](../app/tools/calculator.py)**: Safe AST-based arithmetic tool (`calculator`) preventing arbitrary code execution.
- **[app/tools/web_search.py](../app/tools/web_search.py)**: Tavily search tool (`internet_search`) with error handling and source classification.
- **[app/tools/source_evaluator.py](../app/tools/source_evaluator.py)**: Domain-category classifier (`evaluate_source()`) for web search results.
- **[app/tools/protected_actions.py](../app/tools/protected_actions.py)**: Protected HITL tools `execute_sensitive_action` (writes audit records via `log_approved_action()`) and `delete_uploaded_document` (calls `delete_document_record()`).

### 3.9 Services & Legacy CLI Features (`app/services/`, `app/features/`)
- **[app/services/llm.py](../app/services/llm.py)**: Initializes `ChatOpenAI` pointed at OpenRouter (`https://openrouter.ai/api/v1`) and defines `RESPONSE_FORMAT_INSTRUCTIONS`.
- **[app/services/email.py](../app/services/email.py)**: Defines `EmailProvider` protocol and `NullEmailProvider` stub (password-reset email delivery is not yet wired to an external SMTP/API service).
- **[app/services/chat_service.py](../app/services/chat_service.py)** & **[app/services/streaming.py](../app/services/streaming.py)**: Terminal chat/streaming helpers used by `main.py`.
- **[app/features/conversations.py](../app/features/conversations.py)** & **[app/features/commands.py](../app/features/commands.py)**: Conversation formatting/history helpers and legacy CLI slash commands.

---

## 4. Database Migrations (`alembic/`)

- **[alembic/env.py](../alembic/env.py)**: Binds `Base.metadata` (`app.database.models`) and `settings.DATABASE_URL` for offline/online migrations.
- **[alembic/versions/0001_phase3_saas_schema.py](../alembic/versions/0001_phase3_saas_schema.py)**: Creates all 8 SaaS tables on fresh databases, reconciles legacy SQLite `app_*` tables with nullable `user_id` columns and indexes, and runs `CREATE EXTENSION IF NOT EXISTS vector` on PostgreSQL.
- **[alembic/versions/0002_pgvector_and_doc_dedup.py](../alembic/versions/0002_pgvector_and_doc_dedup.py)**: PostgreSQL-only migration (no-op on SQLite) that alters `app_document_chunks.embedding` to nullable, adds `embedding_vector VECTOR(1536)`, creates HNSW index `idx_chunks_embedding_vector_hnsw`, and creates partial unique index `uq_app_documents_active_scope_hash`.

---

## 5. Frontend Structure (`frontend/`)

- **[frontend/package.json](../frontend/package.json)**: Configures Next.js `16.4.6`, React `19.3.0`, TypeScript, Tailwind CSS `4.3.3`, `react-markdown`, `remark-gfm`, and `react-syntax-highlighter`.
- **[frontend/src/lib/auth.ts](../frontend/src/lib/auth.ts)**: Centralizes `getApiUrl()`, `ensureCsrfToken()`, single-flight `refreshSession()`, `apiFetch()` (attaching `credentials: "include"` and `X-CSRF-Token`, retrying once on `401`), and auth API functions (`loginUser`, `signupUser`, `logoutUser`, `getCurrentUser`, `requestPasswordReset`, `confirmPasswordReset`).
- **[frontend/src/app/layout.tsx](../frontend/src/app/layout.tsx)** & **[globals.css](../frontend/src/app/globals.css)**: Root Next.js layout (Geist fonts) and Tailwind v4 styles.
- **[frontend/src/app/page.tsx](../frontend/src/app/page.tsx)**: Primary authenticated workspace implementing conversation sidebar management, SSE chat streaming (`streamResponse()`), document upload (`handleFileUpload()`) and listing/deletion, and HITL approval prompt resolution.
- **Auth Pages**: [login/page.tsx](../frontend/src/app/login/page.tsx), [signup/page.tsx](../frontend/src/app/signup/page.tsx), [forgot-password/page.tsx](../frontend/src/app/forgot-password/page.tsx), [reset-password/page.tsx](../frontend/src/app/reset-password/page.tsx).

---

## 6. Test Suite Structure (`tests/`)

| Test File | Coverage Scope |
| :--- | :--- |
| `test_auth.py` | Signup, Argon2id hashing, login cookies, `/auth/me`, refresh rotation/reuse, logout, password reset, CSRF, rate limits |
| `test_multi_tenancy.py` | Unauthenticated rejection, cross-user conversation/RAG/HITL/action-log isolation, legacy `NULL` record isolation |
| `test_security_hardening.py` | CSRF/Origin enforcement on all mutating routes, upload size/PDF page limits, rate-limit `Retry-After`, batched HITL rejection, prompt-injection delimiters, `/health` |
| `test_phase3_foundation.py` | Runtime config validation, URL normalization, credential redaction, engine pooling/disposal, Alembic `0001` upgrade/downgrade |
| `test_sqlalchemy_crud.py` | SQLAlchemy 2.x CRUD lifecycle, cross-user isolation, concurrent doc dedup, atomic approval resolution, live Neon PostgreSQL CRUD (isolated schema) |
| `test_pgvector_rag.py` | Embedding dimension validation, Alembic `0002` SQLite no-op, `IntegrityError` dedup recovery, live Neon `pgvector` HNSW search & isolation |
| `test_postgres_checkpointer.py` | Pool cleanup on startup failure, advisory-lock schema coordination, live Neon `PostgresSaver` state, HITL restart persistence, and cleanup |
| `test_rag_and_hitl.py` | PDF/TXT/MD extraction, chunking, failure handling, Python cosine retrieval, HITL interrupt/approve/reject with `SqliteSaver` |
| `test_graph_and_api.py` | Graph routing, tool calls, loop guards, edit/regenerate, and API SSE streaming |
| `test_tools.py` | AST `calculator` safety/errors and mocked `internet_search` responses |
| `test_config.py`, `test_conversations.py`, `test_database.py`, `test_error_handler.py`, `test_integration.py` | Config defaults, legacy conversation/DB helpers, error formatting, and graph smoke test |

---

## 7. Module Relationships

```mermaid
flowchart TB
    FE["Next.js Frontend (frontend/src/app/, lib/auth.ts)"] -->|"HTTP + Cookies + X-CSRF-Token"| API["FastAPI App (api.py)"]
    API --> AUTH["Auth & Security (app/auth/, app/core/security.py, rate_limit.py)"]
    API --> ROUTES["API Routes (app/api/routes.py)"]
    ROUTES --> GRAPH["LangGraph (app/graph/workflow.py, nodes.py, state.py)"]
    GRAPH --> LLM["LLM Service (app/services/llm.py -> OpenRouter)"]
    GRAPH --> TOOLS["Tools (app/tools/toolkit.py, calculator, web_search, protected_actions)"]
    GRAPH --> HITL["HITL Policy (app/hitl/policy.py)"]
    ROUTES --> RAGP["RAG Processor (app/rag/processor.py)"]
    GRAPH --> RAGR["RAG Retriever (app/rag/retriever.py)"]
    RAGP --> EMB["Embeddings (app/rag/embeddings.py)"]
    RAGR --> EMB
    AUTH --> DB_SESS["Session & Engine Pool (app/database/session.py)"]
    ROUTES --> DB_CRUD["SQLAlchemy CRUD (app/database/db.py, models.py)"]
    RAGP --> DB_CRUD
    RAGR --> DB_CRUD
    TOOLS --> DB_CRUD
    DB_CRUD --> DB_SESS
    DB_SESS --> PG["Neon PostgreSQL + pgvector + PostgresSaver"]
    DB_SESS -.->|"Local Dev/Test"| SQLITE["SQLite + SqliteSaver"]
    GRAPH -.->|"Env-Configured Tracing"| LS["LangSmith (langsmith SDK)"]
```

---

## 8. Key Execution Flows

### A. Application Startup
1. `uvicorn api:app` enters `lifespan(app)` in [api.py](../api.py).
2. `settings.validate()` ([app/core/config.py](../app/core/config.py)) validates cookie/CORS/pool/embedding rules.
3. If `settings.is_sqlite`, `initialize_database()` creates/reconciles local SQLite tables; on PostgreSQL, table auto-creation is skipped (managed by Alembic).
4. `get_checkpointer()` ([app/database/session.py](../app/database/session.py)) opens `PostgresSaver` with `psycopg_pool.ConnectionPool` (or `SqliteSaver` on SQLite). If `POSTGRES_CHECKPOINT_SETUP=true`, `_ensure_postgres_checkpoint_schema()` coordinates `checkpointer.setup()` using a PostgreSQL advisory lock.
5. `build_graph(checkpointer)` compiles the LangGraph `StateGraph` into `app.state.graph`. On shutdown or startup error, the checkpointer pool and SQLAlchemy engines (`dispose_db_engines()`) are closed cleanly.

### B. User Authentication
1. Frontend calls `ensureCsrfToken()` (`GET /auth/csrf`) to obtain the `agentdesk_csrf` cookie and `X-CSRF-Token` header.
2. `POST /auth/login` verifies credentials with Argon2id (`verify_password()`), inserts a hashed refresh session in `user_sessions`, and sets HttpOnly `agentdesk_access` and `agentdesk_refresh` cookies.
3. Protected routes depend on `get_current_user` ([app/auth/dependencies.py](../app/auth/dependencies.py)), which decodes the JWT and verifies active user/session state.
4. When an access token expires (`401`), `apiFetch()` ([frontend/src/lib/auth.ts](../frontend/src/lib/auth.ts)) performs a single-flight `POST /auth/refresh` to rotate the refresh token and retry the original request.

### C. Sending a Chat Message
1. Frontend calls `streamResponse("/chat/stream", ...)` ([frontend/src/app/page.tsx](../frontend/src/app/page.tsx)).
2. `stream_chat()` ([app/api/routes.py](../app/api/routes.py)) verifies `get_current_user`, `verify_csrf_and_origin`, rate limits, and `_require_owned_thread()`.
3. `create_streaming_response()` invokes `graph.stream(..., config={"configurable": {"thread_id": ..., "user_id": ...}})` and streams token, status, tool, and error events as SSE.

### D. LangGraph Tool Execution
1. `router_node` classifies the query (`normal`, `web_search`, or `rag`).
2. `chatbot` decides whether to invoke a tool (`calculator`, `internet_search`, or protected tools).
3. `tools_condition` routes tool calls to `approval_gate_node`. Non-protected tools pass directly to `ToolNode`, which executes the tool and returns `ToolMessage` results back to `chatbot`.

### E. RAG Document Upload and Retrieval
1. Frontend uploads a file via `POST /documents/upload`.
2. `process_and_store_document()` validates size/type/PDF pages, extracts segments, claims a deduplication slot (`claim_document_for_ingestion()`), splits text into chunks, generates 1536-dim embeddings, and inserts into `app_document_chunks` (`embedding_vector` on PostgreSQL, `embedding` BLOB on SQLite).
3. During chat, `rag_retrieval_node` calls `retrieve_documents()`, which executes `pgvector` `<=>` cosine search on PostgreSQL (or Python cosine similarity on SQLite) scoped by `user_id` and `thread_id`.

### F. Human-in-the-Loop Approval and Resume
1. When `chatbot` calls `execute_sensitive_action` or `delete_uploaded_document`, `approval_gate_node` inserts a `pending` row into `app_approvals`, emits an `approval_required` SSE event, and pauses via `interrupt()`.
2. Frontend displays the approval card; user submits a decision to `POST /approvals/{approval_id}/decision`.
3. Backend atomically resolves `app_approvals` via `resolve_approval_request()`, resumes the graph with `Command(resume={"approval_id": ..., "decision": ...})`, re-validates DB state inside `approval_gate_node`, and routes to `ToolNode` (or returns rejection messages).

### G. Conversation Persistence and Checkpointing
1. Metadata (`title`, `is_pinned`, `updated_at`) is persisted in `app_conversations`.
2. Graph state (`messages`, node snapshots) is persisted per `thread_id` in `PostgresSaver` (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`) or `SqliteSaver`.
3. `GET /conversations/{thread_id}` restores history via `graph.get_state()`, and `DELETE /conversations/{thread_id}` removes metadata, documents, approvals, and checkpoint rows transactionally.

---

## 9. Architecture & Codebase Conventions

- **Backend / Frontend Separation**: Standalone FastAPI REST + SSE backend at repository root (`api.py`, `app/`) and standalone Next.js App Router SPA/SSR frontend under `frontend/`, communicating over CORS with HttpOnly cookies and `X-CSRF-Token`.
- **Module Organization**: Domain-oriented backend packages (`api`, `auth`, `core`, `database`, `graph`, `hitl`, `rag`, `services`, `tools`).
- **Naming Conventions**: Python modules, functions, and variables use `snake_case`; ORM/Pydantic/Exception classes use `PascalCase`; React components use `PascalCase` and hooks/helpers use `camelCase`.
- **Database Access Conventions**: All runtime CRUD goes through `app/database/db.py` using `_session_scope()` and `get_db_engine()`; tenant-owned queries accept and filter by `user_id`; `app/database/session.py` owns engine pooling and checkpointers.
- **API Communication Conventions**: Mutating endpoints require `verify_csrf_and_origin`; streaming endpoints return `text/event-stream` JSON payloads; errors return sanitized HTTP status codes without leaking credentials or stack traces.
- **Testing Organization**: All tests live in `tests/` using `pytest`; SQLite tests isolate databases via `tmp_path` + `monkeypatch` on `app.database.db.DB_PATH`, while live PostgreSQL tests are gated on `TEST_POSTGRES_URL` and run inside ephemeral `test_*` schemas.
