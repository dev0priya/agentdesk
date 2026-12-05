# AgentDesk — HITL Approval Flow Diagram

## Purpose
This diagram illustrates the Human-in-the-Loop (HITL) approval and execution lifecycle for protected tools (`execute_sensitive_action`, `delete_uploaded_document`) across [app/graph/nodes.py](../../app/graph/nodes.py), [app/hitl/policy.py](../../app/hitl/policy.py), [app/api/routes.py](../../app/api/routes.py), [app/database/db.py](../../app/database/db.py), and [app/tools/protected_actions.py](../../app/tools/protected_actions.py).

## Diagram

```mermaid
sequenceDiagram
    participant U as "User (Next.js UI)"
    participant API as "FastAPI (/chat/stream, /approvals/{id}/decision)"
    participant CHAT as "chatbot + approval_gate_node"
    participant DB as "app_approvals / app_action_logs"
    participant CKPT as "PostgresSaver / SqliteSaver"
    participant TOOL as "ToolNode (protected_actions.py)"

    U->>API: "POST /chat/stream (sensitive request)"
    API->>CHAT: "chatbot emits protected tool_call"
    CHAT->>CHAT: "is_protected_tool() == True & count == 1"
    CHAT->>DB: "create_approval_request(status=pending, sanitized args)"
    CHAT->>CKPT: "interrupt() saves paused checkpoint state"
    CHAT-->>API: "custom event: status=approval_required + approval payload"
    API-->>U: "SSE data: {status: approval_required, approval}"

    Note over U,DB: "Execution is paused; backend can even restart safely"

    U->>API: "POST /approvals/{approval_id}/decision (approved/rejected + X-CSRF-Token)"
    API->>DB: "resolve_approval_request() [atomic WHERE status=pending AND user_id=...]"
    API->>CKPT: "graph.stream(Command(resume={approval_id, decision, reason}), config)"
    CKPT->>CHAT: "Resume approval_gate_node"
    CHAT->>DB: "get_approval_request() re-validates user_id, thread_id, tool_call_id, status"

    alt "Valid approved decision"
        CHAT->>TOOL: "route_after_approval -> tools"
        TOOL->>DB: "Execute action & log_approved_action()"
        TOOL-->>CHAT: "ToolMessage -> chatbot streams final SSE response"
    else "Rejected or mismatched approval"
        CHAT-->>CHAT: "Return rejection ToolMessage -> chatbot informs user"
    end
```

## Explanation
- **Approval vs. Execution**: `approval_gate_node` never executes tools itself; it persists a `pending` record in `app_approvals` (with secret keys redacted by `sanitize_arguments_for_display()`), pauses via `interrupt()`, and emits `approval_required`.
- **Atomic Resolution & DB Re-Validation**: `resolve_approval_request()` atomically transitions `status` from `pending` to `approved`/`rejected`. On `Command(resume=...)`, `approval_gate_node` re-queries `app_approvals` and verifies `user_id`, `thread_id`, `tool_call_id`, `tool_name`, and `resume_payload["approval_id"]` before routing to `ToolNode`.
- **Batch Guard**: Proposing multiple protected tool calls in one turn is automatically rejected by `approval_gate_node`.
