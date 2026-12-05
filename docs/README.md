# AgentDesk Documentation Hub

Welcome to the technical documentation for **AgentDesk**, a full-stack multi-user Agentic AI Chatbot built with **FastAPI**, **LangGraph**, **SQLAlchemy 2.x**, **PostgreSQL (`pgvector`)**, and **Next.js 16**.

---

## Recommended Reading Order

1. **Evaluators / Professors**: Start with the [Root README](../README.md) -> [Project Structure](project-structure.md) -> [System Architecture Diagram](diagrams/system-architecture.md) -> [LangGraph Architecture](langgraph-architecture.md).
2. **Backend & Database Engineers**: Read [Database Architecture](database-architecture.md) -> [Database ER Diagram](diagrams/database-er-diagram.md) -> [Security Architecture](security-architecture.md) -> [API Reference](api-reference.md).
3. **Frontend & Full-Stack Integrators**: Read [Frontend-Backend Communication](diagrams/frontend-backend-communication.md) -> [Authentication Flow](diagrams/authentication-flow.md) -> [API Reference](api-reference.md).
4. **QA & Operations Reviewers**: Read [Testing & Quality Assurance](testing-and-quality.md) -> [Deployment & Environment Configuration](deployment-and-configuration.md).

---

## Core Technical Documentation

| Document | Description |
| :--- | :--- |
| [Root README](../README.md) | High-level project overview, verified technology stack, local quick-start, and current project status. |
| [Project Structure](project-structure.md) | Clean directory tree, per-file responsibilities, module relationships, execution flows, and codebase conventions. |
| [Database Architecture](database-architecture.md) | Complete specification of the 8 ORM tables, `pgvector` `VECTOR(1536)` + HNSW search, `PostgresSaver` checkpointing, SQLite fallback, and Alembic migrations (`0001`, `0002`). |
| [API Reference](api-reference.md) | Detailed documentation for all 29 registered FastAPI endpoints, Pydantic schemas, SSE streaming events, and error responses. |
| [Security Architecture](security-architecture.md) | Argon2id hashing, JWT/rotating refresh sessions, CSRF/Origin checks, multi-tenant isolation, rate limiting, upload limits, HITL controls, and prompt-injection mitigations. |
| [LangGraph Architecture](langgraph-architecture.md) | `ChatState`, 6 graph nodes, conditional routing, ordinary vs. protected tools, RAG/web search integration, `interrupt()` / `Command(resume=...)`, and streaming. |
| [Testing & Quality Assurance](testing-and-quality.md) | Breakdown of all 15 backend test modules (100 tests), isolated Neon schema testing, external service mocking, and frontend `tsc`/`lint`/`build` checks. |
| [Deployment & Environment Configuration](deployment-and-configuration.md) | System requirements, complete environment variable reference, Windows PowerShell local setup, dev-vs-production rules, and readiness checklist. |

---

## Architecture Diagrams (`docs/diagrams/`)

| Diagram | Type | What It Visualizes |
| :--- | :--- | :--- |
| [System Architecture](diagrams/system-architecture.md) | `flowchart TB` | End-to-end Next.js, FastAPI, LangGraph, external AI/search APIs, and dual-backend persistence tiers. |
| [LangGraph Workflow](diagrams/langgraph-workflow.md) | `flowchart TD` | `StateGraph` nodes, `router_node`, `tools_condition`, `approval_gate_node`, `ToolNode`, and return edges. |
| [Database ER Diagram](diagrams/database-er-diagram.md) | `erDiagram` | All 8 ORM tables and verified database-enforced foreign-key relationships. |
| [Authentication Flow](diagrams/authentication-flow.md) | `sequenceDiagram` | Signup, login, Argon2id verification, cookie issuance, CSRF checks, single-flight `401` refresh rotation, and logout. |
| [RAG Pipeline](diagrams/rag-pipeline.md) | `flowchart TB` | Document validation, PDF/TXT/MD extraction, deduplication, chunking (`800`/`150`), `1536`-dim embeddings, and `pgvector`/SQLite retrieval. |
| [HITL Approval Flow](diagrams/hitl-approval-flow.md) | `sequenceDiagram` | Protected tool detection, `interrupt()`, `app_approvals` persistence, `Command(resume=...)`, DB re-validation, and audit logging. |
| [Frontend-Backend Communication](diagrams/frontend-backend-communication.md) | `sequenceDiagram` | `apiFetch()`, cookies, `X-CSRF-Token`, conversation/upload requests, SSE streaming events, and `AbortController` cancellation. |
