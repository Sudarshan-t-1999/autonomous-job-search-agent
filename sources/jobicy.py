import json
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from models import JobListing

API_URL = "https://jobicy.com/api/jobs"
SEARCH_TAGS = (
    "ai", "genai", "llm", "machine-learning", "python", "backend", "data-science",
    "data-analyst", "analytics", "nlp", "mlops", "automation", "business-intelligence",
)
NON_FULL_TIME = re.compile(r"\b(?:part[- ]time|contract|freelance|internship|intern)\b", re.I)


def _field(item: dict, *names, default=None):
    for name in names:
        if item.get(name) is not None:
            return item[name]
    return default


def fetch_jobs() -> list[JobListing]:
    """Use Jobicy's public keyword-filtered remote jobs API."""
    found: dict[str, JobListing] = {}
    for tag in SEARCH_TAGS:
        request = Request(
            f"{API_URL}?{urlencode({'count': 100, 'type': 'full-time', 'tag': tag})}",
            headers={"User-Agent": "JobSearchAgent/0.1", "Accept": "application/json"},
        )
        with urlopen(request, timeout=25) as response:
            payload = json.loads(response.read())
        for item in payload.get("jobs", payload.get("data", [])):
            identifier = f"jobicy:{_field(item, 'id', 'jobId')}"
            title = _field(item, "jobTitle", "title", default="")
            employment = _field(item, "jobType", "job_type")
            employment_values = employment if isinstance(employment, list) else [employment]
            if (not title or identifier.endswith(":None") or NON_FULL_TIME.search(title)
                    or any(value and "full" not in str(value).lower() for value in employment_values)):
                continue
            if identifier in found:
                found[identifier].discovery_keywords.append(f"tag:{tag}")
                continue
            description = _field(item, "jobDescription", "description", "jobExcerpt", default="") or ""
            location = _field(item, "jobGeo", "location", default="Remote (location unspecified)") or "Remote (location unspecified)"
            company = _field(item, "companyName", "company_name", "company", default="Unknown company")
            tags = _field(item, "jobIndustry", "tags", default=[])
            if isinstance(tags, str):
                tags = [value.strip() for value in tags.split(",") if value.strip()]
            found[identifier] = JobListing(
                id=identifier,
                source="Jobicy",
                title=title,
                company=company,
                location=location,
                description=description,
                url=_field(item, "url", "jobUrl", default=""),
                salary_min=_field(item, "annualSalaryMin", "salaryMin", "salary_min"),
                salary_max=_field(item, "annualSalaryMax", "salaryMax", "salary_max"),
                salary_currency=_field(item, "salaryCurrency", "salary_currency"),
                salary_period=_field(item, "salaryPeriod", "salary_period"),
                employment_type=", ".join(str(value) for value in employment_values if value) or None,
                posted_at=_field(item, "pubDate", "publishedAt", "posted_at"),
                tags=tags or [],
                discovery_keywords=[f"tag:{tag}"],
                remote_eligibility="Remote",
            )
    return list(found.values())
