
import json
import logging
import re

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from langchain_core.messages import HumanMessage, RemoveMessage
from langgraph.types import Command

from app.api.schemas import ChatRequest, ChatResponse
from app.auth.dependencies import get_current_user
from app.core.config import settings
from app.core.rate_limit import enforce_user_and_ip_rate_limit
from app.core.security import verify_csrf_and_origin
from app.database.db import (
    create_conversation,
    get_owned_conversation,
    get_conversations,
    update_conversation,
    update_conversation_title,
    rename_conversation,
    set_conversation_pinned,
    delete_conversation,
    get_documents,
    get_document_by_id,
    delete_document_record,
    get_approval_request,
    get_pending_approvals_for_thread,
    resolve_approval_request,
    get_action_logs,
)
from app.database.models import User
from app.rag.embeddings import EmbeddingError
from app.rag.processor import DocumentValidationError, process_and_store_document

router = APIRouter()
logger = logging.getLogger("agentic_chatbot")


class EditMessageRequest(BaseModel):
    thread_id: str
    message_index: int
    message: str
    user_message_index: int | None = None


class RegenerateRequest(BaseModel):
    thread_id: str


class RenameConversationRequest(BaseModel):
    title: str = Field(min_length=1, max_length=80)


class PinConversationRequest(BaseModel):
    is_pinned: bool


class ApprovalDecisionRequest(BaseModel):
    thread_id: str
    decision: str = Field(pattern="^(approved|rejected)$")
    reason: str | None = Field(default=None, max_length=300)


def make_title(message: str) -> str:
    """Generate a compact title from the first user prompt."""

    text = re.sub(r"\s+", " ", message).strip()

    text = re.sub(
        r"^(please|can you|could you|help me|i want to|i need to)\s+",
        "",
        text,
        flags=re.I,
    )

    if not text:
        return "New Chat"

    return text[:57].rstrip(" .,:;!?-") + (
        "…" if len(text) > 57 else ""
    )


