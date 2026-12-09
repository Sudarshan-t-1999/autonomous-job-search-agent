import json
import logging
import os
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import urllib.error
import urllib.request

import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError
from pydantic import ValidationError

from models import CandidateProfile, Evaluation, JobListing
from role_classifier import classify_geography
from salary_normalization import normalize_salary


class LLMError(RuntimeError):
    """Base class for evaluation failures suitable for showing to the user."""


class MissingAPIKeyError(LLMError):
    pass


class LLMConfigurationError(LLMError):
    pass


class LLMAPIError(LLMError):
    pass


class RateLimitError(LLMAPIError):
    pass


class LLMConnectionError(LLMError):
    pass


class InvalidLLMResponseError(LLMError):
    def __init__(self, message: str, raw_response: str | None = None):
        super().__init__(message)
        self.raw_response = raw_response


def redact_api_key(value: str | None) -> str | None:
    """Remove any configured secret from diagnostic text before persistence/display."""
    if value is None:
        return None
    key = configured_api_key()
    return value.replace(key, "[REDACTED API KEY]") if key else value


RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = 1
logger = logging.getLogger(__name__)


def _read_gemini_secret() -> str | None:
    return st.secrets.get("GEMINI_API_KEY")


def configured_api_key(provider: str | None = None) -> str | None:
    """Resolve a provider key without exposing it to the UI or logs."""
    active_provider = (provider or os.getenv("LLM_PROVIDER", "gemini")).strip().lower()
    if active_provider == "gemini":
        try:
            secret_key = _read_gemini_secret()
        except (StreamlitSecretNotFoundError, OSError) as exc:
            # Missing or unreadable local secrets are normal in environment-only setups.
            logger.info("Streamlit Gemini secret unavailable (%s); checking environment variables.", type(exc).__name__)
            secret_key = None
        if secret_key and str(secret_key).strip():
            return str(secret_key).strip()
        return (os.getenv("GEMINI_API_KEY") or os.getenv("LLM_API_KEY") or "").strip() or None
    if active_provider in {"openai", "openai-compatible"}:
        return (os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or "").strip() or None
    return None


def api_key_available(provider: str | None = None) -> bool:
    return configured_api_key(provider) is not None


def _prompt(job: JobListing, profile: CandidateProfile, salary_assessment=None) -> str:
    facts = profile.model_dump_json(indent=2)
    return f"""Evaluate this job for the candidate using only the supplied candidate profile and job listing.
Do not invent skills, qualifications, work history, project outcomes, salary, or geographic permissions.
For unsupported information, say it is not stated or unclear. Relevant experience and project relevance must
refer only to facts actually present in the candidate profile. Cite job-description evidence for requirements.
Avoid generic experience summaries. Connect every match to a specific job requirement and profile evidence.
Include at most 3 strongest skill_matches and project_matches. For missing skills, label each Essential, Preferred,
or Unclear from job description wording; do not infer essentiality without evidence.
This candidate deliberately considers a broad range of plausible roles. Do not reject solely because the
candidate has fewer years of experience than requested. State the experience difference in experience_gap;
treat it as information, not a disqualifier. Recognize transferable skills and adjacent technical experience.
Do not require an exact technology-stack match. List unfamiliar or missing technologies in missing_skills,
and missing_skill_assessments; label each requirement Essential, Preferred, or Unclear based on the listing.
Do not treat a skill as missing if it is not required or mentioned. Missing skills are not automatic reasons to Skip.
Completely unrelated roles such as sales should have low
technical_relevance and should be Skip. technical_relevance measures task and skill alignment, not the years
of experience match. Otherwise favour Apply or Review when there is a plausible fit.

Return valid JSON with all of these fields: score (overall suitability 0-100), recommendation (Apply, Review, or Skip),
role_alignment (brief assessment grounded in responsibilities), technical_relevance (0-100), matching_skills
(skills present in the profile and relevant to this role), transferable_skills (relevant candidate experience or skills),
missing_skills (list of skill names), missing_skill_assessments (list of objects with skill, requirement, job_evidence),
relevant_experience (list of relevant professional facts copied or faithfully summarized from the profile),
project_relevance (brief assessment grounded in profile projects; string or list of strings), skill_matches
(list of objects with skill, job_requirement, profile_evidence), project_matches (list of objects with project,
job_requirement, profile_evidence), experience_compatibility (brief text), experience_gap,
potential_concerns (list), explanation (short evidence-based recommendation), geographic_eligibility (Eligible, Ineligible,
or Unclear), geographic_notes (specific location evidence), salary_eligible (boolean), salary_notes (pay evidence or state
that salary is undisclosed). Skip only for a completely unrelated role or a clearly unmet hard constraint such as an explicit
geographic restriction excluding India or clearly below-minimum pay. If an international remote listing
does not say whether India is allowed, use Unclear and recommend Review when the role otherwise fits; do
not assume it accepts India-based workers. Mark India-compatible or worldwide listings Eligible, explicit
region exclusions such as US-only Ineligible, and missing/ambiguous policy Unclear. Include the specific
location wording in geographic_notes. Treat undisclosed salary as eligible. Minimum is INR
{profile.minimum_ctc_lpa} LPA; reject pay only when clearly below that floor. Never claim excluded skills.
Deterministic salary assessment (authoritative): {salary_assessment.notes if salary_assessment else "Unclear"}.
Set salary_eligible false only when this assessment is Ineligible; otherwise true.
Saved role classification: {job.role_category}.
Saved geographic eligibility: {job.geographic_eligibility}; saved salary eligibility: {job.salary_eligibility}.
Salary values/currency/period: {job.salary_min} - {job.salary_max} {job.salary_currency} {job.salary_period}.
Candidate facts (the only source of candidate claims): {facts}
Job: {job.title} at {job.company}; location: {job.location}; tags: {job.tags}; employment type: {job.employment_type}
Description: {job.description[:12000]}"""


