import io
import json
import urllib.error

import pytest

from evaluator import (
    InvalidLLMResponseError,
    LLMAPIError,
    MAX_RETRIES,
    MissingAPIKeyError,
    RateLimitError,
    evaluate,
)
from models import CandidateProfile, JobListing


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


@pytest.fixture
def job():
    return JobListing(
        id="test-job", source="test", title="Python Developer", company="Example", url="https://example.com"
    )


@pytest.fixture(autouse=True)
def gemini_environment(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setattr("evaluator._read_gemini_secret", lambda: None)


def valid_response():
    evaluation = {
        "score": 82,
        "recommendation": "Apply",
        "explanation": "Python and backend experience are relevant.",
        "technical_relevance": 78,
        "role_alignment": "The role builds Python backend services, aligning with the target role.",
        "matching_skills": ["Python", "FastAPI"],
        "skill_matches": [{"skill": "Python", "job_requirement": "Build Python APIs", "profile_evidence": "Python is listed in candidate skills."}],
        "project_matches": [{"project": "AI Coworker", "job_requirement": "Build AI applications", "profile_evidence": "Streamlit prototype; LLM integration is pending."}],
        "transferable_skills": ["Python", "FastAPI"],
        "missing_skills": [],
        "missing_skill_assessments": [],
        "relevant_experience": ["Developed C++ Teamcenter automation utilities."],
        "project_relevance": "The AI Coworker project shows application prototyping experience.",
        "experience_compatibility": "The role's requested range is not stated.",
        "experience_gap": "None identified.",
        "potential_concerns": [],
        "geographic_eligibility": "Eligible",
        "geographic_notes": "Listing says remote worldwide.",
        "salary_eligible": True,
        "salary_notes": "Salary is undisclosed.",
    }
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(evaluation)}]}}]}


def make_http_error(status, headers=None):
    message = json.dumps({"error": {"status": "TEMPORARY", "message": f"provider returned {status}"}}).encode()
    return urllib.error.HTTPError("https://example.com", status, "provider error", headers or {}, io.BytesIO(message))