def _require_owned_thread(thread_id: str, user_id: str) -> dict:
    """Verify the thread exists and belongs to the authenticated user."""
    conv = get_owned_conversation(thread_id, user_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conv


def update_conversation_details(thread_id: str, message: str, user_id: str):
    current = get_owned_conversation(thread_id, user_id)
    if not current:
        return

    if current.get("title") == "New Chat" or not current.get("title"):
        update_conversation_title(
            thread_id,
            make_title(message),
            user_id=user_id,
        )
    else:
        update_conversation(thread_id, user_id=user_id)


def get_graph_config(thread_id: str, user_id: str | None = None):
    configurable: dict[str, str] = {"thread_id": thread_id}
    metadata: dict[str, str] = {"thread_id": thread_id}
    if user_id:
        configurable["user_id"] = user_id
        metadata["user_id"] = user_id
    return {
        "configurable": configurable,
        "metadata": metadata,
    }


def create_streaming_response(
    graph,
    thread_id: str,
    message: str | Command,
    user_id: str,
):
    config = get_graph_config(thread_id, user_id=user_id)
    stream_input = (
        message
        if isinstance(message, Command)
        else {"messages": [HumanMessage(content=message)]}
    )

    def generate_response():

        announced_tools = set()
        in_think_block = False
        pending_tag_buffer = ""

        def filter_stream_text(chunk_text: str) -> str:
            nonlocal in_think_block, pending_tag_buffer
            text_buf = pending_tag_buffer + chunk_text
            pending_tag_buffer = ""
            output_parts: list[str] = []

            while text_buf:
                if in_think_block:
                    end_idx = text_buf.lower().find("</think>")
                    if end_idx != -1:
                        text_buf = text_buf[end_idx + len("</think>") :]
                        in_think_block = False
                    else:
                        # Keep a small suffix in case </think> spans chunks.
                        if len(text_buf) > 8:
                            pending_tag_buffer = text_buf[-8:]
                        else:
                            pending_tag_buffer = text_buf
                        text_buf = ""
                else:
                    start_idx = text_buf.lower().find("<think>")
                    if start_idx != -1:
                        output_parts.append(text_buf[:start_idx])
                        text_buf = text_buf[start_idx + len("<think>") :]
                        in_think_block = True
                    else:
                        # Hold back potential partial "<think>" prefix at chunk end.
                        partial_idx = text_buf.rfind("<")
                        if partial_idx != -1 and "<think>".startswith(text_buf[partial_idx:].lower()):
                            output_parts.append(text_buf[:partial_idx])
                            pending_tag_buffer = text_buf[partial_idx:]
                        else:
                            output_parts.append(text_buf)
                        text_buf = ""

            return "".join(output_parts)

        def send_event(data):
            return f"data: {json.dumps(data)}\n\n"

        try:
            for event in graph.stream(
                stream_input,
                config=config,
                stream_mode=["messages", "custom"],
            ):

                if not isinstance(event, tuple):
                    continue

                mode, data = event

                # 1. Handle custom events from graph nodes.
                if mode == "custom":

                    if not isinstance(data, dict):
                        continue

                    payload = {
                        "status": data.get("status", "working"),
                        "message": data.get("message", ""),
                        "thread_id": thread_id,
                    }
                    if data.get("tool"):
                        payload["tool"] = data["tool"]
                    if data.get("approval") is not None:
                        payload["approval"] = data["approval"]
                    if data.get("citations") is not None:
                        payload["citations"] = data["citations"]

                    yield send_event(payload)

                    continue

                # 2. Handle message streaming.
                if mode == "messages":

                    message_chunk, metadata = data

                    node_name = metadata.get(
                        "langgraph_node",
                        "",
                    )

                    # 3. Handle AI Chatbot node.
                    if node_name == "chatbot":

                        # Detect tool calls.
                        tool_call_chunks = getattr(
                            message_chunk,
                            "tool_call_chunks",
                            [],
                        ) or []

                        for tool_chunk in tool_call_chunks:

                            tool_name = tool_chunk.get("name")

                            if (
                                tool_name
                                and tool_name not in announced_tools
                            ):

                                announced_tools.add(tool_name)

                                yield send_event({
                                    "status": "tool_started",
                                    "tool": tool_name,
                                    "message": f"Running {tool_name}...",
                                    "thread_id": thread_id,
                                })

                        # Stream only non-tool, non-reasoning AI text.
                        if tool_call_chunks:
                            continue

                        content = message_chunk.content

                        if isinstance(content, str) and content:
                            clean_token = filter_stream_text(content)
                            if clean_token:
                                yield send_event({
                                    "token": clean_token,
                                    "thread_id": thread_id,
                                })

                        elif isinstance(content, list):

                            for part in content:

                                if (
                                    isinstance(part, dict)
                                    and part.get("type") == "text"
                                    and part.get("text")
                                ):
                                    clean_token = filter_stream_text(part["text"])
                                    if clean_token:
                                        yield send_event({
                                            "token": clean_token,
                                            "thread_id": thread_id,
                                        })

                    # 4. Handle ToolNode execution results.
                    elif node_name == "tools":

                        tool_name = getattr(
                            message_chunk,
                            "name",
                            None,
                        ) or "tool"

                        announced_tools.discard(tool_name)

                        yield send_event({
                            "status": "tool_completed",
                            "tool": tool_name,
                            "message": f"{tool_name} completed.",
                            "thread_id": thread_id,
                        })

            # 5. Update conversation title and timestamp.
            if isinstance(message, str):
                update_conversation_details(
                    thread_id,
                    message,
                    user_id=user_id,
                )
            else:
                update_conversation(thread_id, user_id=user_id)

            # 6. Finish SSE stream.
            yield "data: [DONE]\n\n"

        except Exception:

            logger.exception(
                "Streaming error for thread_id=%s",
                thread_id,
            )

            yield send_event({
                "error": "Streaming response failed. Please try again.",
                "thread_id": thread_id,
            })

    return StreamingResponse(
        generate_response(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


def remove_messages_from_state(graph, config, messages):

    removals = [
        RemoveMessage(id=message.id)
        for message in messages
        if message.id is not None
    ]

    if len(removals) != len(messages):
        raise HTTPException(
            status_code=500,
            detail="Could not safely update conversation messages",
        )

    if removals:
        graph.update_state(
            config,
            {"messages": removals},
        )


@router.post("/chat", response_model=ChatResponse, dependencies=[Depends(verify_csrf_and_origin)])
def chat(
    request: ChatRequest,
    app_request: Request,
    current_user: User = Depends(get_current_user),
):
    enforce_user_and_ip_rate_limit(
        app_request,
        scope="chat",
        user_id=current_user.id,
        max_requests=settings.CHAT_RATE_LIMIT_MAX,
        window_seconds=settings.CHAT_RATE_LIMIT_WINDOW_SECONDS,
    )

    if not request.message.strip():
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty",
        )

    if request.thread_id:
        _require_owned_thread(request.thread_id, current_user.id)
        thread_id = request.thread_id
    else:
        thread_id = create_conversation(user_id=current_user.id)

    try:
        result = app_request.app.state.graph.invoke(
            {
                "messages": [
                    HumanMessage(content=request.message)
                ]
            },
            config=get_graph_config(thread_id, user_id=current_user.id),
        )

        update_conversation_details(
            thread_id,
            request.message,
            user_id=current_user.id,
        )

        return ChatResponse(
            response=result["messages"][-1].content,
            thread_id=thread_id,
        )

    except HTTPException:
        raise

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail="Chat processing failed",
        ) from error


@router.post("/conversations", dependencies=[Depends(verify_csrf_and_origin)])
async def new_conversation(current_user: User = Depends(get_current_user)):

    try:
        return {
            "thread_id": create_conversation(user_id=current_user.id),
            "message": "New conversation created successfully",
        }

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail="Could not create conversation",
        ) from error


