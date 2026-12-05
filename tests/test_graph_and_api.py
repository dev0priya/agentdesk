import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.api.routes import router
from app.auth.routes import router as auth_router
from app.core.config import settings
from app.core.rate_limit import api_rate_limiter, auth_rate_limiter
from app.database.db import initialize_database, create_conversation
from app.graph import nodes
from app.graph.workflow import build_graph


class FakeLLM:
    """Deterministic fake LLM for testing graph flows without network calls."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def invoke(self, messages, **kwargs):
        self.calls.append(messages)
        return self.handler(messages, len(self.calls))


# =====================================================
# LANGGRAPH WORKFLOW TESTS
# =====================================================


def test_graph_no_tool_response(monkeypatch):
    fake_router_llm = FakeLLM(
        lambda msgs, n: AIMessage(content='{"route": "normal", "reason": "general"}')
    )
    fake_chat_llm = FakeLLM(
        lambda msgs, n: AIMessage(content="Hello! How can I help?")
    )

    monkeypatch.setattr(nodes, "llm", fake_router_llm)
    monkeypatch.setattr(nodes, "llm_with_tools", fake_chat_llm)

    graph = build_graph(checkpointer=None)
    result = graph.invoke({"messages": [HumanMessage(content="Say hello")]})

    assert result["messages"][-1].content == "Hello! How can I help?"
    assert len(fake_chat_llm.calls) == 1


def test_graph_calculator_tool_call(monkeypatch):
    def chat_handler(messages, call_num):
        if call_num == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_calc_1",
                        "name": "calculator",
                        "args": {"expression": "25 + 5"},
                    }
                ],
            )
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        assert len(tool_msgs) == 1
        assert tool_msgs[0].content == "30"
        return AIMessage(content="25 + 5 equals 30.")

    fake_router_llm = FakeLLM(
        lambda msgs, n: AIMessage(content='{"route": "normal", "reason": "math"}')
    )
    fake_chat_llm = FakeLLM(chat_handler)

    monkeypatch.setattr(nodes, "llm", fake_router_llm)
    monkeypatch.setattr(nodes, "llm_with_tools", fake_chat_llm)

    graph = build_graph(checkpointer=None)
    result = graph.invoke({"messages": [HumanMessage(content="What is 25 + 5?")]})

    assert result["messages"][-1].content == "25 + 5 equals 30."
    assert len(fake_chat_llm.calls) == 2


def test_graph_multiple_tool_calls_in_one_message(monkeypatch):
    def chat_handler(messages, call_num):
        if call_num == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_1",
                        "name": "calculator",
                        "args": {"expression": "25 + 5"},
                    },
                    {
                        "id": "call_2",
                        "name": "calculator",
                        "args": {"expression": "100 / 4"},
                    },
                ],
            )
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        assert [m.content for m in tool_msgs] == ["30", "25.0"]
        return AIMessage(content="The results are 30 and 25.0.")

    fake_router_llm = FakeLLM(
        lambda msgs, n: AIMessage(content='{"route": "normal", "reason": "math"}')
    )
    fake_chat_llm = FakeLLM(chat_handler)

    monkeypatch.setattr(nodes, "llm", fake_router_llm)
    monkeypatch.setattr(nodes, "llm_with_tools", fake_chat_llm)

    graph = build_graph(checkpointer=None)
    result = graph.invoke(
        {"messages": [HumanMessage(content="Compute 25 + 5 and 100 / 4")]}
    )

    assert result["messages"][-1].content == "The results are 30 and 25.0."


def test_graph_tool_error_returned_to_chatbot(monkeypatch):
    def chat_handler(messages, call_num):
        if call_num == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_err",
                        "name": "calculator",
                        "args": {"expression": "10 / 0"},
                    }
                ],
            )
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        assert len(tool_msgs) == 1
        err_payload = json.loads(tool_msgs[0].content)
        assert err_payload["error_type"] == "division_by_zero"
        return AIMessage(content="You cannot divide by zero.")

    fake_router_llm = FakeLLM(
        lambda msgs, n: AIMessage(content='{"route": "normal", "reason": "math"}')
    )
    fake_chat_llm = FakeLLM(chat_handler)

    monkeypatch.setattr(nodes, "llm", fake_router_llm)
    monkeypatch.setattr(nodes, "llm_with_tools", fake_chat_llm)

    graph = build_graph(checkpointer=None)
    result = graph.invoke({"messages": [HumanMessage(content="What is 10 / 0?")]})

    assert result["messages"][-1].content == "You cannot divide by zero."


def test_graph_eliminates_duplicate_web_search(monkeypatch):
    search_calls = []

    def fake_web_search(query, max_results=5):
        search_calls.append(query)
        return [
            {
                "title": "Latest Python News",
                "url": "https://python.org/news",
                "domain": "python.org",
                "content": "Python news content.",
                "score": 0.9,
                "published_date": "2026-02-01",
            }
        ]

    used_no_search_llm = {"called": False}

    def no_search_handler(messages, call_num):
        used_no_search_llm["called"] = True
        system_msg = messages[0].content
        assert "WEB SEARCH RESULTS:" in system_msg
        assert "https://python.org/news" in system_msg
        return AIMessage(content="Here is the latest Python news.")

    fake_no_search_llm = FakeLLM(no_search_handler)
    fake_with_tools_llm = FakeLLM(
        lambda msgs, n: (_ for _ in ()).throw(
            AssertionError("llm_with_tools should not be called after web_search_node")
        )
    )

    monkeypatch.setattr(nodes, "web_search", fake_web_search)
    monkeypatch.setattr(nodes, "llm_without_search", fake_no_search_llm)
    monkeypatch.setattr(nodes, "llm_with_tools", fake_with_tools_llm)

    graph = build_graph(checkpointer=None)
    result = graph.invoke(
        {"messages": [HumanMessage(content="What is the latest Python news?")]}
    )

    assert len(search_calls) == 1
    assert used_no_search_llm["called"] is True
    assert result["messages"][-1].content == "Here is the latest Python news."


def test_graph_web_search_node_failure_does_not_crash(monkeypatch):
    from app.tools.web_search import WebSearchError

    def failing_web_search(query, max_results=5):
        raise WebSearchError("Web search timed out.", error_type="timeout")

    def no_search_handler(messages, call_num):
        assert "Web search timed out." in messages[0].content
        return AIMessage(content="Search timed out, please try again.")

    monkeypatch.setattr(nodes, "web_search", failing_web_search)
    monkeypatch.setattr(nodes, "llm_without_search", FakeLLM(no_search_handler))

    graph = build_graph(checkpointer=None)
    result = graph.invoke(
        {"messages": [HumanMessage(content="What is the latest news today?")]}
    )

    assert result["messages"][-1].content == "Search timed out, please try again."


def test_graph_tool_loop_guard(monkeypatch):
    monkeypatch.setattr(nodes, "MAX_TOOL_ITERATIONS", 2)

    fake_base_llm = FakeLLM(
        lambda msgs, n: AIMessage(content="Stopping tool calls and answering.")
    )
    fake_with_tools = FakeLLM(
        lambda msgs, n: AIMessage(
            content="",
            tool_calls=[
                {
                    "id": f"call_{n}",
                    "name": "calculator",
                    "args": {"expression": "1 + 1"},
                }
            ],
        )
    )

    monkeypatch.setattr(nodes, "llm", fake_base_llm)
    monkeypatch.setattr(nodes, "llm_with_tools", fake_with_tools)

    # Bypass router LLM by using a non-search state directly in chatbot via graph
    # Router will call fake_base_llm first, then chatbot calls fake_with_tools twice,
    # then hits MAX_TOOL_ITERATIONS=2 and calls fake_base_llm.
    graph = build_graph(checkpointer=None)
    result = graph.invoke({"messages": [HumanMessage(content="Loop test")]})

    assert result["messages"][-1].content == "Stopping tool calls and answering."


def test_graph_llm_selected_internet_search(monkeypatch):
    search_calls = []

    def fake_web_search(query, max_results=5):
        search_calls.append(query)
        return [
            {
                "title": "LangGraph Docs",
                "url": "https://langchain.com/langgraph",
                "domain": "langchain.com",
                "content": "LangGraph documentation.",
                "score": 0.92,
                "published_date": None,
            }
        ]

    def chat_handler(messages, call_num):
        if call_num == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_search_1",
                        "name": "internet_search",
                        "args": {"query": "LangGraph docs"},
                    }
                ],
            )
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        assert len(tool_msgs) == 1
        assert "langchain.com" in tool_msgs[0].content
        return AIMessage(content="Found LangGraph docs.")

    monkeypatch.setattr("app.tools.web_search.web_search", fake_web_search)
    monkeypatch.setattr(
        nodes,
        "llm",
        FakeLLM(lambda msgs, n: AIMessage(content='{"route": "normal", "reason": "docs"}')),
    )
    monkeypatch.setattr(nodes, "llm_with_tools", FakeLLM(chat_handler))

    graph = build_graph(checkpointer=None)
    result = graph.invoke({"messages": [HumanMessage(content="Find LangGraph docs")]})

    assert len(search_calls) == 1
    assert result["messages"][-1].content == "Found LangGraph docs."


def test_graph_combined_search_and_calculator(monkeypatch):
    search_calls = []

    def fake_web_search(query, max_results=5):
        search_calls.append(query)
        return [
            {
                "title": "City Population",
                "url": "https://example.com/pop",
                "domain": "example.com",
                "content": "Population is 1000000.",
                "score": 0.9,
                "published_date": "2026-01-01",
            }
        ]

    def no_search_handler(messages, call_num):
        if call_num == 1:
            assert "WEB SEARCH RESULTS:" in messages[0].content
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_calc_after_search",
                        "name": "calculator",
                        "args": {"expression": "1000000 / 2"},
                    }
                ],
            )
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        assert len(tool_msgs) == 1
        assert tool_msgs[0].content == "500000.0"
        return AIMessage(content="Half of 1,000,000 is 500,000.")

    monkeypatch.setattr(nodes, "web_search", fake_web_search)
    monkeypatch.setattr(nodes, "llm_without_search", FakeLLM(no_search_handler))
    monkeypatch.setattr(
        nodes,
        "llm_with_tools",
        FakeLLM(
            lambda msgs, n: AIMessage(content="Half of 1,000,000 is 500,000.")
        ),
    )

    graph = build_graph(checkpointer=None)
    result = graph.invoke(
        {"messages": [HumanMessage(content="What is the current population divided by 2?")]}
    )

    assert len(search_calls) == 1
    assert result["messages"][-1].content == "Half of 1,000,000 is 500,000."


def test_api_edit_message_with_prior_tool_calls(tmp_path, monkeypatch):
    raw_messages = [
        HumanMessage(id="h1", content="25 + 5"),
        AIMessage(id="a1_tc", content="", tool_calls=[{"id": "t1", "name": "calculator", "args": {"expression": "25 + 5"}}]),
        ToolMessage(id="tm1", name="calculator", content="30", tool_call_id="t1"),
        AIMessage(id="a1", content="30"),
        HumanMessage(id="h2", content="Explain that"),
        AIMessage(id="a2", content="25 plus 5 is 30."),
    ]
    updated_calls = []

    class EditGraph:
        def get_state(self, config):
            return SimpleNamespace(values={"messages": raw_messages})

        def update_state(self, config, values):
            updated_calls.append(values["messages"])

        def stream(self, payload, config=None, stream_mode=None):
            yield ("messages", (SimpleNamespace(content="Updated reply", tool_call_chunks=[]), {"langgraph_node": "chatbot"}))
            yield ("custom", {"status": "completed", "message": "Done"})

    client, _, user_id = _create_test_app(tmp_path, monkeypatch, EditGraph())
    thread_id = create_conversation(user_id=user_id)

    # Frontend filtered index for "Explain that" is 2, while user_message_index is 1.
    resp = client.post(
        "/chat/edit/stream",
        json={
            "thread_id": thread_id,
            "message_index": 2,
            "user_message_index": 1,
            "message": "Explain it simply",
        },
    )
    assert resp.status_code == 200
    assert "Updated reply" in resp.text
    # Should remove h2 and a2 (indices 4 and 5 in raw_messages).
    assert [m.id for m in updated_calls[0]] == ["h2", "a2"]


# =====================================================
# API & SSE STREAMING TESTS
# =====================================================


def _create_test_app(tmp_path, monkeypatch, fake_graph):
    db_path = str(tmp_path / "test_api.db")
    monkeypatch.setattr("app.database.db.DB_PATH", db_path)
    monkeypatch.setattr(settings, "APP_ENV", "test")
    monkeypatch.setattr(settings, "JWT_SECRET", "test-jwt-secret-key-at-least-32-chars-long")
    auth_rate_limiter.reset()
    api_rate_limiter.reset()
    initialize_database()

    test_app = FastAPI()
    test_app.include_router(auth_router)
    test_app.include_router(router)
    test_app.state.graph = fake_graph
    client = TestClient(test_app)

    signup_resp = client.post(
        "/auth/signup",
        json={"email": "apitest@example.com", "password": "Password123"},
    )
    assert signup_resp.status_code == 201
    user_id = signup_resp.json()["id"]
    login_resp = client.post(
        "/auth/login",
        json={"email": "apitest@example.com", "password": "Password123"},
    )
    assert login_resp.status_code == 200
    client.headers.update(
        {"X-CSRF-Token": client.cookies.get(settings.CSRF_COOKIE_NAME) or ""}
    )
    return client, db_path, user_id


def test_api_conversations_and_chat(tmp_path, monkeypatch):
    class FakeGraph:
        def invoke(self, payload, config=None):
            return {"messages": [AIMessage(content="Mocked reply")]}

        def get_state(self, config):
            return SimpleNamespace(
                values={
                    "messages": [
                        HumanMessage(content="Hi"),
                        AIMessage(content="Mocked reply"),
                    ]
                }
            )

    client, _, user_id = _create_test_app(tmp_path, monkeypatch, FakeGraph())

    thread_id = create_conversation(user_id=user_id)

    list_resp = client.get("/conversations")
    assert list_resp.status_code == 200
    assert any(row[0] == thread_id for row in list_resp.json()["conversations"])

    chat_resp = client.post("/chat", json={"message": "Hi", "thread_id": thread_id})
    assert chat_resp.status_code == 200
    assert chat_resp.json()["response"] == "Mocked reply"

    empty_resp = client.post("/chat", json={"message": "   ", "thread_id": thread_id})
    assert empty_resp.status_code == 400

    hist_resp = client.get(f"/conversations/{thread_id}")
    assert hist_resp.status_code == 200
    assert len(hist_resp.json()["messages"]) == 2


def test_api_streaming_events(tmp_path, monkeypatch):
    class StreamingGraph:
        def stream(self, payload, config=None, stream_mode=None):
            yield ("custom", {"status": "started", "message": "AI processing started..."})
            yield (
                "messages",
                (
                    SimpleNamespace(
                        content="",
                        tool_call_chunks=[{"name": "calculator"}],
                    ),
                    {"langgraph_node": "chatbot"},
                ),
            )
            yield (
                "messages",
                (
                    SimpleNamespace(name="calculator", content="30"),
                    {"langgraph_node": "tools"},
                ),
            )
            yield (
                "messages",
                (
                    SimpleNamespace(content="30", tool_call_chunks=[]),
                    {"langgraph_node": "chatbot"},
                ),
            )
            yield ("custom", {"status": "completed", "message": "AI response generated successfully."})

    client, _, user_id = _create_test_app(tmp_path, monkeypatch, StreamingGraph())
    thread_id = create_conversation(user_id=user_id)

    resp = client.post(
        "/chat/stream",
        json={"message": "25 + 5", "thread_id": thread_id},
    )
    assert resp.status_code == 200
    body = resp.text
    assert '"status": "started"' in body
    assert '"status": "tool_started"' in body
    assert '"tool": "calculator"' in body
    assert '"status": "tool_completed"' in body
    assert '"token": "30"' in body
    assert '"status": "completed"' in body
    assert "data: [DONE]" in body


def test_api_streaming_error_event(tmp_path, monkeypatch):
    class FailingStreamGraph:
        def stream(self, payload, config=None, stream_mode=None):
            yield ("custom", {"status": "started", "message": "AI processing started..."})
            raise RuntimeError("Simulated LLM failure")

    client, _, user_id = _create_test_app(tmp_path, monkeypatch, FailingStreamGraph())
    thread_id = create_conversation(user_id=user_id)

    resp = client.post(
        "/chat/stream",
        json={"message": "Hello", "thread_id": thread_id},
    )
    assert resp.status_code == 200
    assert '"error": "Streaming response failed. Please try again."' in resp.text
    assert "Simulated LLM failure" not in resp.text
