import json
import sqlite3
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.sqlite import SqliteSaver

from app.api.routes import router
from app.auth.routes import router as auth_router
from app.core.config import settings
from app.core.rate_limit import api_rate_limiter, auth_rate_limiter
from app.database.db import (
    create_approval_request,
    create_conversation,
    initialize_database,
)
from app.graph import nodes
from app.graph.workflow import build_graph
from app.rag.processor import process_and_store_document


def _deterministic_embed(texts: list[str]) -> list[list[float]]:
    vectors = []
    for text in texts:
        lower = text.lower()
        v0 = 1.0 if ("secret" in lower or "alpha" in lower or "beta" in lower) else 0.1
        v1 = 1.0 if ("project" in lower or "document" in lower) else 0.2
        vectors.append([v0, v1, 0.3, 0.4])
    return vectors


def _deterministic_embed_query(query: str) -> list[float]:
    return _deterministic_embed([query])[0]


class FakeLLM:
    def __init__(self, handler):
        self.handler = handler

    def invoke(self, messages, **kwargs):
        return self.handler(messages)


@pytest.fixture
def multi_tenant_env(tmp_path, monkeypatch):
    db_file = tmp_path / "mt_test.db"
    db_path = str(db_file)
    monkeypatch.setattr("app.database.db.DB_PATH", db_path)
    monkeypatch.setattr(settings, "APP_ENV", "test")
    monkeypatch.setattr(settings, "JWT_SECRET", "test-jwt-secret-key-at-least-32-chars-long")
    auth_rate_limiter.reset()
    api_rate_limiter.reset()
    initialize_database()

    monkeypatch.setattr("app.rag.processor.embed_texts", _deterministic_embed)
    monkeypatch.setattr("app.rag.retriever.embed_query", _deterministic_embed_query)

    def router_handler(messages):
        return AIMessage(content='{"route": "normal", "reason": "test"}')

    def chat_handler(messages):
        sys_prompt = messages[0].content
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        if "UPLOADED DOCUMENT EXCERPTS (RAG):" in sys_prompt:
            return AIMessage(content=f"RAG_CONTEXT:{sys_prompt}")
        if not tool_msgs:
            last_human = next(
                (m.content for m in reversed(messages) if isinstance(m, HumanMessage)),
                "",
            )
            if "sensitive" in str(last_human).lower():
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": f"tc_{uuid.uuid4().hex[:8]}",
                            "name": "execute_sensitive_action",
                            "args": {
                                "action_type": "export_report",
                                "target": "internal",
                                "summary": "Tenant isolated sensitive action",
                            },
                        }
                    ],
                )
            return AIMessage(content=f"Echo: {last_human}")
        return AIMessage(content="Sensitive action completed.")

    monkeypatch.setattr(nodes, "llm", FakeLLM(router_handler))
    monkeypatch.setattr(nodes, "llm_with_tools", FakeLLM(chat_handler))

    with SqliteSaver.from_conn_string(db_path) as checkpointer:
        graph = build_graph(checkpointer=checkpointer)
        app = FastAPI()
        app.include_router(auth_router)
        app.include_router(router)
        app.state.graph = graph

        client_a = TestClient(app)
        client_b = TestClient(app)
        anon_client = TestClient(app)

        for c, email in (
            (client_a, "usera@example.com"),
            (client_b, "userb@example.com"),
        ):
            assert c.post("/auth/signup", json={"email": email, "password": "Password123"}).status_code == 201
            assert c.post("/auth/login", json={"email": email, "password": "Password123"}).status_code == 200
            c.headers.update(
                {"X-CSRF-Token": c.cookies.get(settings.CSRF_COOKIE_NAME) or ""}
            )

        yield app, client_a, client_b, anon_client, db_path


# =====================================================
# UNAUTHENTICATED ACCESS REJECTION
# =====================================================


def test_unauthenticated_requests_rejected(multi_tenant_env):
    _, _, _, anon, _ = multi_tenant_env
    assert anon.get("/conversations").status_code == 401
    assert anon.post("/conversations").status_code in (401, 403)
    assert anon.post("/chat", json={"message": "hi"}).status_code in (401, 403)
    assert anon.post("/chat/stream", json={"message": "hi"}).status_code in (401, 403)
    assert anon.get("/documents").status_code == 401
    assert anon.get("/action-logs").status_code == 401


