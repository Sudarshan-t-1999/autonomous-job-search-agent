import html
import re
from difflib import SequenceMatcher
from itertools import combinations


_COMPANY_SUFFIX = re.compile(r"\b(?:incorporated|inc|llc|ltd|limited|corp|corporation|plc|gmbh)\b", re.I)


def _normalized(value: str, *, company: bool = False) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", value or "")).casefold()
    if company:
        text = _COMPANY_SUFFIX.sub(" ", text)
    return " ".join(re.findall(r"[a-z0-9]+", text))


def _similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right, autojunk=False).ratio()


def _locations_compatible(left: str, right: str) -> float:
    a, b = _normalized(left), _normalized(right)
    if a == b:
        return 1.0
    location_noise = {"remote", "hybrid", "onsite", "on", "site", "location", "unspecified", "work", "from", "anywhere"}
    a_tokens = set(a.split()) - location_noise
    b_tokens = set(b.split()) - location_noise
    if not a_tokens and not b_tokens and "remote" in a and "remote" in b:
        return 1.0
    if not a_tokens or not b_tokens:
        return 0.0
    return len(a_tokens & b_tokens) / len(a_tokens | b_tokens)


def find_possible_duplicates(jobs: list[dict], *, title_threshold: float = 0.92,
                              location_threshold: float = 0.8,
                              description_threshold: float = 0.82) -> list[dict]:
    """Return review-only pairs; similar employers/roles alone never merge records."""
    by_company: dict[str, list[dict]] = {}
    for job in jobs:
        company = _normalized(job.get("company", ""), company=True)
        title = _normalized(job.get("title", ""))
        description = _normalized(job.get("description", ""))
        if company and title and description:
            by_company.setdefault(company, []).append({**job, "_title": title, "_description": description})

    results = []
    for group in by_company.values():
        for first, second in combinations(group, 2):
            if first.get("id") == second.get("id"):
                continue
            title_score = _similarity(first["_title"], second["_title"])
            location_score = _locations_compatible(first.get("location", ""), second.get("location", ""))
            description_score = _similarity(first["_description"], second["_description"])
            if (title_score >= title_threshold and location_score >= location_threshold
                    and description_score >= description_threshold):
                results.append({
                    "first": first,
                    "second": second,
                    "title_similarity": title_score,
                    "location_similarity": location_score,
                    "description_similarity": description_score,
                    "confidence": round((title_score + location_score + description_score) / 3, 3),
                })
    return sorted(results, key=lambda pair: pair["confidence"], reverse=True)
