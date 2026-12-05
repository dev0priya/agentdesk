
from typing import Annotated, TypedDict, Any

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class ChatState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    search_results: list[dict[str, Any]]
    search_performed: bool
    search_error: str | None
    rag_results: list[dict[str, Any]]
    rag_performed: bool
    rag_error: str | None
    approval_decision: str | None
    route: str
    route_reason: str