@router.get("/conversations")
async def list_conversations(
    sort: str = Query(
        "recent",
        pattern="^(recent|oldest)$",
    ),
    current_user: User = Depends(get_current_user),
):

    try:
        return {
            "conversations": get_conversations(
                sort=sort,
                user_id=current_user.id,
            )
        }

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail="Could not fetch conversations",
        ) from error


@router.get("/conversations/search")
def search_conversations(
    app_request: Request,
    q: str = Query("", max_length=200),
    sort: str = Query(
        "recent",
        pattern="^(recent|oldest)$",
    ),
    current_user: User = Depends(get_current_user),
):
    """Search conversation titles and checkpointed message text."""
    enforce_user_and_ip_rate_limit(
        app_request,
        scope="search",
        user_id=current_user.id,
        max_requests=settings.SEARCH_RATE_LIMIT_MAX,
        window_seconds=settings.SEARCH_RATE_LIMIT_WINDOW_SECONDS,
    )

    rows = get_conversations(sort=sort, user_id=current_user.id)
    term = q.strip().casefold()

    if not term:
        return {"conversations": rows}

    graph = app_request.app.state.graph
    matches = []

    for row in rows:

        title_match = term in (row[1] or "").casefold()
        message_match = False

        if not title_match:

            try:
                state = graph.get_state(
                    get_graph_config(row[0], user_id=current_user.id)
                )

                messages = (
                    (state.values or {}).get("messages", [])
                )

                for msg in messages:

                    content = msg.content

                    if (
                        isinstance(content, str)
                        and term in content.casefold()
                    ):
                        message_match = True
                        break

                    if isinstance(content, list):

                        text_content = " ".join(
                            str(part.get("text", ""))
                            for part in content
                            if isinstance(part, dict)
                        )

                        if term in text_content.casefold():
                            message_match = True
                            break

            except Exception:
                # Chats without checkpoints remain searchable by title.
                pass

        if title_match or message_match:
            matches.append(row)

    return {"conversations": matches}