# =====================================================
# CONVERSATION & LANGGRAPH THREAD ISOLATION
# =====================================================


def test_conversation_and_thread_isolation(multi_tenant_env):
    _, client_a, client_b, _, _ = multi_tenant_env

    # User B creates a conversation and chats in it
    b_thread = client_b.post("/conversations").json()["thread_id"]
    b_chat = client_b.post("/chat", json={"message": "User B private secret", "thread_id": b_thread})
    assert b_chat.status_code == 200

    # User A cannot see User B's conversation in list or search
    a_list = client_a.get("/conversations").json()["conversations"]
    assert all(row[0] != b_thread for row in a_list)
    a_search = client_a.get("/conversations/search", params={"q": "private secret"}).json()["conversations"]
    assert a_search == []

    # User A cannot read, rename, pin, delete, chat, stream, edit, or regenerate User B's thread
    assert client_a.get(f"/conversations/{b_thread}").status_code == 404
    assert client_a.patch(f"/conversations/{b_thread}", json={"title": "Hacked"}).status_code == 404
    assert client_a.patch(f"/conversations/{b_thread}/pin", json={"is_pinned": True}).status_code == 404
    assert client_a.delete(f"/conversations/{b_thread}").status_code == 404
    assert client_a.post("/chat", json={"message": "Steal", "thread_id": b_thread}).status_code == 404
    assert client_a.post("/chat/stream", json={"message": "Steal", "thread_id": b_thread}).status_code == 404
    assert (
        client_a.post(
            "/chat/edit/stream",
            json={"thread_id": b_thread, "message_index": 0, "message": "Tamper"},
        ).status_code
        == 404
    )
    assert client_a.post("/chat/regenerate/stream", json={"thread_id": b_thread}).status_code == 404

    # User A cannot supply an arbitrary unowned UUID as thread_id
    random_tid = str(uuid.uuid4())
    assert client_a.post("/chat", json={"message": "Hello", "thread_id": random_tid}).status_code == 404

    # User B still owns and can edit/regenerate/read their thread
    b_hist = client_b.get(f"/conversations/{b_thread}")
    assert b_hist.status_code == 200
    assert len(b_hist.json()["messages"]) == 2


# =====================================================
# RAG DOCUMENT & EMBEDDING ISOLATION
# =====================================================


def test_rag_document_and_retrieval_isolation(multi_tenant_env):
    _, client_a, client_b, _, _ = multi_tenant_env

    b_thread = client_b.post("/conversations").json()["thread_id"]
    a_thread = client_a.post("/conversations").json()["thread_id"]

    # User B uploads a confidential document
    upload_b = client_b.post(
        "/documents/upload",
        data={"thread_id": b_thread},
        files={"file": ("b_secret.txt", b"Project Beta secret launch code is 998877", "text/plain")},
    )
    assert upload_b.status_code == 200
    b_doc_id = upload_b.json()["id"]

    # User A cannot list, inspect, or delete User B's document
    assert client_a.get("/documents").json()["documents"] == []
    assert client_a.get(f"/documents/{b_doc_id}").status_code == 404
    assert client_a.delete(f"/documents/{b_doc_id}").status_code == 404

    # User A asks a RAG-keyword question -> must NEVER receive User B's chunks or citations
    a_stream = client_a.post(
        "/chat/stream",
        json={"message": "What is in the uploaded document about Project Beta secret?", "thread_id": a_thread},
    )
    assert a_stream.status_code == 200
    assert "998877" not in a_stream.text
    assert "b_secret.txt" not in a_stream.text

    # User B's query DOES retrieve User B's document and citations
    b_stream = client_b.post(
        "/chat/stream",
        json={"message": "What is in the uploaded document about Project Beta secret?", "thread_id": b_thread},
    )
    assert b_stream.status_code == 200
    assert "b_secret.txt" in b_stream.text
    assert "998877" in b_stream.text

    # User B can delete own document
    assert client_b.delete(f"/documents/{b_doc_id}", params={"thread_id": b_thread}).status_code == 200


