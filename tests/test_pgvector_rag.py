import math
import os
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.database import db
from app.database.models import User
from app.database.session import dispose_db_engines, to_sqlalchemy_url
from app.rag.embeddings import EmbeddingError, pack_embedding, validate_embedding_dimensions
from app.rag.processor import process_and_store_document
from app.rag.retriever import retrieve_documents


def _unit_vec(dim: int, hot_index: int, weight: float = 1.0, secondary: tuple[int, float] | None = None) -> list[float]:
    vec = [0.0] * dim
    vec[hot_index] = weight
    if secondary is not None:
        vec[secondary[0]] = secondary[1]
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec]


def test_validate_embedding_dimensions_rejects_invalid_and_wrong_length():
    with pytest.raises(EmbeddingError):
        validate_embedding_dimensions([], expected_dim=4)
    with pytest.raises(EmbeddingError):
        validate_embedding_dimensions([True, 1.0, 2.0, 3.0], expected_dim=4)
    with pytest.raises(EmbeddingError):
        validate_embedding_dimensions([1.0, float("nan"), 0.0, 0.0], expected_dim=4)
    with pytest.raises(EmbeddingError) as exc_info:
        validate_embedding_dimensions([0.1, 0.2, 0.3], expected_dim=1536)
    assert exc_info.value.error_type == "dimension_mismatch"


