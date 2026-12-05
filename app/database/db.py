from contextlib import contextmanager
from datetime import datetime
import threading
import time
import uuid

from sqlalchemy import and_, bindparam, delete, func, inspect, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.models import (
    ActionLog,
    Approval,
    Base,
    Conversation,
    Document,
    DocumentChunk,
)
from app.database.session import get_db_engine
from app.rag.embeddings import unpack_embedding, validate_embedding_dimensions

DB_PATH = settings.DATABASE_PATH

_DOC_DEDUP_LOCK = threading.Lock()
_CHECKPOINT_TABLES = (
    "checkpoint_writes",
    "checkpoints",
    "checkpoint_blobs",
    "writes",
)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def _session_scope():
    """Yield a transactional SQLAlchemy Session for the active database."""
    engine = get_db_engine()
    session = Session(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with session.begin():
            yield session
    finally:
        session.close()


def _conversation_to_tuple(row: Conversation) -> tuple:
    return (
        row.id,
        row.title,
        row.created_at,
        row.updated_at,
        bool(row.is_pinned),
    )


def _conversation_to_dict(row: Conversation) -> dict:
    return {
        "id": row.id,
        "user_id": row.user_id,
        "title": row.title,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "is_pinned": int(bool(row.is_pinned)),
    }


def _document_to_dict(row: Document, *, include_hash: bool = False) -> dict:
    data = {
        "id": row.id,
        "user_id": row.user_id,
        "thread_id": row.thread_id,
        "filename": row.filename,
        "file_type": row.file_type,
        "file_size": row.file_size,
        "chunk_count": row.chunk_count,
        "status": row.status,
        "error_message": row.error_message,
        "created_at": row.created_at,
    }
    if include_hash:
        data["content_hash"] = row.content_hash
    return data


def _chunk_to_dict(row: DocumentChunk) -> dict:
    return {
        "id": row.id,
        "document_id": row.document_id,
        "user_id": row.user_id,
        "thread_id": row.thread_id,
        "filename": row.filename,
        "chunk_index": row.chunk_index,
        "page_number": row.page_number,
        "content": row.content,
        "embedding": row.embedding,
    }


def _approval_to_dict(row: Approval) -> dict:
    return {
        "id": row.id,
        "user_id": row.user_id,
        "thread_id": row.thread_id,
        "tool_call_id": row.tool_call_id,
        "tool_name": row.tool_name,
        "arguments_json": row.arguments_json,
        "summary": row.summary,
        "status": row.status,
        "decision_reason": row.decision_reason,
        "created_at": row.created_at,
        "resolved_at": row.resolved_at,
    }


def _action_log_to_dict(row: ActionLog) -> dict:
    return {
        "id": row.id,
        "user_id": row.user_id,
        "thread_id": row.thread_id,
        "approval_id": row.approval_id,
        "action_type": row.action_type,
        "target": row.target,
        "summary": row.summary,
        "created_at": row.created_at,
    }


def initialize_database():
    """Initialize SQLite schema for dev/test; never auto-create PostgreSQL tables."""
    engine = get_db_engine()
    if engine.dialect.name != "sqlite":
        return

    Base.metadata.create_all(bind=engine)

    # Non-destructive reconciliation for legacy SQLite databases.
    inspector = inspect(engine)
    with _session_scope() as session:
        conv_cols = {c["name"] for c in inspector.get_columns("app_conversations")}
        if "is_pinned" not in conv_cols:
            session.execute(
                text(
                    "ALTER TABLE app_conversations "
                    "ADD COLUMN is_pinned INTEGER NOT NULL DEFAULT 0"
                )
            )

        for table_name in (
            "app_conversations",
            "app_documents",
            "app_document_chunks",
            "app_approvals",
            "app_action_logs",
        ):
            t_cols = {c["name"] for c in inspector.get_columns(table_name)}
            if "user_id" not in t_cols:
                session.execute(
                    text(f'ALTER TABLE "{table_name}" ADD COLUMN user_id TEXT')
                )


def create_conversation(title="New Chat", user_id: str | None = None):
    thread_id = str(uuid.uuid4())
    now = _now_iso()

    with _session_scope() as session:
        session.add(
            Conversation(
                id=thread_id,
                user_id=user_id,
                title=title,
                created_at=now,
                updated_at=now,
                is_pinned=False,
            )
        )

    return thread_id


def get_owned_conversation(thread_id: str, user_id: str) -> dict | None:
    if not user_id:
        return None
    with _session_scope() as session:
        row = session.execute(
            select(Conversation).where(
                Conversation.id == thread_id,
                Conversation.user_id == user_id,
            )
        ).scalar_one_or_none()
        return _conversation_to_dict(row) if row else None


def update_conversation(thread_id, user_id: str | None = None):
    now = _now_iso()
    with _session_scope() as session:
        stmt = update(Conversation).where(Conversation.id == thread_id)
        if user_id is not None:
            stmt = stmt.where(Conversation.user_id == user_id)
        session.execute(stmt.values(updated_at=now))


def get_conversations(sort="recent", user_id: str | None = None):
    order_col = (
        Conversation.updated_at.asc()
        if sort == "oldest"
        else Conversation.updated_at.desc()
    )
    with _session_scope() as session:
        stmt = select(Conversation)
        if user_id is not None:
            stmt = stmt.where(Conversation.user_id == user_id)
        stmt = stmt.order_by(Conversation.is_pinned.desc(), order_col)
        rows = session.execute(stmt).scalars().all()
        return [_conversation_to_tuple(row) for row in rows]


def update_conversation_title(thread_id, title, user_id: str | None = None):
    now = _now_iso()
    with _session_scope() as session:
        stmt = update(Conversation).where(Conversation.id == thread_id)
        if user_id is not None:
            stmt = stmt.where(Conversation.user_id == user_id)
        result = session.execute(stmt.values(title=title, updated_at=now))
        return (result.rowcount or 0) > 0


def rename_conversation(thread_id, title, user_id: str | None = None):
    return update_conversation_title(thread_id, title, user_id=user_id)


def set_conversation_pinned(thread_id, is_pinned, user_id: str | None = None):
    now = _now_iso()
    with _session_scope() as session:
        stmt = update(Conversation).where(Conversation.id == thread_id)
        if user_id is not None:
            stmt = stmt.where(Conversation.user_id == user_id)
        result = session.execute(
            stmt.values(is_pinned=bool(is_pinned), updated_at=now)
        )
        return (result.rowcount or 0) > 0


def delete_conversation(thread_id, user_id: str | None = None):
    """Delete conversation metadata and its LangGraph checkpoint data for this thread."""
    engine = get_db_engine()
    inspector = inspect(engine)
    existing_checkpoint_tables = [
        t for t in _CHECKPOINT_TABLES if inspector.has_table(t)
    ]

    with _session_scope() as session:
        exists_stmt = select(Conversation.id).where(Conversation.id == thread_id)
        if user_id is not None:
            exists_stmt = exists_stmt.where(Conversation.user_id == user_id)
        exists = session.execute(exists_stmt).scalar_one_or_none()
        if not exists:
            return False

        for table in existing_checkpoint_tables:
            session.execute(
                text(f'DELETE FROM "{table}" WHERE thread_id = :thread_id'),
                {"thread_id": thread_id},
            )

        chunk_del = delete(DocumentChunk).where(DocumentChunk.thread_id == thread_id)
        doc_del = delete(Document).where(Document.thread_id == thread_id)
        approval_del = delete(Approval).where(Approval.thread_id == thread_id)
        conv_del = delete(Conversation).where(Conversation.id == thread_id)

        if user_id is not None:
            chunk_del = chunk_del.where(DocumentChunk.user_id == user_id)
            doc_del = doc_del.where(Document.user_id == user_id)
            approval_del = approval_del.where(Approval.user_id == user_id)
            conv_del = conv_del.where(Conversation.user_id == user_id)

        session.execute(chunk_del)
        session.execute(doc_del)
        session.execute(approval_del)
        session.execute(conv_del)

    return True


# =====================================================
# DOCUMENT & VECTOR STORAGE HELPERS
# =====================================================


def _find_document_in_session(
    session: Session,
    content_hash: str,
    thread_id: str | None = None,
    user_id: str | None = None,
    statuses: tuple[str, ...] = ("ready",),
) -> Document | None:
    if user_id is not None:
        stmt = (
            select(Document)
            .where(
                Document.content_hash == content_hash,
                Document.user_id == user_id,
                func.coalesce(Document.thread_id, "") == (thread_id or ""),
                Document.status.in_(statuses),
            )
            .limit(1)
        )
    else:
        scope = thread_id or "global"
        stmt = (
            select(Document)
            .where(
                Document.content_hash == content_hash,
                func.coalesce(Document.thread_id, "global") == scope,
                Document.user_id.is_(None),
                Document.status.in_(statuses),
            )
            .limit(1)
        )
    return session.execute(stmt).scalar_one_or_none()


def find_document_by_hash(
    content_hash: str,
    thread_id: str | None = None,
    user_id: str | None = None,
):
    with _session_scope() as session:
        row = _find_document_in_session(
            session,
            content_hash,
            thread_id=thread_id,
            user_id=user_id,
            statuses=("ready",),
        )
        return _document_to_dict(row, include_hash=True) if row else None


def claim_document_for_ingestion(
    document_id: str,
    filename: str,
    file_type: str,
    file_size: int,
    content_hash: str,
    thread_id: str | None = None,
    user_id: str | None = None,
    wait_seconds: float = 5.0,
) -> tuple[dict, bool]:
    """
    Atomically claim a document slot for ingestion or return an existing ready document.

    Returns (document_dict, claimed_by_caller).
    """
    scope = thread_id if user_id is not None else (thread_id or "global")
    deadline = time.monotonic() + wait_seconds

    while True:
        with _DOC_DEDUP_LOCK:
            try:
                with _session_scope() as session:
                    existing = _find_document_in_session(
                        session,
                        content_hash,
                        thread_id=thread_id,
                        user_id=user_id,
                        statuses=("ready", "processing"),
                    )
                    if existing is not None:
                        if existing.status == "ready":
                            return _document_to_dict(existing, include_hash=True), False
                    else:
                        now = _now_iso()
                        doc = Document(
                            id=document_id,
                            user_id=user_id,
                            thread_id=scope,
                            filename=filename,
                            file_type=file_type,
                            file_size=file_size,
                            content_hash=content_hash,
                            chunk_count=0,
                            status="processing",
                            created_at=now,
                        )
                        session.add(doc)
                        session.flush()
                        return _document_to_dict(doc, include_hash=True), True
            except IntegrityError:
                # Another worker process won the race via uq_app_documents_active_scope_hash.
                pass

        if time.monotonic() >= deadline:
            # Fallback: allow a fresh record if a prior processing job stalled.
            with _DOC_DEDUP_LOCK:
                try:
                    with _session_scope() as session:
                        ready = _find_document_in_session(
                            session,
                            content_hash,
                            thread_id=thread_id,
                            user_id=user_id,
                            statuses=("ready",),
                        )
                        if ready is not None:
                            return _document_to_dict(ready, include_hash=True), False
                        now = _now_iso()
                        doc = Document(
                            id=document_id,
                            user_id=user_id,
                            thread_id=scope,
                            filename=filename,
                            file_type=file_type,
                            file_size=file_size,
                            content_hash=content_hash,
                            chunk_count=0,
                            status="processing",
                            created_at=now,
                        )
                        session.add(doc)
                        session.flush()
                        return _document_to_dict(doc, include_hash=True), True
                except IntegrityError:
                    with _session_scope() as session:
                        existing = _find_document_in_session(
                            session,
                            content_hash,
                            thread_id=thread_id,
                            user_id=user_id,
                            statuses=("ready", "processing"),
                        )
                        if existing is not None:
                            return _document_to_dict(existing, include_hash=True), False
                    raise

        time.sleep(0.05)


def create_document_record(
    document_id: str,
    filename: str,
    file_type: str,
    file_size: int,
    content_hash: str,
    thread_id: str | None = None,
    status: str = "processing",
    user_id: str | None = None,
):
    now = _now_iso()
    scope = thread_id if user_id is not None else (thread_id or "global")
    with _session_scope() as session:
        session.add(
            Document(
                id=document_id,
                user_id=user_id,
                thread_id=scope,
                filename=filename,
                file_type=file_type,
                file_size=file_size,
                content_hash=content_hash,
                chunk_count=0,
                status=status,
                created_at=now,
            )
        )


def update_document_status(
    document_id: str,
    status: str,
    chunk_count: int = 0,
    error_message: str | None = None,
):
    with _session_scope() as session:
        session.execute(
            update(Document)
            .where(Document.id == document_id)
            .values(
                status=status,
                chunk_count=chunk_count,
                error_message=error_message,
            )
        )


def insert_document_chunks(chunks: list[dict]):
    if not chunks:
        return

    engine = get_db_engine()
    if engine.dialect.name == "postgresql":
        from pgvector.sqlalchemy import Vector

        rows_to_insert: list[dict] = []
        for c in chunks:
            raw_vec = c.get("vector")
            if raw_vec is None:
                raw_vec = unpack_embedding(c["embedding"])
            validated_vec = validate_embedding_dimensions(
                raw_vec,
                expected_dim=settings.EMBEDDING_DIMENSIONS,
            )
            rows_to_insert.append(
                {
                    "id": c["chunk_id"],
                    "document_id": c["document_id"],
                    "user_id": c.get("user_id"),
                    "thread_id": (
                        c.get("thread_id")
                        if c.get("user_id") is not None
                        else (c.get("thread_id") or "global")
                    ),
                    "filename": c["filename"],
                    "chunk_index": c["chunk_index"],
                    "page_number": c.get("page_number"),
                    "content": c["content"],
                    "embedding": None,
                    "embedding_vector": validated_vec,
                }
            )

        stmt = text(
            """
            INSERT INTO app_document_chunks
            (id, document_id, user_id, thread_id, filename, chunk_index, page_number, content, embedding, embedding_vector)
            VALUES (:id, :document_id, :user_id, :thread_id, :filename, :chunk_index, :page_number, :content, :embedding, :embedding_vector)
            """
        ).bindparams(
            bindparam("embedding_vector", type_=Vector(settings.EMBEDDING_DIMENSIONS))
        )

        with _session_scope() as session:
            session.execute(stmt, rows_to_insert)
        return

    with _session_scope() as session:
        session.add_all(
            [
                DocumentChunk(
                    id=c["chunk_id"],
                    document_id=c["document_id"],
                    user_id=c.get("user_id"),
                    thread_id=(
                        c.get("thread_id")
                        if c.get("user_id") is not None
                        else (c.get("thread_id") or "global")
                    ),
                    filename=c["filename"],
                    chunk_index=c["chunk_index"],
                    page_number=c.get("page_number"),
                    content=c["content"],
                    embedding=c["embedding"],
                )
                for c in chunks
            ]
        )


def get_documents(
    thread_id: str | None = None,
    user_id: str | None = None,
) -> list[dict]:
    with _session_scope() as session:
        stmt = select(Document)
        if user_id is not None:
            stmt = stmt.where(Document.user_id == user_id)
            if thread_id:
                stmt = stmt.where(
                    or_(Document.thread_id == thread_id, Document.thread_id.is_(None))
                )
        elif thread_id:
            stmt = stmt.where(
                Document.user_id.is_(None),
                or_(Document.thread_id == thread_id, Document.thread_id == "global"),
            )
        else:
            stmt = stmt.where(Document.user_id.is_(None))

        stmt = stmt.order_by(Document.created_at.desc())
        rows = session.execute(stmt).scalars().all()
        return [_document_to_dict(row) for row in rows]


def get_document_by_id(
    document_id: str,
    user_id: str | None = None,
) -> dict | None:
    with _session_scope() as session:
        stmt = select(Document).where(Document.id == document_id)
        if user_id is not None:
            stmt = stmt.where(Document.user_id == user_id)
        row = session.execute(stmt).scalar_one_or_none()
        return _document_to_dict(row) if row else None


def get_chunks_for_scope(
    thread_id: str | None = None,
    user_id: str | None = None,
) -> list[dict]:
    with _session_scope() as session:
        stmt = (
            select(DocumentChunk)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(Document.status == "ready")
        )
        if user_id is not None:
            stmt = stmt.where(
                DocumentChunk.user_id == user_id,
                Document.user_id == user_id,
            )
            if thread_id:
                stmt = stmt.where(
                    or_(
                        DocumentChunk.thread_id == thread_id,
                        DocumentChunk.thread_id.is_(None),
                    )
                )
        elif thread_id:
            stmt = stmt.where(
                DocumentChunk.user_id.is_(None),
                or_(
                    DocumentChunk.thread_id == thread_id,
                    DocumentChunk.thread_id == "global",
                ),
            )
        else:
            stmt = stmt.where(DocumentChunk.user_id.is_(None))

        rows = session.execute(stmt).scalars().all()
        return [_chunk_to_dict(row) for row in rows]


def search_chunks_by_vector(
    query_vector: list[float],
    thread_id: str | None = None,
    user_id: str | None = None,
    top_k: int = 4,
    min_similarity: float = 0.2,
) -> list[dict]:
    """Perform PostgreSQL pgvector cosine similarity search scoped by user and thread."""
    from pgvector.sqlalchemy import Vector

    validated_query = validate_embedding_dimensions(
        query_vector,
        expected_dim=settings.EMBEDDING_DIMENSIONS,
    )

    filters = [
        "d.status = 'ready'",
        "c.embedding_vector IS NOT NULL",
    ]
    params: dict = {
        "query_vec": validated_query,
        "min_similarity": float(min_similarity),
        "limit": int(top_k),
    }

    if user_id is not None:
        filters.append("c.user_id = :user_id AND d.user_id = :user_id")
        params["user_id"] = user_id
        if thread_id:
            filters.append("(c.thread_id = :thread_id OR c.thread_id IS NULL)")
            params["thread_id"] = thread_id
    elif thread_id:
        filters.append("c.user_id IS NULL AND d.user_id IS NULL")
        filters.append("(c.thread_id = :thread_id OR c.thread_id = 'global')")
        params["thread_id"] = thread_id
    else:
        filters.append("c.user_id IS NULL AND d.user_id IS NULL")

    where_clause = " AND ".join(filters)
    stmt = text(
        f"""
        SELECT c.id AS chunk_id,
               c.document_id,
               c.filename,
               c.chunk_index,
               c.page_number,
               c.content,
               1 - (c.embedding_vector <=> :query_vec) AS score
        FROM app_document_chunks c
        INNER JOIN app_documents d ON d.id = c.document_id
        WHERE {where_clause}
          AND (1 - (c.embedding_vector <=> :query_vec)) >= :min_similarity
        ORDER BY c.embedding_vector <=> :query_vec ASC
        LIMIT :limit
        """
    ).bindparams(bindparam("query_vec", type_=Vector(settings.EMBEDDING_DIMENSIONS)))

    with _session_scope() as session:
        rows = session.execute(stmt, params).mappings().all()

    return [
        {
            "chunk_id": row["chunk_id"],
            "document_id": row["document_id"],
            "filename": row["filename"],
            "chunk_index": row["chunk_index"],
            "page_number": row["page_number"],
            "content": row["content"],
            "score": round(float(row["score"]), 4),
        }
        for row in rows
    ]


def delete_document_record(
    document_id: str,
    thread_id: str | None = None,
    user_id: str | None = None,
) -> bool:
    with _session_scope() as session:
        stmt = select(Document.id).where(Document.id == document_id)
        if user_id is not None:
            stmt = stmt.where(Document.user_id == user_id)
            if thread_id:
                stmt = stmt.where(
                    or_(Document.thread_id == thread_id, Document.thread_id.is_(None))
                )
        elif thread_id:
            stmt = stmt.where(
                Document.user_id.is_(None),
                or_(Document.thread_id == thread_id, Document.thread_id == "global"),
            )
        else:
            stmt = stmt.where(Document.user_id.is_(None))

        exists = session.execute(stmt).scalar_one_or_none()
        if not exists:
            return False

        session.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
        )
        session.execute(delete(Document).where(Document.id == document_id))
        return True


