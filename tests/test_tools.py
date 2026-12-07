import json
from unittest.mock import MagicMock

from app.tools.calculator import calculator
from app.tools.web_search import internet_search, web_search, WebSearchError


# =====================================================
# CALCULATOR TESTS
# =====================================================


def test_calculator_valid_arithmetic():
    assert calculator.invoke({"expression": "25 + 5"}) == "30"
    assert calculator.invoke({"expression": "(25 + 5) * 2"}) == "60"
    assert calculator.invoke({"expression": "100 / 4"}) == "25.0"
    assert calculator.invoke({"expression": "2 ** 5"}) == "32"
    assert calculator.invoke({"expression": "10 % 3"}) == "1"


def test_calculator_division_by_zero():
    for expr in ("10 / 0", "10 // 0", "10 % 0"):
        payload = json.loads(calculator.invoke({"expression": expr}))
        assert payload["error_type"] == "division_by_zero"
        assert "zero" in payload["error"].lower()


def test_calculator_invalid_expressions():
    for expr in ("", "   ", "2 + ", "abc", "x + 1", "__import__('os')"):
        payload = json.loads(calculator.invoke({"expression": expr}))
        assert "error" in payload
        assert payload["error_type"] == "invalid_expression"


def test_calculator_unsupported_operations():
    for expr in ("1 & 2", "1 << 2", "(-1) ** 0.5", "2 ** 101"):
        payload = json.loads(calculator.invoke({"expression": expr}))
        assert "error" in payload
        assert payload["error_type"] == "invalid_expression"


def test_calculator_invalid_input_type():
    payload = json.loads(calculator.func(123))  # type: ignore[arg-type]
    assert payload["error_type"] == "invalid_input_type"


# =====================================================
# INTERNET SEARCH TESTS
# =====================================================


def test_internet_search_success(monkeypatch):
    monkeypatch.setattr("app.tools.web_search.settings.TAVILY_API_KEY", "test-key")

    mock_client = MagicMock()
    mock_client.search.return_value = {
        "results": [
            {
                "title": "Python 3.13 Release",
                "url": "https://www.python.org/downloads/",
                "content": "Python release details.",
                "score": 0.95,
                "published_date": "2026-01-01",
            }
        ]
    }
    monkeypatch.setattr("app.tools.web_search.TavilyClient", lambda api_key: mock_client)

    raw = internet_search.invoke({"query": "Python release"})
    data = json.loads(raw)

    assert isinstance(data, list)
    assert len(data) == 1
    assert data[0]["domain"] == "python.org"
    assert data[0]["source_type"] == "official"
    assert data[0]["is_official_domain"] is True
    assert data[0]["url"] == "https://www.python.org/downloads/"


def test_internet_search_empty_results(monkeypatch):
    monkeypatch.setattr("app.tools.web_search.settings.TAVILY_API_KEY", "test-key")

    mock_client = MagicMock()
    mock_client.search.return_value = {"results": []}
    monkeypatch.setattr("app.tools.web_search.TavilyClient", lambda api_key: mock_client)

    data = json.loads(internet_search.invoke({"query": "obscure query"}))
    assert data["results"] == []
    assert "No search results" in data["message"]


def test_internet_search_invalid_api_key(monkeypatch):
    monkeypatch.setattr("app.tools.web_search.settings.TAVILY_API_KEY", "secret-bad-key")

    mock_client = MagicMock()
    mock_client.search.side_effect = RuntimeError("401 Unauthorized: invalid api key secret-bad-key")
    monkeypatch.setattr("app.tools.web_search.TavilyClient", lambda api_key: mock_client)

    data = json.loads(internet_search.invoke({"query": "news"}))
    assert data["error_type"] == "authentication_error"
    assert data["results"] == []
    assert "secret-bad-key" not in data["error"]


def test_internet_search_rate_limit(monkeypatch):
    monkeypatch.setattr("app.tools.web_search.settings.TAVILY_API_KEY", "test-key")

    mock_client = MagicMock()
    mock_client.search.side_effect = RuntimeError("429 Rate limit exceeded")
    monkeypatch.setattr("app.tools.web_search.TavilyClient", lambda api_key: mock_client)

    data = json.loads(internet_search.invoke({"query": "news"}))
    assert data["error_type"] == "rate_limit"
    assert data["results"] == []


def test_internet_search_timeout(monkeypatch):
    monkeypatch.setattr("app.tools.web_search.settings.TAVILY_API_KEY", "test-key")

    mock_client = MagicMock()
    mock_client.search.side_effect = TimeoutError("Request timed out")
    monkeypatch.setattr("app.tools.web_search.TavilyClient", lambda api_key: mock_client)

    data = json.loads(internet_search.invoke({"query": "news"}))
    assert data["error_type"] == "timeout"
    assert data["results"] == []


def test_internet_search_unexpected_response_structure(monkeypatch):
    monkeypatch.setattr("app.tools.web_search.settings.TAVILY_API_KEY", "test-key")

    mock_client = MagicMock()
    mock_client.search.return_value = {"results": "not-a-list"}
    monkeypatch.setattr("app.tools.web_search.TavilyClient", lambda api_key: mock_client)

    data = json.loads(internet_search.invoke({"query": "news"}))
    assert data["error_type"] == "invalid_response"
    assert data["results"] == []


def test_web_search_missing_api_key(monkeypatch):
    monkeypatch.setattr("app.tools.web_search.settings.TAVILY_API_KEY", None)

    try:
        web_search("hello")
        assert False, "Expected WebSearchError"
    except WebSearchError as err:
        assert err.error_type == "configuration_error"


def test_web_search_rejects_whitespace_and_placeholder_api_key(monkeypatch):
    for bad_key in ("   ", '""', "your-tavily-api-key", "placeholder-key"):
        monkeypatch.setattr("app.tools.web_search.settings.TAVILY_API_KEY", bad_key)
        try:
            web_search("hello")
            assert False, f"Expected WebSearchError for {bad_key!r}"
        except WebSearchError as err:
            assert err.error_type == "configuration_error"


def test_web_search_strips_quotes_and_whitespace_from_api_key(monkeypatch):
    captured = {}
    monkeypatch.setattr("app.tools.web_search.settings.TAVILY_API_KEY", '  "tvly-clean-key"  ')

    mock_client = MagicMock()
    mock_client.search.return_value = {"results": []}

    def fake_client(api_key):
        captured["api_key"] = api_key
        return mock_client

    monkeypatch.setattr("app.tools.web_search.TavilyClient", fake_client)
    assert web_search("latest news") == []
    assert captured["api_key"] == "tvly-clean-key"


def test_internet_search_403_authentication_failure(monkeypatch):
    monkeypatch.setattr("app.tools.web_search.settings.TAVILY_API_KEY", "tvly-bad-key")

    class InvalidAPIKeyError(Exception):
        pass

    mock_client = MagicMock()
    mock_client.search.side_effect = InvalidAPIKeyError("403 Forbidden")
    monkeypatch.setattr("app.tools.web_search.TavilyClient", lambda api_key: mock_client)

    data = json.loads(internet_search.invoke({"query": "news"}))
    assert data["error_type"] == "authentication_error"
    assert "Web search authentication failed" in data["error"]
    assert "tvly-bad-key" not in data["error"]
