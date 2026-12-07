import json
import sqlite3
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from app.api.routes import router
from app.auth.routes import router as auth_router
from app.core.config import settings
from app.core.rate_limit import api_rate_limiter, auth_rate_limiter
from app.database.db import (
    create_conversation,
    delete_document_record,
    get_chunks_for_scope,
    get_documents,
    initialize_database,
)
from app.graph import nodes
from app.graph.workflow import build_graph
from app.rag.embeddings import EmbeddingError
from app.rag.processor import (
    DocumentValidationError,
    chunk_segments,
    process_and_store_document,
    sanitize_filename,
)
from app.rag.retriever import retrieve_documents


def _make_minimal_pdf(text: str) -> bytes:
    """Build a valid single-page PDF containing the given ASCII text."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n"
        ),
        (
            f"4 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin-1")
            + stream
            + b"\nendstream\nendobj\n"
        ),
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    header = b"%PDF-1.4\n"
    offsets = []
    body = bytearray(header)
    for obj in objects:
        offsets.append(len(body))
        body.extend(obj)
    xref_pos = len(body)
    body.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets:
        body.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    body.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "latin-1"
        )
    )
    return bytes(body)


def _deterministic_embed(texts: list[str]) -> list[list[float]]:
    """Deterministic unit-like vectors for unit tests (never used in production)."""
    vectors = []
    for text in texts:
        lower = text.lower()
        v0 = 1.0 if ("revenue" in lower or "budget" in lower or "pdf" in lower) else 0.1
        v1 = 1.0 if ("python" in lower or "langgraph" in lower) else 0.1
        v2 = 1.0 if ("policy" in lower or "approval" in lower) else 0.1
        vectors.append([v0, v1, v2, 0.2])
    return vectors


def _deterministic_embed_query(query: str) -> list[float]:
    return _deterministic_embed([query])[0]


def _setup_temp_db(tmp_path, monkeypatch):
    db_path = str(tmp_path / "test_phase2.db")
    monkeypatch.setattr("app.database.db.DB_PATH", db_path)
    initialize_database()
    return db_path


class FakeLLM:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def invoke(self, messages, **kwargs):
        self.calls.append(messages)
        return self.handler(messages, len(self.calls))


# =====================================================
# RAG UNIT TESTS
# =====================================================


def test_rag_pdf_txt_md_extraction_and_dedup(tmp_path, monkeypatch):
    _setup_temp_db(tmp_path, monkeypatch)
    monkeypatch.setattr("app.rag.processor.embed_texts", _deterministic_embed)

    pdf_bytes = _make_minimal_pdf("Annual budget revenue is 5000")
    pdf_doc = process_and_store_document("report.pdf", pdf_bytes, thread_id="t1")
    assert pdf_doc["file_type"] == "pdf"
    assert pdf_doc["status"] == "ready"
    assert pdf_doc["chunk_count"] >= 1
    assert pdf_doc["deduplicated"] is False

    # Re-uploading identical bytes should deduplicate without adding chunks
    dup_doc = process_and_store_document("report.pdf", pdf_bytes, thread_id="t1")
    assert dup_doc["deduplicated"] is True
    assert dup_doc["id"] == pdf_doc["id"]

    txt_doc = process_and_store_document(
        "notes.txt", b"LangGraph supports stateful workflows.", thread_id="t1"
    )
    assert txt_doc["file_type"] == "txt"
    assert txt_doc["status"] == "ready"

    md_doc = process_and_store_document(
        "guide.md", b"# Policy\n\nApproval is required for deletions.", thread_id="t1"
    )
    assert md_doc["file_type"] == "md"
    assert md_doc["status"] == "ready"

    docs = get_documents(thread_id="t1")
    assert len(docs) == 3

    chunks = get_chunks_for_scope(thread_id="t1")
    pdf_chunks = [c for c in chunks if c["document_id"] == pdf_doc["id"]]
    assert pdf_chunks[0]["page_number"] == 1


def test_rag_invalid_and_empty_files(tmp_path, monkeypatch):
    _setup_temp_db(tmp_path, monkeypatch)

    assert sanitize_filename("../../evil/path\\doc.txt") == "doc.txt"

    for name, data in [
        ("script.exe", b"binary"),
        ("fake.pdf", b"not a real pdf"),
        ("empty.txt", b""),
        ("blank.txt", b"   \n\t  "),
        ("binary.txt", b"hello\x00world"),
    ]:
        try:
            process_and_store_document(name, data, thread_id="t1")
            assert False, f"Expected DocumentValidationError for {name}"
        except DocumentValidationError:
            pass


def test_rag_chunking_configuration():
    long_text = " ".join(f"word{i}" for i in range(120))
    chunks = chunk_segments(
        [{"text": long_text, "page_number": 2}],
        document_id="doc-1",
        filename="manual.pdf",
        thread_id="t1",
        chunk_size=100,
        chunk_overlap=20,
    )
    assert len(chunks) > 2
    assert all(c["document_id"] == "doc-1" for c in chunks)
    assert all(c["filename"] == "manual.pdf" for c in chunks)
    assert all(c["page_number"] == 2 for c in chunks)


def test_rag_embedding_error_marks_document_failed(tmp_path, monkeypatch):
    _setup_temp_db(tmp_path, monkeypatch)

    def fail_embed(texts):
        raise EmbeddingError("Missing embedding API key", error_type="configuration_error")

    monkeypatch.setattr("app.rag.processor.embed_texts", fail_embed)

    try:
        process_and_store_document("doc.txt", b"Valid text content", thread_id="t1")
        assert False, "Expected EmbeddingError"
    except EmbeddingError as err:
        assert err.error_type == "configuration_error"

    docs = get_documents(thread_id="t1")
    assert len(docs) == 1
    assert docs[0]["status"] == "failed"


def test_rag_retrieval_and_deletion(tmp_path, monkeypatch):
    _setup_temp_db(tmp_path, monkeypatch)
    monkeypatch.setattr("app.rag.processor.embed_texts", _deterministic_embed)
    monkeypatch.setattr("app.rag.retriever.embed_query", _deterministic_embed_query)

    doc = process_and_store_document(
        "budget.pdf", _make_minimal_pdf("Annual budget revenue is 5000"), thread_id="t1"
    )

    res = retrieve_documents("What is the budget revenue?", thread_id="t1", min_similarity=0.5)
    assert res["error"] is None
    assert len(res["results"]) == 1
    assert res["results"][0]["filename"] == "budget.pdf"
    assert res["results"][0]["page_number"] == 1

    # Empty retrieval on unrelated thread
    empty_res = retrieve_documents("What is the budget revenue?", thread_id="other-thread")
    assert empty_res["results"] == []

    # Delete document & verify chunks removed
    assert delete_document_record(doc["id"], thread_id="t1") is True
    assert get_documents(thread_id="t1") == []
    assert get_chunks_for_scope(thread_id="t1") == []


# =====================================================
# RAG + LANGGRAPH ROUTING & INTEGRATION TESTS
# =====================================================


def test_graph_rag_routing_and_calculator_integration(tmp_path, monkeypatch):
    _setup_temp_db(tmp_path, monkeypatch)
    monkeypatch.setattr("app.rag.processor.embed_texts", _deterministic_embed)
    monkeypatch.setattr("app.rag.retriever.embed_query", _deterministic_embed_query)

    process_and_store_document(
        "budget.pdf", _make_minimal_pdf("Annual budget revenue is 5000"), thread_id="rag-t1"
    )

    def chat_handler(messages, call_num):
        if call_num == 1:
            sys_prompt = messages[0].content
            assert "UPLOADED DOCUMENT EXCERPTS (RAG):" in sys_prompt
            assert "budget.pdf" in sys_prompt
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "calc_from_rag",
                        "name": "calculator",
                        "args": {"expression": "5000 * 2"},
                    }
                ],
            )
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        assert tool_msgs[0].content == "10000"
        return AIMessage(content="Double the revenue from budget.pdf (p. 1) is 10000.")

    monkeypatch.setattr(nodes, "llm_with_tools", FakeLLM(chat_handler))
    graph = build_graph(checkpointer=None)

    result = graph.invoke(
        {"messages": [HumanMessage(content="Double the revenue from the uploaded pdf")]},
        config={"configurable": {"thread_id": "rag-t1"}},
    )
    assert "10000" in result["messages"][-1].content


def test_graph_normal_question_skips_rag_when_no_docs(tmp_path, monkeypatch):
    _setup_temp_db(tmp_path, monkeypatch)
    monkeypatch.setattr(
        nodes,
        "llm",
        FakeLLM(lambda msgs, n: AIMessage(content='{"route": "normal", "reason": "general"}')),
    )
    monkeypatch.setattr(
        nodes,
        "llm_with_tools",
        FakeLLM(lambda msgs, n: AIMessage(content="Normal answer.")),
    )

    graph = build_graph(checkpointer=None)
    result = graph.invoke(
        {"messages": [HumanMessage(content="What is polymorphism?")]},
        config={"configurable": {"thread_id": "no-docs-t1"}},
    )
    assert result["messages"][-1].content == "Normal answer."


# =====================================================
# HITL INTERRUPT, RESUME & SECURITY TESTS
# =====================================================


def test_hitl_interrupt_approve_and_reject_with_sqlite_checkpointer(tmp_path, monkeypatch):
    db_path = _setup_temp_db(tmp_path, monkeypatch)

    def chat_handler(messages, call_num):
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        if not tool_msgs:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "sensitive_1",
                        "name": "execute_sensitive_action",
                        "args": {
                            "action_type": "send_email",
                            "target": "team@example.com",
                            "summary": "Send weekly status report",
                        },
                    }
                ],
            )
        payload = json.loads(tool_msgs[-1].content)
        if payload.get("status") == "executed":
            return AIMessage(content="Action approved and executed.")
        return AIMessage(content="Action was rejected and cancelled.")

    monkeypatch.setattr(
        nodes,
        "llm",
        FakeLLM(lambda msgs, n: AIMessage(content='{"route": "normal", "reason": "action"}')),
    )
    monkeypatch.setattr(nodes, "llm_with_tools", FakeLLM(chat_handler))

    monkeypatch.setattr(settings, "APP_ENV", "test")
    monkeypatch.setattr(settings, "JWT_SECRET", "test-jwt-secret-key-at-least-32-chars-long")
    auth_rate_limiter.reset()
    api_rate_limiter.reset()

    with SqliteSaver.from_conn_string(db_path) as checkpointer:
        graph = build_graph(checkpointer=checkpointer)

        test_app = FastAPI()
        test_app.include_router(auth_router)
        test_app.include_router(router)
        test_app.state.graph = graph
        client = TestClient(test_app)

        signup_resp = client.post(
            "/auth/signup",
            json={"email": "hitl@example.com", "password": "Password123"},
        )
        assert signup_resp.status_code == 201
        user_id = signup_resp.json()["id"]
        assert (
            client.post(
                "/auth/login",
                json={"email": "hitl@example.com", "password": "Password123"},
            ).status_code
            == 200
        )
        client.headers.update(
            {"X-CSRF-Token": client.cookies.get(settings.CSRF_COOKIE_NAME) or ""}
        )

        # 1. Start thread and trigger protected action -> graph must pause!
        t_approve = create_conversation(user_id=user_id)
        stream_resp = client.post(
            "/chat/stream",
            json={"message": "Send the weekly email", "thread_id": t_approve},
        )
        assert stream_resp.status_code == 200
        assert '"status": "approval_required"' in stream_resp.text

        # Verify pending approval persisted for browser refresh / resume
        pending_resp = client.get(f"/conversations/{t_approve}/pending-approval")
        assert pending_resp.status_code == 200
        approval = pending_resp.json()["pending_approval"]
        assert approval is not None
        assert approval["status"] == "pending"
        assert approval["tool_name"] == "execute_sensitive_action"

        # Verify action has NOT executed yet
        with sqlite3.connect(db_path) as conn:
            count_before = conn.execute("SELECT COUNT(*) FROM app_action_logs").fetchone()[0]
        assert count_before == 0

        # Unowned / wrong thread_id must be rejected with 404
        wrong_resp = client.post(
            f"/approvals/{approval['id']}/decision",
            json={"thread_id": "wrong-thread", "decision": "approved"},
        )
        assert wrong_resp.status_code == 404

        # 2. Approve and resume graph -> action executes
        approve_resp = client.post(
            f"/approvals/{approval['id']}/decision",
            json={"thread_id": t_approve, "decision": "approved"},
        )
        assert approve_resp.status_code == 200
        assert "Action approved and executed." in approve_resp.text

        with sqlite3.connect(db_path) as conn:
            count_after = conn.execute("SELECT COUNT(*) FROM app_action_logs").fetchone()[0]
        assert count_after == 1

        # Duplicate / stale approval submission must return 409 Conflict
        dup_resp = client.post(
            f"/approvals/{approval['id']}/decision",
            json={"thread_id": t_approve, "decision": "approved"},
        )
        assert dup_resp.status_code == 409

        # 3. Rejection flow -> action must NOT execute
        t_reject = create_conversation(user_id=user_id)
        client.post(
            "/chat/stream",
            json={"message": "Send the weekly email", "thread_id": t_reject},
        )
        rej_approval = client.get(f"/conversations/{t_reject}/pending-approval").json()[
            "pending_approval"
        ]
        rej_resp = client.post(
            f"/approvals/{rej_approval['id']}/decision",
            json={"thread_id": t_reject, "decision": "rejected", "reason": "Not ready"},
        )
        assert rej_resp.status_code == 200
        assert "Action was rejected and cancelled." in rej_resp.text

        with sqlite3.connect(db_path) as conn:
            count_after_reject = conn.execute(
                "SELECT COUNT(*) FROM app_action_logs"
            ).fetchone()[0]
        assert count_after_reject == 1


def test_rag_plus_hitl_document_deletion(tmp_path, monkeypatch):
    db_path = _setup_temp_db(tmp_path, monkeypatch)
    monkeypatch.setattr("app.rag.processor.embed_texts", _deterministic_embed)
    monkeypatch.setattr("app.rag.retriever.embed_query", _deterministic_embed_query)

    doc = process_and_store_document(
        "secret.txt", b"Internal policy document.", thread_id="rag-hitl-1"
    )

    def chat_handler(messages, call_num):
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        if not tool_msgs:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "del_doc_1",
                        "name": "delete_uploaded_document",
                        "args": {"document_id": doc["id"]},
                    }
                ],
            )
        return AIMessage(content="The document has been deleted.")

    monkeypatch.setattr(nodes, "llm_with_tools", FakeLLM(chat_handler))

    with SqliteSaver.from_conn_string(db_path) as checkpointer:
        graph = build_graph(checkpointer=checkpointer)
        config = {"configurable": {"thread_id": "rag-hitl-1"}}

        paused = graph.invoke(
            {"messages": [HumanMessage(content="Delete the uploaded document")]},
            config=config,
        )
        assert "__interrupt__" in paused
        assert len(get_documents(thread_id="rag-hitl-1")) == 1

        # Approve in DB and resume
        from app.database.db import get_pending_approvals_for_thread, resolve_approval_request

        pending = get_pending_approvals_for_thread("rag-hitl-1")[0]
        resolve_approval_request(pending["id"], "rag-hitl-1", "approved")

        resumed = graph.invoke(
            Command(resume={"approval_id": pending["id"], "decision": "approved"}),
            config=config,
        )
        assert resumed["messages"][-1].content == "The document has been deleted."
        assert get_documents(thread_id="rag-hitl-1") == []


def test_chatbot_receives_document_ids_and_strips_pre_tool_reasoning(tmp_path, monkeypatch):
    db_path = _setup_temp_db(tmp_path, monkeypatch)
    monkeypatch.setattr("app.rag.processor.embed_texts", _deterministic_embed)
    monkeypatch.setattr("app.rag.retriever.embed_query", _deterministic_embed_query)

    doc = process_and_store_document(
        "policy.txt", b"Confidential policy content.", thread_id="doc-del-sanitize"
    )
    seen_system_prompts = []

    def chat_handler(messages, call_num):
        seen_system_prompts.append(str(messages[0].content))
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        if not tool_msgs:
            return AIMessage(
                content="<think>Let me select document_id</think>I need to call delete_uploaded_document. The tool will pause for approval.",
                tool_calls=[
                    {
                        "id": "del_doc_sanitize_1",
                        "name": "delete_uploaded_document",
                        "args": {"document_id": doc["id"]},
                    }
                ],
            )
        return AIMessage(
            content="<think>Done</think>Deletion was cancelled; your document is still available."
        )

    monkeypatch.setattr(nodes, "llm_with_tools", FakeLLM(chat_handler))

    with SqliteSaver.from_conn_string(db_path) as checkpointer:
        graph = build_graph(checkpointer=checkpointer)
        config = {"configurable": {"thread_id": "doc-del-sanitize"}}

        paused = graph.invoke(
            {"messages": [HumanMessage(content="Delete policy.txt")]},
            config=config,
        )
        assert "__interrupt__" in paused
        assert doc["id"] in seen_system_prompts[0]
        assert "policy.txt" in seen_system_prompts[0]

        # Pre-tool-call planning text must be stripped on tool-calling AIMessage
        tool_ai_msg = next(
            m for m in paused["messages"] if isinstance(m, AIMessage) and getattr(m, "tool_calls", None)
        )
        assert tool_ai_msg.content == ""

        # Reject and verify document is preserved and <think> tags are stripped on final response
        from app.database.db import get_pending_approvals_for_thread, resolve_approval_request

        pending = get_pending_approvals_for_thread("doc-del-sanitize")[0]
        resolve_approval_request(pending["id"], "doc-del-sanitize", "rejected")
        resumed = graph.invoke(
            Command(resume={"approval_id": pending["id"], "decision": "rejected"}),
            config=config,
        )
        final_text = resumed["messages"][-1].content
        assert "<think>" not in final_text
        assert "Deletion was cancelled" in final_text
        assert len(get_documents(thread_id="doc-del-sanitize")) == 1


def test_sse_stream_filters_think_blocks_and_tool_chunks(tmp_path, monkeypatch):
    _setup_temp_db(tmp_path, monkeypatch)
    from langchain_core.messages import AIMessageChunk
    from app.api.routes import create_streaming_response
    from app.database.db import create_conversation

    tid = create_conversation("SSE Sanitize Test")

    class FakeStreamGraph:
        def stream(self, _input, config=None, stream_mode=None):
            yield ("messages", (AIMessageChunk(content="<th"), {"langgraph_node": "chatbot"}))
            yield ("messages", (AIMessageChunk(content="ink>hidden reasoning</think>Visible "), {"langgraph_node": "chatbot"}))
            yield ("messages", (AIMessageChunk(content="answer"), {"langgraph_node": "chatbot"}))
            yield (
                "messages",
                (
                    AIMessageChunk(
                        content="I need to call delete_uploaded_document",
                        tool_call_chunks=[{"name": "delete_uploaded_document", "args": "{}", "id": "tc1", "index": 0}],
                    ),
                    {"langgraph_node": "chatbot"},
                ),
            )

    async def _collect():
        resp = create_streaming_response(FakeStreamGraph(), tid, "hi", user_id="u1")
        chunks = []
        async for chunk in resp.body_iterator:
            chunks.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk)
        return "".join(chunks)

    import asyncio

    body = asyncio.run(_collect())
    assert "hidden reasoning" not in body
    assert "I need to call delete_uploaded_document" not in body
    assert "Visible " in body
    assert "answer" in body
    assert "data: [DONE]" in body


def test_prepare_delete_document_hitl_end_to_end_and_plain_text_approve_guard(
    tmp_path, monkeypatch
):
    db_path = _setup_temp_db(tmp_path, monkeypatch)
    monkeypatch.setattr("app.rag.processor.embed_texts", _deterministic_embed)
    monkeypatch.setattr("app.rag.retriever.embed_query", _deterministic_embed_query)
    monkeypatch.setattr(settings, "APP_ENV", "test")
    monkeypatch.setattr(
        settings, "JWT_SECRET", "test-jwt-secret-key-at-least-32-chars-long"
    )
    auth_rate_limiter.reset()
    api_rate_limiter.reset()

    seen_system_prompts = []
    delete_calls = []

    from app.tools import protected_actions

    orig_delete_record = protected_actions.delete_document_record

    def tracked_delete_record(**kwargs):
        delete_calls.append(kwargs)
        return orig_delete_record(**kwargs)

    monkeypatch.setattr(
        protected_actions, "delete_document_record", tracked_delete_record
    )

    with SqliteSaver.from_conn_string(db_path) as checkpointer:
        graph = build_graph(checkpointer=checkpointer)

        test_app = FastAPI()
        test_app.include_router(auth_router)
        test_app.include_router(router)
        test_app.state.graph = graph
        client = TestClient(test_app)

        signup_resp = client.post(
            "/auth/signup",
            json={"email": "del-hitl@example.com", "password": "Password123"},
        )
        assert signup_resp.status_code == 201
        user_id = signup_resp.json()["id"]
        assert (
            client.post(
                "/auth/login",
                json={"email": "del-hitl@example.com", "password": "Password123"},
            ).status_code
            == 200
        )
        client.headers.update(
            {"X-CSRF-Token": client.cookies.get(settings.CSRF_COOKIE_NAME) or ""}
        )

        # Plain-text "approve" without any valid pending approval must never execute an action.
        t_plain = create_conversation(user_id=user_id)
        doc_plain = process_and_store_document(
            "agentdesk_rag_test_document.pdf",
            _make_minimal_pdf("Plain approve guard test."),
            thread_id=t_plain,
            user_id=user_id,
        )
        monkeypatch.setattr(
            nodes,
            "llm",
            FakeLLM(
                lambda msgs, n: AIMessage(
                    content='{"route": "normal", "reason": "chat"}'
                )
            ),
        )
        monkeypatch.setattr(
            nodes,
            "llm_with_tools",
            FakeLLM(
                lambda msgs, n: AIMessage(
                    content="No pending approval exists to execute."
                )
            ),
        )
        plain_resp = client.post(
            "/chat/stream",
            json={"message": "approve", "thread_id": t_plain},
        )
        assert plain_resp.status_code == 200
        assert '"status": "approval_required"' not in plain_resp.text
        assert len(delete_calls) == 0
        assert len(get_documents(thread_id=t_plain, user_id=user_id)) == 1

        # Reject flow & Approve flow for "Prepare a request to delete ... Ask for my approval before executing."
        t_reject = create_conversation(user_id=user_id)
        doc_reject = process_and_store_document(
            "agentdesk_rag_test_document.pdf",
            _make_minimal_pdf("Reject flow test."),
            thread_id=t_reject,
            user_id=user_id,
        )

        t_approve = create_conversation(user_id=user_id)
        doc_approve = process_and_store_document(
            "agentdesk_rag_test_document.pdf",
            _make_minimal_pdf("Approve flow test."),
            thread_id=t_approve,
            user_id=user_id,
        )

        def chat_handler(messages, call_num):
            sys_content = str(messages[0].content)
            seen_system_prompts.append(sys_content)
            tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
            if not tool_msgs:
                # Pick whichever document_id is present in the thread's injected context.
                target_id = (
                    doc_approve["id"]
                    if doc_approve["id"] in sys_content
                    else doc_reject["id"]
                )
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": f"del_{target_id}",
                            "name": "delete_uploaded_document",
                            "args": {"document_id": target_id},
                        }
                    ],
                )
            payload = json.loads(tool_msgs[-1].content)
            if payload.get("status") == "deleted":
                return AIMessage(content="Document deleted.")
            return AIMessage(content="Document deletion cancelled.")

        monkeypatch.setattr(nodes, "llm_with_tools", FakeLLM(chat_handler))

        # 1. Trigger deletion with "Prepare a request..." phrasing -> SSE emits approval_required & persists DB row.
        rej_stream = client.post(
            "/chat/stream",
            json={
                "message": "Prepare a request to delete agentdesk_rag_test_document.pdf. Ask for my approval before executing.",
                "thread_id": t_reject,
            },
        )
        assert rej_stream.status_code == 200
        assert '"status": "approval_required"' in rej_stream.text
        assert "delete_uploaded_document" in rej_stream.text
        assert "NEVER ask for approval or confirmation in plain text" in seen_system_prompts[-1]
        assert "prepare a request" in seen_system_prompts[-1]

        rej_pending = client.get(
            f"/conversations/{t_reject}/pending-approval"
        ).json()["pending_approval"]
        assert rej_pending is not None
        assert rej_pending["status"] == "pending"
        assert rej_pending["tool_name"] == "delete_uploaded_document"
        assert len(delete_calls) == 0

        # 2. Reject -> must NOT execute delete_uploaded_document.
        rej_decision = client.post(
            f"/approvals/{rej_pending['id']}/decision",
            json={"thread_id": t_reject, "decision": "rejected"},
        )
        assert rej_decision.status_code == 200
        assert "Document deletion cancelled." in rej_decision.text
        assert len(delete_calls) == 0
        assert len(get_documents(thread_id=t_reject, user_id=user_id)) == 1

        # 3. Approve -> must execute delete_uploaded_document exactly once.
        app_stream = client.post(
            "/chat/stream",
            json={
                "message": "Prepare a request to delete agentdesk_rag_test_document.pdf. Ask for my approval before executing.",
                "thread_id": t_approve,
            },
        )
        assert app_stream.status_code == 200
        assert '"status": "approval_required"' in app_stream.text

        app_pending = client.get(
            f"/conversations/{t_approve}/pending-approval"
        ).json()["pending_approval"]
        assert app_pending is not None

        app_decision = client.post(
            f"/approvals/{app_pending['id']}/decision",
            json={"thread_id": t_approve, "decision": "approved"},
        )
        assert app_decision.status_code == 200
        assert "Document deleted." in app_decision.text
        assert len(delete_calls) == 1
        assert get_documents(thread_id=t_approve, user_id=user_id) == []

        # Duplicate approve must return 409 and not re-execute.
        dup_decision = client.post(
            f"/approvals/{app_pending['id']}/decision",
            json={"thread_id": t_approve, "decision": "approved"},
        )
        assert dup_decision.status_code == 409
        assert len(delete_calls) == 1

        # Unused variable check avoidance
        assert doc_plain["id"]

