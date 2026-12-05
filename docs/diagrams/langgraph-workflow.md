# AgentDesk — LangGraph Workflow Diagram

## Purpose
This diagram shows the exact `StateGraph` topology compiled by `build_graph(checkpointer)` in [app/graph/workflow.py](../../app/graph/workflow.py), including initial query routing, `tools_condition`, the Human-in-the-Loop `approval_gate_node`, and the distinction between ordinary tools and protected HITL tools.

## Diagram

```mermaid
flowchart TD
    START(["START"]) --> ROUTER["router (router_node)"]

    ROUTER -->|"route_question: normal"| CHATBOT["chatbot"]
    ROUTER -->|"route_question: web_search"| WEB["web_search (web_search_node)"]
    ROUTER -->|"route_question: rag"| RAG["rag_retrieval (rag_retrieval_node)"]

    WEB --> CHATBOT
    RAG --> CHATBOT

    CHATBOT -->|"tools_condition: no tool_calls"| END_NODE(["END"])
    CHATBOT -->|"tools_condition: tool_calls present"| GATE["approval_gate (approval_gate_node)"]

    subgraph GateLogic["Approval Gate Policy (app/hitl/policy.py)"]
        GATE -->|"Ordinary tool: calculator / internet_search"| APPROVED["approval_decision = approved"]
        GATE -->|"Protected tool: interrupt() + DB re-validation = approved"| APPROVED
        GATE -->|"Protected tool: batched (>1) or rejected"| REJECTED["ToolMessage rejection + approval_decision = rejected"]
    end

    APPROVED -->|"route_after_approval: tools"| TOOLS["tools (ToolNode)"]
    REJECTED -->|"route_after_approval: chatbot"| CHATBOT
    TOOLS --> CHATBOT
```

## Explanation
- **Initial Routing**: `router_node` resets per-turn `search_*`, `rag_*`, and `approval_decision` fields in `ChatState` ([app/graph/state.py](../../app/graph/state.py)), then selects `normal`, `web_search`, or `rag` via keyword rules and `classify_question()`.
- **Ordinary vs. Protected Tools**: `tools_condition` routes any `AIMessage` with `tool_calls` to `approval_gate_node`. Ordinary tools (`calculator`, `internet_search`) pass through immediately to `ToolNode`, whereas protected tools (`execute_sensitive_action`, `delete_uploaded_document`) pause via `interrupt()` until approved and re-validated in `app_approvals`.
- **Loop & Search Guards**: `chatbot` switches to `llm_without_search` when `search_performed=True` and disables tool binding after `MAX_TOOL_ITERATIONS = 6` `ToolMessage`s in a turn.