def test_alembic_0002_is_postgres_only_on_sqlite(tmp_path):
    db_file = tmp_path / "sqlite_alembic_0002.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    repo_root = Path(__file__).resolve().parent.parent
    alembic_cfg = Config(str(repo_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(repo_root / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(alembic_cfg, "head")
    engine = create_engine(db_url)
    cols = {c["name"] for c in inspect(engine).get_columns("app_document_chunks")}
    assert "embedding" in cols
    assert "embedding_vector" not in cols
    engine.dispose()


def test_claim_document_handles_integrity_error_and_returns_existing(tmp_path, monkeypatch):
    db_file = tmp_path / "dedup_integrity.db"
    monkeypatch.setattr("app.database.db.DB_PATH", str(db_file))
    dispose_db_engines()
    db.initialize_database()

    user_id = str(uuid.uuid4())
    with db._session_scope() as session:
        session.add(
            User(
                id=user_id,
                email="race@example.com",
                password_hash="hashed",
                is_active=True,
                is_verified=False,
            )
        )

    thread_id = db.create_conversation("Race Thread", user_id=user_id)
    winner_id = str(uuid.uuid4())
    db.create_document_record(
        document_id=winner_id,
        filename="race.txt",
        file_type="txt",
        file_size=25,
        content_hash="racehash",
        thread_id=thread_id,
        status="ready",
        user_id=user_id,
    )

    real_find = db._find_document_in_session
    call_count = {"n": 0}

    def flaky_find(session, content_hash, thread_id=None, user_id=None, statuses=("ready",)):
        call_count["n"] += 1
        # Simulate first check missing the concurrent insert, then flush raising IntegrityError
        if call_count["n"] == 1:
            orig_flush = session.flush

            def raise_integrity():
                raise IntegrityError("INSERT", {}, Exception("duplicate key"))

            monkeypatch.setattr(session, "flush", raise_integrity)
            return None
        return real_find(session, content_hash, thread_id=thread_id, user_id=user_id, statuses=statuses)

    monkeypatch.setattr(db, "_find_document_in_session", flaky_find)

    doc, claimed = db.claim_document_for_ingestion(
        document_id=str(uuid.uuid4()),
        filename="race.txt",
        file_type="txt",
        file_size=25,
        content_hash="racehash",
        thread_id=thread_id,
        user_id=user_id,
    )
    assert claimed is False
    assert doc["id"] == winner_id
    dispose_db_engines()


@pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"),
    reason="TEST_POSTGRES_URL not set",
)
def test_neon_pgvector_alembic_rag_and_isolation(monkeypatch):
    pg_url = to_sqlalchemy_url(os.environ["TEST_POSTGRES_URL"])
    dispose_db_engines()
    schema_name = f"test_pgvec_{uuid.uuid4().hex[:8]}"

    admin_engine = create_engine(pg_url, pool_pre_ping=True)
    with admin_engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))

    # Run real Alembic 0001 + 0002 migrations inside the isolated schema
    repo_root = Path(__file__).resolve().parent.parent
    alembic_cfg = Config(str(repo_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(repo_root / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", pg_url)

    test_engine = create_engine(pg_url, pool_size=4, max_overflow=2, pool_pre_ping=True)

    @event.listens_for(test_engine, "checkout")
    def _set_search_path(dbapi_conn, connection_record, connection_proxy):
        with dbapi_conn.cursor() as cur:
            cur.execute(f'SET search_path TO "{schema_name}", public')

    # Patch sqlalchemy.engine_from_config temporarily so Alembic uses our schema-scoped engine
    import sqlalchemy as sa

    real_efc = sa.engine_from_config
    monkeypatch.setattr(sa, "engine_from_config", lambda *args, **kwargs: test_engine)
    try:
        command.upgrade(alembic_cfg, "head")
    finally:
        monkeypatch.setattr(sa, "engine_from_config", real_efc)

    try:
        monkeypatch.setattr(db, "get_db_engine", lambda: test_engine)
        monkeypatch.setattr("app.rag.retriever.get_db_engine", lambda: test_engine)

        # Verify 0002 migration artifacts exist in isolated schema
        with test_engine.begin() as conn:
            cols = {
                r[0]
                for r in conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = :s AND table_name = 'app_document_chunks'"
                    ),
                    {"s": schema_name},
                )
            }
            assert "embedding_vector" in cols

            indexes = {
                r[0]
                for r in conn.execute(
                    text(
                        "SELECT indexname FROM pg_indexes WHERE schemaname = :s"
                    ),
                    {"s": schema_name},
                )
            }
            assert "idx_chunks_embedding_vector_hnsw" in indexes
            assert "uq_app_documents_active_scope_hash" in indexes

        dim = settings.EMBEDDING_DIMENSIONS
        user_a = str(uuid.uuid4())
        user_b = str(uuid.uuid4())
        with db._session_scope() as session:
            session.add(User(id=user_a, email="pgvec_a@example.com", password_hash="h"))
            session.add(User(id=user_b, email="pgvec_b@example.com", password_hash="h"))

        thread_a1 = db.create_conversation("Thread A1", user_id=user_a)
        thread_a2 = db.create_conversation("Thread A2", user_id=user_a)

        # Deterministic 1536-dim embeddings mapped by content
        v_top = _unit_vec(dim, 0, weight=1.0)
        v_mid = _unit_vec(dim, 0, weight=0.7, secondary=(1, 0.7))
        v_far = _unit_vec(dim, 2, weight=1.0)

        def fake_embed_texts(texts):
            out = []
            for t in texts:
                if "primary alpha" in t.lower():
                    out.append(v_top)
                elif "secondary beta" in t.lower():
                    out.append(v_mid)
                else:
                    out.append(v_far)
            return out

        monkeypatch.setattr("app.rag.processor.embed_texts", fake_embed_texts)
        monkeypatch.setattr("app.rag.retriever.embed_query", lambda q: v_top)

        doc_top = process_and_store_document(
            filename="alpha.txt",
            content=b"Primary alpha architecture details for Neon pgvector.",
            thread_id=thread_a1,
            user_id=user_a,
        )
        doc_mid = process_and_store_document(
            filename="beta.txt",
            content=b"Secondary beta notes for Neon pgvector.",
            thread_id=thread_a1,
            user_id=user_a,
        )
        doc_global_user_a = process_and_store_document(
            filename="global_a.txt",
            content=b"Unrelated topic omega.",
            thread_id=None,
            user_id=user_a,
        )

        assert doc_top["deduplicated"] is False

        # 1. Similarity ranking + top_k + min_similarity
        res = retrieve_documents(
            query="alpha architecture",
            thread_id=thread_a1,
            top_k=2,
            min_similarity=0.5,
            user_id=user_a,
        )
        assert res["error"] is None
        assert len(res["results"]) == 2
        assert res["results"][0]["document_id"] == doc_top["id"]
        assert res["results"][0]["score"] > res["results"][1]["score"]

        # 2. Cross-user isolation
        res_b = retrieve_documents(
            query="alpha architecture",
            thread_id=thread_a1,
            top_k=4,
            min_similarity=0.0,
            user_id=user_b,
        )
        assert res_b["error"] is None
        assert res_b["results"] == []

        # 3. Thread-scoped retrieval (Thread A2 does not see Thread A1 docs, sees user_a global doc)
        res_a2 = retrieve_documents(
            query="alpha architecture",
            thread_id=thread_a2,
            top_k=4,
            min_similarity=-1.0,
            user_id=user_a,
        )
        returned_doc_ids = {r["document_id"] for r in res_a2["results"]}
        assert doc_top["id"] not in returned_doc_ids
        assert doc_global_user_a["id"] in returned_doc_ids

        # 4. Wrong embedding dimension rejection (insert & query)
        with pytest.raises(EmbeddingError) as insert_err:
            db.insert_document_chunks(
                [
                    {
                        "chunk_id": f"{doc_top['id']}:bad",
                        "document_id": doc_top["id"],
                        "user_id": user_a,
                        "thread_id": thread_a1,
                        "filename": "alpha.txt",
                        "chunk_index": 99,
                        "page_number": None,
                        "content": "bad dim",
                        "vector": [0.1, 0.2, 0.3],
                        "embedding": pack_embedding([0.1, 0.2, 0.3]),
                    }
                ]
            )
        assert insert_err.value.error_type == "dimension_mismatch"

        with pytest.raises(EmbeddingError) as query_err:
            db.search_chunks_by_vector([0.1, 0.2, 0.3], thread_id=thread_a1, user_id=user_a)
        assert query_err.value.error_type == "dimension_mismatch"

        # 5. Active/failed document deduplication behavior
        dup = process_and_store_document(
            filename="alpha_copy.txt",
            content=b"Primary alpha architecture details for Neon pgvector.",
            thread_id=thread_a1,
            user_id=user_a,
        )
        assert dup["deduplicated"] is True
        assert dup["id"] == doc_top["id"]

        failed_id = str(uuid.uuid4())
        db.create_document_record(
            document_id=failed_id,
            filename="retry.txt",
            file_type="txt",
            file_size=20,
            content_hash="retry_hash_pgvec",
            thread_id=thread_a1,
            status="failed",
            user_id=user_a,
        )
        retry_doc, claimed = db.claim_document_for_ingestion(
            document_id=str(uuid.uuid4()),
            filename="retry.txt",
            file_type="txt",
            file_size=20,
            content_hash="retry_hash_pgvec",
            thread_id=thread_a1,
            user_id=user_a,
        )
        assert claimed is True
        assert retry_doc["status"] == "processing"

        # 6. Document & chunk deletion
        assert db.delete_document_record(doc_top["id"], thread_id=thread_a1, user_id=user_a) is True
        after_del = retrieve_documents(
            query="alpha architecture",
            thread_id=thread_a1,
            top_k=4,
            min_similarity=0.9,
            user_id=user_a,
        )
        assert after_del["results"] == []

        # Verify Alembic downgrade works cleanly in isolated schema
        monkeypatch.setattr(sa, "engine_from_config", lambda *args, **kwargs: test_engine)
        try:
            command.downgrade(alembic_cfg, "base")
        finally:
            monkeypatch.setattr(sa, "engine_from_config", real_efc)
    finally:
        test_engine.dispose()
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        admin_engine.dispose()
        dispose_db_engines()
