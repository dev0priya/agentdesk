
import json
import logging
from urllib.parse import urlparse

from tavily import TavilyClient
from langchain_core.tools import tool

from app.core.config import settings
from app.tools.source_evaluator import evaluate_search_results


logger = logging.getLogger("agentic_chatbot")


class WebSearchError(Exception):
    """Sanitized error raised when web search fails."""

    def __init__(self, message: str, error_type: str = "search_error"):
        self.message = message
        self.error_type = error_type
        super().__init__(message)


def _classify_search_exception(error: Exception) -> WebSearchError:
    """Map provider/network exceptions to safe, structured WebSearchError."""
    raw = str(error).lower()
    exc_name = type(error).__name__.lower()

    if (
        "invalidapikey" in exc_name
        or "unauthorized" in raw
        or "invalid api key" in raw
        or "api key" in raw
        or "401" in raw
        or "403" in raw
    ):
        return WebSearchError(
            "Web search authentication failed. Please check the search configuration.",
            error_type="authentication_error",
        )

    if (
        "usagelimit" in exc_name
        or "ratelimit" in exc_name
        or "rate limit" in raw
        or "usage limit" in raw
        or "quota" in raw
        or "429" in raw
    ):
        return WebSearchError(
            "Web search rate limit exceeded. Please try again later.",
            error_type="rate_limit",
        )

    if (
        isinstance(error, TimeoutError)
        or "timeout" in exc_name
        or "timeout" in raw
        or "timed out" in raw
    ):
        return WebSearchError(
            "Web search timed out. Please try again.",
            error_type="timeout",
        )

    if (
        isinstance(error, ConnectionError)
        or "connection" in exc_name
        or "connection" in raw
        or "network" in raw
    ):
        return WebSearchError(
            "Could not reach the web search service due to a network error.",
            error_type="network_error",
        )

    return WebSearchError(
        "Web search failed due to an external service error.",
        error_type="api_error",
    )


def _get_tavily_api_key() -> str:
    raw = (settings.TAVILY_API_KEY or "").strip().strip('"').strip("'").strip()
    if not raw or raw.lower().startswith(("your-", "replace-", "placeholder", "changeme")):
        return ""
    return raw


def web_search(
    query: str,
    max_results: int = 5,
    topic: str = "general",
    time_range: str | None = None,
    include_domains: list[str] | None = None,
    exclude_domains: list[str] | None = None,
) -> list[dict]:
    """
    Search the web with optional date and domain filters.
    """

    if not isinstance(query, str) or not query.strip():
        raise WebSearchError(
            "Search query must be a non-empty string.",
            error_type="invalid_query",
        )

    api_key = _get_tavily_api_key()
    if not api_key:
        raise WebSearchError(
            "Web search is not configured.",
            error_type="configuration_error",
        )

    try:
        client = TavilyClient(api_key=api_key)
        response = client.search(
            query=query.strip(),
            search_depth="basic",
            topic=topic,
            time_range=time_range,
            max_results=max_results,
            include_domains=include_domains,
            exclude_domains=exclude_domains,
        )
    except WebSearchError:
        raise
    except Exception as error:
        logger.warning("Tavily search failed (%s)", type(error).__name__)
        raise _classify_search_exception(error) from error

    if not isinstance(response, dict):
        raise WebSearchError(
            "Web search returned an unexpected response format.",
            error_type="invalid_response",
        )

    raw_results = response.get("results", [])
    if raw_results is None:
        raw_results = []
    if not isinstance(raw_results, list):
        raise WebSearchError(
            "Web search returned an unexpected results structure.",
            error_type="invalid_response",
        )

    results = []

    for item in raw_results:
        if not isinstance(item, dict):
            continue

        url = item.get("url", "")
        if not isinstance(url, str):
            url = ""

        domain = urlparse(url).netloc.lower() if url else ""

        if domain.startswith("www."):
            domain = domain[4:]

        results.append({
            "title": item.get("title", ""),
            "url": url,
            "domain": domain,
            "content": item.get("content", ""),
            "score": item.get("score", 0),
            "published_date": item.get("published_date"),
        })

    return results


@tool
def internet_search(query: str) -> str:
    """
    Search the internet for current information, news,
    and recent updates.
    """

    try:
        results = web_search(
            query=query,
            max_results=5,
        )
    except WebSearchError as error:
        return json.dumps(
            {
                "error": error.message,
                "error_type": error.error_type,
                "results": [],
            },
            ensure_ascii=False,
        )
    except Exception:
        return json.dumps(
            {
                "error": "An unexpected error occurred during web search.",
                "error_type": "execution_error",
                "results": [],
            },
            ensure_ascii=False,
        )

    if not results:
        return json.dumps(
            {
                "results": [],
                "message": "No search results found for this query.",
            },
            ensure_ascii=False,
        )

    evaluated_results = evaluate_search_results(results)

    return json.dumps(
        evaluated_results,
        ensure_ascii=False,
    )
