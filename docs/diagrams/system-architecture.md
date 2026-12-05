# AgentDesk — System Architecture Diagram

## Purpose
This diagram illustrates the high-level system architecture of **AgentDesk**, showing how the Next.js frontend, FastAPI backend, authentication/security layer, LangGraph agent workflow, external AI/search services, and dual-backend persistence (Neon PostgreSQL + `pgvector` and SQLite fallback) interact. Application domain persistence and LangGraph checkpoint persistence are explicitly separated.

## Diagram

```mermaid
flowchart TB
    subgraph Client["Client Tier"]
        FE["Next.js 16 Frontend (frontend/src/app/, lib/auth.ts)"]
    end

    subgraph Backend["FastAPI Backend (api.py)"]
        AUTH["Auth & Security (app/auth/, app/core/security.py, rate_limit.py)"]
        ROUTES["API & SSE Routes (app/api/routes.py)"]
        CLI["Legacy CLI Chat Service (main.py, app/services/chat_service.py)"]
        RAGP["RAG Processor (app/rag/processor.py)"]
        RAGR["RAG Retriever (app/rag/retriever.py)"]
        EMB["Embeddings Client (app/rag/embeddings.py)"]
        LG["LangGraph Workflow (app/graph/workflow.py, nodes.py)"]
        TOOLS["Tools: Calculator & Web Search (app/tools/)"]
        LLM["OpenRouter LLM Client (app/services/llm.py)"]
    end

    subgraph External["External Services"]
        OR["OpenRouter API (ChatOpenAI)"]
        EMB_API["OpenAI-Compatible Embeddings API"]
        TAV["Tavily Web Search API"]
        LS["LangSmith Observability (langsmith SDK)"]
    end

    subgraph Data["Data & Persistence Tier"]
        DB_CRUD["SQLAlchemy 2.x CRUD & Pool (app/database/db.py, session.py)"]
        PG_APP["Neon PostgreSQL: 8 App Tables + pgvector VECTOR(1536)"]
        PG_CKPT["Neon PostgreSQL: PostgresSaver Checkpoints (ConnectionPool)"]
        SQ_APP["SQLite Fallback: App Tables + BLOB Embeddings (chatbot_memory.db)"]
        SQ_CKPT["SQLite Fallback: SqliteSaver Checkpoints"]
    end

    FE -->|"HTTPS/HTTP + Cookies + X-CSRF-Token + SSE"| AUTH
    AUTH --> ROUTES
    ROUTES -->|"stream_input + config(thread_id, user_id)"| LG
    CLI -.->|"Legacy CLI path"| LG
    ROUTES --> RAGP
    RAGP --> EMB
    LG --> RAGR
    RAGR --> EMB
    LG --> LLM
    LG --> TOOLS
    LLM --> OR
    EMB --> EMB_API
    TOOLS --> TAV
    LG -.->|"Env-configured tracing"| LS

    AUTH --> DB_CRUD
    ROUTES --> DB_CRUD
    RAGP --> DB_CRUD
    RAGR --> DB_CRUD
    TOOLS --> DB_CRUD

    DB_CRUD --> PG_APP
    LG -->|"PostgreSQL mode"| PG_CKPT
    DB_CRUD -.->|"SQLite mode"| SQ_APP
    LG -.->|"SQLite mode"| SQ_CKPT
```

## Explanation
- **Request Handling**: [api.py](../../api.py) mounts `/auth/*` ([app/auth/routes.py](../../app/auth/routes.py)) and root API/SSE routes ([app/api/routes.py](../../app/api/routes.py)), protected by Argon2id/JWT session cookies, `verify_csrf_and_origin()`, and `SlidingWindowRateLimiter`.
- **Agent & RAG Execution**: LangGraph orchestrates routing, tool calls, HITL approvals, and RAG context injection using OpenRouter (`ChatOpenAI`), OpenAI-compatible embeddings, and Tavily search.
- **Persistence Separation**: SQLAlchemy 2.x ([app/database/db.py](../../app/database/db.py)) manages the 8 application tables (including `pgvector` `VECTOR(1536)` on PostgreSQL or `LargeBinary` BLOBs on SQLite), while `PostgresSaver` / `SqliteSaver` ([app/database/session.py](../../app/database/session.py)) manages LangGraph checkpoint tables independently.
