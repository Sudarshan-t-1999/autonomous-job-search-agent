import html
import re
from collections import Counter
from urllib.parse import urlsplit, urlunsplit

TARGET_ROLES = (
    "AI / GenAI Engineer",
    "ML Engineer",
    "LLM Engineer",
    "Python Developer",
    "Backend Developer",
    "Data Scientist",
    "Data Analyst",
    "Other relevant roles",
)
MIN_DESCRIPTION_CHARS = 120


def _text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def target_role(job: dict) -> str:
    """Assign an audit-only reporting bucket from the saved title and description."""
    title = _text(job.get("title", ""))
    description = _text(job.get("description", ""))
    lowered = title.lower()
    if re.search(r"\b(?:llm|large language model)\b", lowered):
        return "LLM Engineer"
    if re.search(r"\b(?:gen\s*ai|generative ai|artificial intelligence|ai)\b", lowered):
        return "AI / GenAI Engineer"
    if re.search(r"\b(?:machine learning|ml)\b", lowered):
        return "ML Engineer"
    if re.search(r"\bdata scientist\b", lowered):
        return "Data Scientist"
    if re.search(r"\bdata analyst\b", lowered):
        return "Data Analyst"
    if re.search(r"\bbackend\b", lowered):
        return "Backend Developer"
    if re.search(r"\bpython\b", lowered):
        return "Python Developer"

    # Generic product/software titles are bucketed using explicit role evidence.
    text = f"{title} {description}"
    if re.search(r"\b(?:llm|large language model)\b", text, re.I):
        return "LLM Engineer"
    if re.search(r"\b(?:gen\s*ai|generative ai|artificial intelligence|ai product|ai application)\b", text, re.I):
        return "AI / GenAI Engineer"
    if re.search(r"\b(?:machine learning|\bml\b)\b", text, re.I):
        return "ML Engineer"
    if re.search(r"\bbackend\b", text, re.I):
        return "Backend Developer"
    if re.search(r"\bpython\b", text, re.I):
        return "Python Developer"
    if re.search(r"\bdata scientist\b", text, re.I):
        return "Data Scientist"
    if re.search(r"\bdata analyst\b", text, re.I):
        return "Data Analyst"
    return "Other relevant roles"


_EVIDENCE_TERMS = (
    "Python", "FastAPI", "Flask", "LLM", "GenAI", "machine learning", "NLP", "data science",
    "data analytics", "data engineering", "backend", "automation", "Power BI", "Tableau", "SQL",
    "AI", "ETL", "MLOps", "inference", "API",
)


def classification_reason(job: dict) -> str:
    title = _text(job.get("title", "")) or "Untitled listing"
    description = _text(job.get("description", ""))
    category = job.get("role_category", "Unclassified")
    role = target_role(job)
    evidence = [term for term in _EVIDENCE_TERMS if re.search(rf"\b{re.escape(term)}\b", description, re.I)][:4]
    if len(description) < MIN_DESCRIPTION_CHARS:
        detail = "Job description is short, so this classification has limited supporting detail."
    elif evidence:
        detail = "Description evidence: " + ", ".join(evidence) + "."
    else:
        detail = "The title provides the main role signal; description evidence is limited."
    return f"Saved as {category}; title maps to {role}. {detail}"


def canonical_url(url: str) -> str:
    parts = urlsplit((url or "").strip())
    if not parts.scheme or not parts.netloc:
        return ""
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def audit_summary(jobs: list[dict]) -> dict:
    relevant = [job for job in jobs if job.get("role_category") in {"Direct match", "Adjacent match"}]
    by_role = {role: {"direct": 0, "adjacent": 0} for role in TARGET_ROLES}
    for job in relevant:
        bucket = target_role(job)
        by_role[bucket]["direct" if job["role_category"] == "Direct match" else "adjacent"] += 1

    url_counts = Counter(canonical_url(job.get("url", "")) for job in jobs)
    duplicate_count = sum(count - 1 for url, count in url_counts.items() if url and count > 1)
    insufficient = sum(len(_text(job.get("description", ""))) < MIN_DESCRIPTION_CHARS for job in jobs)
    return {
        "by_role": by_role,
        "insufficient_descriptions": insufficient,
        "duplicate_url_listings": duplicate_count,
        "expired_status": "Not verified",
    }