@pytest.mark.parametrize(
    ("env_name", "key"),
    [("GEMINI_API_KEY", "gemini-test-key"), ("LLM_API_KEY", "shared-test-key")],
)
def test_gemini_key_and_request_are_read_correctly(monkeypatch, job, env_name, key):
    monkeypatch.setenv(env_name, key)
    captured = {}

    def fake_urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeResponse(json.dumps(valid_response()).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    result = evaluate(job, CandidateProfile())

    request = captured["request"]
    assert request.get_header("X-goog-api-key") == key
    assert "/models/gemini-3.5-flash-lite:generateContent" in request.full_url
    assert json.loads(request.data)["generationConfig"]["responseMimeType"] == "application/json"
    assert captured["timeout"] == 45
    assert result.score == 82
    assert result.matching_skills == ["Python", "FastAPI"]
    assert result.relevant_experience
    assert result.evaluated_at


def test_missing_api_key_is_actionable(monkeypatch, job):
    with pytest.raises(MissingAPIKeyError, match="GEMINI_API_KEY"):
        evaluate(job, CandidateProfile())


def test_gemini_rate_limit_is_reported_separately(monkeypatch, job):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    calls = []

    def fake_urlopen(*args, **kwargs):
        calls.append(1)
        raise urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com/", 429, "Too Many Requests", {},
            io.BytesIO(b'{"error":{"status":"RESOURCE_EXHAUSTED","message":"quota exceeded"}}'),
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("evaluator.time.sleep", lambda *_: None)
    with pytest.raises(RateLimitError, match="quota exceeded"):
        evaluate(job, CandidateProfile())
    assert len(calls) == MAX_RETRIES + 1


def test_503_then_success_retries_and_respects_retry_after(monkeypatch, job):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    calls = []
    sleeps = []

    def fake_urlopen(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise make_http_error(503, {"Retry-After": "2"})
        return FakeResponse(json.dumps(valid_response()).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("evaluator.time.sleep", sleeps.append)
    assert evaluate(job, CandidateProfile()).score == 82
    assert len(calls) == 2
    assert sleeps == [2.0]


def test_retry_after_http_date_is_supported():
    from evaluator import _retry_delay

    assert _retry_delay({"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}, 0) == 0


@pytest.mark.parametrize("status", [429, 500, 502, 504])
def test_retryable_statuses_retry_once_before_success(monkeypatch, job, status):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    calls = []
    sleeps = []

    def fake_urlopen(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise make_http_error(status)
        return FakeResponse(json.dumps(valid_response()).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("evaluator.time.sleep", sleeps.append)
    assert evaluate(job, CandidateProfile()).score == 82
    assert len(calls) == 2
    assert sleeps == [1]


def test_repeated_503_raises_after_retry_limit(monkeypatch, job):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    calls = []
    sleeps = []

    def always_503(*args, **kwargs):
        calls.append(1)
        raise make_http_error(503)

    monkeypatch.setattr("urllib.request.urlopen", always_503)
    monkeypatch.setattr("evaluator.time.sleep", sleeps.append)
    with pytest.raises(LLMAPIError, match="HTTP 503"):
        evaluate(job, CandidateProfile())
    assert len(calls) == MAX_RETRIES + 1
    assert sleeps == [1, 2, 4]


def test_invalid_request_is_not_retried(monkeypatch, job):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    calls = []

    def invalid_request(*args, **kwargs):
        calls.append(1)
        raise make_http_error(400)

    monkeypatch.setattr("urllib.request.urlopen", invalid_request)
    monkeypatch.setattr("evaluator.time.sleep", lambda *_: pytest.fail("invalid requests must not retry"))
    with pytest.raises(LLMAPIError, match="HTTP 400"):
        evaluate(job, CandidateProfile())
    assert len(calls) == 1


def test_other_provider_api_errors_are_actionable(monkeypatch, job):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    calls = []

    def fake_urlopen(*args, **kwargs):
        calls.append(1)
        raise urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com/", 401, "Unauthorized", {},
            io.BytesIO(b'{"error":{"message":"key is invalid"}}'),
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("evaluator.time.sleep", lambda *_: pytest.fail("authentication errors must not retry"))
    with pytest.raises(LLMAPIError, match="key is invalid"):
        evaluate(job, CandidateProfile())
    assert calls == [1]


def test_missing_model_is_actionable(monkeypatch, job):
    monkeypatch.setenv("LLM_API_KEY", "test-key")

    def fake_urlopen(*args, **kwargs):
        raise urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com/", 404, "Not Found", {},
            io.BytesIO(b'{"error":{"message":"model not found"}}'),
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(LLMAPIError, match="Check LLM_MODEL"):
        evaluate(job, CandidateProfile())


@pytest.mark.parametrize("project_relevance", [
    "The Conversational Memory Assistant aligns with LLM application work.",
    ["The Conversational Memory Assistant uses JSON memory storage.", "LLM integration is still experimental."],
])
def test_project_relevance_string_and_list_are_normalized(monkeypatch, job, project_relevance):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    payload = json.loads(valid_response()["candidates"][0]["content"]["parts"][0]["text"])
    payload["project_relevance"] = project_relevance
    response = {"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: FakeResponse(json.dumps(response).encode()))
    result = evaluate(job, CandidateProfile())
    assert isinstance(result.project_relevance, str)
    assert "Conversational Memory Assistant" in result.project_relevance


def test_malformed_project_relevance_preserves_raw_response_and_redacts_key(monkeypatch, job):
    key = "secret-test-key"
    monkeypatch.setenv("LLM_API_KEY", key)
    payload = json.loads(valid_response()["candidates"][0]["content"]["parts"][0]["text"])
    payload["project_relevance"] = ["valid statement", 17]
    payload["explanation"] = f"Unexpected echoed credential: {key}"
    text = json.dumps(payload)
    response = {"candidates": [{"content": {"parts": [{"text": text}]}}]}
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: FakeResponse(json.dumps(response).encode()))
    with pytest.raises(InvalidLLMResponseError) as raised:
        evaluate(job, CandidateProfile())
    assert raised.value.raw_response is not None
    assert "valid statement" in raised.value.raw_response
    assert "[REDACTED API KEY]" in raised.value.raw_response
    assert key not in raised.value.raw_response


def test_experience_gap_promotes_plausible_role_to_review(monkeypatch, job):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    job.description = "Requires 9 years of experience with adjacent Python systems work."
    response = valid_response()["candidates"][0]["content"]["parts"][0]["text"]
    payload = json.loads(response)
    payload.update({
        "score": 67,
        "technical_relevance": 72,
        "recommendation": "Skip",
        "experience_gap": "The role asks for 9 years; the profile reports approximately 4.",
    })
    captured_prompt = {}

    def fake_urlopen(request, timeout):
        captured_prompt["text"] = json.loads(request.data)["contents"][0]["parts"][0]["text"]
        return FakeResponse(json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    result = evaluate(job, CandidateProfile())
    assert result.experience_gap.startswith("The role asks for 9 years")
    assert result.recommendation == "Review"
    assert "Do not reject solely because the" in captured_prompt["text"]
    assert "Do not require an exact technology-stack match" in captured_prompt["text"]
    assert "specific job requirement and profile evidence" in captured_prompt["text"]
    assert "Essential, Preferred" in captured_prompt["text"]


def test_unrelated_sales_role_keeps_low_relevance_and_skip(monkeypatch, job):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    job.title = "Sales Development Representative"
    payload = json.loads(valid_response()["candidates"][0]["content"]["parts"][0]["text"])
    payload.update({"score": 5, "technical_relevance": 4, "recommendation": "Skip"})
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: FakeResponse(json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}).encode()),
    )
    result = evaluate(job, CandidateProfile())
    assert result.technical_relevance == 4
    assert result.recommendation == "Skip"


def test_unclear_international_remote_location_requires_review(monkeypatch, job):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    payload = json.loads(valid_response()["candidates"][0]["content"]["parts"][0]["text"])
    payload.update({
        "geographic_eligibility": "Unclear",
        "geographic_notes": "The listing does not specify whether India is eligible.",
        "recommendation": "Apply",
    })
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: FakeResponse(json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}).encode()),
    )
    result = evaluate(job, CandidateProfile())
    assert result.geographic_eligibility == "Unclear"
    assert result.recommendation == "Review"


def test_undisclosed_salary_is_not_rejected(monkeypatch, job):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    payload = json.loads(valid_response()["candidates"][0]["content"]["parts"][0]["text"])
    payload.update({"salary_eligible": False, "salary_notes": "No salary information found", "recommendation": "Skip"})
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: FakeResponse(json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}).encode()),
    )
    result = evaluate(job, CandidateProfile())
    assert result.salary_eligible is True
    assert "undisclosed" in result.salary_notes.lower()
    assert result.recommendation == "Review"


