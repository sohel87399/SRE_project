"""
Configuration — all secrets loaded from environment / .env file.
Never hardcode API keys here.
"""

import os
from dotenv import load_dotenv

load_dotenv()


def _require(key: str) -> str:
    """Return env var or raise a clear error if missing."""
    value = os.getenv(key)
    if not value:
        raise EnvironmentError(
            f"Required environment variable '{key}' is not set. "
            f"Copy .env.example to .env and fill in the value."
        )
    return value


# ── Ocean.io ──────────────────────────────────────────────────────────────────
OCEAN_API_KEY: str = ""          # loaded lazily — see get_ocean_key()

# ── Prospeo ───────────────────────────────────────────────────────────────────
PROSPEO_API_KEY: str = ""        # loaded lazily — see get_prospeo_key()

# ── Brevo ─────────────────────────────────────────────────────────────────────
BREVO_API_KEY: str = ""          # loaded lazily
BREVO_SENDER_EMAIL: str = ""
BREVO_SENDER_NAME: str = ""

# ── Pipeline tuning ───────────────────────────────────────────────────────────
MAX_COMPANIES: int = int(os.getenv("MAX_COMPANIES", "10"))


def get_ocean_key() -> str:
    return _require("OCEAN_API_KEY")


def get_prospeo_key() -> str:
    return _require("PROSPEO_API_KEY")


def get_brevo_key() -> str:
    return _require("BREVO_API_KEY")


def get_brevo_sender() -> tuple[str, str]:
    """Return (email, name) for the Brevo sender."""
    return _require("BREVO_SENDER_EMAIL"), _require("BREVO_SENDER_NAME")
