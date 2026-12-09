import json
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from models import JobListing

API_URL = "https://remoteok.com/api"
SEARCH_TAGS = (
    "python", "machine-learning", "artificial-intelligence", "llm", "data-science",
    "data-analyst", "analytics", "backend", "automation",
)
NON_FULL_TIME = re.compile(r"\b(?:part[- ]time|contract|freelance|internship|intern)\b", re.I)


def fetch_jobs() -> list[JobListing]:
    """Search the public feed by focused tags and merge duplicate listings."""
    found: dict[str, JobListing] = {}
    for tag in SEARCH_TAGS:
        request = Request(
            f"{API_URL}?{urlencode({'tag': tag})}",
            headers={"User-Agent": "JobSearchAgent/0.1", "Accept": "application/json"},
        )
        with urlopen(request, timeout=25) as response:
            payload = json.loads(response.read())
        for item in payload:
            if not isinstance(item, dict) or not item.get("id") or not item.get("position"):
                continue  # The first object in this feed contains its usage terms.
            title = item["position"]
            tags = item.get("tags") or []
            if isinstance(tags, str):
                tags = [tag.strip() for tag in tags.split(",") if tag.strip()]
            employment = item.get("type")
            if NON_FULL_TIME.search(title) or (employment and "full" not in str(employment).lower()):
                continue
            identifier = f"remoteok:{item['id']}"
            if identifier in found:
                found[identifier].discovery_keywords.append(f"tag:{tag}")
                continue
            found[identifier] = JobListing(
                id=identifier,
                source="Remote OK",
                title=title,
                company=item.get("company") or "Unknown company",
                location=item.get("location") or "Remote (location unspecified)",
                description=item.get("description") or "",
                url=item.get("url") or f"https://remoteok.com/remote-jobs/{item['id']}",
                salary_min=item.get("salary_min") or None,
                salary_max=item.get("salary_max") or None,
                salary_currency=item.get("salary_currency") or None,
                employment_type=str(employment) if employment else None,
                posted_at=item.get("date") or None,
                tags=tags,
                discovery_keywords=[f"tag:{tag}"],
                remote_eligibility="Remote",
            )
    return list(found.values())