def _retry_delay(headers, retry_number: int) -> float:
    retry_after = headers.get("Retry-After") if headers else None
    if retry_after:
        try:
            return max(0.0, float(retry_after))
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(retry_after)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    return RETRY_BACKOFF_SECONDS * (2**retry_number)


def _calibrate_broad_recommendation(evaluation: Evaluation) -> Evaluation:
    # Keep plausible adjacent roles in the review queue despite stack or seniority gaps.
    if evaluation.geographic_eligibility == "Ineligible" or not evaluation.salary_eligible:
        evaluation.recommendation = "Skip"
        return evaluation
    if evaluation.geographic_eligibility == "Unclear" and evaluation.recommendation == "Apply":
        evaluation.recommendation = "Review"
    if (
        evaluation.recommendation == "Skip"
        and evaluation.technical_relevance is not None
        and evaluation.technical_relevance >= 20
        and evaluation.geographic_eligibility != "Ineligible"
        and evaluation.salary_eligible
    ):
        evaluation.recommendation = "Review"
    return evaluation


def _apply_listing_constraints(evaluation: Evaluation, job: JobListing, profile: CandidateProfile, salary=None) -> Evaluation:
    updates = {}
    geographic_status = classify_geography(job.location, job.description)
    salary = salary or normalize_salary(job, profile.minimum_ctc_lpa)
    if job.geographic_eligibility == "Ineligible" or geographic_status == "Ineligible":
        updates.update({
            "geographic_eligibility": "Ineligible",
            "location_eligible": False,
            "geographic_notes": f"The saved listing classification marks this location ineligible: {job.location}. Provider assessment: {evaluation.geographic_notes}",
        })
    updates.update({
        "salary_eligibility": salary.eligibility,
        "salary_eligible": salary.salary_eligible,
        "salary_notes": salary.notes,
        "salary_conversion_rate": salary.conversion_rate,
        "salary_conversion_date": salary.conversion_date,
        "salary_conversion_source": salary.conversion_source,
        "salary_annual_inr_min": salary.annual_inr_min,
        "salary_annual_inr_max": salary.annual_inr_max,
    })
    result = evaluation.model_copy(update=updates)
    if result.geographic_eligibility == "Ineligible" or salary.eligibility == "Ineligible":
        result.recommendation = "Skip"
    elif salary.eligibility == "Unclear" and result.recommendation == "Apply":
        result.recommendation = "Review"
    return result


def _request(provider: str, prompt: str, api_key: str) -> tuple[urllib.request.Request, str]:
    if provider == "gemini":
        model = os.getenv("LLM_MODEL", "gemini-3.5-flash-lite")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        }
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        )
        return request, "gemini"

    base = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("LLM_MODEL", "gpt-4o-mini")
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "response_format": {"type": "json_object"},
    }
    request = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
    )
    return request, "openai-compatible"


def _extract_text(data: dict, provider: str) -> str:
    try:
        if provider == "gemini":
            return data["candidates"][0]["content"]["parts"][0]["text"]
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise InvalidLLMResponseError(
            "The provider returned no evaluation text. Check the model response and safety or token limits."
        ) from exc