# =====================================================
# HUMAN-IN-THE-LOOP APPROVAL HELPERS
# =====================================================


def create_approval_request(
    thread_id: str,
    tool_call_id: str,
    tool_name: str,
    arguments_json: str,
    summary: str,
    user_id: str | None = None,
) -> dict:
    approval_id = str(uuid.uuid4())
    now = _now_iso()
    with _session_scope() as session:
        row = Approval(
            id=approval_id,
            user_id=user_id,
            thread_id=thread_id,
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            arguments_json=arguments_json,
            summary=summary,
            status="pending",
            created_at=now,
        )
        session.add(row)
        session.flush()
        return _approval_to_dict(row)


def get_approval_request(
    approval_id: str,
    user_id: str | None = None,
) -> dict | None:
    with _session_scope() as session:
        stmt = select(Approval).where(Approval.id == approval_id)
        if user_id is not None:
            stmt = stmt.where(Approval.user_id == user_id)
        row = session.execute(stmt).scalar_one_or_none()
        return _approval_to_dict(row) if row else None


def get_approval_by_tool_call(
    thread_id: str,
    tool_call_id: str,
    user_id: str | None = None,
) -> dict | None:
    with _session_scope() as session:
        stmt = select(Approval).where(
            Approval.thread_id == thread_id,
            Approval.tool_call_id == tool_call_id,
        )
        if user_id is not None:
            stmt = stmt.where(Approval.user_id == user_id)
        stmt = stmt.order_by(Approval.created_at.desc()).limit(1)
        row = session.execute(stmt).scalar_one_or_none()
        return _approval_to_dict(row) if row else None


