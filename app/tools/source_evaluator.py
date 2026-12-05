
from urllib.parse import urlparse


OFFICIAL_DOMAINS = {
    "openai.com",
    "anthropic.com",
    "google.com",
    "deepmind.google",
    "microsoft.com",
    "python.org",
    "langchain.com",
    "tavily.com",
}

COMMUNITY_DOMAINS = {
    "reddit.com",
    "stackoverflow.com",
    "community.openai.com",
    "community.langchain.com",
}

SOCIAL_MEDIA_DOMAINS = {
    "instagram.com",
    "facebook.com",
    "youtube.com",
    "linkedin.com",
    "x.com",
    "twitter.com",
    "tiktok.com",
}


def get_source_domain(url: str) -> str:
    """Extract the normalized domain from a URL."""

    domain = urlparse(url).netloc.lower()

    if domain.startswith("www."):
        domain = domain[4:]

    return domain


def matches_domain(domain: str, known_domain: str) -> bool:
    """Match a domain and its subdomains."""

    return (
        domain == known_domain
        or domain.endswith("." + known_domain)
    )


def evaluate_source(url: str) -> dict:
    """
    Classify a source using known domain categories.

    This is domain classification, not factual verification.
    """

    domain = get_source_domain(url)

    if not domain:
        return {
            "domain": "",
            "source_type": "unknown",
            "is_official_domain": False,
        }

    # Specific categories must be checked before general domains.
    if any(
        matches_domain(domain, item)
        for item in COMMUNITY_DOMAINS
    ):
        source_type = "community"
        is_official = False

    elif any(
        matches_domain(domain, item)
        for item in SOCIAL_MEDIA_DOMAINS
    ):
        source_type = "social_media"
        is_official = False

    elif any(
        matches_domain(domain, item)
        for item in OFFICIAL_DOMAINS
    ):
        source_type = "official"
        is_official = True

    elif domain.endswith(".gov") or ".gov." in domain:
        source_type = "government"
        is_official = False

    else:
        source_type = "third_party"
        is_official = False

    return {
        "domain": domain,
        "source_type": source_type,
        "is_official_domain": is_official,
    }


def evaluate_search_results(results: list[dict]) -> list[dict]:
    """Add source classification to Tavily search results."""

    evaluated_results = []

    for result in results:
        source_info = evaluate_source(
            result.get("url", "")
        )

        evaluated_results.append({
            **result,
            **source_info,
        })

    return evaluated_results
