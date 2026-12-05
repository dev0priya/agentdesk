# AgentDesk

**Full-Stack Agentic AI Chatbot with RAG, Tool Calling, Persistent Memory, and Human-in-the-Loop**

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.165.0-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1.2.22-1C3C3C)
![Next.js](https://img.shields.io/badge/Next.js-16.4.6-000000?logo=next.js&logoColor=white)
![React](https://img.shields.io/badge/React-19.3.0-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white)

AgentDesk is a multi-user, full-stack Agentic AI web application built with **FastAPI**, **LangGraph**, **SQLAlchemy 2.x**, **PostgreSQL (`pgvector`)**, and **Next.js 16**. It combines dynamic query routing, Retrieval-Augmented Generation (RAG), external tool calling, persistent graph checkpointing, multi-tenant data isolation, and Human-in-the-Loop (HITL) approval gates for sensitive operations.

---

## Table of Contents

- [Project Overview](#project-overview)
- [Key Features](#key-features)
- [Technology Stack](#technology-stack)
- [System Architecture](#system-architecture)
- [LangGraph Workflow](#langgraph-workflow)
- [RAG and File Upload Workflow](#rag-and-file-upload-workflow)
- [Database Architecture](#database-architecture)
- [Project Folder Structure](#project-folder-structure)
- [API Overview](#api-overview)
- [Authentication and Security](#authentication-and-security)
- [Local Installation and Setup](#local-installation-and-setup)
- [Testing](#testing)
- [Current Limitations and Future Enhancements](#current-limitations-and-future-enhancements)
- [Project Status](#project-status)
- [Documentation](#documentation)
- [License and Contributions](#license-and-contributions)

---

## Project Overview

### What AgentDesk Is
AgentDesk is a stateful, multi-tenant conversational AI platform where an LLM-powered agent can route user requests across normal conversation, live web search, and private document retrieval (RAG), execute bounded tools, and pause execution for explicit human approval before running sensitive actions.

### Problem It Addresses
Standard single-turn chatbot wrappers lack persistent multi-turn workflow state, private document grounding, safe tool execution boundaries, and user-level isolation. AgentDesk addresses these gaps by:
- Separating user-owned data across conversations, uploaded documents, approvals, and audit logs.
- Grounding answers in user-uploaded documents via vector similarity search (`pgvector` on PostgreSQL, float32 `BLOB` cosine fallback on SQLite).
- Requiring explicit human confirmation via LangGraph `interrupt()` before executing protected actions.

### Why an Agentic AI Architecture
Instead of a linear prompt-response pipeline, AgentDesk uses a stateful **LangGraph `StateGraph`** so the system can:
- Classify intent in a dedicated router node (`normal`, `web_search`, or `rag`).
- Conditionally invoke tools (`calculator`, `internet_search`, protected actions) and loop back to the LLM with tool results.
- Persist intermediate graph snapshots per `thread_id` and resume interrupted approvals even across backend restarts.

### Target Users and Objectives
- **End Users / Evaluators**: Authenticated users managing isolated chat threads, uploading PDF/TXT/Markdown knowledge files, and approving or rejecting sensitive tool calls.
- **Core Objectives**:
  1. Multi-user authentication and strict tenant isolation.
  2. Stateful agent orchestration with streaming Server-Sent Events (SSE).
  3. Accurate, scoped RAG retrieval with PostgreSQL `pgvector` and SQLite compatibility.
  4. Auditable Human-in-the-Loop approval enforcement.

---

## Key Features

- **Multi-User Authentication & Session Management**: Implemented in [app/auth/routes.py](app/auth/routes.py) and [app/core/security.py](app/core/security.py) using Argon2id password hashing, HttpOnly JWT access cookies, rotating opaque refresh tokens stored as SHA-256 hashes in `user_sessions`, session listing/revocation, and single-use password reset tokens.
- **Conversational Chat Interface**: Built in [frontend/src/app/page.tsx](frontend/src/app/page.tsx) with conversation creation, search, renaming, pinning, deletion, message editing, response regeneration, and Markdown + syntax-highlighted code rendering.
- **LangGraph-Based Agent Workflow**: Defined in [app/graph/workflow.py](app/graph/workflow.py) and [app/graph/nodes.py](app/graph/nodes.py) with `router_node`, conditional routing, `chatbot`, `approval_gate_node`, and `ToolNode`.
- **LLM Integration via OpenRouter**: Configured in [app/services/llm.py](app/services/llm.py) using `ChatOpenAI` pointed at `https://openrouter.ai/api/v1` with configurable `OPENROUTER_MODEL` and `TEMPERATURE`.
- **Tool Calling (Calculator & Tavily Web Search)**:
  - `calculator` ([app/tools/calculator.py](app/tools/calculator.py)): Safe AST-based arithmetic evaluator.
  - `internet_search` ([app/tools/web_search.py](app/tools/web_search.py)): Live web search via `tavily-python` paired with source quality evaluation ([app/tools/source_evaluator.py](app/tools/source_evaluator.py)).
- **Streaming AI Responses via SSE**: `POST /chat/stream`, `POST /chat/edit/stream`, `POST /chat/regenerate/stream`, and `POST /approvals/{approval_id}/decision` stream incremental tokens, status updates, and approval prompts via `StreamingResponse` (`text/event-stream`).
- **Conversation Persistence & Resume**: Conversations are persisted in `app_conversations` and LangGraph checkpoints keyed by `thread_id`, allowing full state restoration via `GET /conversations/{thread_id}`.
- **RAG Document Upload & Retrieval**: Supports `.pdf`, `.txt`, `.md`, and `.markdown` files ([app/rag/processor.py](app/rag/processor.py)), SHA-256 content-hash deduplication, `RecursiveCharacterTextSplitter` chunking, and scoped retrieval ([app/rag/retriever.py](app/rag/retriever.py)).
- **PostgreSQL with `pgvector`**: Uses `VECTOR(1536)` storage, an HNSW cosine index (`vector_cosine_ops`), and `<=>` cosine distance queries ([app/database/db.py](app/database/db.py)) with a SQLite `BLOB` + Python cosine fallback for local development.
- **LangGraph Checkpoint Persistence**: Uses `PostgresSaver` backed by `psycopg_pool.ConnectionPool` on PostgreSQL and `SqliteSaver` on SQLite ([app/database/session.py](app/database/session.py)).
- **Human-in-the-Loop (HITL) Approval Workflow**: Protected tools (`execute_sensitive_action`, `delete_uploaded_document`) defined in [app/hitl/policy.py](app/hitl/policy.py) pause at `approval_gate_node` via `interrupt()`, persist pending records in `app_approvals`, and resume via `Command(resume=...)` after DB ownership re-validation.
- **Multi-Tenant Data Isolation**: All CRUD operations in [app/database/db.py](app/database/db.py) filter by `user_id`; legacy `NULL`-owned rows remain isolated and inaccessible to authenticated users.
- **CSRF Protection, Origin Validation & Rate Limiting**: `verify_csrf_and_origin()` ([app/core/security.py](app/core/security.py)) protects mutating endpoints; `SlidingWindowRateLimiter` ([app/core/rate_limit.py](app/core/rate_limit.py)) throttles auth, chat, upload, and search routes.
- **LangSmith Observability (Configuration-Driven)**: `langsmith==0.16.2` is included in [requirements.txt](requirements.txt) and `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, and `LANGSMITH_PROJECT` are exposed in [app/core/config.py](app/core/config.py).

---

## Technology Stack

| Technology | Purpose | Verified Version |
| :--- | :--- | :--- |
| Next.js | Frontend React framework (App Router, Turbopack) | `16.4.6` |
| React | Frontend UI library | `19.3.0` |
| TypeScript | Frontend static typing | `^5` |
| Tailwind CSS | Utility-first CSS styling | `4.3.3` |
| Python | Backend runtime | `3.12` (`3.12.10` in `.venv`) |
| FastAPI | Backend REST & SSE web framework | `0.165.0` |
| Uvicorn | ASGI server | `0.54.0` |
| LangGraph | Stateful agent graph orchestration | `1.2.22` |
| LangChain (`langchain-core`, `langchain-openai`, `langchain-text-splitters`) | LLM abstractions, OpenAI-compatible client, text splitting | `1.8.1` / `1.8.0` / `1.2.0` |
| SQLAlchemy | ORM & database query/pooling layer | `2.1.9` |
| Alembic | Database schema migrations | `1.20.1` |
| Neon PostgreSQL | Managed PostgreSQL database host | Version managed by project configuration |
| `pgvector` | PostgreSQL vector similarity extension & Python bindings | `0.5.1` (Python) / `0.8.7` (Neon extension noted in project config) |
| `psycopg` / `psycopg_pool` | PostgreSQL driver and connection pool | `3.3.9` / `3.3.3` |
| `langgraph-checkpoint-postgres` / `langgraph-checkpoint-sqlite` | LangGraph checkpoint persistence backends | `3.2.1` / `3.1.3` |
| OpenRouter | LLM API gateway (`ChatOpenAI` compatible) | Version managed by project configuration |
| OpenAI-compatible Embeddings | Vector embeddings (`openai/text-embedding-3-small`, 1536 dims) | Version managed by project configuration |
| Tavily (`tavily-python`) | Web search API integration | `0.8.5` |
| LangSmith | Tracing/observability SDK | `0.16.2` |
| `pytest` | Backend test framework | `9.2.0` |

---

## System Architecture

```mermaid
flowchart LR
    U["User Browser"] --> FE["Next.js 16 Frontend (frontend/src/app/)"]
    FE -->|"Cookies + X-CSRF-Token + SSE"| API["FastAPI Backend (api.py)"]
    API --> AUTH["Auth & Security (app/auth/, app/core/security.py)"]
    API --> ROUTES["API Routes (app/api/routes.py)"]
    ROUTES --> GRAPH["LangGraph Workflow (app/graph/workflow.py)"]
    GRAPH --> LLM["OpenRouter LLM (app/services/llm.py)"]
    GRAPH --> TOOLS["Tools: Calculator & Tavily (app/tools/)"]
    ROUTES --> RAGP["RAG Processor (app/rag/processor.py)"]
    GRAPH --> RAGR["RAG Retriever (app/rag/retriever.py)"]
    RAGP --> EMB["Embeddings Client (app/rag/embeddings.py)"]
    RAGR --> EMB
    ROUTES --> DB["SQLAlchemy 2.x CRUD (app/database/db.py)"]
    RAGP --> DB
    RAGR --> DB
    DB --> PG["Neon PostgreSQL + pgvector"]
    GRAPH -->|"PostgreSQL mode"| CKPT_PG["PostgresSaver + ConnectionPool"]
    CKPT_PG --> PG
    DB -.->|"Local dev/test fallback"| SQLITE["SQLite (chatbot_memory.db)"]
    GRAPH -.->|"SQLite mode"| CKPT_SQ["SqliteSaver"]
    CKPT_SQ -.-> SQLITE
```

### Architecture Summary
The Next.js frontend communicates with FastAPI using `fetch` with `credentials: "include"`, automatic CSRF header injection, and single-flight `401` token refresh ([frontend/src/lib/auth.ts](frontend/src/lib/auth.ts)). FastAPI routes authenticate every request via HttpOnly cookies, validate CSRF/Origin on mutations, and invoke either the SQLAlchemy data layer ([app/database/db.py](app/database/db.py)) or the compiled LangGraph `StateGraph` ([app/graph/workflow.py](app/graph/workflow.py)). In PostgreSQL mode, application tables, `pgvector` embeddings, and `PostgresSaver` checkpoints all persist in PostgreSQL; in SQLite mode, `SqliteSaver` and `LargeBinary` BLOB embeddings provide a local fallback.

---

## LangGraph Workflow

Implemented in [app/graph/workflow.py](app/graph/workflow.py), [app/graph/state.py](app/graph/state.py), and [app/graph/nodes.py](app/graph/nodes.py):

```mermaid
flowchart TD
    START(["START"]) --> ROUTER["router_node"]
    ROUTER -->|"route = normal"| CHATBOT["chatbot"]
    ROUTER -->|"route = web_search"| WEB["web_search_node"]
    ROUTER -->|"route = rag"| RAG["rag_retrieval_node"]
    WEB --> CHATBOT
    RAG --> CHATBOT
    CHATBOT -->|"tools_condition: no tool calls"| END_NODE(["END"])
    CHATBOT -->|"tools_condition: tool calls present"| GATE["approval_gate_node"]
    GATE -->|"Non-protected or interrupt() + Command(resume=approved)"| TOOLS["ToolNode (tools)"]
    GATE -->|"Rejected or invalid resume"| CHATBOT
    TOOLS --> CHATBOT
```

### Workflow Components
- **`ChatState`** ([app/graph/state.py](app/graph/state.py)): Tracks `messages` (`add_messages` reducer), `search_results`, `search_performed`, `search_error`, `rag_results`, `rag_performed`, `rag_error`, `approval_decision`, `route`, and `route_reason`.
- **`router_node` & `route_question`**: Classifies incoming queries into `normal`, `web_search`, or `rag` routes.
- **`chatbot`**: Invokes the OpenRouter LLM with retrieved search/RAG context and bound tools.
- **`tools_condition`**: Built-in LangGraph prebuilt condition routing to `approval_gate` when the LLM emits tool calls, or `END` otherwise.
- **`approval_gate_node`**: Allows non-protected tools (`calculator`, `internet_search`) to proceed immediately. For protected tools (`execute_sensitive_action`, `delete_uploaded_document`), it rejects batched multiple protected tool calls, creates a `pending` row in `app_approvals`, emits an `approval_required` stream event, and pauses via `interrupt()`.
- **`Command(resume=...)` & Checkpointing**: On user decision via `POST /approvals/{approval_id}/decision`, the graph resumes using the persisted `thread_id` checkpoint. `approval_gate_node` re-validates the `app_approvals` record (`user_id`, `thread_id`, `tool_call_id`, `tool_name`, `status == "approved"`) and `resume_payload["approval_id"]` before routing to `ToolNode`.

---

## RAG and File Upload Workflow

1. **File Selection**: The user selects a `.pdf`, `.txt`, `.md`, or `.markdown` file in [frontend/src/app/page.tsx](frontend/src/app/page.tsx).
2. **Multipart Upload**: `handleFileUpload()` sends `FormData` to `POST /documents/upload` with `X-CSRF-Token`.
3. **API Validation**: `upload_document()` in [app/api/routes.py](app/api/routes.py) verifies authentication (`get_current_user`), CSRF/Origin (`verify_csrf_and_origin`), upload rate limit (`UPLOAD_RATE_LIMIT_MAX`), thread ownership (`_require_owned_thread`), and byte limit (`MAX_UPLOAD_BYTES`, returning HTTP `413` if exceeded).
4. **Extraction & Validation**: `process_and_store_document()` in [app/rag/processor.py](app/rag/processor.py) sanitizes filenames, rejects binary null bytes in text files, parses PDFs with `pypdf.PdfReader`, and rejects encrypted/corrupted PDFs or PDFs exceeding `MAX_PDF_PAGES` (`100`).
5. **Deduplication**: Computes a SHA-256 `content_hash` and calls `claim_document_for_ingestion()` ([app/database/db.py](app/database/db.py)), preventing duplicate active (`processing`/`ready`) documents in the same `(user_id, thread_id, content_hash)` scope while allowing retries of `failed` uploads.
6. **Chunking**: `chunk_segments()` splits text using `RecursiveCharacterTextSplitter` (`RAG_CHUNK_SIZE=800`, `RAG_CHUNK_OVERLAP=150`).
7. **Embedding Generation**: `embed_texts()` in [app/rag/embeddings.py](app/rag/embeddings.py) generates vectors using `EMBEDDING_MODEL` (`openai/text-embedding-3-small`, **1536 dimensions** in `settings.EMBEDDING_DIMENSIONS`).
8. **Vector Storage**:
   - **PostgreSQL**: `insert_document_chunks()` validates `len(vector) == 1536` via `validate_embedding_dimensions()` and inserts into `app_document_chunks.embedding_vector` (`VECTOR(1536)`).
   - **SQLite**: Packs float32 bytes into `app_document_chunks.embedding` (`BLOB`).
9. **Similarity Search**: `retrieve_documents()` ([app/rag/retriever.py](app/rag/retriever.py)) queries PostgreSQL via `search_chunks_by_vector()` using `<=>` cosine distance (`1 - (embedding_vector <=> :query_vec)`), filtered by `d.status = 'ready'`, `user_id`, `thread_id`, `RAG_MIN_SIMILARITY` (`0.2`), and `RAG_TOP_K` (`4`). On SQLite, it uses `get_chunks_for_scope()` and Python `cosine_similarity()`.
10. **Context & Generation**: `rag_retrieval_node()` wraps retrieved chunks in untrusted data delimiters and passes them to `chatbot` to generate the final response.

---

## Database Architecture

- **Primary Managed Database Target**: Neon PostgreSQL with `pgvector` extension enabled (`VECTOR(1536)` + HNSW index `idx_chunks_embedding_vector_hnsw` using `vector_cosine_ops`).
- **ORM & Migrations**: SQLAlchemy 2.x ([app/database/models.py](app/database/models.py), [app/database/session.py](app/database/session.py), [app/database/db.py](app/database/db.py)) with Alembic ([alembic/versions/0001_phase3_saas_schema.py](alembic/versions/0001_phase3_saas_schema.py) and PostgreSQL-only [alembic/versions/0002_pgvector_and_doc_dedup.py](alembic/versions/0002_pgvector_and_doc_dedup.py)).
- **Checkpointing**: `PostgresSaver` + `psycopg_pool.ConnectionPool` (with advisory-lock schema coordination in `_ensure_postgres_checkpoint_schema()`) for PostgreSQL; `SqliteSaver` for SQLite.
- **SQLite Fallback**: Local development and unit/regression tests support `sqlite:///chatbot_memory.db` (or isolated `tmp_path` SQLite databases).

### Verified ORM Tables

| Table | Purpose |
| :--- | :--- |
| `users` | Registered user accounts, normalized emails, Argon2id password hashes, and active/verified flags. |
| `user_sessions` | Server-side refresh sessions storing hashed refresh tokens, expiry, revocation timestamps, IP, and user agent. |
| `password_reset_tokens` | Single-use hashed password reset tokens with expiration and `used_at` tracking. |
| `app_conversations` | Conversation metadata (`id` as `thread_id`, `user_id`, `title`, `is_pinned`, timestamps). |
| `app_documents` | Uploaded document metadata, SHA-256 `content_hash`, ingestion `status`, and active-scope deduplication index. |
| `app_document_chunks` | Chunked document text, page numbers, SQLite `embedding` (`LargeBinary`), and PostgreSQL `embedding_vector` (`VECTOR(1536)`). |
| `app_approvals` | Pending and resolved HITL tool approval requests tied to `user_id`, `thread_id`, and `tool_call_id`. |
| `app_action_logs` | Audit log of executed protected actions linked to `user_id`, `thread_id`, and optional `approval_id`. |

> **Important Migration Note**: Neon `public` schema production migrations (`alembic upgrade head`) and production `PostgresSaver` checkpoint setup have **not yet been executed**. All live Neon PostgreSQL verification was performed inside isolated temporary test schemas (`test_*`).

---

## Project Folder Structure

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
├── main.py
├── requirements.txt
├── chatbot_memory.db
├── app/
│   ├── api/
│   │   ├── routes.py
│   │   └── schemas.py
│   ├── auth/
│   │   ├── dependencies.py
│   │   ├── routes.py
│   │   └── schemas.py
│   ├── core/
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
│   │   └── policy.py
│   ├── rag/
│   │   ├── embeddings.py
│   │   ├── processor.py
│   │   └── retriever.py
│   ├── services/
│   │   ├── chat_service.py
│   │   ├── email.py
│   │   ├── llm.py
│   │   └── streaming.py
│   └── tools/
│       ├── calculator.py
│       ├── protected_actions.py
│       ├── source_evaluator.py
│       ├── toolkit.py
│       └── web_search.py
├── frontend/
│   ├── eslint.config.mjs
│   ├── next.config.ts
│   ├── package.json
│   ├── tsconfig.json
│   ├── public/
│   └── src/
│       ├── app/
│       │   ├── forgot-password/page.tsx
│       │   ├── globals.css
│       │   ├── layout.tsx
│       │   ├── login/page.tsx
│       │   ├── page.tsx
│       │   ├── reset-password/page.tsx
│       │   └── signup/page.tsx
│       └── lib/
│           └── auth.ts
└── tests/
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

### Key Responsibilities

| Path | Responsibility |
| :--- | :--- |
| [api.py](api.py) | FastAPI application entry point, `lifespan()` startup/shutdown, CORS middleware, `/health`, and router mounting. |
| [app/core/config.py](app/core/config.py) | Environment variable loading, `Settings`, `validate_runtime_settings()`, and `redact_database_url()`. |
| [app/api/](app/api/) | Authenticated chat, SSE streaming, conversation, document/RAG, and HITL approval endpoints + Pydantic schemas. |
| [app/auth/](app/auth/) | Authentication routes (`/auth/*`), session dependencies (`get_current_user`), and auth schemas. |
| [app/core/](app/core/) | Security helpers (Argon2id, JWT, CSRF/Origin), sliding-window rate limiter, logging, and error handling. |
| [app/database/](app/database/) | SQLAlchemy 2.x models, pooled engine/checkpointer session management, and dual-backend CRUD (`db.py`). |
| [app/graph/](app/graph/) | `ChatState`, LangGraph nodes (`router_node`, `chatbot`, `approval_gate_node`), and `build_graph()`. |
| [app/rag/](app/rag/) | File validation/extraction/chunking (`processor.py`), embedding generation/validation (`embeddings.py`), and retrieval (`retriever.py`). |
| [app/tools/](app/tools/) | `calculator`, `internet_search`, `source_evaluator`, protected HITL tools, and `ToolNode` registration. |
| [app/services/](app/services/) | OpenRouter `ChatOpenAI` client (`llm.py`), `NullEmailProvider` (`email.py`), and CLI helpers. |
| [frontend/src/app/](frontend/src/app/) | Next.js App Router pages for chat (`/`), login, signup, forgot-password, and reset-password. |
| [frontend/src/lib/](frontend/src/lib/) | Frontend API client (`apiFetch`), CSRF token handling, and single-flight refresh (`auth.ts`). |
| [tests/](tests/) | Automated backend test suite (SQLite, security, multi-tenancy, mocked graph/API, and isolated Neon PostgreSQL tests). |
| [alembic/](alembic/) | Database migration environment and versioned migration scripts (`0001`, `0002`). |

---

## API Overview

| Group | Method & Path | Purpose | Auth & CSRF |
| :--- | :--- | :--- | :--- |
| **Health** | `GET /health` | Liveness check (`{"status": "ok"}`) | Public |
| **Auth** | `GET /auth/csrf` | Issue CSRF cookie and `X-CSRF-Token` header | Public |
| **Auth** | `POST /auth/signup` | Register user account | Origin/CSRF + Rate limit |
| **Auth** | `POST /auth/login` | Authenticate user and set HttpOnly cookies | Origin/CSRF + Rate limit |
| **Auth** | `POST /auth/refresh` | Rotate refresh token and issue new access cookie | Refresh cookie + CSRF + Rate limit |
| **Auth** | `POST /auth/logout` | Revoke active session and clear auth cookies | CSRF |
| **Auth** | `GET /auth/me` | Return authenticated user profile | `get_current_user` |
| **Auth** | `GET /auth/sessions` | List active user sessions | `get_current_user` |
| **Auth** | `DELETE /auth/sessions/{session_id}` | Revoke a specific session owned by user | `get_current_user` + CSRF |
| **Auth** | `POST /auth/password-reset/request` | Generate single-use password reset token | CSRF + Rate limit |
| **Auth** | `POST /auth/password-reset/confirm` | Validate reset token and update password | CSRF + Rate limit |
| **Chat & Streaming** | `POST /chat` | Synchronous chat turn | `get_current_user` + CSRF |
| **Chat & Streaming** | `POST /chat/stream` | SSE streaming chat turn | `get_current_user` + CSRF |
| **Chat & Streaming** | `POST /chat/edit/stream` | Truncate/edit user message and re-stream | `get_current_user` + CSRF |
| **Chat & Streaming** | `POST /chat/regenerate/stream` | Regenerate last assistant response via SSE | `get_current_user` + CSRF |
| **Conversations** | `POST /conversations` | Create new conversation thread | `get_current_user` + CSRF |
| **Conversations** | `GET /conversations` | List user-owned conversations | `get_current_user` |
| **Conversations** | `GET /conversations/search` | Search user-owned conversations | `get_current_user` |
| **Conversations** | `GET /conversations/{thread_id}` | Load conversation messages & checkpoint history | `get_current_user` |
| **Conversations** | `PATCH /conversations/{thread_id}` | Rename conversation | `get_current_user` + CSRF |
| **Conversations** | `PATCH /conversations/{thread_id}/pin` | Pin or unpin conversation | `get_current_user` + CSRF |
| **Conversations** | `DELETE /conversations/{thread_id}` | Delete thread, docs, approvals, and checkpoints | `get_current_user` + CSRF |
| **Documents / RAG** | `POST /documents/upload` | Upload, chunk, embed, and index document | `get_current_user` + CSRF |
| **Documents / RAG** | `GET /documents` | List user documents (optionally scoped by `thread_id`) | `get_current_user` |
| **Documents / RAG** | `GET /documents/{document_id}` | Get document metadata | `get_current_user` |
| **Documents / RAG** | `DELETE /documents/{document_id}` | Delete document and chunks | `get_current_user` + CSRF |
| **Approvals & Logs** | `GET /conversations/{thread_id}/pending-approval` | Fetch pending HITL approval for thread | `get_current_user` |
| **Approvals & Logs** | `POST /approvals/{approval_id}/decision` | Approve/reject protected action & resume SSE | `get_current_user` + CSRF |
| **Approvals & Logs** | `GET /action-logs` | List user HITL audit logs | `get_current_user` |

---

## Authentication and Security

- **Password Hashing**: Argon2id via `argon2-cffi` with password policy validation in [app/core/security.py](app/core/security.py).
- **Access & Refresh Tokens**: Short-lived HS256 JWT access cookies (`agentdesk_access`, 15 min default) paired with opaque rotating refresh tokens (`agentdesk_refresh`, 7 days default) stored as SHA-256 hashes in `user_sessions`. Token reuse revokes the session.
- **CSRF & Origin Validation**: `verify_csrf_and_origin()` validates `Origin`/`Referer` against `CORS_ORIGINS` and verifies `X-CSRF-Token` against the `agentdesk_csrf` cookie via constant-time `hmac.compare_digest`. Enforced on mutating application and auth endpoints.
- **Multi-User Data Isolation**: Every tenant-scoped table (`app_conversations`, `app_documents`, `app_document_chunks`, `app_approvals`, `app_action_logs`) filters by `user_id`. Legacy `NULL`-owned rows are inaccessible to authenticated users.
- **Upload Validation & Limits**: Enforces extension/content validation (`.pdf`, `.txt`, `.md`, `.markdown`), rejects encrypted/malformed PDFs, enforces `MAX_UPLOAD_BYTES` (`10 MiB` -> HTTP `413`), and enforces `MAX_PDF_PAGES` (`100`).
- **Rate Limiting**: `SlidingWindowRateLimiter` ([app/core/rate_limit.py](app/core/rate_limit.py)) enforces per-user and per-IP limits with `Retry-After` headers. *Limitation*: state is stored in-memory per process and is not shared across multiple backend workers.
- **HITL Protected Action Validation**: `approval_gate_node` rejects batched protected tool calls and re-validates both the database `app_approvals` row and `resume_payload["approval_id"]` before allowing `ToolNode` execution; sensitive keys are redacted by `sanitize_arguments_for_display()`.
- **Prompt Injection Defense Limitations**: Untrusted RAG chunks and Tavily search results are wrapped in explicit data delimiters before reaching the LLM, which mitigates but does **not** guarantee complete protection against prompt injection.

---

## Local Installation and Setup

### Prerequisites
- Python `3.12`
- Node.js & npm (compatible with Next.js `16.4.6` and React `19.3.0`)
- An OpenRouter API key (and optional Tavily / OpenAI embedding keys)

### 1. Backend Setup (Windows PowerShell)

```powershell
git clone <YOUR_REPOSITORY_URL>
cd agentic-ai-chatbot

py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

### 2. Environment Variables
No `.env.example` file currently exists in the repository (creating a sanitized `.env.example` is recommended for a future task). Create a local `.env` file in the repository root with the required variable names (never commit real secrets):

- **Required for local SQLite chat**: `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`
- **Optional Tools / Embeddings / Observability**: `TAVILY_API_KEY`, `EMBEDDING_API_KEY` (or `OPENAI_API_KEY`), `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS` (`1536`), `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`
- **Database**:
  - **SQLite (default local)**: `DATABASE_PATH=chatbot_memory.db` (or omit `DATABASE_URL`). `api.py` automatically runs `initialize_database()` on startup for SQLite.
  - **PostgreSQL (Neon)**: Set `DATABASE_URL=postgresql+psycopg://<user>:<password>@<host>/<db>?sslmode=require`, plus optional `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`, `DB_POOL_RECYCLE`, and `POSTGRES_CHECKPOINT_SETUP`. Do **not** run ad-hoc migrations against a production Neon `public` schema without an explicit deployment cutover plan.
- **Security / Cookies / CORS**: `APP_ENV` (`development`), `JWT_SECRET` (required in staging/production), `CORS_ORIGINS` (`http://localhost:3000,http://127.0.0.1:3000`), `COOKIE_SECURE`, `COOKIE_SAMESITE`
- **Frontend (`frontend/.env.local` optional)**: `NEXT_PUBLIC_API_URL` (defaults to `http://localhost:8000` or `http://127.0.0.1:8000` in [frontend/src/lib/auth.ts](frontend/src/lib/auth.ts))

### 3. Frontend Setup

```powershell
cd frontend
npm install
```

### 4. Running Locally

Start the backend ASGI server from the repository root:

```powershell
.venv\Scripts\Activate.ps1
python -m uvicorn api:app --reload --host 127.0.0.1 --port 8000
```

In a separate terminal, start the frontend development server:

```powershell
cd frontend
npm run dev
```

Local URLs:
- Frontend: `http://localhost:3000`
- Backend API & Health: `http://127.0.0.1:8000` (`GET /health`)

---

## Testing

### Backend Verification

```powershell
.venv\Scripts\python.exe -m pytest -v
```

### Frontend Verification

```powershell
cd frontend
npx tsc --noEmit
npm run lint
npm run build
```

### Audited Test Status
- **Backend**: **100 passed, 0 skipped** in the audited `pytest -v` run (with `TEST_POSTGRES_URL` configured for isolated temporary-schema Neon tests).
  - Live Neon PostgreSQL integration tests ([tests/test_sqlalchemy_crud.py](tests/test_sqlalchemy_crud.py), [tests/test_pgvector_rag.py](tests/test_pgvector_rag.py), [tests/test_postgres_checkpointer.py](tests/test_postgres_checkpointer.py)) executed against isolated temporary `test_*` schemas without modifying `public` or `chatbot_memory.db`.
  - External OpenRouter, embedding, and Tavily APIs were mocked in automated tests.
- **Frontend**: `npx tsc --noEmit`, `npm run lint`, and `npm run build` all passed (0 errors, 5 pre-existing `@next/next/no-img-element` warnings in `login/page.tsx`, `signup/page.tsx`, and `page.tsx`).

---

## Current Limitations and Future Enhancements

### Current Limitations
- **Neon `public` Schema Cutover Pending**: Alembic migrations (`0001`, `0002`) and `PostgresSaver` checkpoint setup have been verified in isolated test schemas only, not yet applied to the production `public` schema.
- **No Production Container / CI-CD Config**: No `Dockerfile`, `docker-compose.yml`, or CI/CD pipeline workflows are currently present.
- **Email Delivery Stub**: [app/services/email.py](app/services/email.py) uses `NullEmailProvider`; password reset tokens are generated and validated in DB, but no external email service sends them.
- **Process-Local Rate Limiting**: `SlidingWindowRateLimiter` is in-memory and not shared across multiple worker processes.
- **External API Live End-to-End Verification**: Automated tests mock OpenRouter, embeddings, and Tavily; live external API behavior under Neon runtime remains unverified in automated CI.
- **Voice Features Not Implemented**: Voice input/output is planned and not present in the current codebase.

### Possible Future Enhancements
- Real-time Voice Agent (speech-to-text input and text-to-speech playback).
- Shared Redis-backed rate limiting for multi-worker deployments.
- Production transactional email provider integration (SMTP / Resend / SES).
- Docker containerization, CI/CD test pipelines, and production observability dashboards.

---

## Project Status

| Area | Status |
| :--- | :--- |
| FastAPI Auth, Sessions, CSRF, Rate Limiting, Multi-Tenancy | Implemented & Tested |
| LangGraph Agent, Tools, Streaming SSE, HITL Interrupt/Resume | Implemented & Tested |
| SQLAlchemy 2.x Dual-Backend CRUD (SQLite + PostgreSQL) | Implemented & Tested |
| `pgvector` (`VECTOR(1536)`) Storage, HNSW Index & Cosine Search | Implemented & Tested (Isolated Neon Schema) |
| `PostgresSaver` Checkpointing & Pool Lifecycle | Implemented & Tested (Isolated Neon Schema) |
| Next.js 16 Chat, Auth, RAG Upload & HITL Approval UI | Implemented & Build-Verified |
| Production Neon `public` Schema Cutover & Container Deployment | Pending |
| Outbound Email Delivery & Real-Time Voice Agent | Planned |

---

## Documentation

Full technical documentation is available in the [docs/](docs/README.md) directory:

### Project Overview
- [Documentation Hub](docs/README.md) — Central navigation index and recommended reading order.
- [Project Structure & Module Architecture](docs/project-structure.md) — Complete directory tree, module responsibilities, execution flows, and conventions.

### Architecture
- [System Architecture Diagram](docs/diagrams/system-architecture.md) — End-to-end Next.js, FastAPI, LangGraph, external services, and persistence tiers.
- [Frontend-Backend Communication Diagram](docs/diagrams/frontend-backend-communication.md) — Cookie auth, CSRF headers, uploads, SSE streaming, and HITL resumption.

### Backend and API
- [API Reference](docs/api-reference.md) — Complete specification of all 29 FastAPI endpoints, Pydantic schemas, SSE event payloads, and error codes.

### Database
- [Database Architecture & Data Flow](docs/database-architecture.md) — 8 ORM tables, Alembic migrations (`0001`, `0002`), `pgvector`, `PostgresSaver`, and SQLite fallback.
- [Database ER Diagram](docs/diagrams/database-er-diagram.md) — Verified table schemas and database-enforced foreign-key relationships.

### Security
- [Security Architecture](docs/security-architecture.md) — Argon2id, JWT/refresh rotation, CSRF/Origin checks, multi-tenancy, rate limiting, and prompt-injection mitigations.
- [Authentication Flow Diagram](docs/diagrams/authentication-flow.md) — Signup, login, token rotation, CSRF validation, and logout sequence.

### LangGraph and Agent Workflow
- [LangGraph Workflow & Agent Architecture](docs/langgraph-architecture.md) — `ChatState`, 6 nodes, conditional routing, tools, RAG/web search, HITL, and checkpointing.
- [LangGraph Workflow Diagram](docs/diagrams/langgraph-workflow.md) — Visual `StateGraph` routing and approval gate flow.
- [RAG Pipeline Diagram](docs/diagrams/rag-pipeline.md) — Document validation, chunking, 1536-dim embeddings, `pgvector`/SQLite search, and context injection.
- [HITL Approval Flow Diagram](docs/diagrams/hitl-approval-flow.md) — `interrupt()`, pending DB persistence, `Command(resume=...)`, and DB re-validation.

### Testing and Quality
- [Testing & Quality Assurance](docs/testing-and-quality.md) — 15 backend test modules (100 tests), isolated Neon schema testing, mocking boundaries, and frontend checks.

### Deployment and Configuration
- [Deployment & Environment Configuration](docs/deployment-and-configuration.md) — System requirements, 45+ environment variables, Windows PowerShell setup, and production readiness checklist.

---

## License and Contributions

No `LICENSE` file or contribution policy currently exists in this repository. Licensing and contribution guidelines can be added prior to public release.
