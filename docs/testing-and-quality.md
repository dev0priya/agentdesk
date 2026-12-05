# AgentDesk — Testing & Quality Assurance Documentation

This document describes the verified testing architecture, database isolation strategy, external service mocking approach, frontend quality checks, execution commands, observed test results, and known testing limitations of **AgentDesk**.

---

## Table of Contents

1. [Testing Overview & Configuration](#1-testing-overview--configuration)
2. [Backend Testing Architecture](#2-backend-testing-architecture)
3. [Database Testing Strategy (SQLite & Neon PostgreSQL)](#3-database-testing-strategy-sqlite--neon-postgresql)
4. [External Service Mocking](#4-external-service-mocking)
5. [Frontend Quality Checks](#5-frontend-quality-checks)
6. [Exact Execution Commands (Windows PowerShell)](#6-exact-execution-commands-windows-powershell)
7. [Observed Test Results](#7-observed-test-results)
8. [Quality Assurance Limitations & Recommended Improvements](#8-quality-assurance-limitations--recommended-improvements)

---

## 1. Testing Overview & Configuration

- **Backend Test Runner**: `pytest` (`9.2.0` in `.venv`, with `anyio==4.16.0`).
- **Configuration Files**: No `pytest.ini`, `pyproject.toml`, or `.github/` CI workflow files exist in the repository. `pytest` runs with default root discovery on [tests/](../tests/).
- **Coverage Tooling**: `pytest-cov` is **not** installed or configured in [requirements.txt](../requirements.txt).
- **Frontend Tooling**: Configured via [frontend/package.json](../frontend/package.json), [frontend/tsconfig.json](../frontend/tsconfig.json), and [frontend/eslint.config.mjs](../frontend/eslint.config.mjs). No Jest, Vitest, or Playwright frontend test runner is currently configured.

---

## 2. Backend Testing Architecture

The backend suite contains **15 test modules** totaling **100 test functions** under [tests/](../tests/):

| Category | Test Module(s) | Test Count | What It Verifies |
| :--- | :--- | :---: | :--- |
| **Authentication & Sessions** | [tests/test_auth.py](../tests/test_auth.py) | 11 | Signup normalization & Argon2id hashing, duplicate email/weak password rejection, login HttpOnly cookies, `/auth/me` JWT/session validation, refresh token rotation & reuse detection, logout, password reset expiry/reuse, CSRF/Origin checks, auth rate limits |
| **Multi-Tenancy Isolation** | [tests/test_multi_tenancy.py](../tests/test_multi_tenancy.py) | 5 | Unauthenticated request rejection (`401`), cross-user conversation/thread isolation, RAG document/retrieval isolation, HITL approval & action log isolation, legacy `NULL`-owned record isolation |
| **Security Hardening** | [tests/test_security_hardening.py](../tests/test_security_hardening.py) | 7 | CSRF/Origin enforcement across all mutating endpoints, `413` upload byte limit, PDF page limit/encrypted/malformed rejection, rate-limit `Retry-After` & stale-key pruning, batched protected tool call rejection, untrusted RAG/web delimiters, `/health` secret-free response |
| **Phase 3 Foundation & Alembic** | [tests/test_phase3_foundation.py](../tests/test_phase3_foundation.py) | 13 | Dev/prod runtime config validation, SQLAlchemy model coverage, isolated Alembic `0001` upgrade/downgrade (fresh & legacy SQLite), URL detection/normalization, credential redaction, engine caching/disposal, mocked `PostgresSaver` pool & `lifespan()` |
| **SQLAlchemy CRUD & Concurrency** | [tests/test_sqlalchemy_crud.py](../tests/test_sqlalchemy_crud.py) | 6 | SQLite CRUD lifecycle, cross-user & `NULL`-owned isolation, concurrent document deduplication, atomic concurrent approval resolution, `initialize_database()` skipping PostgreSQL, live Neon PostgreSQL CRUD & isolation (gated by `TEST_POSTGRES_URL`) |
| **`pgvector` & RAG Migration** | [tests/test_pgvector_rag.py](../tests/test_pgvector_rag.py) | 4 | `validate_embedding_dimensions()` error handling, Alembic `0002` PostgreSQL-only no-op on SQLite, `IntegrityError` deduplication recovery, live Neon Alembic `0001`+`0002` + `pgvector` HNSW `<=>` retrieval & isolation (gated by `TEST_POSTGRES_URL`) |
| **PostgreSQL Checkpointing** | [tests/test_postgres_checkpointer.py](../tests/test_postgres_checkpointer.py) | 3 | Pool & engine cleanup on startup failure, `pg_advisory_lock` fast-path/coordination, live Neon `PostgresSaver` (`invoke`, `get_state`, `update_state`, `stream`), HITL `interrupt()`/`Command(resume=...)` across simulated backend restart, checkpoint cleanup on thread deletion (gated by `TEST_POSTGRES_URL`) |
| **RAG & HITL (SQLite)** | [tests/test_rag_and_hitl.py](../tests/test_rag_and_hitl.py) | 9 | PDF/TXT/MD extraction & deduplication, invalid/empty file rejection, chunking config, embedding failure status, Python cosine retrieval & deletion, RAG routing + calculator, HITL interrupt/approve/reject with `SqliteSaver` |
| **LangGraph & Streaming API** | [tests/test_graph_and_api.py](../tests/test_graph_and_api.py) | 13 | Graph routing, calculator & web search tool calls, duplicate search guard, loop guard, message edit with prior tool calls, conversations/chat API, SSE streaming events & error events |
| **Tools** | [tests/test_tools.py](../tests/test_tools.py) | 12 | AST `calculator` valid arithmetic, division by zero, invalid/unsupported expressions, and mocked `internet_search` success/empty/error/timeout handling |
| **Legacy Smoke & Core** | `test_config.py` (5), `test_conversations.py` (3), `test_database.py` (3), `test_error_handler.py` (5), `test_integration.py` (1) | 17 | Config defaults, legacy SQLite table & conversation helpers, error handler formatting, and graph smoke response |

*(Note: `test_database.py` defines 3 `def test_` functions and 1 `test_db` fixture; `test_conversations.py` defines 3 `def test_` functions and 1 `test_db` fixture; exact collected total is **100** test items.)*

---

## 3. Database Testing Strategy (SQLite & Neon PostgreSQL)

### 3.1 SQLite Isolation
- Tests never write to or reset the repository's `chatbot_memory.db`.
- Fixtures use pytest's `tmp_path` combined with `monkeypatch.setattr("app.database.db.DB_PATH", str(tmp_path / "..."))` and `initialize_database()`.
- `get_effective_database_url()` in [app/database/session.py](../app/database/session.py) checks whether `db_module.DB_PATH != settings.DATABASE_PATH` before reading `settings.DATABASE_URL`, ensuring monkeypatched SQLite tests never hit PostgreSQL even when `.env` contains a PostgreSQL URL.

### 3.2 Live Neon PostgreSQL Isolated-Schema Testing
- Three integration tests are gated by the `TEST_POSTGRES_URL` environment variable (skipped automatically when unset):
  - `test_postgres_crud_and_isolation_integration` ([tests/test_sqlalchemy_crud.py](../tests/test_sqlalchemy_crud.py))
  - `test_neon_pgvector_alembic_rag_and_isolation` ([tests/test_pgvector_rag.py](../tests/test_pgvector_rag.py))
  - `test_neon_postgres_checkpointer_hitl_restart_and_cleanup` ([tests/test_postgres_checkpointer.py](../tests/test_postgres_checkpointer.py))
- **Isolation Mechanism**: Each test creates an ephemeral schema (`test_crud_<hex>`, `test_pgvec_<hex>`, `test_ckpt_<hex>`), binds SQLAlchemy `checkout` events and `psycopg_pool.ConnectionPool` checkouts to `SET search_path TO "<schema>", public`, runs migrations/tests inside that schema, and executes `DROP SCHEMA IF EXISTS "<schema>" CASCADE` in `finally:`.
- **Production `public` Schema**: Production Neon `public` schema migrations and checkpoint setup have **not** been applied or tested against production tables.

---

## 4. External Service Mocking

| External Service | Automated Test Handling | Live vs. Mocked Status |
| :--- | :--- | :--- |
| **OpenRouter / LLM (`ChatOpenAI`)** | Mocked in `test_graph_and_api.py`, `test_rag_and_hitl.py`, `test_multi_tenancy.py`, `test_security_hardening.py`, and `test_postgres_checkpointer.py` | **Mocked** in 99 tests; `tests/test_integration.py::test_chatbot_graph_response` invokes the live configured LLM |
| **Embedding Provider (`OpenAIEmbeddings`)** | Mocked via `monkeypatch` on `app.rag.processor.embed_texts` and `app.rag.retriever.embed_query` | **Mocked** (deterministic vectors; 1536-dim vectors used in Neon `pgvector` test) |
| **Tavily Web Search (`tavily-python`)** | Mocked in `test_tools.py` and `test_graph_and_api.py` | **Mocked** (not called live in automated tests) |
| **Email Provider (`EmailProvider`)** | Uses `NullEmailProvider` ([app/services/email.py](../app/services/email.py)) inspecting `last_dev_reset` in memory | **Stubbed** (no external email delivery exists) |
| **Neon PostgreSQL (`pgvector` & `PostgresSaver`)** | Mocked in `test_phase3_foundation.py` and `test_postgres_checkpointer.py` unit tests; **live Neon** in the 3 `TEST_POSTGRES_URL` integration tests | **Both**: unit tests use mocks; 3 integration tests execute against real Neon in isolated schemas |

---

## 5. Frontend Quality Checks

Configured in [frontend/package.json](../frontend/package.json):

- **`npx tsc --noEmit`**: Runs TypeScript static type checking across `frontend/src/`.
- **`npm run lint`** (`eslint`): Runs ESLint using `eslint-config-next` (`16.4.6`).
- **`npm run build`** (`next build`): Builds the production Next.js App Router bundle with Turbopack, verifying route compilation and TypeScript checks.
- **`npm run start`** (`next start`): Starts the compiled Next.js production server (requires prior `npm run build`).

---

## 6. Exact Execution Commands (Windows PowerShell)

### Backend

```powershell
# Activate virtual environment
.venv\Scripts\Activate.ps1

# Run syntax/bytecode compilation check
.venv\Scripts\python.exe -m compileall -q app api.py alembic

# Run complete backend test suite (Neon PostgreSQL tests skip unless TEST_POSTGRES_URL is set)
.venv\Scripts\python.exe -m pytest -v

# Run a specific test module
.venv\Scripts\python.exe -m pytest tests/test_auth.py -v
```

### Frontend

```powershell
cd frontend

# Install dependencies (if needed)
npm install

# TypeScript type check
npx tsc --noEmit

# ESLint check
npm run lint

# Production build
npm run build
```

---

## 7. Observed Test Results

No code or tests were modified during documentation tasks 6.1–6.6. The most recent verified full-suite results recorded in this project (immediately following Task 5.2d, with `TEST_POSTGRES_URL` configured for isolated Neon schema tests) are:

- **Backend (`compileall` + `pytest -v`)**:
  - `compileall -q app api.py alembic`: exited `0`.
  - `.venv\Scripts\python.exe -m pytest -v`: **100 passed, 0 skipped, 0 failed** (including all 3 live Neon PostgreSQL isolated-schema integration tests).
- **Frontend (`frontend/`)**:
  - `npx tsc --noEmit`: exited `0`.
  - `npm run lint`: exited `0` (**0 errors**, 5 pre-existing `@next/next/no-img-element` warnings across `login/page.tsx`, `signup/page.tsx`, and `page.tsx`).
  - `npm run build`: exited `0` (all 6 App Router routes built cleanly).

---

## 8. Quality Assurance Limitations & Recommended Improvements

### Current Limitations
1. **No Frontend Automated Test Suite**: No unit, component, or E2E browser tests (Jest, React Testing Library, Playwright) are configured in `frontend/`.
2. **External AI APIs Mocked in Suite**: OpenRouter, `OpenAIEmbeddings`, and Tavily are mocked across feature/RAG/API tests; real provider latency, quota errors, and schema responses are not exercised end-to-end in CI.
3. **No Code Coverage Tooling**: `pytest-cov` is not installed, so line/branch coverage percentages are not tracked.
4. **No CI/CD Pipeline**: No GitHub Actions or automated PR check workflow exists in the repository.
5. **Process-Local Rate Limiting**: `SlidingWindowRateLimiter` tests verify single-process behavior only; multi-worker rate limiting is not implemented or tested.
6. **Production Schema Cutover Untested on `public`**: Only ephemeral `test_*` schemas on Neon have been migrated and tested.

### Recommended Future Improvements
- Add GitHub Actions CI running `compileall`, `pytest -v`, and frontend `tsc`/`lint`/`build` on every commit.
- Install `pytest-cov` to enforce minimum backend test coverage thresholds.
- Add Playwright E2E tests covering browser login, CSRF refresh, SSE streaming, document upload, and HITL approval UI flows.
- Execute a staging smoke test with unmocked OpenRouter, embedding, and Tavily keys against a migrated PostgreSQL staging database.
