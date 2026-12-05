from concurrent.futures import ThreadPoolExecutor
import os
import uuid

import pytest
from sqlalchemy import text

from app.database import db
from app.database.models import Base, User
from app.database.session import dispose_db_engines, get_db_engine
from app.rag.processor import process_and_store_document


def _seed_user(user_id: str, email: str) -> None:
    with db._session_scope() as session:
        session.add(
            User(
                id=user_id,
                email=email,
                password_hash="hashed",
                is_active=True,
                is_verified=False,
            )
        )


def test_sqlalchemy_crud_lifecycle_sqlite(tmp_path, monkeypatch):
    db_file = tmp_path / "crud_sqlite.db"
    monkeypatch.setattr("app.database.db.DB_PATH", str(db_file))
    dispose_db_engines()
    db.initialize_database()

    user_id = str(uuid.uuid4())
    _seed_user(user_id, "crud@example.com")

    # Conversations CRUD
    thread_id = db.create_conversation("First Chat", user_id=user_id)
    owned = db.get_owned_conversation(thread_id, user_id)
    assert owned is not None
    assert owned["title"] == "First Chat"
    assert owned["is_pinned"] == 0

    assert db.rename_conversation(thread_id, "Renamed Chat", user_id=user_id) is True
    assert db.set_conversation_pinned(thread_id, True, user_id=user_id) is True
    db.update_conversation(thread_id, user_id=user_id)

    convs = db.get_conversations(sort="recent", user_id=user_id)
    assert len(convs) == 1
    assert convs[0][0] == thread_id
    assert convs[0][1] == "Renamed Chat"
    assert convs[0][4] is True

    # Documents & chunks CRUD
    doc_id = str(uuid.uuid4())
    db.create_document_record(
        document_id=doc_id,
        filename="notes.txt",
        file_type="txt",
        file_size=120,
        content_hash="abc123hash",
        thread_id=thread_id,
        status="processing",
        user_id=user_id,
    )
    assert db.find_document_by_hash("abc123hash", thread_id=thread_id, user_id=user_id) is None

    db.insert_document_chunks(
        [
            {
                "chunk_id": f"{doc_id}:0",
                "document_id": doc_id,
                "user_id": user_id,
                "thread_id": thread_id,
                "filename": "notes.txt",
                "chunk_index": 0,
                "page_number": None,
                "content": "AgentDesk SQLAlchemy refactor",
                "embedding": b"\x00\x00\x80\x3f",
            }
        ]
    )
    db.update_document_status(doc_id, status="ready", chunk_count=1)

    found = db.find_document_by_hash("abc123hash", thread_id=thread_id, user_id=user_id)
    assert found is not None
    assert found["id"] == doc_id
    assert len(db.get_documents(thread_id=thread_id, user_id=user_id)) == 1
    assert db.get_document_by_id(doc_id, user_id=user_id) is not None
    assert len(db.get_chunks_for_scope(thread_id=thread_id, user_id=user_id)) == 1

    # Approvals & action logs CRUD
    approval = db.create_approval_request(
        thread_id=thread_id,
        tool_call_id="tc-1",
        tool_name="execute_sensitive_action",
        arguments_json='{"action_type":"send_email"}',
        summary="Send email",
        user_id=user_id,
    )
    assert approval["status"] == "pending"
    assert db.get_approval_request(approval["id"], user_id=user_id) is not None
    assert db.get_approval_by_tool_call(thread_id, "tc-1", user_id=user_id) is not None
    assert len(db.get_pending_approvals_for_thread(thread_id, user_id=user_id)) == 1

    resolved = db.resolve_approval_request(
        approval["id"],
        thread_id,
        "approved",
        reason="Looks good",
        user_id=user_id,
    )
    assert resolved is not None
    assert resolved["status"] == "approved"
    assert db.get_pending_approvals_for_thread(thread_id, user_id=user_id) == []

    log_id = db.log_approved_action(
        thread_id=thread_id,
        action_type="send_email",
        target="ops@example.com",
        summary="Sent",
        approval_id=approval["id"],
        user_id=user_id,
    )
    logs = db.get_action_logs(user_id=user_id, thread_id=thread_id)
    assert len(logs) == 1
    assert logs[0]["id"] == log_id

    assert db.delete_document_record(doc_id, thread_id=thread_id, user_id=user_id) is True
    assert db.delete_conversation(thread_id, user_id=user_id) is True
    assert db.get_owned_conversation(thread_id, user_id) is None
    dispose_db_engines()


