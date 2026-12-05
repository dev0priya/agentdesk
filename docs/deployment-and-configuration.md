# AgentDesk — Deployment & Environment Configuration

This document describes the verified system requirements, environment variables, local Windows PowerShell setup, database and external service configuration, development-vs-production differences, deployment prerequisites, readiness checklist, and troubleshooting guide for **AgentDesk**.

---

## Table of Contents

1. [System Requirements](#1-system-requirements)
2. [Environment Variables Reference](#2-environment-variables-reference)
3. [Local Development Setup (Windows PowerShell)](#3-local-development-setup-windows-powershell)
4. [Database Configuration](#4-database-configuration)
5. [External Service Configuration](#5-external-service-configuration)
6. [Development vs. Production Comparison](#6-development-vs-production-comparison)
7. [Deployment Architecture & Prerequisites](#7-deployment-architecture--prerequisites)
8. [Production Readiness Checklist](#8-production-readiness-checklist)
9. [Troubleshooting](#9-troubleshooting)

---

## 1. System Requirements

### Core Runtime & Dependencies
- **Operating System**: Developed and verified on **Windows** (`PowerShell`); standard Python/Node.js runtimes are cross-platform.
- **Python**: `3.12` (`3.12.10` verified in `.venv`) with dependencies pinned in [requirements.txt](../requirements.txt).
- **Node.js & npm**: Required for Next.js `16.4.6` and React `19.3.0` (`@types/node@^20` in [frontend/package.json](../frontend/package.json)).
- **PostgreSQL + `pgvector`**: Required for production/staging (`validate_runtime_settings()` in [app/core/config.py](../app/core/config.py) rejects SQLite in `staging`/`production`). Verified against **Neon PostgreSQL** with `pgvector` (`0.8.7` extension).
- **SQLite**: Built-in fallback for local development and isolated unit/regression tests (`chatbot_memory.db`).

### Required vs. Optional Integrations
- **Required**: `OPENROUTER_API_KEY` (checked at import time in [app/services/llm.py](../app/services/llm.py)).
- **Optional (Feature-Dependent)**:
  - `TAVILY_API_KEY` (required only for web search tool calls).
  - `EMBEDDING_API_KEY` / `OPENAI_API_KEY` (falls back to `OPENROUTER_API_KEY` if unset).
  - `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` (optional observability).
  - `DATABASE_URL` (defaults to `sqlite:///chatbot_memory.db` if omitted in `development`).

---

## 2. Environment Variables Reference

All backend variables are loaded from `.env` via `python-dotenv` in [app/core/config.py](../app/core/config.py). Frontend variables are read by Next.js in [frontend/src/lib/auth.ts](../frontend/src/lib/auth.ts).

### 2.1 Application & Logging
| Variable | Purpose | Required | Default | Format | Component |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `APP_ENV` | Runtime environment mode | Optional | `"development"` | `development`, `test`, `staging`, `production` | `config.py`, `security.py`, `email.py` |
| `LOG_LEVEL` | Root logger threshold | Optional | `"INFO"` | `DEBUG`, `INFO`, `WARNING`, `ERROR` | `logging_config.py`, `config.py` |

### 2.2 Authentication, Cookies & Security
| Variable | Purpose | Required | Default | Format | Component |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `JWT_SECRET` | HS256 JWT signing key | **Required** in `staging`/`production` | Ephemeral random secret in dev/test | String (`>= 32` chars in prod) | `config.py`, `security.py` |
| `CORS_ORIGINS` | Allowed browser origins & CSRF Origin allowlist | **Required** in `staging`/`production` | `http://localhost:3000,http://127.0.0.1:3000` (dev/test) | Comma-separated origins (no `*` or localhost in prod) | `api.py`, `security.py` |
| `COOKIE_SECURE` | `Secure` flag on auth/CSRF cookies | Optional | `false` (`true` when `APP_ENV=production`) | Boolean (`true`/`false`) | `security.py` |
| `COOKIE_SAMESITE` | `SameSite` cookie attribute | Optional | `"lax"` | `lax`, `strict`, `none` (requires `COOKIE_SECURE=true`) | `security.py` |
| `COOKIE_DOMAIN` | Optional cookie `Domain` attribute | Optional | `None` | Domain string | `security.py` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | JWT access cookie TTL | Optional | `15` | Integer (minutes) | `security.py` |
| `REFRESH_TOKEN_EXPIRE_DAYS` | Refresh session & CSRF cookie TTL | Optional | `7` | Integer (days) | `auth/routes.py`, `security.py` |
| `PASSWORD_RESET_EXPIRE_MINUTES` | Password reset token TTL | Optional | `30` | Integer (minutes) | `auth/routes.py` |
| `ACCESS_COOKIE_NAME` | Access JWT cookie name | Optional | `"agentdesk_access"` | String | `security.py`, `dependencies.py` |
| `REFRESH_COOKIE_NAME` | Refresh token cookie name | Optional | `"agentdesk_refresh"` | String | `security.py`, `auth/routes.py` |
| `CSRF_COOKIE_NAME` | Double-submit CSRF cookie name | Optional | `"agentdesk_csrf"` | String | `security.py`, `auth/routes.py` |

### 2.3 Rate Limiting
| Variable | Purpose | Required | Default | Format | Component |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `AUTH_RATE_LIMIT_MAX` | Max auth requests per window | Optional | `15` | Integer | `rate_limit.py` |
| `AUTH_RATE_LIMIT_WINDOW_SECONDS` | Auth rate-limit window | Optional | `60` | Integer (seconds) | `rate_limit.py` |
| `CHAT_RATE_LIMIT_MAX` | Max chat requests per user/window | Optional | `30` | Integer | `api/routes.py` |
| `CHAT_RATE_LIMIT_WINDOW_SECONDS` | Chat rate-limit window | Optional | `60` | Integer (seconds) | `api/routes.py` |
| `UPLOAD_RATE_LIMIT_MAX` | Max uploads per user/window | Optional | `10` | Integer | `api/routes.py` |
| `UPLOAD_RATE_LIMIT_WINDOW_SECONDS` | Upload rate-limit window | Optional | `60` | Integer (seconds) | `api/routes.py` |
| `SEARCH_RATE_LIMIT_MAX` | Max conversation searches per window | Optional | `30` | Integer | `api/routes.py` |
| `SEARCH_RATE_LIMIT_WINDOW_SECONDS` | Search rate-limit window | Optional | `60` | Integer (seconds) | `api/routes.py` |

### 2.4 Database & LangGraph Checkpointing
| Variable | Purpose | Required | Default | Format | Component |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `DATABASE_PATH` | Local SQLite DB file path | Optional | `"chatbot_memory.db"` | File path | `config.py`, `db.py` |
| `DATABASE_URL` | Primary database connection URI | **Required** in `staging`/`production` | `sqlite:///{DATABASE_PATH}` | `sqlite:///...`, `postgresql://...`, or `postgresql+psycopg://...` | `config.py`, `session.py`, `alembic/env.py` |
| `DB_POOL_SIZE` | SQLAlchemy & `psycopg_pool` pool size | Optional | `5` | Integer (`>= 1`) | `session.py` |
| `DB_MAX_OVERFLOW` | SQLAlchemy max overflow connections | Optional | `10` | Integer (`>= 0`) | `session.py` |
| `DB_POOL_TIMEOUT` | Connection checkout timeout | Optional | `30` | Integer (`>= 1`, seconds) | `session.py` |
| `DB_POOL_RECYCLE` | Max connection lifetime/recycle | Optional | `1800` | Integer (`>= 0`, seconds) | `session.py` |
| `POSTGRES_CHECKPOINT_SETUP` | Run `PostgresSaver` schema setup at startup | Optional | `false` | Boolean (`true`/`false`) | `api.py`, `session.py` |

### 2.5 LLM, Embeddings, RAG, Tools & Observability
| Variable | Purpose | Required | Default | Format | Component |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `OPENROUTER_API_KEY` | OpenRouter API key for `ChatOpenAI` | **Required** | `None` | API key string | `services/llm.py` |
| `OPENROUTER_MODEL` | Chat model identifier | Optional | `"openrouter/free"` | OpenRouter model slug | `services/llm.py` |
| `TEMPERATURE` | LLM sampling temperature | Optional | `0.7` | Float | `services/llm.py` |
| `EMBEDDING_API_KEY` | Dedicated embedding key | Optional | Falls back to `OPENAI_API_KEY` or `OPENROUTER_API_KEY` | API key string | `rag/embeddings.py` |
| `OPENAI_API_KEY` | Alternative OpenAI key for embeddings | Optional | `None` | API key string | `config.py` |
| `EMBEDDING_BASE_URL` | Embedding API base URL | Optional | `https://api.openai.com/v1` (if `OPENAI_API_KEY` set) else `https://openrouter.ai/api/v1` | URL | `rag/embeddings.py` |
| `EMBEDDING_MODEL` | Embedding model name | Optional | `"openai/text-embedding-3-small"` | Model string | `rag/embeddings.py` |
| `EMBEDDING_DIMENSIONS` | Vector dimension (must match `pgvector` schema) | Optional | `1536` | Integer (`>= 1`) | `db.py`, `0002` migration |
| `RAG_CHUNK_SIZE` | Text splitter chunk size | Optional | `800` | Integer (chars) | `rag/processor.py` |
| `RAG_CHUNK_OVERLAP` | Chunk overlap size | Optional | `150` | Integer (chars) | `rag/processor.py` |
| `RAG_TOP_K` | Max chunks returned per query | Optional | `4` | Integer | `rag/retriever.py` |
| `RAG_MIN_SIMILARITY` | Minimum cosine similarity threshold | Optional | `0.2` | Float | `rag/retriever.py` |
| `MAX_UPLOAD_BYTES` | Max upload file size | Optional | `10485760` (`10 MiB`) | Integer (bytes) | `api/routes.py` |
| `MAX_PDF_PAGES` | Max allowed PDF pages | Optional | `100` | Integer | `rag/processor.py` |
| `TAVILY_API_KEY` | Tavily web search key | Optional | `None` | API key string | `tools/web_search.py` |
| `LANGSMITH_TRACING` | Enable LangSmith tracing | Optional | `"false"` | String (`"true"`/`"false"`) | `config.py` |
| `LANGSMITH_API_KEY` | LangSmith API key | Optional | `None` | API key string | `config.py` |
| `LANGSMITH_PROJECT` | LangSmith project name | Optional | `"AgentDesk"` | String | `config.py` |
| `NEXT_PUBLIC_API_URL` | Frontend backend API base URL | Optional | `http://localhost:8000` / `http://127.0.0.1:8000` | URL (no trailing slash) | `frontend/src/lib/auth.ts` |

### 2.6 Email Provider
No external email provider environment variables exist yet; [app/services/email.py](../app/services/email.py) uses `NullEmailProvider` (stub).

### 2.7 Sanitized `.env` Example (Reference Only — Do Not Commit `.env`)
*(Note: No `.env.example` file exists in the repository; `.env` is ignored by [.gitignore](../.gitignore).)*

```ini
APP_ENV=development
LOG_LEVEL=INFO

OPENROUTER_API_KEY=<your-openrouter-api-key>
OPENROUTER_MODEL=openrouter/free
TEMPERATURE=0.7

# Optional tools & embeddings
TAVILY_API_KEY=<your-tavily-api-key>
EMBEDDING_MODEL=openai/text-embedding-3-small
EMBEDDING_DIMENSIONS=1536

# Local SQLite (default) OR PostgreSQL
DATABASE_PATH=chatbot_memory.db
# DATABASE_URL=postgresql+psycopg://<user>:<password>@<host>/<db>?sslmode=require
POSTGRES_CHECKPOINT_SETUP=false

# Security (JWT_SECRET >= 32 chars required in staging/production)
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
COOKIE_SECURE=false
COOKIE_SAMESITE=lax
```

---

## 3. Local Development Setup (Windows PowerShell)

### 3.1 Backend Setup

```powershell
# 1. Navigate to repository root
cd D:\personal-projects\agentic-ai-chatbot

# 2. Create Python 3.12 virtual environment (if not already present)
py -3.12 -m venv .venv

# 3. Activate the virtual environment
.venv\Scripts\Activate.ps1

# 4. Install pinned backend dependencies
pip install -r requirements.txt

# 5. Create .env in repository root with required variables (see Section 2.7)

# 6. Start FastAPI with Uvicorn
python -m uvicorn api:app --reload --host 127.0.0.1 --port 8000
```

Verify the backend health endpoint in another terminal:

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8000/health"
# Expected: @{status=ok}
```

### 3.2 Frontend Setup

```powershell
# 1. Navigate to frontend directory
cd D:\personal-projects\agentic-ai-chatbot\frontend

# 2. Install npm dependencies
npm install

# 3. Optional: create frontend/.env.local if overriding backend URL
# NEXT_PUBLIC_API_URL=http://127.0.0.1:8000

# 4. Start Next.js development server
npm run dev
```

Access the application at `http://localhost:3000`.

---

## 4. Database Configuration

- **Application Data vs. Checkpoints**: Application tables (`users`, `user_sessions`, `password_reset_tokens`, `app_conversations`, `app_documents`, `app_document_chunks`, `app_approvals`, `app_action_logs`) are managed by SQLAlchemy/Alembic; LangGraph state tables (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`) are managed by `PostgresSaver` / `SqliteSaver`.
- **SQLite Mode (`sqlite:///...`)**: `api.py` calls `initialize_database()` on startup, creating/reconciling tables in `chatbot_memory.db` and opening `SqliteSaver`.
- **PostgreSQL / Neon Mode (`postgresql://` or `postgresql+psycopg://`)**:
  - Requires `pgvector` extension (`CREATE EXTENSION IF NOT EXISTS vector` in migration `0001`).
  - `api.py` skips `initialize_database()` so PostgreSQL tables are managed strictly by Alembic (`alembic upgrade head`).
  - SQLAlchemy uses `get_db_engine()` with `pool_size`, `max_overflow`, `pool_timeout`, `pool_recycle`, and `pool_pre_ping=True`.
  - `get_checkpointer()` opens `psycopg_pool.ConnectionPool` (`prepare_threshold=0`, `autocommit=True`) + `PostgresSaver`. When `POSTGRES_CHECKPOINT_SETUP=true`, `_ensure_postgres_checkpoint_schema()` coordinates idempotent setup via `pg_advisory_lock`.
  - On shutdown, `lifespan()` exits `get_checkpointer()` (closing the pool) and calls `dispose_db_engines()`.
- **Current Neon `public` Schema Status**: Migrations `0001` & `0002` and `PostgresSaver` setup have been verified in **isolated temporary `test_*` schemas only**; production Neon `public` schema cutover has **not** yet been executed.

---

## 5. External Service Configuration

| Service | Configuration | Current Status |
| :--- | :--- | :--- |
| **OpenRouter** | `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `TEMPERATURE` | Operational in runtime (`llm.py`); mocked in 99/100 automated tests (`test_integration.py` calls live LLM) |
| **Embedding Provider** | `EMBEDDING_API_KEY` / `OPENAI_API_KEY`, `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS` | Operational in runtime (`embeddings.py`); mocked in automated tests |
| **Tavily** | `TAVILY_API_KEY` | Operational in runtime (`web_search.py`); mocked in automated tests |
| **LangSmith** | `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` | Configured in `config.py` with `langsmith==0.16.2` |
| **Email Provider** | None configured | `NullEmailProvider` stub only (`app/services/email.py`); does not send real emails |

---

## 6. Development vs. Production Comparison

| Aspect | Development (`APP_ENV=development`) | Production (`APP_ENV=production`) |
| :--- | :--- | :--- |
| **Database** | SQLite (`chatbot_memory.db`) or PostgreSQL | **PostgreSQL required** (`validate_runtime_settings()`) |
| **JWT Secret** | Ephemeral auto-generated secret if unset | **Required**, `>= 32` chars, non-placeholder |
| **Cookies** | `COOKIE_SECURE=false`, `COOKIE_SAMESITE=lax` | `COOKIE_SECURE=true` default; HTTPS required |
| **CORS / CSRF Origins** | Defaults to `http://localhost:3000,http://127.0.0.1:3000` | Explicit HTTPS origins required; no `*` and no `localhost`/`127.0.0.1` |
| **Rate Limiting** | Single-process in-memory `SlidingWindowRateLimiter` | Single-process in-memory (needs Redis for multi-worker) |
| **Logging** | Console + `logs/app.log` (`RotatingFileHandler`) | Console + file logging (requires log aggregation on host) |
| **Workers / Processes** | `uvicorn api:app --reload` (single process) | Multi-worker ASGI requires Redis rate limiting & `POSTGRES_CHECKPOINT_SETUP=false` after initial setup |

---

## 7. Deployment Architecture & Prerequisites

- **Existing Deployment Artifacts**: No `Dockerfile`, `docker-compose.yml`, `Procfile`, reverse proxy config, or CI/CD pipeline files currently exist in the repository.
- **Backend Build & Startup**:
  - Syntax check: `.venv\Scripts\python.exe -m compileall -q app api.py alembic`
  - Migrations (prior to app start on target PostgreSQL): `alembic upgrade head` + `initialize_postgres_checkpointer()`
  - Startup: `uvicorn api:app --host 0.0.0.0 --port 8000`
- **Frontend Build & Startup**:
  - Build: `cd frontend && npm run build`
  - Startup: `cd frontend && npm run start` (with `NEXT_PUBLIC_API_URL` pointing to the public HTTPS backend URL)
- **Networking & Storage**: HTTPS termination required for `COOKIE_SECURE=true`; CORS origins must match the deployed frontend origin; `logs/` directory requires writable local disk or stdout log shipping; PostgreSQL hosting (Neon) handles persistent database/vector storage.

---

## 8. Production Readiness Checklist

| Checklist Item | Current Status |
| :--- | :--- |
| Runtime config validator (`validate_runtime_settings()`) | **Completed** (`config.py`) |
| Frontend TypeScript, ESLint & production build | **Verified** (`tsc`, `lint`, `next build` exited `0`) |
| Backend SQLite & isolated Neon PostgreSQL test suite | **Verified** (`100 passed, 0 skipped` in Task 5.2d) |
| Environment secrets provisioned in production host | **Pending** |
| Production Neon `public` schema Alembic migrations (`0001`, `0002`) | **Pending** (tested in isolated `test_*` schemas only) |
| Production `PostgresSaver` checkpoint initialization | **Pending** (`initialize_postgres_checkpointer()`) |
| Production `CORS_ORIGINS` & `COOKIE_SECURE=true` configured | **Pending** (host-dependent) |
| Shared Redis rate-limit backend for multi-worker deployments | **Pending** (not implemented) |
| Production transactional email provider (replacing `NullEmailProvider`) | **Pending** (not implemented) |
| Live unmocked external provider smoke tests & backup/recovery runbook | **Not Verified** |

---

## 9. Troubleshooting

- **Virtual Environment / Missing Packages**: Ensure `.venv\Scripts\Activate.ps1` is active and run `pip install -r requirements.txt`. Verify `python` resolves to `.venv\Scripts\python.exe`.
- **Missing Node Dependencies**: Run `npm install` inside `frontend/` before `npm run dev` or `npm run build`.
- **Missing `OPENROUTER_API_KEY` on Startup**: [app/services/llm.py](../app/services/llm.py) raises `ValueError("OPENROUTER_API_KEY missing. Check your .env file.")` at import time if unset.
- **PostgreSQL / `pgvector` Errors**: Verify `DATABASE_URL` uses `postgresql://` or `postgresql+psycopg://`, SSL mode is included (`?sslmode=require` for Neon), `vector` extension is enabled, and `EMBEDDING_DIMENSIONS` matches the `VECTOR(1536)` column.
- **CSRF `403` or Cookie Persistence Issues**: Ensure `CORS_ORIGINS` includes the exact frontend origin (`http://localhost:3000` vs `http://127.0.0.1:3000`), `NEXT_PUBLIC_API_URL` uses the matching hostname so cookies are same-site, and `GET /auth/csrf` is called before mutating requests (`apiFetch()` handles this automatically).
- **`401` on `/auth/me` or Startup Validation Error**: Check `APP_ENV` and `validate_runtime_settings()` rules (e.g., `staging`/`production` requires PostgreSQL, `JWT_SECRET >= 32` chars, and valid `CORS_ORIGINS`).
