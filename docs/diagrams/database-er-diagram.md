# AgentDesk — Database Entity-Relationship Diagram

## Purpose
This diagram documents all **8** SQLAlchemy ORM tables defined in [app/database/models.py](../../app/database/models.py) and migrated by [0001_phase3_saas_schema.py](../../alembic/versions/0001_phase3_saas_schema.py) and [0002_pgvector_and_doc_dedup.py](../../alembic/versions/0002_pgvector_and_doc_dedup.py). Only database-enforced foreign-key relationships are drawn.

## Diagram

```mermaid
erDiagram
    users ||--o{ user_sessions : "has (FK user_id CASCADE)"
    users ||--o{ password_reset_tokens : "has (FK user_id CASCADE)"
    users ||--o{ app_conversations : "owns (FK user_id CASCADE)"
    users ||--o{ app_documents : "owns (FK user_id CASCADE)"
    users ||--o{ app_document_chunks : "owns (FK user_id CASCADE)"
    users ||--o{ app_approvals : "owns (FK user_id CASCADE)"
    users ||--o{ app_action_logs : "owns (FK user_id CASCADE)"
    app_documents ||--o{ app_document_chunks : "contains (FK document_id CASCADE)"
    app_approvals ||--o{ app_action_logs : "logged by (FK approval_id SET NULL)"

    users {
        string id PK
        string email UK
        text password_hash
        string full_name
        boolean is_active
        boolean is_verified
        datetime created_at
        datetime updated_at
    }

    user_sessions {
        string id PK
        string user_id FK
        string refresh_token_hash UK
        datetime expires_at
        datetime revoked_at
        string user_agent
        string ip_address
        datetime created_at
    }

    password_reset_tokens {
        string id PK
        string user_id FK
        string token_hash UK
        datetime expires_at
        datetime used_at
        datetime created_at
    }

    app_conversations {
        string id PK
        string user_id FK
        string title
        string created_at
        string updated_at
        boolean is_pinned
    }

    app_documents {
        string id PK
        string user_id FK
        string thread_id
        string filename
        string file_type
        integer file_size
        string content_hash
        integer chunk_count
        string status
        text error_message
        string created_at
    }

    app_document_chunks {
        string id PK
        string document_id FK
        string user_id FK
        string thread_id
        string filename
        integer chunk_index
        integer page_number
        text content
        bytes embedding
        vector embedding_vector
    }

    app_approvals {
        string id PK
        string user_id FK
        string thread_id
        string tool_call_id
        string tool_name
        text arguments_json
        text summary
        string status
        text decision_reason
        string created_at
        string resolved_at
    }

    app_action_logs {
        string id PK
        string user_id FK
        string thread_id
        string approval_id FK
        string action_type
        string target
        text summary
        string created_at
    }
```

## Explanation
- **Enforced Foreign Keys**: `user_id` on `user_sessions`, `password_reset_tokens`, and the 5 `app_*` tables references `users.id` (`ON DELETE CASCADE`); `app_document_chunks.document_id` references `app_documents.id` (`ON DELETE CASCADE`); `app_action_logs.approval_id` references `app_approvals.id` (`ON DELETE SET NULL`).
- **Logical `thread_id` Scoping (No FK)**: `thread_id` on `app_documents`, `app_document_chunks`, `app_approvals`, and `app_action_logs` is enforced by application queries in [app/database/db.py](../../app/database/db.py) rather than a database foreign key, allowing user-global documents (`thread_id IS NULL`) and legacy `'global'` scope rows.
- **`pgvector` Storage (PostgreSQL-only)**: Migration `0002` adds `embedding_vector VECTOR(1536)` + HNSW index `idx_chunks_embedding_vector_hnsw` on `app_document_chunks`, and partial unique index `uq_app_documents_active_scope_hash` on `app_documents`. SQLite continues using `embedding` (`LargeBinary`).
- **LangGraph Checkpoints**: `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, and `checkpoint_migrations` are managed separately by `PostgresSaver` / `SqliteSaver` and are not ORM models.
