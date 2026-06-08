"""
main.py — Outreach Pipeline Orchestrator

Usage:
    python main.py --domain stripe.com
    python main.py --domain stripe.com --max-companies 15
    python main.py --domain stripe.com --dry-run
    python main.py --domain stripe.com --output results.json

This module ties together all three stages:
  Stage 1: Ocean.io   → lookalike company domains
  Stage 2: Prospeo    → decision-maker contacts + verified emails
  Stage 3: Brevo      → personalized outreach emails sent
"""

import argparse
import json
import sys
from dataclasses import asdict
from typing import List

from outreach_pipeline.stages import ocean, prospeo, brevo
from outreach_pipeline.models import Company, Contact
from outreach_pipeline.utils.logger import get_logger

logger = get_logger("main")


# ── CLI ────────────────────────────────────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="outreach-pipeline",
        description="Automated cold-outreach pipeline: lookalikes → contacts → emails.",
    )
    parser.add_argument(
        "--domain",
        required=True,
        metavar="DOMAIN",
        help="Seed company domain to find lookalikes for (e.g. stripe.com).",
    )
    parser.add_argument(
        "--max-companies",
        type=int,
        default=None,
        metavar="N",
        help="Override MAX_COMPANIES env var. Default: 10.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run all stages but skip actually sending emails.",
    )
    parser.add_argument(
        "--output",
        metavar="FILE",
        default=None,
        help="Save the full contact list to a JSON file (e.g. results.json).",
    )
    return parser.parse_args()


# ── Safety checkpoint ──────────────────────────────────────────────────────────

def _confirmation_prompt(
    companies: List[Company],
    contacts: List[Contact],
    dry_run: bool,
) -> bool:
    """
    Print a summary table and ask the user to confirm before sending.
    Returns True if the user approves.
    """
    verified = contacts  # already filtered by Stage 2
    sample = verified[:5]

    print("\n" + "=" * 50)
    print("         OUTREACH SUMMARY")
    print("=" * 50)
    print(f"  Lookalike companies found : {len(companies)}")
    print(f"  Decision-makers found     : {len(contacts)}")
    print(f"  Verified emails ready     : {len(verified)}")

    if sample:
        print("\n  Sample contacts:")
        for c in sample:
            print(f"    - {c.full_name}, {c.title} @ {c.company} <{c.email}>")
        if len(verified) > 5:
            print(f"    … and {len(verified) - 5} more.")

    print("=" * 50)

    if dry_run:
        print("\n  [DRY RUN MODE] — emails will be logged, not sent.\n")
        return True

    if not verified:
        print("\n  No verified contacts to send to. Exiting.\n")
        return False

    try:
        answer = input(f"\n  Proceed and send emails to {len(verified)} contact(s)? [y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("\n  Aborted.")
        return False

    return answer == "y"


# ── Output helpers ─────────────────────────────────────────────────────────────

def _save_output(contacts: List[Contact], path: str) -> None:
    """Serialize contacts to a JSON file."""
    data = [asdict(c) for c in contacts]
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        logger.info("Contact list saved to '%s' (%d records).", path, len(data))
    except OSError as exc:
        logger.error("Could not write output file '%s': %s", path, exc)


def _print_send_summary(results: list) -> None:
    """Print a final per-contact send status table."""
    print("\n" + "=" * 50)
    print("         SEND RESULTS")
    print("=" * 50)
    for r in results:
        status = "✓ SENT" if r.success else f"✗ FAILED ({r.error})"
        print(f"  {r.contact.email:<35}  {status}")
    sent = sum(1 for r in results if r.success)
    print("-" * 50)
    print(f"  Total: {sent}/{len(results)} emails sent successfully.")
    print("=" * 50 + "\n")


# ── Orchestrator ───────────────────────────────────────────────────────────────

def main() -> None:
    args = parse_args()

    seed_domain: str = args.domain.strip().lower()
    # Strip leading http(s):// if someone passes a full URL
    for prefix in ("https://", "http://", "www."):
        if seed_domain.startswith(prefix):
            seed_domain = seed_domain[len(prefix):]

    logger.info("=" * 50)
    logger.info("  Outreach Pipeline starting")
    logger.info("  Seed domain  : %s", seed_domain)
    logger.info("  Max companies: %s", args.max_companies or "default (env/10)")
    logger.info("  Dry run      : %s", args.dry_run)
    logger.info("=" * 50)

    # ── Stage 1 ────────────────────────────────────────────────────────────────
    max_companies_override = args.max_companies
    if max_companies_override is not None:
        companies = ocean.run(seed_domain, max_companies=max_companies_override)
    else:
        companies = ocean.run(seed_domain)

    if not companies:
        logger.error("No lookalike companies found. Cannot continue. Exiting.")
        sys.exit(1)

    # ── Stage 2 ────────────────────────────────────────────────────────────────
    contacts = prospeo.run(companies)

    # ── Optional JSON output (before confirmation, so it's always written) ────
    if args.output and contacts:
        _save_output(contacts, args.output)

    # ── Safety checkpoint ──────────────────────────────────────────────────────
    approved = _confirmation_prompt(companies, contacts, dry_run=args.dry_run)
    if not approved:
        logger.info("Outreach cancelled by user. Exiting.")
        sys.exit(0)

    # ── Stage 3 ────────────────────────────────────────────────────────────────
    results = brevo.run(contacts, dry_run=args.dry_run)

    # ── Final summary ──────────────────────────────────────────────────────────
    _print_send_summary(results)

    sent_count = sum(1 for r in results if r.success)
    if sent_count == 0 and not args.dry_run:
        logger.error("No emails were sent successfully.")
        sys.exit(1)

    logger.info("Pipeline complete.")


if __name__ == "__main__":
    main()