@router.get("/conversations/{thread_id}")
def get_conversation_history(
    thread_id: str,
    app_request: Request,
    current_user: User = Depends(get_current_user),
):
    _require_owned_thread(thread_id, current_user.id)

    try:
        state = app_request.app.state.graph.get_state(
            get_graph_config(thread_id, user_id=current_user.id)
        )

        if not state.values:
            raise HTTPException(
                status_code=404,
                detail="Conversation not found",
            )

        history = []
        for msg in state.values.get("messages", []):
            if msg.type in ("tool", "system"):
                continue
            if getattr(msg, "tool_calls", None):
                continue
            raw_content = msg.content
            if isinstance(raw_content, str):
                cleaned = re.sub(r"<think>[\s\S]*?</think>", "", raw_content, flags=re.IGNORECASE)
                cleaned = re.sub(r"<think>[\s\S]*$", "", cleaned, flags=re.IGNORECASE).strip()
                if not cleaned:
                    continue
                history.append({"role": msg.type, "content": cleaned})
            else:
                history.append({"role": msg.type, "content": raw_content})

        return {
            "thread_id": thread_id,
            "messages": history,
        }

    except HTTPException:
        raise

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail="Could not fetch conversation history",
        ) from error


@router.patch("/conversations/{thread_id}", dependencies=[Depends(verify_csrf_and_origin)])
async def rename_chat(
    thread_id: str,
    request: RenameConversationRequest,
    current_user: User = Depends(get_current_user),
):

    title = re.sub(
        r"\s+",
        " ",
        request.title,
    ).strip()

    if not title:
        raise HTTPException(
            status_code=400,
            detail="Title cannot be empty",
        )

    if not rename_conversation(thread_id, title, user_id=current_user.id):
        raise HTTPException(
            status_code=404,
            detail="Conversation not found",
        )

    return {
        "thread_id": thread_id,
        "title": title,
    }


@router.patch("/conversations/{thread_id}/pin", dependencies=[Depends(verify_csrf_and_origin)])
async def pin_chat(
    thread_id: str,
    request: PinConversationRequest,
    current_user: User = Depends(get_current_user),
):

    if not set_conversation_pinned(
        thread_id,
        request.is_pinned,
        user_id=current_user.id,
    ):
        raise HTTPException(
            status_code=404,
            detail="Conversation not found",
        )

    return {
        "thread_id": thread_id,
        "is_pinned": request.is_pinned,
    }


@router.delete("/conversations/{thread_id}", dependencies=[Depends(verify_csrf_and_origin)])
async def delete_chat(
    thread_id: str,
    current_user: User = Depends(get_current_user),
):

    if not delete_conversation(thread_id, user_id=current_user.id):
        raise HTTPException(
            status_code=404,
            detail="Conversation not found",
        )

    return {
        "thread_id": thread_id,
        "deleted": True,
    }


@router.post("/chat/stream", dependencies=[Depends(verify_csrf_and_origin)])
def stream_chat(
    request: ChatRequest,
    app_request: Request,
    current_user: User = Depends(get_current_user),
):
    enforce_user_and_ip_rate_limit(
        app_request,
        scope="chat",
        user_id=current_user.id,
        max_requests=settings.CHAT_RATE_LIMIT_MAX,
        window_seconds=settings.CHAT_RATE_LIMIT_WINDOW_SECONDS,
    )

    if not request.message.strip():
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty",
        )

    if request.thread_id:
        _require_owned_thread(request.thread_id, current_user.id)
        thread_id = request.thread_id
    else:
        thread_id = create_conversation(user_id=current_user.id)

    return create_streaming_response(
        app_request.app.state.graph,
        thread_id,
        request.message,
        user_id=current_user.id,
    )


@router.post("/chat/edit/stream", dependencies=[Depends(verify_csrf_and_origin)])
def edit_message(
    request: EditMessageRequest,
    app_request: Request,
    current_user: User = Depends(get_current_user),
):
    enforce_user_and_ip_rate_limit(
        app_request,
        scope="chat",
        user_id=current_user.id,
        max_requests=settings.CHAT_RATE_LIMIT_MAX,
        window_seconds=settings.CHAT_RATE_LIMIT_WINDOW_SECONDS,
    )

    if not request.message.strip():
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty",
        )

    _require_owned_thread(request.thread_id, current_user.id)

    graph = app_request.app.state.graph
    config = get_graph_config(request.thread_id, user_id=current_user.id)

    try:
        state = graph.get_state(config)

        if not state.values:
            raise HTTPException(
                status_code=404,
                detail="Conversation not found",
            )

        messages = state.values.get("messages", [])
        index = request.message_index

        if request.user_message_index is not None:
            human_indices = [
                i for i, msg in enumerate(messages) if msg.type == "human"
            ]
            if (
                request.user_message_index < 0
                or request.user_message_index >= len(human_indices)
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid user message index",
                )
            index = human_indices[request.user_message_index]
        elif (
            index < 0
            or index >= len(messages)
            or messages[index].type != "human"
        ):
            raise HTTPException(
                status_code=400,
                detail="Invalid user message index",
            )

        remove_messages_from_state(
            graph,
            config,
            messages[index:],
        )

        return create_streaming_response(
            graph,
            request.thread_id,
            request.message.strip(),
            user_id=current_user.id,
        )

    except HTTPException:
        raise

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail="Could not edit message",
        ) from error


