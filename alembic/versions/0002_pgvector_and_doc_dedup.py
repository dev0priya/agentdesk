"""Add pgvector embedding_vector column, HNSW index, and active document dedup index.

PostgreSQL only: SQLite continues to store float32 BLOB embeddings and run
Python cosine similarity fallback.

Revision ID: 0002_pgvector_and_doc_dedup
Revises: 0001_phase3_saas_schema
Create Date: 2026-12-03 13:10:00
"""
from typing import Sequence, Union

from alembic import op
from pgvector.sqlalchemy import Vector
import sqlalchemy as sa

from app.core.config import settings


revision: str = "0002_pgvector_and_doc_dedup"
down_revision: Union[str, Sequence[str], None] = "0001_phase3_saas_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.alter_column(
        "app_document_chunks",
        "embedding",
        existing_type=sa.LargeBinary(),
        nullable=True,
    )
    op.add_column(
        "app_document_chunks",
        sa.Column(
            "embedding_vector",
            Vector(settings.EMBEDDING_DIMENSIONS),
            nullable=True,
        ),
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_chunks_embedding_vector_hnsw
        ON app_document_chunks
        USING hnsw (embedding_vector vector_cosine_ops)
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_app_documents_active_scope_hash
        ON app_documents (
            COALESCE(user_id, ''),
            COALESCE(thread_id, ''),
            content_hash
        )
        WHERE status IN ('processing', 'ready')
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.execute("DROP INDEX IF EXISTS uq_app_documents_active_scope_hash")
    op.execute("DROP INDEX IF EXISTS idx_chunks_embedding_vector_hnsw")
    op.drop_column("app_document_chunks", "embedding_vector")
    op.execute(
        "UPDATE app_document_chunks SET embedding = ''::bytea WHERE embedding IS NULL"
    )
    op.alter_column(
        "app_document_chunks",
        "embedding",
        existing_type=sa.LargeBinary(),
        nullable=False,
    )
