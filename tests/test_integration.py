from langchain_core.messages import HumanMessage
from app.graph.workflow import build_graph


def test_chatbot_graph_response():
    graph = build_graph(checkpointer=None)

    result = graph.invoke(
        {
            "messages": [
                HumanMessage(content="Reply with only: Hello")
            ]
        }
    )

    assert "messages" in result
    assert len(result["messages"]) >= 2
    assert result["messages"][-1].content.strip() != ""