# =====================================================
# HITL APPROVAL & ACTION LOG ISOLATION
# =====================================================


def test_hitl_approval_and_action_log_isolation(multi_tenant_env):
    _, client_a, client_b, _, _ = multi_tenant_env

    b_thread = client_b.post("/conversations").json()["thread_id"]
    a_thread = client_a.post("/conversations").json()["thread_id"]

    # User B triggers a protected sensitive action -> pauses
    stream_b = client_b.post(
        "/chat/stream",
        json={"message": "Run sensitive action", "thread_id": b_thread},
    )
    assert stream_b.status_code == 200
    assert '"status": "approval_required"' in stream_b.text

    b_pending = client_b.get(f"/conversations/{b_thread}/pending-approval").json()["pending_approval"]
    assert b_pending is not None
    b_approval_id = b_pending["id"]

    # User A cannot inspect User B's pending approval or approve/reject it
    assert client_a.get(f"/conversations/{b_thread}/pending-approval").status_code == 404
    assert (
        client_a.post(
            f"/approvals/{b_approval_id}/decision",
            json={"thread_id": b_thread, "decision": "approved"},
        ).status_code
        == 404
    )
    assert (
        client_a.post(
            f"/approvals/{b_approval_id}/decision",
            json={"thread_id": a_thread, "decision": "approved"},
        ).status_code
        == 404
    )

    # User B approves own action -> executes and logs under User B only
    approve_b = client_b.post(
        f"/approvals/{b_approval_id}/decision",
        json={"thread_id": b_thread, "decision": "approved"},
    )
    assert approve_b.status_code == 200
    assert "Sensitive action completed." in approve_b.text

    b_logs = client_b.get("/action-logs").json()["action_logs"]
    a_logs = client_a.get("/action-logs").json()["action_logs"]
    assert len(b_logs) == 1
    assert a_logs == []


# =====================================================
# LEGACY NULL-OWNED DATA ISOLATION
# =====================================================


def test_legacy_null_owned_records_inaccessible_and_preserved(multi_tenant_env):
    _, client_a, client_b, _, db_path = multi_tenant_env

    # Create legacy NULL-owned records directly in DB
    legacy_tid = create_conversation(title="Legacy Null Chat", user_id=None)
    legacy_doc = process_and_store_document(
        "legacy.txt",
        b"Legacy alpha secret content",
        thread_id=legacy_tid,
        user_id=None,
    )
    legacy_approval = create_approval_request(
        thread_id=legacy_tid,
        tool_call_id="legacy_tc_1",
        tool_name="execute_sensitive_action",
        arguments_json="{}",
        summary="Legacy approval",
        user_id=None,
    )

    # Neither User A nor User B can see, access, or delete legacy records
    for client in (client_a, client_b):
        assert all(row[0] != legacy_tid for row in client.get("/conversations").json()["conversations"])
        assert client.get(f"/conversations/{legacy_tid}").status_code == 404
        assert client.delete(f"/conversations/{legacy_tid}").status_code == 404
        assert all(d["id"] != legacy_doc["id"] for d in client.get("/documents").json()["documents"])
        assert client.get(f"/documents/{legacy_doc['id']}").status_code == 404
        assert client.delete(f"/documents/{legacy_doc['id']}").status_code == 404
        assert client.get(f"/conversations/{legacy_tid}/pending-approval").status_code == 404
        assert (
            client.post(
                f"/approvals/{legacy_approval['id']}/decision",
                json={"thread_id": legacy_tid, "decision": "approved"},
            ).status_code
            == 404
        )

    # Legacy records remain intact in SQLite
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT title FROM app_conversations WHERE id = ?", (legacy_tid,)).fetchone() == ("Legacy Null Chat",)
        assert conn.execute("SELECT filename FROM app_documents WHERE id = ?", (legacy_doc["id"],)).fetchone() == ("legacy.txt",)
        assert conn.execute("SELECT status FROM app_approvals WHERE id = ?", (legacy_approval["id"],)).fetchone() == ("pending",)