def _raise_api_error(exc: urllib.error.HTTPError) -> None:
    try:
        body = json.loads(exc.read().decode("utf-8"))
        detail = body.get("error", {}).get("message", "")
        code = body.get("error", {}).get("status", "")
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
        detail, code = "", ""

    if exc.code == 429:
        raise RateLimitError(
            f"The LLM provider rate limit or quota was reached ({code or exc.code}). "
            f"{detail or 'Wait before retrying, or check your provider quota and billing.'}"
        ) from exc
    if exc.code in (401, 403):
        raise LLMAPIError(
            f"The provider rejected the API key or its permissions ({exc.code}). "
            "Check that the key is valid and enabled for this API. " + detail
        ) from exc
    if exc.code == 404:
        raise LLMAPIError(
            f"The provider could not find the configured model or endpoint (404). "
            "Check LLM_MODEL and the provider API version. " + detail
        ) from exc
    if exc.code >= 500:
        raise LLMAPIError(
            f"The LLM provider is temporarily unavailable (HTTP {exc.code}). "
            "Wait briefly and retry; check the provider status if the problem continues. " + detail
        ) from exc
    raise LLMAPIError(f"The LLM provider returned HTTP {exc.code}. {detail}".strip()) from exc


def evaluate(job: JobListing, profile: CandidateProfile) -> Evaluation:
    """Call Gemini or an OpenAI-compatible API and validate its structured result."""
    provider = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
    if provider not in {"gemini", "openai", "openai-compatible"}:
        raise LLMConfigurationError("LLM_PROVIDER must be gemini or openai-compatible.")

    api_key = configured_api_key(provider)
    if not api_key:
        key_location = "GEMINI_API_KEY in .streamlit/secrets.toml, GEMINI_API_KEY, or LLM_API_KEY" if provider == "gemini" else "LLM_API_KEY or OPENAI_API_KEY"
        raise MissingAPIKeyError(f"Missing API key. Configure {key_location}, then restart Streamlit.")

    salary_assessment = normalize_salary(job, profile.minimum_ctc_lpa)
    request, response_provider = _request(provider, _prompt(job, profile, salary_assessment), api_key)
    data = None
    raw_provider_response = None
    for retry_number in range(MAX_RETRIES + 1):
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                try:
                    raw_provider_response = response.read().decode("utf-8")
                    data = json.loads(raw_provider_response)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise InvalidLLMResponseError(
                        "The provider response was not valid JSON.", redact_api_key(raw_provider_response)
                    ) from exc
            break
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRYABLE_STATUS_CODES or retry_number == MAX_RETRIES:
                _raise_api_error(exc)
            delay = _retry_delay(exc.headers, retry_number)
            exc.close()
            time.sleep(delay)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LLMConnectionError(
                f"Could not reach the LLM provider: {getattr(exc, 'reason', str(exc))}. Check network access and retry."
            ) from exc

    provider_response = raw_provider_response or json.dumps(data, ensure_ascii=False)
    try:
        text = _extract_text(data, response_provider)
    except InvalidLLMResponseError as exc:
        raise InvalidLLMResponseError(str(exc), redact_api_key(provider_response)) from exc
    required_fields = {
        "score", "technical_relevance", "transferable_skills", "missing_skills", "experience_gap",
        "geographic_eligibility", "geographic_notes", "salary_eligible", "recommendation", "explanation",
        "role_alignment", "matching_skills", "missing_skill_assessments", "relevant_experience",
        "project_relevance", "experience_compatibility", "potential_concerns", "salary_notes",
    }
    try:
        payload = json.loads(text)
        if isinstance(payload, dict) and isinstance(payload.get("project_relevance"), list):
            parts = payload["project_relevance"]
            if not parts or any(not isinstance(part, str) or not part.strip() for part in parts):
                raise InvalidLLMResponseError("project_relevance must be a non-empty string or list of strings.", redact_api_key(text))
            payload["project_relevance"] = " ".join(part.strip() for part in parts)
        elif isinstance(payload, dict) and (not isinstance(payload.get("project_relevance"), str) or not payload["project_relevance"].strip()):
            raise InvalidLLMResponseError("project_relevance must be a non-empty string or list of strings.", redact_api_key(text))
        if not isinstance(payload, dict) or required_fields - payload.keys():
            missing = sorted(required_fields - payload.keys()) if isinstance(payload, dict) else sorted(required_fields)
            raise InvalidLLMResponseError(f"The evaluation response is missing required fields: {', '.join(missing)}", redact_api_key(text))
        result = Evaluation.model_validate(payload)
        result = _apply_listing_constraints(result, job, profile, salary_assessment)
        result = _calibrate_broad_recommendation(result)
        result.evaluated_at = datetime.now(timezone.utc).isoformat()
        return result
    except json.JSONDecodeError as exc:
        raise InvalidLLMResponseError("The model evaluation text is not valid JSON.", redact_api_key(text)) from exc
    except InvalidLLMResponseError:
        raise
    except ValidationError as exc:
        raise InvalidLLMResponseError(
            "The provider returned JSON that does not match the required evaluation fields: "
            + str(exc), redact_api_key(text)
        ) from exc
