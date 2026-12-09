import html
import re
from typing import Literal

RoleCategory = Literal["Direct match", "Adjacent match", "Unrelated"]
GeographicEligibility = Literal["Eligible", "Ineligible", "Unclear"]

DIRECT_TITLE_PATTERNS = tuple(re.compile(pattern, re.I) for pattern in (
    r"\b(?:ai|artificial intelligence|gen\s*ai|generative ai|llm|large language model)\b.*\b(?:engineer|developer)\b",
    r"\b(?:engineer|developer)\b.*\b(?:ai|artificial intelligence|gen\s*ai|generative ai|llm|large language model)\b",
    r"\b(?:machine learning|ml)\b.*\b(?:engineer|developer)\b",
    r"\b(?:engineer|developer)\b.*\b(?:machine learning|ml)\b",
    r"\bpython\b.*\b(?:developer|engineer)\b",
    r"\b(?:developer|engineer)\b.*\bpython\b",
    r"\bdata scientist\b",
    r"\bdata analyst\b",
    r"\bnlp\b.*\b(?:engineer|developer)\b",
    r"\b(?:engineer|developer)\b.*\bnlp\b",
))
ADJACENT_TITLE_PATTERNS = tuple(re.compile(pattern, re.I) for pattern in (
    r"\bdata engineer\b", r"\banalytics engineer\b", r"\b(?:bi|business intelligence)\s+(?:developer|analyst)\b",
    r"\bmlops\b", r"\bautomation\s+(?:engineer|developer)\b", r"\bbackend\s+(?:software\s+)?(?:engineer|developer)\b",
    r"\bsoftware engineer\b", r"\bsoftware developer\b", r"\bapplied ai\b",
))
UNRELATED_TITLE = re.compile(
    r"\b(?:sales|account executive|account manager|customer success|human resources|\bhr\b|recruit(?:er|ing)|"
    r"talent acquisition|compliance|\bgrc\b|marketing|communications|public relations|finance|financial analyst|"
    r"accounting|fp\s*&\s*a|financial planning|investment|quality assurance|qa engineer|android|ios|mobile developer)\b",
    re.I,
)
TECHNICAL_EVIDENCE = re.compile(
    r"\b(?:python|fastapi|flask|sql|machine learning|\bml\b|\bai\b|llm|nlp|data analysis|analytics|"
    r"data science|data engineering|data engineer|mlops|model\w*|inference|api|software|automation|script\w*|"
    r"etl|pipeline|algorithm|backend|business intelligence|power bi|tableau|dashboard|report\w*|"
    r"statistics|experimentation|regression|dbt|scikit.learn|pandas)\b",
    re.I,
)
AI_RESPONSIBILITY = re.compile(r"\b(?:build|develop|train|deploy|implement|design|own|create)\b.{0,100}\b(?:ai|ml|llm|model|machine learning|nlp)\b", re.I)
PYTHON_BACKEND = re.compile(r"\b(?:python|fastapi|flask)\b", re.I)

COUNTRIES = (
    "United States", "USA", "U.S.", "US", "United Kingdom", "UK", "Canada", "Australia", "New Zealand",
    "Germany", "France", "Spain", "Italy", "Netherlands", "Ireland", "Switzerland", "Portugal", "Poland",
    "Singapore", "Japan", "Brazil", "Mexico", "Israel", "South Africa", "Europe", "European Union",
    "North America", "EMEA",
)
_country_alt = "|".join(re.escape(country) for country in sorted(COUNTRIES, key=len, reverse=True))
COUNTRY_RESTRICTION = re.compile(
    rf"(?:\b(?:{_country_alt})\s*(?:[-–:]\s*)?(?:only|based|residents?|citizens?|authorization required)\b|"
    rf"\b(?:only|must be based|must reside|must live|work authorization required in)\s+(?:in\s+)?(?:{_country_alt})\b)",
    re.I,
)
INDIA_EXCLUSION = re.compile(
    r"\b(?:excluding|except|not open to|does not hire|cannot hire|cannot employ|not eligible in|outside)\s+(?:in\s+)?India\b",
    re.I,
)
INDIA_ELIGIBILITY = re.compile(
    r"\b(?:hire|employ|accept|open to|eligible for|work from|work remotely from|based in)\s+(?:candidates?\s+)?(?:in\s+)?India\b|"
    r"\bIndia\s+(?:based|eligible|included|supported)\b",
    re.I,
)


