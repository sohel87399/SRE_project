# Outreach Pipeline

A fully automated cold-outreach CLI that takes one seed company domain and:

1. Finds **lookalike companies** via Ocean.io
2. Finds **C-suite / VP decision-makers** with verified emails via Prospeo
3. Sends **personalized outreach emails** via Brevo Transactional Email API

---

## Project Structure

```
outreach_pipeline/
├── main.py               # Entry point — orchestrates all three stages
├── config.py             # Loads all API keys from environment
├── models.py             # Dataclasses: Company, Contact
├── stages/
│   ├── ocean.py          # Stage 1: Ocean.io lookalike discovery
│   ├── prospeo.py        # Stage 2: Prospeo contact + email finder
│   └── brevo.py          # Stage 3: Brevo email sender
├── utils/
│   ├── logger.py         # Structured logging (stdout, HH:MM:SS format)
│   └── retry.py          # Retry decorator with exponential back-off
├── .env.example          # Template for required environment variables
├── requirements.txt
└── README.md
```

---

## Setup

### 1. Clone and install dependencies

```bash
git clone <repo-url>
cd outreach_pipeline
pip install -r requirements.txt
```

### 2. Configure environment variables

```bash
cp .env.example .env
```

Open `.env` and fill in:

| Variable             | Description                                               |
|----------------------|-----------------------------------------------------------|
| `OCEAN_API_KEY`      | Ocean.io API key (Settings → API in the Ocean.io dashboard) |
| `PROSPEO_API_KEY`    | Prospeo API key (app.prospeo.io → API)                    |
| `BREVO_API_KEY`      | Brevo API key (app.brevo.com → Settings → API Keys)       |
| `BREVO_SENDER_EMAIL` | Verified sender email in your Brevo account               |
| `BREVO_SENDER_NAME`  | Display name shown in the "From" field                    |
| `MAX_COMPANIES`      | Max lookalike companies to retrieve (default: `10`)       |

> **Important:** `BREVO_SENDER_EMAIL` must be a verified sender address in your
> Brevo account. Go to **Settings → Senders & IP** to add and verify one.

---

## Usage

### Basic run

```bash
python main.py --domain stripe.com
```

### With options

```bash
# Limit lookalike companies
python main.py --domain stripe.com --max-companies 15

# Dry run — runs all stages, logs emails, does NOT send
python main.py --domain stripe.com --dry-run

# Save full contact list to JSON
python main.py --domain stripe.com --output results.json

# Combine flags
python main.py --domain stripe.com --max-companies 5 --dry-run --output contacts.json
```

---

## Pipeline Walkthrough

### Stage 1 — Ocean.io (Lookalike Discovery)

Calls `POST https://api.ocean.io/lookalikes` with your seed domain.  
Returns a ranked list of similar companies (by firmographics, size, industry).  
Output is capped at `MAX_COMPANIES` (default 10) to control API credit usage.

**Auth:** Bearer token via `Authorization` header.

### Stage 2 — Prospeo (Contact + Email Finder)

For each domain from Stage 1, calls `POST https://api.prospeo.io/domain-search`.  
Filters contacts to **C-suite and VP-level** roles only (CEO, CTO, VP Sales, Head of, etc.).  
Only keeps contacts with `VERIFIED` or `CATCH_ALL` email status.  
Deduplicates contacts across domains (same email = one entry).

**Auth:** API key via `X-KEY` header.

### Stage 3 — Brevo (Email Sending)

For each verified contact, sends a personalized transactional email via  
`POST https://api.brevo.com/v3/smtp/email`.  
Email is personalized with the contact's first name, job title, and company name.  
Both HTML and plain-text versions are sent for deliverability.

**Auth:** API key via `api-key` header.

### Safety Checkpoint

Before Stage 3 fires, the pipeline always prints a summary and asks:

```
========================================== 
         OUTREACH SUMMARY
==========================================
  Lookalike companies found : 12
  Decision-makers found     : 27
  Verified emails ready     : 19

  Sample contacts:
    - John Smith, VP Sales @ Acme Corp <j.smith@acme.com>
    - Sara Lee, CTO @ TechBase <s.lee@techbase.io>
    ...
==========================================

  Proceed and send emails to 19 contact(s)? [y/N]:
```

Type `y` to send. Any other input cancels without sending.

---

## Resilience & Edge Cases

| Scenario                             | Behaviour                                              |
|--------------------------------------|--------------------------------------------------------|
| API rate limit (HTTP 429)            | Waits for `Retry-After` then retries up to 3×          |
| Transient network error              | Retries with exponential back-off (1s → 2s → 4s)      |
| Domain returns no contacts           | Logged and skipped; pipeline continues                 |
| Contact missing email                | Skipped with a debug log entry                         |
| Duplicate email across companies     | Deduplicated — sent once only                          |
| Ocean.io returns seed domain itself  | Filtered out automatically                             |
| Invalid email format                 | Skipped with a log warning                             |
| `--dry-run` flag                     | All stages run; emails logged but never sent           |

---

## Known Limitations

- **Ocean.io API access** is gated to paying customers; the API endpoint and
  response schema may differ slightly from the documented format. If you get
  unexpected results, check the `results` key in the raw response and adjust
  `stages/ocean.py` accordingly.
- **Prospeo credits** are consumed per domain search request (1 credit per
  domain, up to 50 results). With `MAX_COMPANIES=10` you spend up to 10 credits
  per pipeline run.
- **Brevo free tier** allows 300 emails/day. Upgrade your plan if you need
  higher volume.
- The seniority filter in `stages/prospeo.py` (`SENIORITY_KEYWORDS`) is
  keyword-based. Unusual job title formats may slip through or be missed —
  review and extend the list as needed.
- The pipeline does **not** handle unsubscribe/opt-out logic. Ensure your
  outreach complies with CAN-SPAM, GDPR, and any other applicable regulations
  before sending at scale.
