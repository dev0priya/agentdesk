import logging

from app.core.config import settings
from app.database.db import get_chunks_for_scope, search_chunks_by_vector
from app.database.session import get_db_engine
from app.rag.embeddings import (
    EmbeddingError,
    cosine_similarity,
    embed_query,
    unpack_embedding,
)

logger = logging.getLogger("agentic_chatbot")


def retrieve_documents(
    query: str,
    thread_id: str | None = None,
    top_k: int | None = None,
    min_similarity: float | None = None,
    user_id: str | None = None,
) -> dict:
    """
    Retrieve top-k relevant document chunks for the given query, user, and thread scope.

    Returns:
        {
            "results": list[dict],
            "error": str | None,
        }
    """
    if not query or not query.strip():
        return {"results": [], "error": None}

    limit = top_k if top_k is not None else settings.RAG_TOP_K
    threshold = (
        min_similarity
        if min_similarity is not None
        else settings.RAG_MIN_SIMILARITY
    )

    if get_db_engine().dialect.name == "postgresql":
        try:
            query_vector = embed_query(query)
            results = search_chunks_by_vector(
                query_vector=query_vector,
                thread_id=thread_id,
                user_id=user_id,
                top_k=limit,
                min_similarity=threshold,
            )
            return {"results": results, "error": None}
        except EmbeddingError as error:
            logger.warning("RAG retrieval embedding error: %s", error.error_type)
            return {"results": [], "error": error.message}

    chunks = get_chunks_for_scope(thread_id=thread_id, user_id=user_id)
    if not chunks:
        return {"results": [], "error": None}

    try:
        query_vector = embed_query(query)
    except EmbeddingError as error:
        logger.warning("RAG retrieval embedding error: %s", error.error_type)
        return {"results": [], "error": error.message}

    scored: list[dict] = []
    for chunk in chunks:
        chunk_vector = unpack_embedding(chunk["embedding"])
        score = cosine_similarity(query_vector, chunk_vector)
        if score >= threshold:
            scored.append({
                "chunk_id": chunk["id"],
                "document_id": chunk["document_id"],
                "filename": chunk["filename"],
                "chunk_index": chunk["chunk_index"],
                "page_number": chunk.get("page_number"),
                "content": chunk["content"],
                "score": round(score, 4),
            })

    scored.sort(key=lambda item: item["score"], reverse=True)
    return {
        "results": scored[:limit],
        "error": None,
    }
