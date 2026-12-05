import hashlib
import io
import os
import re
import uuid

from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader

from app.core.config import settings
from app.database.db import (
    claim_document_for_ingestion,
    find_document_by_hash,
    insert_document_chunks,
    update_document_status,
)
from app.rag.embeddings import EmbeddingError, embed_texts, pack_embedding


ALLOWED_EXTENSIONS = {".pdf", ".txt", ".md", ".markdown"}


class DocumentValidationError(Exception):
    """Raised when an uploaded document fails validation or extraction."""


def sanitize_filename(filename: str) -> str:
    """Prevent path traversal and unsafe characters in uploaded filenames."""
    if not filename or not isinstance(filename, str):
        raise DocumentValidationError("Filename is required.")

    # Strip directory components across both POSIX and Windows separators.
    base = filename.replace("\\", "/").split("/")[-1]
    base = base.replace("\x00", "").strip()
    base = re.sub(r"[^\w.\- ()]+", "_", base)

    if not base or base in (".", ".."):
        raise DocumentValidationError("Invalid filename.")

    if len(base) > 150:
        name, ext = os.path.splitext(base)
        base = name[: 150 - len(ext)] + ext

    return base


def validate_file_type(filename: str, content: bytes) -> str:
    """Validate file extension and actual file content."""
    if not content:
        raise DocumentValidationError("Uploaded file is empty.")

    if len(content) > settings.MAX_UPLOAD_BYTES:
        max_mb = settings.MAX_UPLOAD_BYTES // (1024 * 1024)
        raise DocumentValidationError(
            f"File exceeds maximum allowed size of {max_mb} MB."
        )

    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentValidationError(
            "Unsupported file type. Allowed types: PDF, TXT, and Markdown (.md)."
        )

    if ext == ".pdf":
        if not content.lstrip().startswith(b"%PDF-"):
            raise DocumentValidationError(
                "File does not appear to be a valid PDF document."
            )
        return "pdf"

    # Reject binary payloads disguised as text/markdown.
    if b"\x00" in content:
        raise DocumentValidationError(
            "Text/Markdown files cannot contain binary null bytes."
        )

    return "md" if ext in (".md", ".markdown") else "txt"


def clean_text(text: str) -> str:
    """Normalize whitespace and line breaks while preserving paragraph structure."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_segments(content: bytes, file_type: str) -> list[dict]:
    """Extract cleaned text segments (with page numbers for PDFs)."""
    segments: list[dict] = []

    if file_type == "pdf":
        try:
            reader = PdfReader(io.BytesIO(content))
        except Exception as error:
            raise DocumentValidationError(
                "Could not parse PDF file. The document may be corrupted or encrypted."
            ) from error

        if getattr(reader, "is_encrypted", False):
            raise DocumentValidationError(
                "Encrypted or password-protected PDF files are not supported."
            )

        if len(reader.pages) > settings.MAX_PDF_PAGES:
            raise DocumentValidationError(
                f"PDF exceeds maximum allowed limit of {settings.MAX_PDF_PAGES} pages."
            )

        for page_index, page in enumerate(reader.pages):
            try:
                page_text = page.extract_text() or ""
            except Exception:
                page_text = ""

            cleaned = clean_text(page_text)
            if cleaned:
                segments.append({
                    "text": cleaned,
                    "page_number": page_index + 1,
                })
    else:
        try:
            decoded = content.decode("utf-8")
        except UnicodeDecodeError as error:
            raise DocumentValidationError(
                "Text file must be valid UTF-8 encoded text."
            ) from error

        cleaned = clean_text(decoded)
        if cleaned:
            segments.append({
                "text": cleaned,
                "page_number": None,
            })

    if not segments:
        raise DocumentValidationError(
            "No extractable text was found in the uploaded document."
        )

    return segments


def chunk_segments(
    segments: list[dict],
    document_id: str,
    filename: str,
    thread_id: str | None = None,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
    user_id: str | None = None,
) -> list[dict]:
    """Split extracted segments into overlapping chunks with metadata."""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size or settings.RAG_CHUNK_SIZE,
        chunk_overlap=chunk_overlap or settings.RAG_CHUNK_OVERLAP,
    )

    chunks: list[dict] = []
    chunk_index = 0

    for segment in segments:
        pieces = splitter.split_text(segment["text"])
        page_number = segment.get("page_number")

        for piece in pieces:
            cleaned_piece = piece.strip()
            if not cleaned_piece:
                continue

            chunks.append({
                "chunk_id": f"{document_id}:{chunk_index}",
                "document_id": document_id,
                "user_id": user_id,
                "thread_id": thread_id if user_id is not None else (thread_id or "global"),
                "filename": filename,
                "chunk_index": chunk_index,
                "page_number": page_number,
                "content": cleaned_piece,
            })
            chunk_index += 1

    if not chunks:
        raise DocumentValidationError(
            "Document produced no valid text chunks."
        )

    return chunks


def process_and_store_document(
    filename: str,
    content: bytes,
    thread_id: str | None = None,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
    user_id: str | None = None,
) -> dict:
    """Run the full RAG ingestion pipeline and return document metadata."""
    safe_name = sanitize_filename(filename)
    file_type = validate_file_type(safe_name, content)
    content_hash = hashlib.sha256(content).hexdigest()

    # Deduplicate identical uploads within the same user + thread scope.
    existing = find_document_by_hash(content_hash, thread_id=thread_id, user_id=user_id)
    if existing:
        return {
            **existing,
            "deduplicated": True,
        }

    segments = extract_segments(content, file_type)
    document_id = str(uuid.uuid4())

    doc_record, claimed = claim_document_for_ingestion(
        document_id=document_id,
        filename=safe_name,
        file_type=file_type,
        file_size=len(content),
        content_hash=content_hash,
        thread_id=thread_id,
        user_id=user_id,
    )
    if not claimed:
        return {
            **doc_record,
            "deduplicated": True,
        }

    try:
        chunks = chunk_segments(
            segments=segments,
            document_id=document_id,
            filename=safe_name,
            thread_id=thread_id,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            user_id=user_id,
        )

        vectors = embed_texts([c["content"] for c in chunks])

        for chunk, vector in zip(chunks, vectors):
            chunk["vector"] = vector
            chunk["embedding"] = pack_embedding(vector)

        insert_document_chunks(chunks)
        update_document_status(
            document_id=document_id,
            status="ready",
            chunk_count=len(chunks),
        )

        return {
            "id": document_id,
            "user_id": user_id,
            "thread_id": thread_id if user_id is not None else (thread_id or "global"),
            "filename": safe_name,
            "file_type": file_type,
            "file_size": len(content),
            "chunk_count": len(chunks),
            "status": "ready",
            "deduplicated": False,
        }

    except EmbeddingError as error:
        update_document_status(
            document_id=document_id,
            status="failed",
            error_message=error.message,
        )
        raise
    except Exception as error:
        update_document_status(
            document_id=document_id,
            status="failed",
            error_message="Document processing failed.",
        )
        raise DocumentValidationError("Document processing failed.") from error
