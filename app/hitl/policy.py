import json
from typing import Any


# Tools that ALWAYS require explicit human approval before execution.
PROTECTED_TOOLS: dict[str, dict[str, str]] = {
    "execute_sensitive_action": {
        "category": "sensitive_operation",
        "description": "Execute a sensitive or irreversible external/system action.",
    },
    "delete_uploaded_document": {
        "category": "delete_record",
        "description": "Permanently delete an uploaded document and its indexed chunks.",
    },
    # Reserved policy entries for future integrations:
    "send_email": {
        "category": "communication",
        "description": "Send an email to an external recipient.",
    },
    "delete_record": {
        "category": "delete_record",
        "description": "Delete a stored record.",
    },
    "update_external_system": {
        "category": "external_mutation",
        "description": "Modify state in an external system.",
    },
    "make_purchase": {
        "category": "financial",
        "description": "Authorize a financial transaction or purchase.",
    },
}

SENSITIVE_ARG_KEYS = {
    "api_key",
    "token",
    "secret",
    "password",
    "authorization",
    "credential",
}


def is_protected_tool(tool_name: str) -> bool:
    """Return True if the given tool requires human approval."""
    return tool_name in PROTECTED_TOOLS


def sanitize_arguments_for_display(args: dict[str, Any]) -> dict[str, Any]:
    """Redact any sensitive keys before storing/displaying arguments."""
    if not isinstance(args, dict):
        return {}

    sanitized: dict[str, Any] = {}
    for key, value in args.items():
        if any(secret in str(key).lower() for secret in SENSITIVE_ARG_KEYS):
            sanitized[str(key)] = "[REDACTED]"
        else:
            sanitized[str(key)] = value
    return sanitized


def summarize_protected_action(tool_name: str, args: dict[str, Any]) -> str:
    """Create a human-readable summary of a proposed protected action."""
    safe_args = sanitize_arguments_for_display(args)

    if tool_name == "delete_uploaded_document":
        doc_id = safe_args.get("document_id", "unknown")
        return f"Delete uploaded document '{doc_id}' and all its indexed chunks."

    if tool_name == "execute_sensitive_action":
        action_type = safe_args.get("action_type", "sensitive_action")
        target = safe_args.get("target", "unspecified target")
        summary = safe_args.get("summary", "")
        base = f"Execute '{action_type}' targeting '{target}'"
        return f"{base}: {summary}" if summary else f"{base}."

    policy_desc = PROTECTED_TOOLS.get(tool_name, {}).get(
        "description",
        "Execute protected action.",
    )
    return f"{policy_desc} Args: {json.dumps(safe_args, ensure_ascii=False)}"
