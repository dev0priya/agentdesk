import logging
import math
import struct

from langchain_openai import OpenAIEmbeddings

from app.core.config import settings

logger = logging.getLogger("agentic_chatbot")


class EmbeddingError(Exception):
    """Sanitized error raised when embedding generation fails."""

    def __init__(self, message: str, error_type: str = "embedding_error"):
        self.message = message
        self.error_type = error_type
        super().__init__(message)


def get_embedding_client() -> OpenAIEmbeddings:
    """Create an embedding client using dedicated embedding configuration."""
    api_key = settings.EMBEDDING_API_KEY
    if not api_key:
        raise EmbeddingError(
            "Embedding provider API key is not configured. "
            "Set EMBEDDING_API_KEY, OPENAI_API_KEY, or OPENROUTER_API_KEY in .env.",
            error_type="configuration_error",
        )

    return OpenAIEmbeddings(
        model=settings.EMBEDDING_MODEL,
        api_key=api_key,
        base_url=settings.EMBEDDING_BASE_URL,
    )


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Generate embeddings for a list of document chunks."""
    if not texts:
        return []

    try:
        client = get_embedding_client()
        vectors = client.embed_documents(texts)
    except EmbeddingError:
        raise
    except Exception as error:
        logger.warning("Embedding generation failed (%s)", type(error).__name__)
        raise EmbeddingError(
            "Failed to generate document embeddings. Please check embedding configuration.",
            error_type="provider_error",
        ) from error

    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise EmbeddingError(
            "Embedding provider returned an unexpected vector count.",
            error_type="invalid_response",
        )

    return vectors


def embed_query(query: str) -> list[float]:
    """Generate an embedding vector for a search query."""
    if not query or not query.strip():
        raise EmbeddingError(
            "Query cannot be empty.",
            error_type="invalid_query",
        )

    try:
        client = get_embedding_client()
        vector = client.embed_query(query.strip())
    except EmbeddingError:
        raise
    except Exception as error:
        logger.warning("Query embedding failed (%s)", type(error).__name__)
        raise EmbeddingError(
            "Failed to generate query embedding.",
            error_type="provider_error",
        ) from error

    if not isinstance(vector, list) or not vector:
        raise EmbeddingError(
            "Embedding provider returned an empty query vector.",
            error_type="invalid_response",
        )

    return vector


def validate_embedding_dimensions(
    vector: list[float],
    expected_dim: int | None = None,
) -> list[float]:
    """Validate that an embedding vector contains finite numbers and matches expected_dim."""
    if not isinstance(vector, (list, tuple)) or not vector:
        raise EmbeddingError(
            "Embedding vector must be a non-empty list of numbers.",
            error_type="invalid_response",
        )

    normalized: list[float] = []
    for val in vector:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise EmbeddingError(
                "Embedding vector contains non-numeric values.",
                error_type="invalid_response",
            )
        fval = float(val)
        if not math.isfinite(fval):
            raise EmbeddingError(
                "Embedding vector contains non-finite values.",
                error_type="invalid_response",
            )
        normalized.append(fval)

    if expected_dim is not None and len(normalized) != expected_dim:
        raise EmbeddingError(
            f"Embedding dimension mismatch: expected {expected_dim}, got {len(normalized)}.",
            error_type="dimension_mismatch",
        )

    return normalized


def pack_embedding(vector: list[float]) -> bytes:
    """Serialize a float vector into compact float32 bytes."""
    return struct.pack(f"<{len(vector)}f", *vector)


def unpack_embedding(blob: bytes) -> list[float]:
    """Deserialize float32 bytes back into a float list."""
    count = len(blob) // 4
    return list(struct.unpack(f"<{count}f", blob))


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    if not a or not b or len(a) != len(b):
        return 0.0

    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))

    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0

    return dot / (norm_a * norm_b)
