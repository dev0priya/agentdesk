# AgentDesk — LangGraph Workflow & Agent Architecture

This document provides a complete, codebase-verified technical specification of **AgentDesk**'s LangGraph agent workflow, state management, conditional routing, tool execution, RAG and web search integration, Human-in-the-Loop (HITL) approval gates, checkpoint persistence, and SSE streaming.

---

## Table of Contents

1. [LangGraph Architecture Overview](#1-langgraph-architecture-overview)
2. [Graph State Management (`ChatState`)](#2-graph-state-management-chatstate)
3. [Node-by-Node Specification](#3-node-by-node-specification)
4. [Conditional Routing](#4-conditional-routing)
5. [Tool Execution Architecture](#5-tool-execution-architecture)
6. [RAG & Web Search Integration](#6-rag--web-search-integration)
7. [Human-in-the-Loop (HITL) Workflow](#7-human-in-the-loop-hitl-workflow)
8. [Persistence & Checkpointing](#8-persistence--checkpointing)
9. [Streaming Execution (SSE)](#9-streaming-execution-sse)
10. [LLM Integration](#10-llm-integration)
11. [End-to-End Execution Walkthroughs](#11-end-to-end-execution-walkthroughs)
12. [Architecture Limitations](#12-architecture-limitations)

---

## 1. LangGraph Architecture Overview

In AgentDesk, **LangGraph** (`langgraph==1.2.22`) orchestrates multi-step reasoning, dynamic query routing, external tool execution, RAG grounding, and pause-and-resume Human-in-the-Loop (HITL) approvals as a stateful directed graph.

A graph-based `StateGraph` ([app/graph/workflow.py](../app/graph/workflow.py)) is used instead of a linear chain because:
- Different queries require different pre-LLM enrichment paths (`normal`, `web_search`, or `rag`).
- Tool calls emitted by the LLM must pass through a deterministic approval gate (`approval_gate_node`) before `ToolNode` executes, and return to `chatbot` with `ToolMessage` results.
- Protected actions require pausing mid-execution via `interrupt()` and resuming later (even after a backend restart) using persisted checkpoints keyed by `thread_id`.

`build_graph(checkpointer)` registers 6 nodes (`router`, `web_search`, `rag_retrieval`, `chatbot`, `approval_gate`, `tools`), wires `START` and `END` boundaries with fixed and conditional edges, and compiles the graph with the active checkpointer (`PostgresSaver` or `SqliteSaver`).

```mermaid
flowchart TD
    START(["START"]) --> ROUTER["router (router_node)"]
    ROUTER -->|"route_question: normal"| CHATBOT["chatbot"]
    ROUTER -->|"route_question: web_search"| WEB["web_search (web_search_node)"]
    ROUTER -->|"route_question: rag"| RAG["rag_retrieval (rag_retrieval_node)"]
    WEB --> CHATBOT
    RAG --> CHATBOT
    CHATBOT -->|"tools_condition: END"| END_NODE(["END"])
    CHATBOT -->|"tools_condition: tools"| GATE["approval_gate (approval_gate_node)"]
    GATE -->|"route_after_approval: approved"| TOOLS["tools (ToolNode)"]
    GATE -->|"route_after_approval: rejected"| CHATBOT
    TOOLS --> CHATBOT
```

---

## 2. Graph State Management (`ChatState`)

Defined in [app/graph/state.py](../app/graph/state.py) as `class ChatState(TypedDict, total=False)`:

| Field | Type | Reducer / Update Behavior | Purpose |
| :--- | :--- | :--- | :--- |
| `messages` | `Annotated[list[AnyMessage], add_messages]` | `add_messages` (appends/merges by message ID; supports `RemoveMessage`) | Full conversation message history (`HumanMessage`, `AIMessage`, `ToolMessage`) |
| `search_results` | `list[dict[str, Any]]` | Overwrite | Evaluated Tavily search results for the current turn |
| `search_performed` | `bool` | Overwrite | Indicates `web_search_node` ran this turn (prevents duplicate search) |
| `search_error` | `str | None` | Overwrite | Sanitized error message if `web_search_node` failed |
| `rag_results` | `list[dict[str, Any]]` | Overwrite | Retrieved document chunks and similarity scores for the current turn |
| `rag_performed` | `bool` | Overwrite | Indicates `rag_retrieval_node` ran this turn |
| `rag_error` | `str | None` | Overwrite | Sanitized error message if RAG retrieval failed |
| `approval_decision` | `str | None` | Overwrite | `"approved"` or `"rejected"` outcome from `approval_gate_node` |
| `route` | `str` | Overwrite | Selected initial route: `"normal"`, `"web_search"`, or `"rag"` |
| `route_reason` | `str` | Overwrite | Short explanation of the routing decision |

### State Flow Across a Turn
1. **Entry**: API routes invoke `graph.stream({"messages": [HumanMessage(content=message)]}, config=config)` (or `Command(resume=...)` for HITL).
2. **Turn Reset**: `router_node` resets `search_*`, `rag_*`, and `approval_decision` at the start of each turn.
3. **Accumulation**: `chatbot` appends its `AIMessage` (with or without `tool_calls`) via `add_messages`, and `ToolNode` appends `ToolMessage` responses. `chatbot` clears transient `search_*` and `rag_*` fields after generating its response.

---

## 3. Node-by-Node Specification

All node functions are implemented in [app/graph/nodes.py](../app/graph/nodes.py) (with `tool_node` in [app/tools/toolkit.py](../app/tools/toolkit.py)).

| Node Name | Input State | Main Operation | Output State Updates | Next Routing & Error Handling |
| :--- | :--- | :--- | :--- | :--- |
| **`router`** (`router_node`) | `messages`, `config` (`thread_id`, `user_id`) | Checks `get_documents()` for user/thread; applies keyword rules (`rag_keywords`, `search_keywords`); falls back to `classify_question()` via `llm.invoke()` | Resets `search_*`, `rag_*`, `approval_decision`; sets `route` and `route_reason` | `route_question()` -> `chatbot`, `web_search`, or `rag_retrieval`; defaults to `"normal"` on classification failure |
| **`web_search`** (`web_search_node`) | `messages` | Calls `web_search(query, max_results=5)` (Tavily) and `evaluate_search_results()` | Sets `search_results`, `search_performed=True`, `search_error` | Fixed edge -> `chatbot`; catches `WebSearchError` and unexpected exceptions safely into `search_error` |
| **`rag_retrieval`** (`rag_retrieval_node`) | `messages`, `config` (`thread_id`, `user_id`) | Emits `tool_started` custom event; calls `retrieve_documents()`; emits `tool_completed` with `citations` | Sets `rag_results`, `rag_performed=True`, `rag_error` | Fixed edge -> `chatbot`; retrieval/embedding errors recorded in `rag_error` |
| **`chatbot`** (`chatbot`) | `messages`, `search_*`, `rag_*` | Emits `started` custom event; builds `system_prompt` with untrusted delimiters; enforces `MAX_TOOL_ITERATIONS = 6` and duplicate-search prevention; invokes `active_llm` | Appends `AIMessage` to `messages`; resets `search_*`, `rag_*`, `approval_decision`; emits `completed` if no `tool_calls` | `tools_condition` -> `approval_gate` (if `tool_calls`) or `END` |
| **`approval_gate`** (`approval_gate_node`) | `messages`, `config` (`thread_id`, `user_id`) | Checks `is_protected_tool()`; rejects >1 protected call; persists `app_approvals` row; emits `approval_required`; calls `interrupt()`; re-validates DB + `resume_payload` | Sets `approval_decision="approved"` or appends rejection `ToolMessage`s + `approval_decision="rejected"` | `route_after_approval()` -> `tools` (`"approved"`) or `chatbot` (`"rejected"`) |
| **`tools`** (`ToolNode(tools)`) | `messages` (`AIMessage.tool_calls`) | Executes registered LangChain tools (`calculator`, `internet_search`, `execute_sensitive_action`, `delete_uploaded_document`) | Appends `ToolMessage` results to `messages` | Fixed edge -> `chatbot` |

---

## 4. Conditional Routing

Implemented in [app/graph/workflow.py](../app/graph/workflow.py):

1. **Initial Routing (`route_question`)**:
   - Reads `state.get("route", "normal")`.
   - `"web_search"` -> `web_search`
   - `"rag"` -> `rag_retrieval`
   - Otherwise -> `chatbot` (`"normal"`)
2. **Post-Chatbot Tool Routing (`tools_condition`)**:
   - LangGraph's prebuilt `tools_condition` inspects the last `AIMessage`:
     - If `tool_calls` are present -> routes `"tools"` key to `approval_gate`.
     - If no `tool_calls` -> routes to `END`.
3. **Post-Approval Routing (`route_after_approval`)**:
   - If `state.get("approval_decision") == "approved"` -> routes to `tools` (`ToolNode`).
   - Otherwise -> routes back to `chatbot` with rejection `ToolMessage`s so the LLM can inform the user.

---

## 5. Tool Execution Architecture

Tools are registered in [app/tools/toolkit.py](../app/tools/toolkit.py) and bound to the LLM in [app/graph/nodes.py](../app/graph/nodes.py):

| Tool | Category | Source | Behavior & Safety |
| :--- | :--- | :--- | :--- |
| `calculator` | Ordinary | [app/tools/calculator.py](../app/tools/calculator.py) | Safe AST evaluator (`safe_calculate()`) for arithmetic; returns structured JSON errors on invalid syntax, division by zero, or exponent > 100 |
| `internet_search` | Ordinary | [app/tools/web_search.py](../app/tools/web_search.py) | Calls Tavily API (`tavily-python`), evaluates domains via `evaluate_search_results()`, maps auth/rate-limit/timeout errors to `WebSearchError` |
| `execute_sensitive_action` | **Protected (HITL)** | [app/tools/protected_actions.py](../app/tools/protected_actions.py) | Requires human approval; writes audit log via `log_approved_action()` |
| `delete_uploaded_document` | **Protected (HITL)** | [app/tools/protected_actions.py](../app/tools/protected_actions.py) | Requires human approval; deletes user-owned document & chunks via `delete_document_record()` |

### Guards & Tool Binding
- **Ordinary vs. Protected**: Ordinary tools pass through `approval_gate_node` automatically; protected tools (`is_protected_tool()`) trigger `interrupt()`.
- **Duplicate Search Prevention**: If `search_performed` is `True` (because `web_search_node` already ran), `chatbot` binds `llm_without_search` so the LLM cannot redundantly invoke `internet_search`.
- **Tool Iteration Guard (`MAX_TOOL_ITERATIONS = 6`)**: `chatbot` counts `ToolMessage`s since the last `HumanMessage`; once `tool_message_count >= 6`, it switches to unbound `llm` and instructs the model to finalize its answer without more tool calls.

---

## 6. RAG & Web Search Integration

### 6.1 RAG Workflow
1. `router_node` checks `get_documents(thread_id=thread_id, user_id=user_id)` and routes to `rag_retrieval` when document-related keywords or LLM classification match.
2. `rag_retrieval_node` calls `retrieve_documents()` ([app/rag/retriever.py](../app/rag/retriever.py)).
3. `embed_query()` ([app/rag/embeddings.py](../app/rag/embeddings.py)) generates the query vector.
4. On **PostgreSQL**, `search_chunks_by_vector()` validates `1536` dimensions and executes `<=>` cosine similarity against `app_document_chunks.embedding_vector` (`VECTOR(1536)` with HNSW index), scoped by `user_id`, `thread_id`, `d.status = 'ready'`, `RAG_MIN_SIMILARITY`, and `RAG_TOP_K`. On **SQLite**, `get_chunks_for_scope()` unpacks `LargeBinary` BLOB embeddings and ranks them in Python with `cosine_similarity()`.
5. `chatbot` injects retrieved chunks inside `<untrusted_document_excerpts>` delimiters with `UNTRUSTED CONTEXT SECURITY RULE`.

### 6.2 Web Search Workflow
1. `router_node` routes current-information queries to `web_search_node`.
2. `web_search_node` calls `web_search(query=question, max_results=5)` (Tavily) and `evaluate_search_results()` ([app/tools/source_evaluator.py](../app/tools/source_evaluator.py)) to classify domains (`official`, `community`, `social_media`, etc.).
3. `chatbot` injects results inside `<untrusted_web_search_results>` delimiters, binds `llm_without_search` to prevent duplicate searches, and cites actual URLs.

---

## 7. Human-in-the-Loop (HITL) Workflow

1. **Detection**: `approval_gate_node` filters `tool_calls` with `is_protected_tool()` ([app/hitl/policy.py](../app/hitl/policy.py)). Batched multiple protected calls are immediately rejected.
2. **Persistence & Pause**: Arguments are sanitized (`sanitize_arguments_for_display()`), a `pending` row is created in `app_approvals` via `create_approval_request()`, an `approval_required` custom stream event is emitted, and `interrupt(...)` pauses graph execution.
3. **User Decision & Resume**: Frontend submits `POST /approvals/{approval_id}/decision`. FastAPI calls `resolve_approval_request()` (atomic `WHERE status = 'pending' AND user_id = ...`) and resumes the graph via `Command(resume={"approval_id": approval_id, "decision": ..., "reason": ...})`.
4. **DB Re-Validation**: Inside `approval_gate_node`, `get_approval_request()` re-reads `app_approvals` and verifies `user_id`, `thread_id`, `tool_call_id`, `tool_name`, `status == "approved"`, and `resume_payload["approval_id"]` before allowing `ToolNode` execution. On rejection, `ToolMessage` rejections are returned to `chatbot`.

```mermaid
sequenceDiagram
    participant FE as "Frontend"
    participant API as "FastAPI"
    participant GATE as "approval_gate_node"
    participant DB as "app_approvals / Checkpointer"
    participant TOOL as "ToolNode"
    FE->>API: "POST /chat/stream"
    API->>GATE: "chatbot emits protected tool_call"
    GATE->>DB: "create_approval_request(status=pending)"
    GATE-->>API: "interrupt() + custom approval_required"
    API-->>FE: "SSE approval_required"
    FE->>API: "POST /approvals/{id}/decision (approved)"
    API->>DB: "resolve_approval_request(status=approved)"
    API->>GATE: "Command(resume={approval_id, decision})"
    GATE->>DB: "Re-validate app_approvals record"
    GATE->>TOOL: "route_after_approval -> tools"
    TOOL->>DB: "Execute protected action & log_approved_action()"
    TOOL-->>API: "ToolMessage -> chatbot final SSE tokens"
```

---

## 8. Persistence & Checkpointing

Configured in [app/database/session.py](../app/database/session.py) and [api.py](../api.py):

- **PostgreSQL (`PostgresSaver`)**: Used whenever `DATABASE_URL` starts with `postgresql://` or `postgresql+psycopg://`. Backed by `psycopg_pool.ConnectionPool` (`min_size=min(1, DB_POOL_SIZE)`, `max_size=DB_POOL_SIZE`, `timeout=DB_POOL_TIMEOUT`, `max_lifetime=DB_POOL_RECYCLE`, `check=ConnectionPool.check_connection`, `autocommit=True`, `prepare_threshold=0`).
- **Controlled Schema Setup**: `POSTGRES_CHECKPOINT_SETUP` defaults to `False` ([app/core/config.py](../app/core/config.py)). When `True` (or via `initialize_postgres_checkpointer()`), `_ensure_postgres_checkpoint_schema()` checks `to_regclass(current_schema() || '.<table>')` and uses `pg_advisory_lock` / `pg_advisory_unlock` so concurrent workers do not race or reset tables.
- **SQLite Fallback (`SqliteSaver`)**: Used for local SQLite development and `tmp_path` tests.
- **Metadata vs. Checkpoints**: Conversation titles/pins live in `app_conversations`; message/node snapshots live in `checkpoints`, `checkpoint_blobs`, and `checkpoint_writes` keyed by `thread_id`. `delete_conversation()` cleans up both in one transaction.
- **Restart & HITL Persistence**: Verified on isolated Neon schemas in `test_neon_postgres_checkpointer_hitl_restart_and_cleanup` ([tests/test_postgres_checkpointer.py](../tests/test_postgres_checkpointer.py)) where a graph paused at `interrupt()`, closed its pool, opened a new pool/graph, and resumed via `Command(resume=...)`.
- **Production Status**: Production Neon `public` schema checkpoint initialization has **not** yet been executed; only isolated temporary `test_*` schemas have been initialized and tested.

---

## 9. Streaming Execution (SSE)

Implemented in `create_streaming_response()` ([app/api/routes.py](../app/api/routes.py#L122-L290)) and consumed by `streamResponse()` ([frontend/src/app/page.tsx](../frontend/src/app/page.tsx)):

- **Stream Mode**: `graph.stream(stream_input, config=config, stream_mode=["messages", "custom"])`.
- **Event Mapping**:
  - `mode == "custom"`: Emits `{"status": ..., "message": ..., "thread_id": ...}` plus optional `tool`, `approval`, or `citations` (`started`, `completed`, `tool_started`, `tool_completed`, `approval_required`).
  - `mode == "messages"` (`node_name == "chatbot"`): Emits `{"status": "tool_started", "tool": ..., "message": "Running <tool>...", "thread_id": ...}` for tool chunks, and `{"token": <text>, "thread_id": ...}` for AI text tokens.
  - `mode == "messages"` (`node_name == "tools"`): Emits `{"status": "tool_completed", "tool": ..., "message": "<tool> completed.", "thread_id": ...}`.
  - End of stream: Emits `data: [DONE]\n\n`.
  - Exceptions: Emits `{"error": "Streaming response failed. Please try again.", "thread_id": ...}`.
- **Client Cancel**: Frontend uses `AbortController` (`controllerRef.current?.abort()`) to abort in-flight `fetch` streams.

---

## 10. LLM Integration

Configured in [app/services/llm.py](../app/services/llm.py):
- **Client**: `ChatOpenAI(model=settings.OPENROUTER_MODEL, api_key=settings.OPENROUTER_API_KEY, base_url="https://openrouter.ai/api/v1", temperature=settings.TEMPERATURE)`.
- **Bindings**: [app/graph/nodes.py](../app/graph/nodes.py) defines `llm_with_tools = llm.bind_tools(tools)` and `llm_without_search` (for post-search turns), plus unbound `llm` (for `classify_question()` and `MAX_TOOL_ITERATIONS` fallback).
- **System Prompt**: Combines base assistant instructions, HITL policy instructions, `RESPONSE_FORMAT_INSTRUCTIONS` (strict fenced Markdown rules), and conditional search/RAG untrusted context blocks.
- **Error Handling**: `classify_question()` catches exceptions and falls back to `"normal"`; streaming exceptions are caught in `create_streaming_response()` and emitted as sanitized SSE error events.

---

## 11. End-to-End Execution Walkthroughs

### 11.1 Normal Chat / Tool Request
1. Frontend `streamResponse("/chat/stream", ...)` sends `POST /chat/stream` with `message` and `thread_id`.
2. FastAPI verifies `get_current_user`, `verify_csrf_and_origin`, rate limit, and `_require_owned_thread()`.
3. `create_streaming_response()` prepares `{"messages": [HumanMessage(content=message)]}` and `config={"configurable": {"thread_id": thread_id, "user_id": user_id}}`.
4. `router_node` classifies the query (`normal`, `web_search`, or `rag`).
5. Any selected enrichment node (`web_search_node` or `rag_retrieval_node`) runs and passes context to `chatbot`.
6. `chatbot` invokes the LLM; if a non-protected tool (e.g., `calculator`) is called, `tools_condition` -> `approval_gate` (auto-approves) -> `tools` (`ToolNode`) -> `chatbot`.
7. `chatbot` streams final text tokens as SSE `{"token": ...}` events, followed by `data: [DONE]\n\n`.
8. `update_conversation_details()` updates `app_conversations` title/timestamp, and the checkpointer persists the updated `ChatState`.

### 11.2 Protected Action (HITL) Request
1. `chatbot` emits a protected `tool_call` (e.g., `execute_sensitive_action`).
2. `tools_condition` routes to `approval_gate_node`, which creates a `pending` row in `app_approvals`, emits SSE `approval_required`, and pauses at `interrupt()`.
3. User approves in the UI (`POST /approvals/{approval_id}/decision`).
4. FastAPI atomically updates `app_approvals` (`resolve_approval_request()`) and resumes `graph.stream(Command(resume=...), config=config)`.
5. `approval_gate_node` re-validates `app_approvals`, routes to `ToolNode`, `execute_sensitive_action` runs and writes to `app_action_logs`, and `chatbot` streams the final confirmation.

---

## 12. Architecture Limitations

1. **Production Neon `public` Checkpoint Cutover Pending**: `PostgresSaver` setup has been verified in isolated `test_*` schemas only; production `public` schema initialization is pending.
2. **Legacy CLI Runner (`main.py`)**: [main.py](../main.py) and [app/services/chat_service.py](../app/services/chat_service.py) still use `SqliteSaver.from_conn_string(DB_PATH)` directly rather than `get_checkpointer()`.
3. **Prompt Injection Residual Risk**: `<untrusted_web_search_results>` and `<untrusted_document_excerpts>` delimiters reduce risk but do not eliminate prompt injection; deterministic HITL gating remains necessary for protected actions.
4. **External Provider Dependency**: Live OpenRouter, embedding, and Tavily calls depend on external API availability and credentials (mocked in automated tests except `test_integration.py`).
5. **Client-Side Stream Abort**: Aborting `AbortController` in the browser closes the HTTP connection; LangGraph does not implement a separate server-side mid-token cancellation endpoint.
