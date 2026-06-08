"""
Stage 2 — Decision-maker discovery via Prospeo (new API, two-step flow).

Prospeo new API requires TWO calls per domain:

STEP 1 — Search Person
  POST https://api.prospeo.io/search-person
  Auth: X-KEY header
  Body:
    {
      "page": 1,
      "filters": {
        "company": {
          "websites": { "include": ["razorpay.com"] }
        },
        "person_seniority": {
          "include": ["Founder/Owner", "C-Suite", "Vice President", "Director", "Head", "Partner"]
        }
      }
    }
  Response: { "results": [{ "person": { "person_id": "...", "first_name": ..., ... }, "company": {...} }] }
  NOTE: email is NOT returned here — only person_id + profile data.

STEP 2 — Enrich Person (get the email)
  POST https://api.prospeo.io/enrich-person
  Auth: X-KEY header
  Body:
    {
      "only_verified_email": true,
      "data": { "person_id": "<id_from_step1>" }
    }
  Response: { "person": { "email": { "status": "VERIFIED", "email": "..." }, ... } }
  Cost: 1 credit per verified email found. 0 credits if no match.

Credits note: search costs 1 credit per page of 25 results.
             enrich costs 1 credit per verified email found.
             Both calls are wrapped in retry logic.

Valid seniority enum values (from Prospeo docs):
  Founder/Owner | C-Suite | Partner | Vice President | Head | Director |
  Manager | Senior | Entry | Intern
"""

import re
import time
import requests
from typing import List, Optional

from outreach_pipeline.config import get_prospeo_key
from outreach_pipeline.models import Company, Contact
from outreach_pipeline.utils.logger import get_logger
from outreach_pipeline.utils.retry import retry

logger = get_logger("stage2.prospeo")

PROSPEO_SEARCH_URL = "https://api.prospeo.io/search-person"
PROSPEO_ENRICH_URL = "https://api.prospeo.io/enrich-person"

# Target seniority levels — matches Prospeo's exact enum values
TARGET_SENIORITIES: list[str] = [
    "Founder/Owner",
    "C-Suite",
    "Vice President",
    "Director",
    "Head",
    "Partner",
]

# Delay between enrich calls to respect Prospeo rate limits (seconds)
# Prospeo free/starter plans allow ~1 req/sec; 2.5s gives comfortable headroom
ENRICH_DELAY = 2.5

# Cooldown between domains after finishing all enrich calls for one domain
DOMAIN_COOLDOWN = 5.0


class ProspeoAPIError(Exception):
    """Raised when the Prospeo API returns an unexpected error."""
    pass


def _is_valid_email(email: str) -> bool:
    """Basic email sanity check."""
    pattern = r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$"
    return bool(re.match(pattern, email))


# ── Step 1: Search ─────────────────────────────────────────────────────────────