@router.post("/chat/regenerate/stream", dependencies=[Depends(verify_csrf_and_origin)])
def regenerate_response(
    request: RegenerateRequest,
    app_request: Request,
    current_user: User = Depends(get_current_user),
):
    enforce_user_and_ip_rate_limit(
        app_request,
        scope="chat",
        user_id=current_user.id,
        max_requests=settings.CHAT_RATE_LIMIT_MAX,
        window_seconds=settings.CHAT_RATE_LIMIT_WINDOW_SECONDS,
    )
    _require_owned_thread(request.thread_id, current_user.id)

    graph = app_request.app.state.graph
    config = get_graph_config(request.thread_id, user_id=current_user.id)

    try:
        state = graph.get_state(config)

        if not state.values:
            raise HTTPException(
                status_code=404,
                detail="Conversation not found",
            )

        messages = state.values.get("messages", [])

        user_index = next(
            (
                index
                for index in range(len(messages) - 1, -1, -1)
                if messages[index].type == "human"
            ),
            None,
        )

        if user_index is None:
            raise HTTPException(
                status_code=400,
                detail="No user message found to regenerate",
            )

        original_message = messages[user_index].content

        if not isinstance(original_message, str):
            raise HTTPException(
                status_code=400,
                detail="Cannot regenerate this message type",
            )

        remove_messages_from_state(
            graph,
            config,
            messages[user_index:],
        )

        return create_streaming_response(
            graph,
            request.thread_id,
            original_message,
            user_id=current_user.id,
        )

    except HTTPException:
        raise

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail="Could not regenerate response",
        ) from error


# =====================================================
# RAG DOCUMENT MANAGEMENT ENDPOINTS
# =====================================================


@router.post("/documents/upload", dependencies=[Depends(verify_csrf_and_origin)])
def upload_document(
    app_request: Request,
    file: UploadFile = File(...),
    thread_id: str | None = Form(None),
    current_user: User = Depends(get_current_user),
):
    """Validate, extract, chunk, embed, and store an uploaded document."""
    enforce_user_and_ip_rate_limit(
        app_request,
        scope="upload",
        user_id=current_user.id,
        max_requests=settings.UPLOAD_RATE_LIMIT_MAX,
        window_seconds=settings.UPLOAD_RATE_LIMIT_WINDOW_SECONDS,
    )

    if thread_id:
        _require_owned_thread(thread_id, current_user.id)

    try:
        raw_bytes = file.file.read(settings.MAX_UPLOAD_BYTES + 1)
        if len(raw_bytes) > settings.MAX_UPLOAD_BYTES:
            max_mb = max(1, settings.MAX_UPLOAD_BYTES // (1024 * 1024))
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds maximum allowed size of {max_mb} MB.",
            )
        result = process_and_store_document(
            filename=file.filename or "",
            content=raw_bytes,
            thread_id=thread_id,
            user_id=current_user.id,
        )
        return result
    except HTTPException:
        raise
    except DocumentValidationError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except EmbeddingError as error:
        raise HTTPException(status_code=503, detail=error.message) from error
    except Exception as error:
        logger.exception("Unexpected document upload error")
        raise HTTPException(
            status_code=500,
            detail="Could not process uploaded document.",
        ) from error


