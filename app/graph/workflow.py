
from langgraph.graph import StateGraph, START, END
from langgraph.prebuilt import tools_condition

from app.graph.state import ChatState
from app.graph.nodes import (
    router_node,
    web_search_node,
    rag_retrieval_node,
    approval_gate_node,
    chatbot,
)
from app.tools.toolkit import tool_node


def route_question(state: ChatState):
    route = state.get("route", "normal")

    if route == "web_search":
        return "web_search"

    if route == "rag":
        return "rag_retrieval"

    return "normal"


def route_after_approval(state: ChatState):
    if state.get("approval_decision") == "approved":
        return "tools"
    return "chatbot"


def build_graph(checkpointer):

    builder = StateGraph(ChatState)

    # Register nodes
    builder.add_node("router", router_node)
    builder.add_node("web_search", web_search_node)
    builder.add_node("rag_retrieval", rag_retrieval_node)
    builder.add_node("chatbot", chatbot)
    builder.add_node("approval_gate", approval_gate_node)
    builder.add_node("tools", tool_node)

    # Initial routing
    builder.add_edge(START, "router")

    builder.add_conditional_edges(
        "router",
        route_question,
        {
            "normal": "chatbot",
            "web_search": "web_search",
            "rag_retrieval": "rag_retrieval",
        },
    )

    # Retrieval & search paths
    builder.add_edge("web_search", "chatbot")
    builder.add_edge("rag_retrieval", "chatbot")

    # Chatbot decides whether tools are required
    builder.add_conditional_edges(
        "chatbot",
        tools_condition,
        {
            "tools": "approval_gate",
            END: END,
        },
    )

    # Approval gate routes to ToolNode if approved, or back to chatbot if rejected
    builder.add_conditional_edges(
        "approval_gate",
        route_after_approval,
        {
            "tools": "tools",
            "chatbot": "chatbot",
        },
    )

    # After tool execution, return to chatbot
    builder.add_edge("tools", "chatbot")

    # Preserve existing checkpointing
    return builder.compile(checkpointer=checkpointer)