def test_cross_user_and_legacy_null_isolation(tmp_path, monkeypatch):
    db_file = tmp_path / "isolation_sqlite.db"
    monkeypatch.setattr("app.database.db.DB_PATH", str(db_file))
    dispose_db_engines()
    db.initialize_database()

    user_a = str(uuid.uuid4())
    user_b = str(uuid.uuid4())
    _seed_user(user_a, "a@example.com")
    _seed_user(user_b, "b@example.com")

    conv_a = db.create_conversation("User A Chat", user_id=user_a)
    conv_legacy = db.create_conversation("Legacy Chat", user_id=None)

    assert db.get_owned_conversation(conv_a, user_b) is None
    assert db.get_owned_conversation(conv_legacy, user_a) is None
    assert db.rename_conversation(conv_a, "Hacked", user_id=user_b) is False
    assert db.set_conversation_pinned(conv_a, True, user_id=user_b) is False
    assert db.delete_conversation(conv_a, user_id=user_b) is False

    doc_a = str(uuid.uuid4())
    db.create_document_record(
        document_id=doc_a,
        filename="secret.txt",
        file_type="txt",
        file_size=50,
        content_hash="secrethash",
        thread_id=conv_a,
        status="ready",
        user_id=user_a,
    )
    db.insert_document_chunks(
        [
            {
                "chunk_id": f"{doc_a}:0",
                "document_id": doc_a,
                "user_id": user_a,
                "thread_id": conv_a,
                "filename": "secret.txt",
                "chunk_index": 0,
                "page_number": None,
                "content": "Secret content",
                "embedding": b"\x00\x00\x80\x3f",
            }
        ]
    )
    assert db.get_documents(thread_id=conv_a, user_id=user_b) == []
    assert db.get_document_by_id(doc_a, user_id=user_b) is None
    assert db.get_chunks_for_scope(thread_id=conv_a, user_id=user_b) == []
    assert db.delete_document_record(doc_a, thread_id=conv_a, user_id=user_b) is False

    appr_a = db.create_approval_request(
        thread_id=conv_a,
        tool_call_id="tc-a",
        tool_name="execute_sensitive_action",
        arguments_json="{}",
        summary="A only",
        user_id=user_a,
    )
    assert db.get_approval_request(appr_a["id"], user_id=user_b) is None
    assert db.get_approval_by_tool_call(conv_a, "tc-a", user_id=user_b) is None
    assert db.get_pending_approvals_for_thread(conv_a, user_id=user_b) == []
    assert (
        db.resolve_approval_request(appr_a["id"], conv_a, "approved", user_id=user_b)
        is None
    )

    db.log_approved_action(
        thread_id=conv_a,
        action_type="send_email",
        target="a@example.com",
        summary="A log",
        approval_id=appr_a["id"],
        user_id=user_a,
    )
    assert db.get_action_logs(user_id=user_b) == []
    dispose_db_engines()


def test_concurrent_document_deduplication(tmp_path, monkeypatch):
    db_file = tmp_path / "concurrent_dedup.db"
    monkeypatch.setattr("app.database.db.DB_PATH", str(db_file))
    dispose_db_engines()
    db.initialize_database()

    user_id = str(uuid.uuid4())
    _seed_user(user_id, "dedup@example.com")
    thread_id = db.create_conversation("Dedup Thread", user_id=user_id)

    embed_calls = {"count": 0}

    def fake_embed_texts(texts):
        embed_calls["count"] += 1
        return [[0.5, 0.5] for _ in texts]

    monkeypatch.setattr("app.rag.processor.embed_texts", fake_embed_texts)

    payload = b"Concurrent deduplication test document content."

    def _upload():
        return process_and_store_document(
            filename="same.txt",
            content=payload,
            thread_id=thread_id,
            user_id=user_id,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_upload)
        f2 = pool.submit(_upload)
        r1 = f1.result()
        r2 = f2.result()

    assert embed_calls["count"] == 1
    assert {r1["deduplicated"], r2["deduplicated"]} == {False, True}
    assert r1["id"] == r2["id"]
    assert len(db.get_documents(thread_id=thread_id, user_id=user_id)) == 1
    dispose_db_engines()