@router.get("/documents")
async def list_documents(
    thread_id: str | None = Query(None),
    current_user: User = Depends(get_current_user),
):
    """List uploaded documents scoped to the authenticated user."""
    if thread_id:
        _require_owned_thread(thread_id, current_user.id)

    try:
        return {
            "documents": get_documents(
                thread_id=thread_id,
                user_id=current_user.id,
            )
        }
    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail="Could not fetch documents.",
        ) from error


@router.get("/documents/{document_id}")
async def get_document_details(
    document_id: str,
    current_user: User = Depends(get_current_user),
):
    """Return metadata for a single document owned by the authenticated user."""
    doc = get_document_by_id(document_id, user_id=current_user.id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"document": doc}


@router.delete("/documents/{document_id}", dependencies=[Depends(verify_csrf_and_origin)])
async def delete_document(
    document_id: str,
    thread_id: str | None = Query(None),
    current_user: User = Depends(get_current_user),
):
    """Delete an uploaded document and its vector chunks."""
    if thread_id:
        _require_owned_thread(thread_id, current_user.id)

    if not delete_document_record(
        document_id=document_id,
        thread_id=thread_id,
        user_id=current_user.id,
    ):
        raise HTTPException(
            status_code=404,
            detail="Document not found",
        )
    return {"document_id": document_id, "deleted": True}


# =====================================================
# HUMAN-IN-THE-LOOP APPROVAL & ACTION LOG ENDPOINTS
# =====================================================


@router.get("/conversations/{thread_id}/pending-approval")
async def get_pending_approval(
    thread_id: str,
    app_request: Request,
    current_user: User = Depends(get_current_user),
):
    """Return any pending HITL approval for the owned thread, if the graph is paused."""
    _require_owned_thread(thread_id, current_user.id)

    try:
        pending = get_pending_approvals_for_thread(
            thread_id,
            user_id=current_user.id,
        )
        if not pending:
            return {"pending_approval": None}

        latest = pending[0]
        try:
            args = json.loads(latest["arguments_json"])
        except Exception:
            args = {}

        return {
            "pending_approval": {
                "id": latest["id"],
                "thread_id": latest["thread_id"],
                "tool_name": latest["tool_name"],
                "tool_call_id": latest["tool_call_id"],
                "arguments": args,
                "summary": latest["summary"],
                "status": latest["status"],
                "created_at": latest["created_at"],
            }
        }
    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail="Could not check pending approvals.",
        ) from error


@router.post("/approvals/{approval_id}/decision", dependencies=[Depends(verify_csrf_and_origin)])
def submit_approval_decision(
    approval_id: str,
    request: ApprovalDecisionRequest,
    app_request: Request,
    current_user: User = Depends(get_current_user),
):
    """Validate and record a human approval/rejection, then stream the resumed graph."""
    _require_owned_thread(request.thread_id, current_user.id)

    existing = get_approval_request(approval_id, user_id=current_user.id)
    if not existing:
        raise HTTPException(
            status_code=404,
            detail="Approval request not found",
        )

    if existing["thread_id"] != request.thread_id:
        raise HTTPException(
            status_code=403,
            detail="Approval request does not belong to this conversation",
        )

    if existing["status"] != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Approval request has already been {existing['status']}.",
        )

    resolved = resolve_approval_request(
        approval_id=approval_id,
        thread_id=request.thread_id,
        decision=request.decision,
        reason=request.reason,
        user_id=current_user.id,
    )
    if not resolved:
        raise HTTPException(
            status_code=409,
            detail="Approval request could not be resolved or was already processed.",
        )

    resume_command = Command(
        resume={
            "approval_id": approval_id,
            "decision": request.decision,
            "reason": request.reason,
        }
    )

    return create_streaming_response(
        app_request.app.state.graph,
        request.thread_id,
        resume_command,
        user_id=current_user.id,
    )


@router.get("/action-logs")
async def list_action_logs(
    thread_id: str | None = Query(None),
    current_user: User = Depends(get_current_user),
):
    """List sensitive-action audit logs scoped to the authenticated user."""
    if thread_id:
        _require_owned_thread(thread_id, current_user.id)
    return {
        "action_logs": get_action_logs(
            user_id=current_user.id,
            thread_id=thread_id,
        )
    }
