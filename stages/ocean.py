"""
Stage 1 — Lookalike company discovery via Ocean.io.

Ocean.io API reference (v3):
  POST https://api.ocean.io/v3/search/companies
  Auth: x-api-token header  (NOT Bearer — plain API key value)
  Body:
    {
      "size": <int>,
      "fields": ["domain", "name"],
      "companiesFilters": {
        "lookalikeDomains": ["<seed_domain>"],
        "excludeDomains":   ["<seed_domain>"]
      }
    }

Response shape:
  {
    "detail": "OK",
    "total": 8432,
    "creditsUsed": 1,
    "companies": [
      { "company": { "domain": "razorpay.com", "name": "Razorpay" }, "relevance": "A" },
      ...
    ]
  }

Relevance grades: A (highest) → B → C → D
"""

import requests
from typing import List

from outreach_pipeline.config import get_ocean_key, MAX_COMPANIES
from outreach_pipeline.models import Company
from outreach_pipeline.utils.logger import get_logger
from outreach_pipeline.utils.retry import retry

logger = get_logger("stage1.ocean")

OCEAN_SEARCH_URL = "https://api.ocean.io/v3/search/companies"


class OceanAPIError(Exception):
    """Raised when the Ocean.io API returns an unexpected error."""
    pass


@retry(max_attempts=3, base_delay=2.0, exceptions=(requests.RequestException, OceanAPIError))
def _fetch_lookalikes(domain: str, limit: int, api_key: str) -> dict:
    """
    Single HTTP call to Ocean.io /v3/search/companies with lookalikeDomains filter.
    Isolated so the retry decorator only wraps the network boundary.
    """
    headers = {
        "x-api-token": api_key,          # plain key, no 'Bearer' prefix
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    payload = {
        "size": limit,
        "fields": ["domain", "name"],
        "companiesFilters": {
            "lookalikeDomains": [domain],
            "excludeDomains": [domain],   # don't return the seed itself
        },
    }

    response = requests.post(OCEAN_SEARCH_URL, json=payload, headers=headers, timeout=30)

    if response.status_code == 429:
        exc = OceanAPIError("Rate limited by Ocean.io (HTTP 429)")
        exc.retry_after = response.headers.get("Retry-After", 5)  # type: ignore[attr-defined]
        raise exc

    if response.status_code in (401, 403):
        raise OceanAPIError(
            f"Ocean.io authentication failed (HTTP {response.status_code}). "
            "Check your OCEAN_API_KEY."
        )

    if response.status_code == 422:
        raise OceanAPIError(
            f"Ocean.io validation error: {response.text[:400]}"
        )

    if not response.ok:
        raise OceanAPIError(
            f"Ocean.io returned HTTP {response.status_code}: {response.text[:300]}"
        )

    return response.json()


def run(seed_domain: str, max_companies: int = MAX_COMPANIES) -> List[Company]:
    """
    Entry point for Stage 1.

    Args:
        seed_domain:   The company domain to find lookalikes for (e.g. "stripe.com").
        max_companies: Maximum number of lookalike companies to return.

    Returns:
        List of Company objects sorted by relevance grade.
    """
    logger.info(
        "Stage 1 — Ocean.io lookalike search for '%s' (max %d)",
        seed_domain, max_companies,
    )

    api_key = get_ocean_key()

    try:
        data = _fetch_lookalikes(seed_domain, max_companies, api_key)
    except OceanAPIError as exc:
        logger.error("Stage 1 failed: %s", exc)
        return []

    raw: list = data.get("companies", [])

    if not raw:
        logger.warning("Ocean.io returned no lookalike companies for '%s'.", seed_domain)
        if data.get("missingDomains"):
            logger.warning("Missing domain reason: %s", data["missingDomains"])
        return []

    companies: List[Company] = []
    seen: set[str] = set()

    for item in raw[:max_companies]:
        co = item.get("company") or {}
        domain = (co.get("domain") or "").strip().lower()

        if not domain or domain in seen:
            continue

        seen.add(domain)
        companies.append(
            Company(
                domain=domain,
                name=co.get("name"),
                relevance_score=item.get("relevance"),   # letter grade: A/B/C/D
            )
        )

    logger.info("Stage 1 complete — %d lookalike companies found.", len(companies))
    for c in companies:
        logger.info("  • %-35s  relevance=%s", c.domain, c.relevance_score)

    return companies
