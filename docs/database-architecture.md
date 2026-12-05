# AgentDesk — Database Architecture & Data Flow

This document describes the verified database architecture, schema definitions, vector storage design, LangGraph checkpoint persistence, connection lifecycle, and data flows of **AgentDesk**.

---

## Table of Contents

1. [Introduction](#1-introduction)
2. [Database Technologies](#2-database-technologies)
3. [ORM Models & Table Specifications](#3-orm-models--table-specifications)
4. [Entity-Relationship Diagram](#4-entity-relationship-diagram)
5. [Multi-Tenancy & User Data Isolation](#5-multi-tenancy--user-data-isolation)
6. [RAG Document & Embedding Storage Flow](#6-rag-document--embedding-storage-flow)
7. [LangGraph Checkpoint Persistence (`PostgresSaver` & `SqliteSaver`)](#7-langgraph-checkpoint-persistence-postgressaver--sqlitesaver)
8. [SQLAlchemy Engine, Connection Pooling & Lifecycle](#8-sqlalchemy-engine-connection-pooling--lifecycle)
9. [Alembic Migrations (`0001` & `0002`)](#9-alembic-migrations-0001--0002)
10. [Step-by-Step Data Flows](#10-step-by-step-data-flows)
11. [Current Database Limitations & Pending Production Steps](#11-current-database-limitations--pending-production-steps)

---

## 1. Introduction

AgentDesk uses a **dual-backend relational + vector persistence architecture** built on **SQLAlchemy 2.x** and **Alembic**, supporting:
- **PostgreSQL + `pgvector`** (hosted on **Neon**) for multi-user SaaS persistence, HNSW cosine vector search, and `PostgresSaver` graph checkpointing.
- **SQLite** (`chatbot_memory.db` / ephemeral `tmp_path` test databases) for local single-node development and automated unit/regression testing.

The database layer strictly separates **application domain data** (8 ORM-managed tables: auth, conversations, documents, chunks, approvals, action logs) from **LangGraph checkpoint state** (checkpointer-managed tables: `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`).

---

## 2. Database Technologies

| Technology | Role in AgentDesk | Source / Configuration |
| :--- | :--- | :--- |
| **PostgreSQL** | Primary relational database for multi-user SaaS runtime | Configured via `DATABASE_URL` (`postgresql://` or `postgresql+psycopg://`) in [app/core/config.py](../app/core/config.py) |
| **Neon** | Managed serverless PostgreSQL host (`pgvector` `0.8.7` enabled) | Accessed via `psycopg` / `psycopg_pool` with `prepare_threshold=0` for PgBouncer compatibility |
| **`pgvector`** | PostgreSQL vector extension (`VECTOR(1536)` + HNSW `vector_cosine_ops`) | `pgvector==0.5.1` in [requirements.txt](../requirements.txt); enabled in [0001](../alembic/versions/0001_phase3_saas_schema.py) & [0002](../alembic/versions/0002_pgvector_and_doc_dedup.py) |
| **SQLAlchemy 2.x** | ORM models, parameterized queries, transaction scopes, and engine pooling | `sqlalchemy==2.1.9`; [models.py](../app/database/models.py), [session.py](../app/database/session.py), [db.py](../app/database/db.py) |
| **Alembic** | Versioned schema migrations for PostgreSQL and SQLite | `alembic==1.20.1`; [alembic/env.py](../alembic/env.py), [alembic/versions/](../alembic/versions/) |
| **SQLite Fallback** | Local development & isolated test database (`LargeBinary` BLOB + `SqliteSaver`) | Controlled by `DATABASE_PATH` (`chatbot_memory.db`) and `app.database.db.DB_PATH` |
| **LangGraph `PostgresSaver`** | Persistent LangGraph state & HITL interrupt/resume storage on PostgreSQL | `langgraph-checkpoint-postgres==3.2.1` + `psycopg_pool==3.3.3` in [session.py](../app/database/session.py) |

---

## 3. ORM Models & Table Specifications

All 8 application tables are defined in [app/database/models.py](../app/database/models.py) and migrated by [alembic/versions/0001_phase3_saas_schema.py](../alembic/versions/0001_phase3_saas_schema.py) and [alembic/versions/0002_pgvector_and_doc_dedup.py](../alembic/versions/0002_pgvector_and_doc_dedup.py).

### 3.1 `users`
Stores registered user accounts and credentials.

| Column | Type | Constraints / Default | Purpose |
| :--- | :--- | :--- | :--- |
| `id` | `String(36)` | `PRIMARY KEY` | UUID user identifier |
| `email` | `String(255)` | `UNIQUE`, `NOT NULL` | Normalized lowercase email |
| `password_hash` | `Text` | `NOT NULL` | Argon2id password hash |
| `full_name` | `String(120)` | `NULL` | Optional display name |
| `is_active` | `Boolean` | `NOT NULL`, default `True` | Account active flag |
| `is_verified` | `Boolean` | `NOT NULL`, default `False` | Email verification flag |
| `created_at` | `DateTime(timezone=True)` | `NOT NULL`, default UTC now | Creation timestamp |
| `updated_at` | `DateTime(timezone=True)` | `NOT NULL`, default/onupdate UTC now | Last update timestamp |

- **Indexes**: `idx_users_email` on `(email)`.

### 3.2 `user_sessions`
Stores server-side refresh sessions for rotating opaque refresh tokens.

| Column | Type | Constraints / Default | Purpose |
| :--- | :--- | :--- | :--- |
| `id` | `String(36)` | `PRIMARY KEY` | Session UUID |
| `user_id` | `String(36)` | `FK -> users.id (ON DELETE CASCADE)`, `NOT NULL` | Owning user |
| `refresh_token_hash` | `String(128)` | `UNIQUE`, `NOT NULL` | SHA-256 hash of opaque refresh token |
| `expires_at` | `DateTime(timezone=True)` | `NOT NULL` | Session expiration timestamp |
| `revoked_at` | `DateTime(timezone=True)` | `NULL` | Revocation timestamp (`NULL` if active) |
| `user_agent` | `String(255)` | `NULL` | Client User-Agent string |
| `ip_address` | `String(64)` | `NULL` | Client IP address |
| `created_at` | `DateTime(timezone=True)` | `NOT NULL`, default UTC now | Session creation timestamp |

- **Indexes**: `idx_user_sessions_user_id` on `(user_id)`.

### 3.3 `password_reset_tokens`
Stores single-use hashed password reset tokens.

| Column | Type | Constraints / Default | Purpose |
| :--- | :--- | :--- | :--- |
| `id` | `String(36)` | `PRIMARY KEY` | Reset record UUID |
| `user_id` | `String(36)` | `FK -> users.id (ON DELETE CASCADE)`, `NOT NULL` | Target user |
| `token_hash` | `String(128)` | `UNIQUE`, `NOT NULL` | SHA-256 hash of reset token |
| `expires_at` | `DateTime(timezone=True)` | `NOT NULL` | Token expiration timestamp |
| `used_at` | `DateTime(timezone=True)` | `NULL` | Consumption timestamp |
| `created_at` | `DateTime(timezone=True)` | `NOT NULL`, default UTC now | Creation timestamp |

- **Indexes**: `idx_password_reset_user_id` on `(user_id)`.

### 3.4 `app_conversations`
Stores conversation thread metadata (`id` serves as LangGraph `thread_id`).

| Column | Type | Constraints / Default | Purpose |
| :--- | :--- | :--- | :--- |
| `id` | `String(36)` | `PRIMARY KEY` | Conversation / LangGraph `thread_id` |
| `user_id` | `String(36)` | `FK -> users.id (ON DELETE CASCADE)`, `NULL` | Owning user (`NULL` for legacy rows) |
| `title` | `String(255)` | `NULL` | Conversation title |
| `created_at` | `String(64)` | `NULL` | ISO-8601 timestamp string |
| `updated_at` | `String(64)` | `NULL` | ISO-8601 timestamp string |
| `is_pinned` | `Boolean` | `NOT NULL`, default `False` | Pin flag for sidebar ordering |

- **Indexes**: `idx_conversations_user_pinned_updated` on `(user_id, is_pinned, updated_at)`.

### 3.5 `app_documents`
Stores uploaded RAG document metadata and ingestion status.

| Column | Type | Constraints / Default | Purpose |
| :--- | :--- | :--- | :--- |
| `id` | `String(36)` | `PRIMARY KEY` | Document UUID |
| `user_id` | `String(36)` | `FK -> users.id (ON DELETE CASCADE)`, `NULL` | Owning user (`NULL` for legacy rows) |
| `thread_id` | `String(36)` | `NULL` | Optional thread scope (`NULL` = user-global; `'global'` for legacy) |
| `filename` | `String(255)` | `NOT NULL` | Sanitized original filename |
| `file_type` | `String(16)` | `NOT NULL` | `'pdf'`, `'txt'`, or `'md'` |
| `file_size` | `Integer` | `NOT NULL` | File size in bytes |
| `content_hash` | `String(64)` | `NOT NULL` | SHA-256 hex digest of raw content |
| `chunk_count` | `Integer` | `NOT NULL`, default `0` | Number of indexed chunks |
| `status` | `String(32)` | `NOT NULL`, default `'processing'` | `'processing'`, `'ready'`, or `'failed'` |
| `error_message` | `Text` | `NULL` | Sanitized failure reason |
| `created_at` | `String(64)` | `NOT NULL` | ISO-8601 timestamp string |

- **Indexes**:
  - `idx_documents_user_thread` on `(user_id, thread_id)`
  - `idx_documents_hash_scope` on `(content_hash, thread_id)`
  - `uq_app_documents_active_scope_hash` (**PostgreSQL-only partial unique index** added in migration `0002`): `UNIQUE ON (COALESCE(user_id, ''), COALESCE(thread_id, ''), content_hash) WHERE status IN ('processing', 'ready')`.

### 3.6 `app_document_chunks`
Stores text chunks and vector embeddings linked to `app_documents`.

| Column | Type | Constraints / Default | Purpose |
| :--- | :--- | :--- | :--- |
| `id` | `String(64)` | `PRIMARY KEY` | `<document_id>:<chunk_index>` |
| `document_id` | `String(36)` | `FK -> app_documents.id (ON DELETE CASCADE)`, `NOT NULL` | Parent document |
| `user_id` | `String(36)` | `FK -> users.id (ON DELETE CASCADE)`, `NULL` | Owning user |
| `thread_id` | `String(36)` | `NULL` | Thread scope (`NULL` for user-global) |
| `filename` | `String(255)` | `NOT NULL` | Source document filename |
| `chunk_index` | `Integer` | `NOT NULL` | Zero-based chunk index |
| `page_number` | `Integer` | `NULL` | 1-based PDF page number (`NULL` for TXT/MD) |
| `content` | `Text` | `NOT NULL` | Chunk text |
| `embedding` | `LargeBinary` | `NULL` in ORM/PG (`NOT NULL` in SQLite `0001`) | Float32 packed bytes (SQLite mode) |
| `embedding_vector` | `VECTOR(1536)` | `NULL` (**PostgreSQL-only**, added in migration `0002`) | Native `pgvector` embedding vector |

- **Indexes**:
  - `idx_chunks_user_doc` on `(user_id, document_id)`
  - `idx_chunks_thread_id` on `(thread_id)`
  - `idx_chunks_embedding_vector_hnsw` (**PostgreSQL-only**, added in migration `0002`): `USING hnsw (embedding_vector vector_cosine_ops)`.

### 3.7 `app_approvals`
Stores Human-in-the-Loop approval requests for protected tool calls.

| Column | Type | Constraints / Default | Purpose |
| :--- | :--- | :--- | :--- |
| `id` | `String(36)` | `PRIMARY KEY` | Approval UUID |
| `user_id` | `String(36)` | `FK -> users.id (ON DELETE CASCADE)`, `NULL` | Owning user |
| `thread_id` | `String(36)` | `NOT NULL` | Associated conversation thread |
| `tool_call_id` | `String(128)` | `NOT NULL` | LLM tool call ID |
| `tool_name` | `String(128)` | `NOT NULL` | Protected tool name |
| `arguments_json` | `Text` | `NOT NULL` | Sanitized JSON arguments |
| `summary` | `Text` | `NOT NULL` | Human-readable action summary |
| `status` | `String(32)` | `NOT NULL`, default `'pending'` | `'pending'`, `'approved'`, or `'rejected'` |
| `decision_reason` | `Text` | `NULL` | Optional user decision reason |
| `created_at` | `String(64)` | `NOT NULL` | ISO-8601 timestamp string |
| `resolved_at` | `String(64)` | `NULL` | Resolution timestamp |

- **Indexes**: `idx_approvals_user_thread_status` on `(user_id, thread_id, status)`.

### 3.8 `app_action_logs`
Stores immutable audit records for executed protected actions.

| Column | Type | Constraints / Default | Purpose |
| :--- | :--- | :--- | :--- |
| `id` | `String(36)` | `PRIMARY KEY` | Audit log UUID |
| `user_id` | `String(36)` | `FK -> users.id (ON DELETE CASCADE)`, `NULL` | Owning user |
| `thread_id` | `String(36)` | `NOT NULL` | Associated conversation thread |
| `approval_id` | `String(36)` | `FK -> app_approvals.id (ON DELETE SET NULL)`, `NULL` | Optional linked approval record |
| `action_type` | `String(128)` | `NOT NULL` | Action identifier |
| `target` | `String(255)` | `NOT NULL` | Action target |
| `summary` | `Text` | `NOT NULL` | Action summary |
| `created_at` | `String(64)` | `NOT NULL` | ISO-8601 timestamp string |

- **Indexes**: `idx_action_logs_user_created` on `(user_id, created_at)`.

*(Note: `thread_id` on `app_documents`, `app_document_chunks`, `app_approvals`, and `app_action_logs` is enforced logically in application queries rather than via a database foreign key so user-global documents with `thread_id = NULL` are supported.)*

---

## 4. Entity-Relationship Diagram

Only database-enforced foreign-key relationships are shown below:

```mermaid
erDiagram
    users ||--o{ user_sessions : "has sessions (CASCADE)"
    users ||--o{ password_reset_tokens : "has reset tokens (CASCADE)"
    users ||--o{ app_conversations : "owns conversations (CASCADE)"
    users ||--o{ app_documents : "owns documents (CASCADE)"
    users ||--o{ app_document_chunks : "owns chunks (CASCADE)"
    users ||--o{ app_approvals : "owns approvals (CASCADE)"
    users ||--o{ app_action_logs : "owns action logs (CASCADE)"
    app_documents ||--o{ app_document_chunks : "contains chunks (CASCADE)"
    app_approvals ||--o{ app_action_logs : "referenced by log (SET NULL)"

    users {
        string id PK
        string email UK
        text password_hash
        boolean is_active
        boolean is_verified
    }
    user_sessions {
        string id PK
        string user_id FK
        string refresh_token_hash UK
        datetime expires_at
        datetime revoked_at
    }
    password_reset_tokens {
        string id PK
        string user_id FK
        string token_hash UK
        datetime expires_at
        datetime used_at
    }
    app_conversations {
        string id PK
        string user_id FK
        string title
        boolean is_pinned
    }
    app_documents {
        string id PK
        string user_id FK
        string thread_id
        string content_hash
        string status
    }
    app_document_chunks {
        string id PK
        string document_id FK
        string user_id FK
        string thread_id
        bytes embedding
        vector embedding_vector
    }
    app_approvals {
        string id PK
        string user_id FK
        string thread_id
        string tool_call_id
        string status
    }
    app_action_logs {
        string id PK
        string user_id FK
        string thread_id
        string approval_id FK
        string action_type
    }
```

---

## 5. Multi-Tenancy & User Data Isolation

- **Mandatory `user_id` Filtering**: All runtime queries in [app/database/db.py](../app/database/db.py) (`get_owned_conversation`, `get_conversations`, `update_conversation_title`, `set_conversation_pinned`, `delete_conversation`, `get_documents`, `get_document_by_id`, `get_chunks_for_scope`, `search_chunks_by_vector`, `delete_document_record`, `get_approval_request`, `resolve_approval_request`, `get_action_logs`) filter by `user_id` when called from authenticated API routes.
- **No Global Fallback**: Authenticated users can retrieve their thread-scoped documents (`c.thread_id == thread_id`) plus their own user-global documents (`c.thread_id IS NULL` with `c.user_id == user_id` and `d.user_id == user_id`), never another user's documents.
- **Legacy `NULL`-Owned Isolation**: Records migrated from pre-SaaS SQLite (`user_id IS NULL`) are preserved in the schema but are inaccessible to authenticated users (`user_id = current_user.id` excludes `NULL`).
- **Route Ownership Guard**: `_require_owned_thread(thread_id, current_user.id)` in [app/api/routes.py](../app/api/routes.py) rejects unauthorized thread access with HTTP `404` before invoking LangGraph or RAG operations.

---

## 6. RAG Document & Embedding Storage Flow

- **Configured Vector Dimension**: `EMBEDDING_DIMENSIONS = 1536` ([app/core/config.py](../app/core/config.py)), matching `openai/text-embedding-3-small`.
- **Dimension Validation**: `validate_embedding_dimensions()` ([app/rag/embeddings.py](../app/rag/embeddings.py)) rejects empty, non-numeric, boolean, non-finite (`NaN`/`Inf`), or wrong-length vectors before PostgreSQL insert or search.
- **PostgreSQL Storage & Search**:
  - `insert_document_chunks()` writes `embedding=None` and `embedding_vector=<1536-float vector>` via `pgvector.sqlalchemy.Vector(1536)`.
  - `search_chunks_by_vector()` queries `app_document_chunks c INNER JOIN app_documents d ON d.id = c.document_id` where `d.status = 'ready'`, `c.embedding_vector IS NOT NULL`, `c.user_id = :user_id AND d.user_id = :user_id`, `(1 - (c.embedding_vector <=> :query_vec)) >= :min_similarity`, ordered by `c.embedding_vector <=> :query_vec ASC LIMIT :limit` to leverage `idx_chunks_embedding_vector_hnsw`.
- **SQLite Fallback**:
  - `insert_document_chunks()` writes float32 packed bytes into `DocumentChunk.embedding` (`LargeBinary`).
  - `retrieve_documents()` calls `get_chunks_for_scope()`, unpacks bytes via `unpack_embedding()`, and ranks results in Python using `cosine_similarity()`.
- **Concurrency-Safe Deduplication**: `claim_document_for_ingestion()` coordinates in-process threads with `_DOC_DEDUP_LOCK` and handles `IntegrityError` raised by `uq_app_documents_active_scope_hash` across concurrent PostgreSQL workers, returning the existing `ready` document while allowing `failed` uploads to be retried.

---

## 7. LangGraph Checkpoint Persistence (`PostgresSaver` & `SqliteSaver`)

LangGraph checkpoint tables (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`) are **separate** from the 8 SQLAlchemy application tables and are managed by the checkpointer library:

- **PostgreSQL (`PostgresSaver`)**: Configured in `get_checkpointer()` ([app/database/session.py](../app/database/session.py)):
  - Normalizes `DATABASE_URL` to `postgresql://...` via `to_psycopg_url()`.
  - Opens a `psycopg_pool.ConnectionPool` with `min_size=min(1, DB_POOL_SIZE)`, `max_size=DB_POOL_SIZE`, `timeout=DB_POOL_TIMEOUT`, `max_lifetime=DB_POOL_RECYCLE`, `check=ConnectionPool.check_connection`, and `kwargs={"autocommit": True, "prepare_threshold": 0}`.
  - Controlled schema setup: `setup_postgres=False` by default. When `setup_postgres=True` (via `initialize_postgres_checkpointer()` or `POSTGRES_CHECKPOINT_SETUP=true`), `_ensure_postgres_checkpoint_schema()` checks `to_regclass(current_schema() || '.<table>')` and uses `pg_advisory_lock` / `pg_advisory_unlock` so concurrent workers do not race or reset tables.
- **SQLite (`SqliteSaver`)**: Used automatically when `DATABASE_URL` starts with `sqlite:///` (or when tests monkeypatch `app.database.db.DB_PATH`).
- **Conversation Deletion Cleanup**: `delete_conversation()` inspects existing checkpoint tables via `inspect(engine).has_table(...)` and deletes rows matching `thread_id` inside the same transaction as `app_conversations` cleanup.

---

## 8. SQLAlchemy Engine, Connection Pooling & Lifecycle

Implemented in [app/database/session.py](../app/database/session.py) and [api.py](../api.py):

- **URL Normalization**: `to_sqlalchemy_url()` converts `postgresql://` to `postgresql+psycopg://` for SQLAlchemy; `to_psycopg_url()` converts `postgresql+psycopg://` to `postgresql://` for `psycopg_pool`.
- **Engine Caching & Pooling**: `get_db_engine()` maintains a thread-safe `_engines` cache keyed by normalized URL. PostgreSQL engines configure `pool_size=DB_POOL_SIZE` (default `5`), `max_overflow=DB_MAX_OVERFLOW` (default `10`), `pool_timeout=DB_POOL_TIMEOUT` (default `30`), `pool_recycle=DB_POOL_RECYCLE` (default `1800`), and `pool_pre_ping=True`.
- **Session Scope**:
  - FastAPI auth routes use `get_db_session()` (`Depends(get_db_session)`), which yields a `Session` and closes it in `finally:`.
  - CRUD functions in `db.py` use `_session_scope()`, wrapping operations in `with session.begin():` for automatic commit on success and rollback on exception.
- **Startup & Shutdown**:
  - Startup skips `initialize_database()` on PostgreSQL (preserving Alembic as the sole PostgreSQL schema authority).
  - Shutdown (and startup errors) exit the `get_checkpointer()` context manager (closing `ConnectionPool`) and call `dispose_db_engines()`.

---

## 9. Alembic Migrations (`0001` & `0002`)

| Revision | Scope | Operations |
| :--- | :--- | :--- |
| [0001_phase3_saas_schema](../alembic/versions/0001_phase3_saas_schema.py) | Fresh SQLite & PostgreSQL + Legacy SQLite reconciliation | Creates `users`, `user_sessions`, `password_reset_tokens`, and `app_*` tables (or adds nullable `user_id`, FKs, and indexes to existing SQLite tables). Enables `CREATE EXTENSION IF NOT EXISTS vector` on PostgreSQL. |
| [0002_pgvector_and_doc_dedup](../alembic/versions/0002_pgvector_and_doc_dedup.py) | **PostgreSQL-only** (no-op on SQLite) | Alters `app_document_chunks.embedding` to nullable; adds `embedding_vector VECTOR(1536)`; creates HNSW index `idx_chunks_embedding_vector_hnsw`; creates partial unique index `uq_app_documents_active_scope_hash`. Downgrade backfills `''::bytea` before restoring `NOT NULL` on `embedding`. |

---

## 10. Step-by-Step Data Flows

### A. User Registration & Login
1. `POST /auth/signup` checks uniqueness of normalized email in `users`, hashes password with Argon2id, and inserts a `User` row.
2. `POST /auth/login` verifies password hash, generates an opaque refresh token, hashes it with SHA-256, inserts a `UserSession` row, and sets HttpOnly `agentdesk_access` (JWT) and `agentdesk_refresh` cookies.
3. `POST /auth/refresh` atomically revokes/rotates the `UserSession` row; reuse of an already-revoked token revokes the session.

### B. Conversation Creation & Message Persistence
1. `POST /conversations` calls `create_conversation(user_id=current_user.id)`, inserting into `app_conversations`.
2. `POST /chat/stream` verifies ownership via `get_owned_conversation()`, runs `graph.stream()` with `thread_id` and `user_id`, updates `app_conversations.updated_at` / `title`, and saves message state into LangGraph checkpoint tables.

### C. Document Upload & Retrieval
1. `POST /documents/upload` validates file and thread ownership, computes SHA-256 `content_hash`, and calls `claim_document_for_ingestion()` (`app_documents` row in `'processing'`).
2. `chunk_segments()` + `embed_texts()` generate 1536-dim vectors; `insert_document_chunks()` writes `app_document_chunks`; `update_document_status()` marks `app_documents.status = 'ready'`.
3. `rag_retrieval_node()` -> `retrieve_documents()` queries `search_chunks_by_vector()` (PostgreSQL `<=>`) or `get_chunks_for_scope()` (SQLite Python cosine) scoped by `user_id` and `thread_id`.

### D. HITL Approval & Action Logging
1. `approval_gate_node()` inserts a `'pending'` row into `app_approvals` and pauses via `interrupt()`.
2. `POST /approvals/{approval_id}/decision` calls `resolve_approval_request()`, executing an atomic conditional `UPDATE app_approvals SET status = :decision ... WHERE id = :id AND thread_id = :thread_id AND user_id = :user_id AND status = 'pending'`.
3. On approval, `execute_sensitive_action` inserts an audit row into `app_action_logs`.

### E. LangGraph Checkpoint Save & Resume
1. During graph execution or `interrupt()`, `PostgresSaver` / `SqliteSaver` writes serialized channel state and pending writes keyed by `(thread_id, checkpoint_ns, checkpoint_id)`.
2. After a backend restart or subsequent request, `graph.get_state(config)` or `graph.invoke(Command(resume=...), config=config)` loads the latest checkpoint from `checkpoints` / `checkpoint_blobs` and resumes execution from the interrupted node.

---

## 11. Current Database Limitations & Pending Production Steps

1. **Production Neon `public` Schema Cutover Pending**: Migrations `0001` and `0002` and `initialize_postgres_checkpointer()` have only been executed in isolated temporary `test_*` schemas. Running `alembic upgrade head` and `initialize_postgres_checkpointer()` against the target production schema is still required before production launch.
2. **No Historical SQLite Data Migration**: Historical rows in `chatbot_memory.db` (including legacy `NULL`-owned records and SQLite checkpoints) have **not** been migrated to PostgreSQL.
3. **Embedding Dimension Coupling**: `app_document_chunks.embedding_vector` is fixed at `VECTOR(1536)` by default (`settings.EMBEDDING_DIMENSIONS`); switching to an embedding model with a different dimension requires a matching schema migration and re-indexing.
4. **No Automated Backup/Retention Policy in Repo**: Database backup, PITR, and checkpoint pruning policies are managed externally at the Neon project level and are not configured in repository scripts.