def test_below_minimum_salary_is_explicitly_ineligible(monkeypatch, job):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    job.salary_min, job.salary_max, job.salary_currency, job.salary_period = 500_000, 600_000, "INR", "yearly"
    payload = json.loads(valid_response()["candidates"][0]["content"]["parts"][0]["text"])
    payload.update({"salary_eligible": True, "recommendation": "Apply"})
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: FakeResponse(json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}).encode()),
    )
    result = evaluate(job, CandidateProfile())
    assert result.salary_eligible is False
    assert result.recommendation == "Skip"
    assert "below" in result.salary_notes


def test_missing_skill_is_reported_with_requirement_level(monkeypatch, job):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    payload = json.loads(valid_response()["candidates"][0]["content"]["parts"][0]["text"])
    payload.update({
        "missing_skills": ["PyTorch"],
        "missing_skill_assessments": [{"skill": "PyTorch", "requirement": "Preferred", "job_evidence": "PyTorch is preferred."}],
    })
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: FakeResponse(json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}).encode()),
    )
    result = evaluate(job, CandidateProfile())
    assert result.missing_skills == ["PyTorch"]
    assert result.missing_skill_assessments[0].requirement == "Preferred"


def test_international_remote_that_accepts_india_is_eligible(monkeypatch, job):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    payload = json.loads(valid_response()["candidates"][0]["content"]["parts"][0]["text"])
    payload.update({
        "geographic_eligibility": "Eligible",
        "geographic_notes": "Remote role accepts employees based in India.",
        "recommendation": "Apply",
    })
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: FakeResponse(json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}).encode()),
    )
    result = evaluate(job, CandidateProfile())
    assert result.geographic_eligibility == "Eligible"
    assert result.salary_eligibility == "Unclear"
    assert result.recommendation == "Review"


def test_explicitly_ineligible_location_is_skip(monkeypatch, job):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    job.location = "Remote - US only"
    job.geographic_eligibility = "Ineligible"
    payload = json.loads(valid_response()["candidates"][0]["content"]["parts"][0]["text"])
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: FakeResponse(json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}).encode()),
    )
    result = evaluate(job, CandidateProfile())
    assert result.geographic_eligibility == "Ineligible"
    assert result.recommendation == "Skip"


@pytest.mark.parametrize("body", [b"not-json", b'{"candidates":[]}', b'{"candidates":[{"content":{"parts":[{"text":"{}"}]}}]}'])
def test_invalid_provider_responses_are_not_silently_accepted(monkeypatch, job, body):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: FakeResponse(body))
    with pytest.raises(InvalidLLMResponseError):
        evaluate(job, CandidateProfile())
