"""Phase 3 SaaS multi-tenant schema foundation.

Supports:
1. Fresh database installation (creates all 8 SaaS tables).
2. Existing AgentDesk SQLite database (reconciles existing app_* tables by
   adding nullable user_id, foreign keys, and indexes without losing data).
3. PostgreSQL + pgvector deployment.

Revision ID: 0001_phase3_saas_schema
Revises:
Create Date: 2026-12-02 22:45:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0001_phase3_saas_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


NEW_INDEXES = {
    "app_conversations": [
        ("idx_conversations_user_pinned_updated", ["user_id", "is_pinned", "updated_at"]),
    ],
    "app_documents": [
        ("idx_documents_user_thread", ["user_id", "thread_id"]),
        ("idx_documents_hash_scope", ["content_hash", "thread_id"]),
    ],
    "app_document_chunks": [
        ("idx_chunks_user_doc", ["user_id", "document_id"]),
        ("idx_chunks_thread_id", ["thread_id"]),
    ],
    "app_approvals": [
        ("idx_approvals_user_thread_status", ["user_id", "thread_id", "status"]),
    ],
    "app_action_logs": [
        ("idx_action_logs_user_created", ["user_id", "created_at"]),
    ],
}


def _ensure_user_id_and_indexes(inspector, table_name: str) -> None:
    """Reconcile an existing legacy app_* table with nullable user_id, FK, and indexes."""
    existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
    if "user_id" not in existing_cols:
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.add_column(sa.Column("user_id", sa.String(length=36), nullable=True))
            batch_op.create_foreign_key(
                f"fk_{table_name}_user_id",
                "users",
                ["user_id"],
                ["id"],
                ondelete="CASCADE",
            )

    existing_indexes = {ix["name"] for ix in inspector.get_indexes(table_name)}
    for index_name, cols in NEW_INDEXES.get(table_name, []):
        if index_name not in existing_indexes:
            op.create_index(index_name, table_name, cols)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    if "users" not in existing_tables:
        op.create_table(
            "users",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("email", sa.String(length=255), nullable=False, unique=True),
            sa.Column("password_hash", sa.Text(), nullable=False),
            sa.Column("full_name", sa.String(length=120), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("idx_users_email", "users", ["email"])

    if "user_sessions" not in existing_tables:
        op.create_table(
            "user_sessions",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "user_id",
                sa.String(length=36),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("refresh_token_hash", sa.String(length=128), nullable=False, unique=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("user_agent", sa.String(length=255), nullable=True),
            sa.Column("ip_address", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("idx_user_sessions_user_id", "user_sessions", ["user_id"])

    if "password_reset_tokens" not in existing_tables:
        op.create_table(
            "password_reset_tokens",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "user_id",
                sa.String(length=36),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("token_hash", sa.String(length=128), nullable=False, unique=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("idx_password_reset_user_id", "password_reset_tokens", ["user_id"])

    if "app_conversations" not in existing_tables:
        op.create_table(
            "app_conversations",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "user_id",
                sa.String(length=36),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("title", sa.String(length=255), nullable=True),
            sa.Column("created_at", sa.String(length=64), nullable=True),
            sa.Column("updated_at", sa.String(length=64), nullable=True),
            sa.Column("is_pinned", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
        op.create_index(
            "idx_conversations_user_pinned_updated",
            "app_conversations",
            ["user_id", "is_pinned", "updated_at"],
        )
    else:
        _ensure_user_id_and_indexes(inspector, "app_conversations")

    if "app_documents" not in existing_tables:
        op.create_table(
            "app_documents",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "user_id",
                sa.String(length=36),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("thread_id", sa.String(length=36), nullable=True),
            sa.Column("filename", sa.String(length=255), nullable=False),
            sa.Column("file_type", sa.String(length=16), nullable=False),
            sa.Column("file_size", sa.Integer(), nullable=False),
            sa.Column("content_hash", sa.String(length=64), nullable=False),
            sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="processing"),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_at", sa.String(length=64), nullable=False),
        )
        op.create_index("idx_documents_user_thread", "app_documents", ["user_id", "thread_id"])
        op.create_index("idx_documents_hash_scope", "app_documents", ["content_hash", "thread_id"])
    else:
        _ensure_user_id_and_indexes(inspector, "app_documents")

    if "app_document_chunks" not in existing_tables:
        op.create_table(
            "app_document_chunks",
            sa.Column("id", sa.String(length=64), primary_key=True),
            sa.Column(
                "document_id",
                sa.String(length=36),
                sa.ForeignKey("app_documents.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "user_id",
                sa.String(length=36),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("thread_id", sa.String(length=36), nullable=True),
            sa.Column("filename", sa.String(length=255), nullable=False),
            sa.Column("chunk_index", sa.Integer(), nullable=False),
            sa.Column("page_number", sa.Integer(), nullable=True),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("embedding", sa.LargeBinary(), nullable=False),
        )
        op.create_index("idx_chunks_user_doc", "app_document_chunks", ["user_id", "document_id"])
        op.create_index("idx_chunks_thread_id", "app_document_chunks", ["thread_id"])
    else:
        _ensure_user_id_and_indexes(inspector, "app_document_chunks")

    if "app_approvals" not in existing_tables:
        op.create_table(
            "app_approvals",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "user_id",
                sa.String(length=36),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("thread_id", sa.String(length=36), nullable=False),
            sa.Column("tool_call_id", sa.String(length=128), nullable=False),
            sa.Column("tool_name", sa.String(length=128), nullable=False),
            sa.Column("arguments_json", sa.Text(), nullable=False),
            sa.Column("summary", sa.Text(), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
            sa.Column("decision_reason", sa.Text(), nullable=True),
            sa.Column("created_at", sa.String(length=64), nullable=False),
            sa.Column("resolved_at", sa.String(length=64), nullable=True),
        )
        op.create_index(
            "idx_approvals_user_thread_status",
            "app_approvals",
            ["user_id", "thread_id", "status"],
        )
    else:
        _ensure_user_id_and_indexes(inspector, "app_approvals")

    if "app_action_logs" not in existing_tables:
        op.create_table(
            "app_action_logs",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "user_id",
                sa.String(length=36),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("thread_id", sa.String(length=36), nullable=False),
            sa.Column(
                "approval_id",
                sa.String(length=36),
                sa.ForeignKey("app_approvals.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("action_type", sa.String(length=128), nullable=False),
            sa.Column("target", sa.String(length=255), nullable=False),
            sa.Column("summary", sa.Text(), nullable=False),
            sa.Column("created_at", sa.String(length=64), nullable=False),
        )
        op.create_index("idx_action_logs_user_created", "app_action_logs", ["user_id", "created_at"])
    else:
        _ensure_user_id_and_indexes(inspector, "app_action_logs")


def _table_has_rows(bind, table_name: str) -> bool:
    result = bind.execute(sa.text(f'SELECT 1 FROM "{table_name}" LIMIT 1')).fetchone()
    return result is not None


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    # Preserve pre-existing legacy tables if any contain data or LangGraph checkpoints exist.
    is_legacy_db = bool(
        {"checkpoints", "writes", "conversations"} & existing_tables
    ) or any(
        t in existing_tables and _table_has_rows(bind, t)
        for t in (
            "app_conversations",
            "app_documents",
            "app_document_chunks",
            "app_approvals",
            "app_action_logs",
        )
    )

    if is_legacy_db:
        for table_name in (
            "app_action_logs",
            "app_approvals",
            "app_document_chunks",
            "app_documents",
            "app_conversations",
        ):
            if table_name not in existing_tables:
                continue
            existing_indexes = {ix["name"] for ix in inspector.get_indexes(table_name)}
            for index_name, _ in NEW_INDEXES.get(table_name, []):
                if index_name in existing_indexes:
                    op.drop_index(index_name, table_name=table_name)

            existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
            if "user_id" in existing_cols:
                with op.batch_alter_table(table_name) as batch_op:
                    fk_names = {fk["name"] for fk in inspector.get_foreign_keys(table_name) if fk.get("name")}
                    fk_name = f"fk_{table_name}_user_id"
                    if fk_name in fk_names:
                        batch_op.drop_constraint(fk_name, type_="foreignkey")
                    batch_op.drop_column("user_id")
    else:
        for table_name in (
            "app_action_logs",
            "app_approvals",
            "app_document_chunks",
            "app_documents",
            "app_conversations",
        ):
            if table_name in existing_tables:
                existing_indexes = {ix["name"] for ix in inspector.get_indexes(table_name)}
                for index_name, _ in NEW_INDEXES.get(table_name, []):
                    if index_name in existing_indexes:
                        op.drop_index(index_name, table_name=table_name)
                op.drop_table(table_name)

    if "password_reset_tokens" in existing_tables:
        op.drop_index("idx_password_reset_user_id", table_name="password_reset_tokens")
        op.drop_table("password_reset_tokens")

    if "user_sessions" in existing_tables:
        op.drop_index("idx_user_sessions_user_id", table_name="user_sessions")
        op.drop_table("user_sessions")

    if "users" in existing_tables:
        op.drop_index("idx_users_email", table_name="users")
        op.drop_table("users")