def get_pending_approvals_for_thread(
    thread_id: str,
    user_id: str | None = None,
) -> list[dict]:
    with _session_scope() as session:
        stmt = select(Approval).where(
            Approval.thread_id == thread_id,
            Approval.status == "pending",
        )
        if user_id is not None:
            stmt = stmt.where(Approval.user_id == user_id)
        stmt = stmt.order_by(Approval.created_at.desc())
        rows = session.execute(stmt).scalars().all()
        return [_approval_to_dict(row) for row in rows]


def resolve_approval_request(
    approval_id: str,
    thread_id: str,
    decision: str,
    reason: str | None = None,
    user_id: str | None = None,
) -> dict | None:
    if decision not in ("approved", "rejected"):
        raise ValueError("Decision must be 'approved' or 'rejected'.")

    now = _now_iso()
    with _session_scope() as session:
        conditions = [
            Approval.id == approval_id,
            Approval.thread_id == thread_id,
            Approval.status == "pending",
        ]
        if user_id is not None:
            conditions.append(Approval.user_id == user_id)

        result = session.execute(
            update(Approval)
            .where(and_(*conditions))
            .values(
                status=decision,
                decision_reason=reason,
                resolved_at=now,
            )
        )
        if (result.rowcount or 0) == 0:
            return None

        row = session.execute(
            select(Approval).where(Approval.id == approval_id)
        ).scalar_one_or_none()
        return _approval_to_dict(row) if row else None


def log_approved_action(
    thread_id: str,
    action_type: str,
    target: str,
    summary: str,
    approval_id: str | None = None,
    user_id: str | None = None,
) -> str:
    log_id = str(uuid.uuid4())
    now = _now_iso()
    with _session_scope() as session:
        session.add(
            ActionLog(
                id=log_id,
                user_id=user_id,
                thread_id=thread_id,
                approval_id=approval_id,
                action_type=action_type,
                target=target,
                summary=summary,
                created_at=now,
            )
        )
    return log_id


def get_action_logs(user_id: str, thread_id: str | None = None) -> list[dict]:
    with _session_scope() as session:
        stmt = select(ActionLog).where(ActionLog.user_id == user_id)
        if thread_id:
            stmt = stmt.where(ActionLog.thread_id == thread_id)
        stmt = stmt.order_by(ActionLog.created_at.desc())
        rows = session.execute(stmt).scalars().all()
        return [_action_log_to_dict(row) for row in rows]
