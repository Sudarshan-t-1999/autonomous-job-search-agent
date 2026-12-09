# Autonomous job search agent

A personal Streamlit MVP for finding relevant AI/ML, Python, data, and adjacent roles, deduplicating them in SQLite, evaluating fit with an LLM, and tracking application status. Role relevance is classified before LLM evaluation; unrelated listings do not consume evaluation calls. It does not submit applications.

## Setup

Requires Python 3.11+.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
streamlit run app.py
```

The first launch creates `jobs.sqlite3` beside the app. Use **Discover targeted roles** to fetch current listings. The dashboard shows direct/adjacent counts, unrelated listings, location exclusions, source counts, and discovery keywords. Filtered listings can be inspected without sending them to the evaluator. The profile form saves the candidate profile to the same local database.

## LLM configuration

Set `LLM_API_KEY` or `GEMINI_API_KEY` to enable Gemini evaluation. The default model is `gemini-3.5-flash-lite`; override it with `LLM_MODEL`. Alternatively, set `LLM_PROVIDER=openai-compatible`, `LLM_API_KEY`, and optionally `LLM_BASE_URL` and `LLM_MODEL` for an OpenAI-compatible API. OpenAI-compatible providers can also use `OPENAI_API_KEY`.

Evaluation errors remain visible in the app until the next evaluation attempt. Full exception tracebacks are written to the Streamlit terminal. Missing keys, API authentication/configuration errors, quota/rate limits, network failures, and malformed model responses are reported separately.
Transient HTTP 429, 500, 502, 503, and 504 responses are retried up to three times with exponential backoff and `Retry-After` support. Already saved evaluations are skipped on retry.

In PowerShell, for the current session:

```powershell
$env:LLM_API_KEY = "your-key"
# Optional: $env:LLM_PROVIDER = "openai-compatible"
```

Keys are read from environment variables and are not stored in SQLite. Do not commit credentials.

## Architecture

- `discovery.py` and `role_classifier.py`: classify role relevance, geography, remote mode, and salary before evaluation.
- `sources/jobsforce_india.py`: searches the documented JobsForce India API for Bengaluru and remote roles using targeted titles; respects the published request limit and 429 `Retry-After` responses.
- `sources/jobicy.py`: searches Jobicy's public jobs API with focused role tags.
- `sources/remoteok.py`: searches the public Remote OK feed using focused tags.
- `models.py`: Pydantic candidate, listing, and evaluation models.
- `db.py`: SQLite persistence, uniqueness-based deduplication, profile and status storage.
- `evaluator.py`: provider-selectable structured LLM evaluation.
- `app.py`: Streamlit profile editor, discovery controls, evaluation, listing details, and status tracking.

## Current limitations

- These are public APIs/feeds; source availability, search coverage, and listing freshness vary. Source links and attribution are retained in the dashboard.
- Geographic eligibility and salary are separate from role relevance. Explicit exclusions are filtered from evaluation, ambiguous eligibility and undisclosed salaries are retained, and the original listing should be checked before applying.
- The ₹7 LPA floor is applied only when a listing advertises INR salary with a recognized annual or monthly period. Other currencies and periods remain unclear rather than being converted speculatively.
- Job evaluation calls the configured LLM and may incur provider charges. Evaluation is manual and only runs when requested.
- Application preparation, resume generation, browser automation, CAPTCHA handling, and submission are not implemented. Application status is manually tracked; no attempted action is recorded as a submitted application.
- The source feed is fetched on demand and is subject to Remote OK availability and terms. Credit and direct links are shown in the app.

## Tests

```powershell
python -m pytest
```
