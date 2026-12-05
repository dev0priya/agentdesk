import json

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.database.db import delete_document_record, log_approved_action


@tool
def execute_sensitive_action(
    action_type: str,
    target: str,
    summary: str,
    config: RunnableConfig,
) -> str:
    """Execute a sensitive action (e.g. send_email, update_record, make_purchase, export_data)
    after explicit human approval. Records the approved action safely in the audit log.
    """
    configurable = (config.get("configurable") or {}) if config else {}
    thread_id = configurable.get("thread_id") or "default"
    user_id = configurable.get("user_id")

    log_id = log_approved_action(
        thread_id=thread_id,
        action_type=action_type,
        target=target,
        summary=summary,
        user_id=user_id,
    )

    return json.dumps(
        {
            "status": "executed",
            "log_id": log_id,
            "action_type": action_type,
            "target": target,
            "summary": summary,
            "message": f"Approved action '{action_type}' for '{target}' has been executed and logged.",
        },
        ensure_ascii=False,
    )


@tool
def delete_uploaded_document(
    document_id: str,
    config: RunnableConfig,
) -> str:
    """Permanently delete an uploaded document and its vector chunks by document_id.
    Requires explicit human approval before execution.
    """
    configurable = (config.get("configurable") or {}) if config else {}
    thread_id = configurable.get("thread_id") or None
    user_id = configurable.get("user_id")

    deleted = delete_document_record(
        document_id=document_id,
        thread_id=thread_id,
        user_id=user_id,
    )
    if not deleted:
        return json.dumps(
            {
                "status": "not_found",
                "document_id": document_id,
                "message": "Document not found or does not belong to this conversation.",
            },
            ensure_ascii=False,
        )

    return json.dumps(
        {
            "status": "deleted",
            "document_id": document_id,
            "message": f"Document '{document_id}' and its chunks were permanently deleted.",
        },
        ensure_ascii=False,
    )
