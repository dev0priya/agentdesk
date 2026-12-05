# AgentDesk — RAG Pipeline Diagram

## Purpose
This diagram shows the complete document ingestion, deduplication, chunking, embedding, vector storage, and similarity retrieval pipeline implemented in [app/rag/processor.py](../../app/rag/processor.py), [app/rag/embeddings.py](../../app/rag/embeddings.py), [app/rag/retriever.py](../../app/rag/retriever.py), [app/database/db.py](../../app/database/db.py), and [app/graph/nodes.py](../../app/graph/nodes.py).

## Diagram

```mermaid
flowchart TB
    subgraph Ingestion["1. Document Upload & Indexing (POST /documents/upload)"]
        FE_UP["Frontend handleFileUpload()"] --> API_UP["FastAPI upload_document(): Auth + CSRF + Rate Limit (10/60s) + <= 10 MiB"]
        API_UP --> VAL["validate_file_type() (.pdf, .txt, .md, .markdown) + sanitize_filename()"]
        VAL --> EXT["extract_segments() (pypdf <= 100 pages, non-encrypted / UTF-8)"]
        EXT --> DEDUP["claim_document_for_ingestion() (SHA-256 hash + partial unique index)"]
        DEDUP -->|"Already ready"| RETDUP["Return deduplicated: true"]
        DEDUP -->|"Claimed (status=processing)"| CHUNK["chunk_segments(): RecursiveCharacterTextSplitter (size=800, overlap=150)"]
        CHUNK --> EMB_T["embed_texts() (openai/text-embedding-3-small, 1536 dims)"]
        EMB_T -->|"PostgreSQL"| PG_INS["insert_document_chunks(): validate 1536 dims -> VECTOR(1536)"]
        EMB_T -->|"SQLite fallback"| SQ_INS["insert_document_chunks(): pack float32 -> LargeBinary BLOB"]
        PG_INS --> READY["update_document_status(status=ready)"]
        SQ_INS --> READY
    end

    subgraph Retrieval["2. Query Retrieval & Grounded Generation"]
        Q["User Query -> router_node (route=rag)"] --> RAG_N["rag_retrieval_node -> retrieve_documents()"]
        RAG_N --> EMB_Q["embed_query() -> 1536-dim query vector"]
        EMB_Q -->|"PostgreSQL"| PG_VEC["search_chunks_by_vector(): <=> cosine + HNSW (top_k=4, min_sim=0.2)"]
        EMB_Q -->|"SQLite fallback"| SQ_VEC["get_chunks_for_scope() + Python cosine_similarity()"]
        PG_VEC --> DELIM["chatbot injects <untrusted_document_excerpts> (user_id + thread_id scoped)"]
        SQ_VEC --> DELIM
        DELIM --> ANS["OpenRouter LLM generates cited response"]
    end
```

## Explanation
- **Configured Parameters** ([app/core/config.py](../../app/core/config.py)): `MAX_UPLOAD_BYTES = 10485760` (`10 MiB`), `MAX_PDF_PAGES = 100`, `RAG_CHUNK_SIZE = 800`, `RAG_CHUNK_OVERLAP = 150`, `EMBEDDING_DIMENSIONS = 1536`, `RAG_TOP_K = 4`, `RAG_MIN_SIMILARITY = 0.2`.
- **Deduplication**: `claim_document_for_ingestion()` combines `_DOC_DEDUP_LOCK` with PostgreSQL partial unique index `uq_app_documents_active_scope_hash` (catching `IntegrityError`) so concurrent workers do not duplicate active (`processing`/`ready`) documents while `failed` uploads remain retryable.
- **Tenant Isolation**: Every retrieval query filters strictly by `user_id` and `thread_id` (or user-global `thread_id IS NULL` owned by the same `user_id`).