@retry(max_attempts=3, base_delay=3.0, exceptions=(requests.RequestException, ProspeoAPIError))
def _search_people(domain: str, page: int, api_key: str) -> dict:
    """
    Search for decision-makers at a given domain using Prospeo's search-person endpoint.
    Returns the raw response dict. Does NOT include emails.
    """
    headers = {
        "X-KEY": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    payload = {
        "page": page,
        "filters": {
            "company": {
                "websites": {
                    "include": [domain]
                }
            },
            "person_seniority": {
                "include": TARGET_SENIORITIES
            }
        }
    }

    response = requests.post(PROSPEO_SEARCH_URL, json=payload, headers=headers, timeout=30)

    if response.status_code == 429:
        exc = ProspeoAPIError(f"Rate limited by Prospeo search (HTTP 429) for '{domain}'")
        exc.retry_after = response.headers.get("Retry-After", 10)  # type: ignore[attr-defined]
        raise exc

    if response.status_code == 401:
        raise ProspeoAPIError("Prospeo authentication failed. Check your PROSPEO_API_KEY.")

    if not response.ok:
        raise ProspeoAPIError(
            f"Prospeo search HTTP {response.status_code} for '{domain}': {response.text[:300]}"
        )

    data = response.json()

    # NO_RESULTS is a valid state — not an error
    if data.get("error") and data.get("error_code") == "NO_RESULTS":
        return {"results": [], "pagination": {"total_count": 0}}

    if data.get("error"):
        code = data.get("error_code", "UNKNOWN")
        msg = data.get("filter_error") or data.get("error_toast") or str(data)
        raise ProspeoAPIError(f"Prospeo search error ({code}) for '{domain}': {msg}")

    return data


# ── Step 2: Enrich (get email) ─────────────────────────────────────────────────

@retry(max_attempts=4, base_delay=15.0, exceptions=(requests.RequestException, ProspeoAPIError))
def _enrich_person(person_id: str, api_key: str) -> Optional[dict]:
    """
    Enrich a person by person_id to retrieve their verified work email.
    Returns the response dict, or None if no match / no verified email.
    """
    headers = {
        "X-KEY": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    payload = {
        "only_verified_email": True,
        "data": {
            "person_id": person_id
        }
    }

    response = requests.post(PROSPEO_ENRICH_URL, json=payload, headers=headers, timeout=30)

    if response.status_code == 429:
        exc = ProspeoAPIError(f"Rate limited by Prospeo enrich (HTTP 429) for person_id={person_id}")
        exc.retry_after = response.headers.get("Retry-After", 10)  # type: ignore[attr-defined]
        raise exc

    if response.status_code == 401:
        raise ProspeoAPIError("Prospeo authentication failed. Check your PROSPEO_API_KEY.")

    if not response.ok:
        raise ProspeoAPIError(
            f"Prospeo enrich HTTP {response.status_code} for person_id={person_id}: {response.text[:300]}"
        )

    data = response.json()

    # NO_MATCH means person exists but no verified email — not a hard error
    if data.get("error") and data.get("error_code") in ("NO_MATCH", "INSUFFICIENT_CREDITS"):
        return None

    if data.get("error"):
        code = data.get("error_code", "UNKNOWN")
        raise ProspeoAPIError(f"Prospeo enrich error ({code}) for person_id={person_id}: {data}")

    return data


# ── Parser ─────────────────────────────────────────────────────────────────────

def _parse_contact(person_data: dict, company_data: dict, domain: str, email: str) -> Optional[Contact]:
    """Build a Contact from Prospeo person + company data + resolved email."""
    first_name = (person_data.get("first_name") or "").strip()
    last_name = (person_data.get("last_name") or "").strip()

    if not first_name:
        full = (person_data.get("full_name") or "").strip()
        parts = full.split(" ", 1)
        first_name = parts[0] if parts else ""
        last_name = parts[1] if len(parts) > 1 else ""

    if not first_name:
        return None

    title = (person_data.get("current_job_title") or "").strip()

    # Fall back to most recent job history if current_job_title is empty
    if not title:
        for job in (person_data.get("job_history") or []):
            if job.get("current"):
                title = (job.get("title") or "").strip()
                break

    company_name = (
        company_data.get("name")
        or company_data.get("website")
        or domain
    ).strip()

    return Contact(
        first_name=first_name,
        last_name=last_name,
        title=title or "Executive",
        company=company_name,
        domain=domain,
        email=email.lower(),
    )


# ── Stage entry point ──────────────────────────────────────────────────────────

def run(companies: List[Company]) -> List[Contact]:
    """
    Entry point for Stage 2.

    For each company domain:
      1. Search for decision-makers (returns person_id, no email)
      2. Enrich each person_id to get verified work email
      3. Build Contact objects, deduplicate by email

    Args:
        companies: List of Company objects from Stage 1.

    Returns:
        Deduplicated list of Contact objects with verified work emails.
    """
    logger.info("Stage 2 — Prospeo contact search for %d domains.", len(companies))

    if not companies:
        logger.warning("Stage 2 received no companies — skipping.")
        return []

    api_key = get_prospeo_key()
    all_contacts: List[Contact] = []
    seen_emails: set[str] = set()

    for idx, company in enumerate(companies, start=1):
        domain = company.domain
        logger.info("[%d/%d] Searching decision-makers at '%s'…", idx, len(companies), domain)

        # ── Step 1: Search ─────────────────────────────────────────────────────
        try:
            search_data = _search_people(domain, page=1, api_key=api_key)
        except ProspeoAPIError as exc:
            logger.warning("  Skipping '%s' (search failed): %s", domain, exc)
            continue

        results = search_data.get("results", [])
        total = search_data.get("pagination", {}).get("total_count", 0)

        if not results:
            logger.info("  No decision-makers found at '%s'.", domain)
            continue

        logger.info("  Found %d candidates (total in DB: %d). Enriching for emails…", len(results), total)

        # ── Step 2: Enrich each person for their verified email ────────────────
        domain_contacts = 0
        for result in results:
            person_data: dict = result.get("person") or {}
            company_data: dict = result.get("company") or {}
            person_id: str = person_data.get("person_id", "")

            if not person_id:
                logger.debug("  Skipping result with no person_id at '%s'.", domain)
                continue

            time.sleep(ENRICH_DELAY)  # gentle rate limiting between enrich calls

            try:
                enrich_data = _enrich_person(person_id, api_key)
            except ProspeoAPIError as exc:
                logger.debug("  Enrich failed for person_id=%s: %s", person_id, exc)
                continue

            if not enrich_data:
                logger.debug("  No verified email for person_id=%s — skipping.", person_id)
                continue

            # Extract email from enrich response
            enriched_person = enrich_data.get("person") or person_data
            enriched_company = enrich_data.get("company") or company_data

            email_obj = enriched_person.get("email") or {}
            if isinstance(email_obj, dict):
                email_value = (email_obj.get("email") or "").strip()
                email_status = (email_obj.get("status") or "").upper()
            else:
                email_value = str(email_obj).strip()
                email_status = "VERIFIED"

            if not email_value or not _is_valid_email(email_value):
                logger.debug("  Invalid/missing email for person_id=%s.", person_id)
                continue

            if email_status not in ("VERIFIED", "CATCH_ALL"):
                logger.debug(
                    "  Skipping person_id=%s — email status '%s' not accepted.",
                    person_id, email_status,
                )
                continue

            email_lower = email_value.lower()
            if email_lower in seen_emails:
                logger.debug("  Dedup: skipping duplicate email '%s'.", email_lower)
                continue

            contact = _parse_contact(enriched_person, enriched_company, domain, email_lower)
            if not contact:
                continue

            seen_emails.add(email_lower)
            all_contacts.append(contact)
            domain_contacts += 1
            logger.info(
                "  ✓ %s | %s | %s",
                contact.full_name, contact.title, contact.email,
            )

        logger.info(
            "  → %d verified contact(s) added from '%s'.",
            domain_contacts, domain,
        )

        # Cooldown between domains to let the rate limiter reset
        if idx < len(companies):
            logger.debug("  Cooling down %.1fs before next domain…", DOMAIN_COOLDOWN)
            time.sleep(DOMAIN_COOLDOWN)

    logger.info(
        "Stage 2 complete — %d unique verified contacts across %d domains.",
        len(all_contacts), len(companies),
    )
    return all_contacts