def plain_text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def classify_role(title: str, description: str) -> RoleCategory:
    title_text = re.sub(r"[-‐–—]", " ", plain_text(title))
    description_text = re.sub(r"[-‐–—]", " ", plain_text(description))
    direct_title = any(pattern.search(title_text) for pattern in DIRECT_TITLE_PATTERNS)
    if UNRELATED_TITLE.search(title_text) and not direct_title:
        return "Unrelated"

    description_has_evidence = bool(TECHNICAL_EVIDENCE.search(description_text))
    if direct_title:
        return "Direct match" if description_has_evidence else "Adjacent match"

    if any(pattern.search(title_text) for pattern in ADJACENT_TITLE_PATTERNS):
        if re.search(r"\bbackend\b", title_text, re.I) and PYTHON_BACKEND.search(description_text):
            return "Direct match"
        if re.search(r"\bsoftware (?:engineer|developer)\b", title_text, re.I):
            if re.search(r"\b(?:ai|ml|llm|machine learning|nlp)\b", description_text, re.I):
                return "Direct match" if AI_RESPONSIBILITY.search(description_text) else "Adjacent match"
            return "Unrelated"
        if re.search(r"\b(?:data engineer|analytics engineer|bi |business intelligence|mlops|automation)\b", title_text, re.I):
            return "Adjacent match" if description_has_evidence else "Unrelated"
        if re.search(r"\bbackend\b", title_text, re.I):
            return "Adjacent match" if description_has_evidence else "Unrelated"
        return "Adjacent match" if description_has_evidence else "Unrelated"

    # Catch AI/ML product work whose title is generic, without broadening to generic engineering.
    if re.search(r"\b(?:software|backend|platform)\b", title_text, re.I) and re.search(
        r"\b(?:ai|machine learning|\bml\b|llm|nlp|data science|analytics)\b", description_text, re.I
    ):
        return "Direct match" if AI_RESPONSIBILITY.search(description_text) else "Adjacent match"
    # Generic titles must be supported by role-specific description evidence.
    # Generic words such as "software", "SQL", or "dashboard" alone would
    # otherwise pull in unrelated frontend and finance roles.
    relevant_description = re.search(
        r"\b(?:python|fastapi|flask|machine learning|\bml\b|\bai\b|llm|nlp|data science|data analytics|"
        r"data engineering|data engineer|mlops|automation|backend|business intelligence|power bi|tableau|dbt)\b",
        description_text, re.I,
    )
    if relevant_description and re.search(r"\b(?:engineer|developer|analyst|scientist)\b", title_text, re.I):
        return "Adjacent match"
    return "Unrelated"


def classify_geography(location: str, description: str = "") -> GeographicEligibility:
    location_text = plain_text(location)
    description_text = plain_text(description)
    text = f"{location_text} {description_text}"
    if INDIA_EXCLUSION.search(text) or COUNTRY_RESTRICTION.search(text):
        return "Ineligible"
    if re.search(r"\b(?:Bengaluru|Bangalore|India)\b", location_text, re.I):
        return "Eligible"
    if re.search(r"\b(?:worldwide|anywhere|global remote)\b", location_text, re.I):
        return "Eligible"
    if re.search(r"\b(?:work from anywhere|worldwide|global remote)\b", description_text, re.I):
        return "Eligible"
    if INDIA_ELIGIBILITY.search(description_text):
        return "Eligible"
    return "Unclear"


def classify_remote_eligibility(location: str, description: str = "", source_remote: bool | None = None) -> str:
    if source_remote is True:
        return "Remote"
    if source_remote is False:
        text = plain_text(f"{location} {description}")
        if re.search(r"\bhybrid\b", text, re.I):
            return "Hybrid"
        return "On-site"
    text = plain_text(f"{location} {description}")
    if re.search(r"\bhybrid\b", text, re.I):
        return "Hybrid"
    if re.search(r"\bremote\b|work from home|work from anywhere", text, re.I):
        return "Remote"
    return "Unknown"


def classify_salary(salary_min, salary_max, currency: str | None, period: str | None, minimum_ctc_lpa: float = 7) -> str:
    if salary_min is None and salary_max is None:
        return "Unclear"  # Undisclosed salary remains eligible for evaluation.
    if not currency or currency.upper() != "INR" or not period:
        return "Unclear"
    multiplier = {"year": 1, "yearly": 1, "annual": 1, "annually": 1, "month": 12, "monthly": 12}
    annual_max = salary_max if salary_max is not None else salary_min
    factor = multiplier.get(period.lower())
    if factor is None:
        return "Unclear"
    if annual_max * factor < minimum_ctc_lpa * 100_000:
        return "Ineligible"
    if salary_min is not None and salary_min * factor >= minimum_ctc_lpa * 100_000:
        return "Eligible"
    return "Unclear"