def test_concurrent_approval_resolution_is_atomic(tmp_path, monkeypatch):
    db_file = tmp_path / "concurrent_approval.db"
    monkeypatch.setattr("app.database.db.DB_PATH", str(db_file))
    dispose_db_engines()
    db.initialize_database()

    user_id = str(uuid.uuid4())
    _seed_user(user_id, "approver@example.com")
    thread_id = db.create_conversation("Approval Thread", user_id=user_id)
    approval = db.create_approval_request(
        thread_id=thread_id,
        tool_call_id="tc-race",
        tool_name="execute_sensitive_action",
        arguments_json="{}",
        summary="Race condition test",
        user_id=user_id,
    )

    def _resolve(decision: str):
        return db.resolve_approval_request(
            approval_id=approval["id"],
            thread_id=thread_id,
            decision=decision,
            user_id=user_id,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_resolve, "approved")
        f2 = pool.submit(_resolve, "rejected")
        res1 = f1.result()
        res2 = f2.result()

    winners = [r for r in (res1, res2) if r is not None]
    losers = [r for r in (res1, res2) if r is None]
    assert len(winners) == 1
    assert len(losers) == 1
    dispose_db_engines()


def test_initialize_database_skips_postgres(monkeypatch):
    class FakeDialect:
        name = "postgresql"

    class FakeEngine:
        dialect = FakeDialect()

    called = {"create_all": 0}
    monkeypatch.setattr(db, "get_db_engine", lambda: FakeEngine())
    monkeypatch.setattr(
        Base.metadata,
        "create_all",
        lambda bind: called.__setitem__("create_all", called["create_all"] + 1),
    )

    db.initialize_database()
    assert called["create_all"] == 0


@pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"),
    reason="TEST_POSTGRES_URL not set",
)
def test_postgres_crud_and_isolation_integration(monkeypatch):
    from sqlalchemy import create_engine, event
    from sqlalchemy.exc import IntegrityError
    from app.core.config import settings
    from app.database.session import to_sqlalchemy_url
    from app.rag.embeddings import pack_embedding

    pg_url = to_sqlalchemy_url(os.environ["TEST_POSTGRES_URL"])
    dispose_db_engines()
    schema_name = f"test_crud_{uuid.uuid4().hex[:8]}"

    admin_engine = create_engine(pg_url, pool_pre_ping=True)
    with admin_engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))

    test_engine = create_engine(pg_url, pool_size=4, max_overflow=2, pool_pre_ping=True)

    @event.listens_for(test_engine, "checkout")
    def _set_search_path(dbapi_conn, connection_record, connection_proxy):
        with dbapi_conn.cursor() as cur:
            cur.execute(f'SET search_path TO "{schema_name}", public')

    with test_engine.begin() as conn:
        Base.metadata.create_all(bind=conn)
        conn.execute(
            text(
                f"ALTER TABLE app_document_chunks "
                f"ADD COLUMN IF NOT EXISTS embedding_vector vector({settings.EMBEDDING_DIMENSIONS})"
            )
        )

    try:
        monkeypatch.setattr(db, "get_db_engine", lambda: test_engine)

        user_a = str(uuid.uuid4())
        user_b = str(uuid.uuid4())
        _seed_user(user_a, "pg_a@example.com")
        _seed_user(user_b, "pg_b@example.com")

        # 1. Conversation CRUD & ownership
        thread_a = db.create_conversation("PG Chat A", user_id=user_a)
        thread_legacy = db.create_conversation("PG Legacy", user_id=None)

        assert db.get_owned_conversation(thread_a, user_a)["title"] == "PG Chat A"
        assert db.get_owned_conversation(thread_a, user_b) is None
        assert db.get_owned_conversation(thread_legacy, user_a) is None

        assert db.rename_conversation(thread_a, "PG Renamed", user_id=user_a) is True
        assert db.rename_conversation(thread_a, "Hacked", user_id=user_b) is False
        assert db.set_conversation_pinned(thread_a, True, user_id=user_a) is True
        db.update_conversation(thread_a, user_id=user_a)
        convs_a = db.get_conversations(user_id=user_a)
        assert len(convs_a) == 1
        assert convs_a[0][1] == "PG Renamed"
        assert convs_a[0][4] is True

        # 2. Document & chunk CRUD + isolation
        doc_a = str(uuid.uuid4())
        db.create_document_record(
            document_id=doc_a,
            filename="pg_doc.txt",
            file_type="txt",
            file_size=42,
            content_hash="pg_hash_1",
            thread_id=thread_a,
            status="processing",
            user_id=user_a,
        )
        assert db.find_document_by_hash("pg_hash_1", thread_id=thread_a, user_id=user_a) is None
        vec_1536 = [1.0] + [0.0] * (settings.EMBEDDING_DIMENSIONS - 1)
        db.insert_document_chunks(
            [
                {
                    "chunk_id": f"{doc_a}:0",
                    "document_id": doc_a,
                    "user_id": user_a,
                    "thread_id": thread_a,
                    "filename": "pg_doc.txt",
                    "chunk_index": 0,
                    "page_number": None,
                    "content": "Neon PostgreSQL CRUD verification chunk",
                    "vector": vec_1536,
                    "embedding": pack_embedding(vec_1536),
                }
            ]
        )
        db.update_document_status(doc_a, status="ready", chunk_count=1)

        assert db.find_document_by_hash("pg_hash_1", thread_id=thread_a, user_id=user_a) is not None
        assert len(db.get_documents(thread_id=thread_a, user_id=user_a)) == 1
        assert db.get_documents(thread_id=thread_a, user_id=user_b) == []
        assert len(db.get_chunks_for_scope(thread_id=thread_a, user_id=user_a)) == 1
        assert db.get_chunks_for_scope(thread_id=thread_a, user_id=user_b) == []

        # 3. Approval creation, isolation & atomic concurrent resolution
        appr = db.create_approval_request(
            thread_id=thread_a,
            tool_call_id="tc-pg-1",
            tool_name="execute_sensitive_action",
            arguments_json='{"action_type":"send_email"}',
            summary="PG approval test",
            user_id=user_a,
        )
        assert db.get_approval_request(appr["id"], user_id=user_b) is None
        assert db.get_pending_approvals_for_thread(thread_a, user_id=user_b) == []

        def _resolve_race(decision: str):
            return db.resolve_approval_request(
                appr["id"], thread_a, decision, user_id=user_a
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_resolve_race, "approved")
            f2 = pool.submit(_resolve_race, "rejected")
            r1, r2 = f1.result(), f2.result()

        assert len([r for r in (r1, r2) if r is not None]) == 1
        assert len([r for r in (r1, r2) if r is None]) == 1

        # 4. Action log persistence & isolation
        log_id = db.log_approved_action(
            thread_id=thread_a,
            action_type="send_email",
            target="pg@example.com",
            summary="PG action logged",
            approval_id=appr["id"],
            user_id=user_a,
        )
        assert len(db.get_action_logs(user_id=user_a, thread_id=thread_a)) == 1
        assert db.get_action_logs(user_id=user_b) == []
        assert db.get_action_logs(user_id=user_a)[0]["id"] == log_id

        # 5. Transaction rollback behavior
        rollback_thread_id = str(uuid.uuid4())
        with pytest.raises(RuntimeError):
            with db._session_scope() as session:
                session.execute(
                    text(
                        "INSERT INTO app_conversations (id, user_id, title, is_pinned) "
                        "VALUES (:id, :uid, 'Should Rollback', false)"
                    ),
                    {"id": rollback_thread_id, "uid": user_a},
                )
                raise RuntimeError("Simulated mid-transaction failure")
        assert db.get_owned_conversation(rollback_thread_id, user_a) is None

        # 6. PostgreSQL partial unique index for multi-worker document deduplication
        with test_engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX uq_app_documents_active_scope_hash "
                    "ON app_documents (COALESCE(user_id, ''), COALESCE(thread_id, ''), content_hash) "
                    "WHERE status IN ('processing', 'ready')"
                )
            )

        # Duplicate active ('ready'/'processing') in same scope is blocked by DB constraint
        with pytest.raises(IntegrityError):
            db.create_document_record(
                document_id=str(uuid.uuid4()),
                filename="dup.txt",
                file_type="txt",
                file_size=42,
                content_hash="pg_hash_1",
                thread_id=thread_a,
                status="processing",
                user_id=user_a,
            )

        # Failed status does NOT block re-upload of a new hash
        failed_doc = str(uuid.uuid4())
        db.create_document_record(
            document_id=failed_doc,
            filename="retry.txt",
            file_type="txt",
            file_size=10,
            content_hash="pg_retry_hash",
            thread_id=None,
            status="failed",
            user_id=user_a,
        )
        retry_doc = str(uuid.uuid4())
        db.create_document_record(
            document_id=retry_doc,
            filename="retry.txt",
            file_type="txt",
            file_size=10,
            content_hash="pg_retry_hash",
            thread_id=None,
            status="processing",
            user_id=user_a,
        )
        assert db.get_document_by_id(retry_doc, user_id=user_a) is not None

        # Cleanup
        assert db.delete_document_record(doc_a, thread_id=thread_a, user_id=user_a) is True
        assert db.delete_conversation(thread_a, user_id=user_a) is True
        assert db.get_owned_conversation(thread_a, user_a) is None
    finally:
        test_engine.dispose()
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        admin_engine.dispose()
        dispose_db_engines()
