import json
import logging
import threading
import time
import urllib.error
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from models import JobListing
from role_classifier import classify_role

API_URL = "https://jobsforceindia.com/api/public/v1/jobs"
logger = logging.getLogger(__name__)
SEARCH_TERMS = (
    "AI Engineer", "GenAI Engineer", "LLM Engineer", "LLM Application Developer",
    "Machine Learning Engineer", "Applied ML Engineer", "Python Developer",
    "Python Backend Developer", "Backend Engineer Python", "Data Scientist",
    "Data Analyst", "BI Analyst", "Business Intelligence Developer", "Analytics Engineer",
    "NLP Engineer", "MLOps Engineer", "Data Engineer", "Automation Engineer",
    "Automation Developer", "AI Application Developer",
)
_REQUEST_LOCK = threading.Lock()
_LAST_REQUEST = 0.0
_MIN_REQUEST_INTERVAL = 0.51  # 120/minute published API limit.


def _get_json(url: str) -> dict:
    global _LAST_REQUEST
    request = Request(url, headers={"User-Agent": "JobSearchAgent/0.1", "Accept": "application/json"})
    for attempt in range(3):
        with _REQUEST_LOCK:
            delay = _MIN_REQUEST_INTERVAL - (time.monotonic() - _LAST_REQUEST)
            if delay > 0:
                time.sleep(delay)
            _LAST_REQUEST = time.monotonic()
            try:
                with urlopen(request, timeout=20) as response:
                    return json.loads(response.read())
            except urllib.error.HTTPError as exc:
                if exc.code != 429 or attempt == 2:
                    raise
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                try:
                    wait = max(0.0, float(retry_after)) if retry_after else 0.0
                except ValueError:
                    try:
                        retry_at = parsedate_to_datetime(retry_after)
                        if retry_at.tzinfo is None:
                            retry_at = retry_at.replace(tzinfo=timezone.utc)
                        wait = max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
                    except (TypeError, ValueError, OverflowError):
                        wait = 0.0
        if exc.code == 429:
            time.sleep(max(wait, _MIN_REQUEST_INTERVAL))


def _description(item: dict) -> str:
    parts = [item.get("description", ""), *(item.get("responsibilities") or []),
             *(item.get("qualifications") or []), *(item.get("skills") or [])]
    return "\n".join(str(part) for part in parts if part)


def fetch_jobs() -> list[JobListing]:
    """Search India-based full-time listings in Bengaluru and remote mode."""
    summaries: dict[str, dict] = {}
    for term in SEARCH_TERMS:
        for geography in ({"city": "Bengaluru"}, {"work_mode": "remote"}):
            params = {
                "q": term,
                "job_type": "full-time",
                "posted_within_days": 30,
                "per_page": 5,
                **geography,
            }
            result = _get_json(f"{API_URL}?{urlencode(params)}")
            for item in result.get("results", []):
                identifier = str(item.get("id", ""))
                if not identifier:
                    continue
                if identifier in summaries:
                    summaries[identifier]["_discovery_keywords"].append(term)
                else:
                    summaries[identifier] = {**item, "_discovery_keywords": [term]}

    jobs = []
    for identifier, summary in summaries.items():
        title = summary.get("title", "")
        short_description = summary.get("summary", "")
        keywords = list(dict.fromkeys(summary["_discovery_keywords"]))
        description = short_description
        # Retrieve the full role text for likely matches before final classification.
        if classify_role(title, short_description) != "Unrelated":
            try:
                detail = _get_json(f"{API_URL}/{quote(identifier, safe='')}")
                description = _description(detail)
            except Exception:
                logger.exception("JobsForce India detail lookup failed for listing %s; using summary", identifier)

        hiring = summary.get("hiring") or {}
        location_info = summary.get("location") or {}
        city = location_info.get("city")
        state = location_info.get("state")
        country = location_info.get("country", "India")
        location = ", ".join(part for part in (city, state, country) if part) or "India"
        if location_info.get("remote"):
            location = f"Remote · {location}"
        salary = summary.get("salary") or {}
        experience = summary.get("experience") or {}
        tags = [value for value in (summary.get("category"), experience.get("label")) if value]
        jobs.append(JobListing(
            id=f"jobsforceindia:{identifier}",
            source="JobsForce India",
            title=title,
            company=hiring.get("display") or hiring.get("name") or "Confidential employer",
            location=location,
            description=description,
            url=summary.get("url") or f"https://jobsforceindia.com/jobs/{quote(identifier, safe='')}",
            salary_min=salary.get("min"),
            salary_max=salary.get("max"),
            salary_currency=salary.get("currency"),
            salary_period=salary.get("period"),
            employment_type=summary.get("job_type"),
            posted_at=summary.get("posted_date"),
            tags=tags,
            discovery_keywords=keywords,
            remote_eligibility=("Remote" if location_info.get("remote") or summary.get("work_mode") == "remote"
                                else "Hybrid" if summary.get("work_mode") == "hybrid" else "On-site"),
        ))
    return jobs
