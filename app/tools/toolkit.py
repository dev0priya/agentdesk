
from langgraph.prebuilt import ToolNode

from app.tools.calculator import calculator
from app.tools.web_search import internet_search
from app.tools.protected_actions import (
    execute_sensitive_action,
    delete_uploaded_document,
)


# Register all available tools.
tools = [
    calculator,
    internet_search,
    execute_sensitive_action,
    delete_uploaded_document,
]

# Create LangGraph ToolNode.
tool_node = ToolNode(tools)
