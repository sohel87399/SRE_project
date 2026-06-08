"""
Stage 3 — Personalized outreach via Brevo Transactional Email API.

Brevo API reference:
  POST https://api.brevo.com/v3/smtp/email
  Auth: api-key header
  Body: {
    "sender": { "name": "...", "email": "..." },
    "to":     [{ "email": "...", "name": "..." }],
    "subject": "...",
    "htmlContent": "...",
    "textContent": "..."
  }

Rate limits: Brevo enforces per-plan sending limits; the retry decorator handles
transient 429s and honours Retry-After where provided.

Email template design goals:
  ✓ Opens with recipient's name and a company-specific hook
  ✓ Single, clear call-to-action (15-min call)
  ✓ Under 150 words
  ✓ Plain-text companion included for deliverability
"""

import requests
from typing import List
from dataclasses import dataclass

from outreach_pipeline.config import get_brevo_key, get_brevo_sender
from outreach_pipeline.models import Contact
from outreach_pipeline.utils.logger import get_logger
from outreach_pipeline.utils.retry import retry

logger = get_logger("stage3.brevo")

BREVO_SEND_URL = "https://api.brevo.com/v3/smtp/email"

# ── Email copy ─────────────────────────────────────────────────────────────────

EMAIL_SUBJECT_TEMPLATE = "Quick question about {company}'s growth strategy"

EMAIL_HTML_TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="font-family:Arial,sans-serif;font-size:15px;line-height:1.6;color:#222;max-width:600px;margin:0 auto;padding:20px">
  <p>Hi {first_name},</p>

  <p>
    I came across {company} and was genuinely impressed — it's rare to see a team
    executing so clearly at the {title} level in this space.
  </p>

  <p>
    We help companies like yours accelerate revenue by identifying the right accounts
    before competitors do. Teams we've worked with typically see a 30–40 % lift in
    qualified pipeline within the first 90 days.
  </p>

  <p>
    Would you be open to a <strong>15-minute call this week</strong>? I'll come
    prepared with a few ideas specific to {company} — no pitch deck, just a
    focused conversation.
  </p>

  <p>
    Either way, keep up the great work.<br>
    <br>
    {sender_name}
  </p>
</body>
</html>
"""

EMAIL_TEXT_TEMPLATE = """\
Hi {first_name},

I came across {company} and was genuinely impressed — it's rare to see a team
executing so clearly at the {title} level in this space.

We help companies like yours accelerate revenue by identifying the right accounts
before competitors do. Teams we've worked with typically see a 30–40% lift in
qualified pipeline within the first 90 days.

Would you be open to a 15-minute call this week? I'll come prepared with a few
ideas specific to {company} — no pitch deck, just a focused conversation.

Either way, keep up the great work.

{sender_name}
"""


# ── Result model ───────────────────────────────────────────────────────────────

@dataclass
class SendResult:
    contact: Contact
    success: bool
    message_id: str = ""
    error: str = ""


# ── API helpers ────────────────────────────────────────────────────────────────

class BrevoAPIError(Exception):
    """Raised when the Brevo API returns an unexpected error."""
    pass


@retry(max_attempts=3, base_delay=2.0, exceptions=(requests.RequestException, BrevoAPIError))
def _send_one(payload: dict, api_key: str) -> str:
    """
    Fire one transactional email via Brevo.
    Returns the Brevo message ID on success.
    """
    headers = {
        "api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    response = requests.post(BREVO_SEND_URL, json=payload, headers=headers, timeout=30)

    if response.status_code == 429:
        exc = BrevoAPIError("Rate limited by Brevo (HTTP 429)")
        exc.retry_after = response.headers.get("Retry-After", 5)  # type: ignore[attr-defined]
        raise exc

    if response.status_code == 401:
        raise BrevoAPIError(
            "Brevo authentication failed. Check your BREVO_API_KEY."
        )

    if not response.ok:
        raise BrevoAPIError(
            f"Brevo returned HTTP {response.status_code}: {response.text[:300]}"
        )

    return response.json().get("messageId", "")


def _build_payload(
    contact: Contact,
    sender_email: str,
    sender_name: str,
) -> dict:
    """Build the Brevo API request body for a single contact."""
    subject = EMAIL_SUBJECT_TEMPLATE.format(company=contact.company)
    html_body = EMAIL_HTML_TEMPLATE.format(
        first_name=contact.first_name,
        company=contact.company,
        title=contact.title,
        sender_name=sender_name,
    )
    text_body = EMAIL_TEXT_TEMPLATE.format(
        first_name=contact.first_name,
        company=contact.company,
        title=contact.title,
        sender_name=sender_name,
    )

    return {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": contact.email, "name": contact.full_name}],
        "subject": subject,
        "htmlContent": html_body,
        "textContent": text_body,
    }


# ── Stage entry point ──────────────────────────────────────────────────────────

def run(contacts: List[Contact], dry_run: bool = False) -> List[SendResult]:
    """
    Entry point for Stage 3.

    Args:
        contacts: Verified contacts from Stage 2.
        dry_run:  If True, builds emails and logs them but does NOT send.

    Returns:
        List of SendResult objects with per-contact success/failure info.
    """
    if not contacts:
        logger.warning("Stage 3 received no contacts — nothing to send.")
        return []

    api_key = get_brevo_key() if not dry_run else "DRY_RUN"
    sender_email, sender_name = get_brevo_sender() if not dry_run else ("dry@run.local", "Dry Run")

    mode_label = "[DRY RUN] " if dry_run else ""
    logger.info(
        "%sStage 3 — Sending emails to %d contact(s) via Brevo.",
        mode_label, len(contacts),
    )

    results: List[SendResult] = []

    for idx, contact in enumerate(contacts, start=1):
        logger.info(
            "%s[%d/%d] Sending to %s <%s>…",
            mode_label, idx, len(contacts), contact.full_name, contact.email,
        )

        payload = _build_payload(contact, sender_email or "", sender_name or "")

        if dry_run:
            logger.info(
                "  [DRY RUN] Would send: Subject='%s' → %s",
                payload["subject"], contact.email,
            )
            results.append(SendResult(contact=contact, success=True, message_id="dry-run"))
            continue

        try:
            message_id = _send_one(payload, api_key)
            logger.info("  ✓ Sent — message ID: %s", message_id)
            results.append(SendResult(contact=contact, success=True, message_id=message_id))
        except BrevoAPIError as exc:
            logger.error("  ✗ Failed to send to %s: %s", contact.email, exc)
            results.append(SendResult(contact=contact, success=False, error=str(exc)))

    sent = sum(1 for r in results if r.success)
    failed = len(results) - sent
    logger.info(
        "%sStage 3 complete — %d sent, %d failed.",
        mode_label, sent, failed,
    )
    return results
