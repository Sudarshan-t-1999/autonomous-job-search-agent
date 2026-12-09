import logging

from streamlit.testing.v1 import AppTest

import db
import evaluator
from evaluator import LLMAPIError, RateLimitError
from models import CandidateProfile, Evaluation, JobListing


def test_evaluation_failure_remains_visible_after_rerun(monkeypatch, caplog):
    listing = JobListing(
        id="remoteok:test", source="Remote OK", title="Python Developer", company="Example",
        url="https://example.com", description="Python backend role",
    )
    row = listing.model_dump() | {"tags": [], "evaluation": None, "status": "New",
                                  "role_category": "Direct match", "geographic_eligibility": "Eligible",
                                  "salary_eligibility": "Unclear"}
    monkeypatch.setattr(db, "list_jobs", lambda: [row])
    monkeypatch.setattr(db, "load_profile", lambda: CandidateProfile())
    monkeypatch.setattr(db, "save_evaluation", lambda *args: None)
    monkeypatch.setattr(db, "save_evaluation_failure", lambda *args, **kwargs: None)
    monkeypatch.setattr(db, "mark_evaluation_attempt", lambda *args: None)
    monkeypatch.setattr(db, "list_evaluation_history", lambda *args: [])
    monkeypatch.setattr(db, "get_job_counts", lambda: {"direct": 1, "adjacent": 0, "unrelated": 0,
                                                         "geography_ineligible": 0, "sent_to_llm": 0, "sources": []})

    def fail_evaluation(*args):
        raise RateLimitError("Quota reached. Wait before retrying.")

    monkeypatch.setattr(evaluator, "evaluate", fail_evaluation)
    caplog.set_level(logging.ERROR)
    from pathlib import Path

    app_path = Path(__file__).parents[1] / "app.py"
    app = AppTest.from_file(str(app_path)).run()
    button = next(item for item in app.button if item.label.startswith(("Evaluate ", "Retry ")))
    button.click().run()

    messages = [item.value for item in app.error]
    assert any("RateLimitError" in message and "Quota reached" in message for message in messages)
    assert not app.exception
    assert any(record.exc_info for record in caplog.records)


def test_retry_only_calls_jobs_without_saved_evaluations(monkeypatch):
    rows = []
    for identifier in ("job-b", "job-a"):
        listing = JobListing(
            id=identifier, source="Remote OK", title="Python Developer", company="Example",
            url=f"https://example.com/{identifier}",
        )
        rows.append(listing.model_dump() | {"tags": [], "evaluation": None, "status": "New",
                                           "role_category": "Adjacent match", "geographic_eligibility": "Eligible",
                                           "salary_eligibility": "Unclear"})

    monkeypatch.setattr(db, "list_jobs", lambda: rows)
    monkeypatch.setattr(db, "load_profile", lambda: CandidateProfile())
    monkeypatch.setattr(db, "get_job_counts", lambda: {"direct": 0, "adjacent": 2, "unrelated": 0,
                                                         "geography_ineligible": 0, "sent_to_llm": 0, "sources": []})
    monkeypatch.setattr(db, "mark_evaluation_attempt", lambda *args: None)
    monkeypatch.setattr(db, "save_evaluation_failure", lambda job_id, error, **kwargs: next(
        row for row in rows if row["id"] == job_id
    ).update({"evaluation_error": error}))
    monkeypatch.setattr(db, "list_evaluation_history", lambda *args: [])

    def save_evaluation(job_id, evaluation):
        row = next(row for row in rows if row["id"] == job_id)
        row["evaluation"] = evaluation
        row["evaluation_error"] = None

    monkeypatch.setattr(db, "save_evaluation", save_evaluation)
    calls = []

    def evaluate_with_one_failure(job, _profile):
        calls.append(job.id)
        if job.id == "job-b" and calls.count("job-b") == 1:
            raise LLMAPIError("Temporary failure for this listing.")
        return Evaluation(
            score=80, recommendation="Apply", explanation="Relevant experience.", technical_relevance=78,
            transferable_skills=["Python"], missing_skills=[], experience_gap="Not stated",
            geographic_eligibility="Eligible", salary_eligible=True,
        )

    monkeypatch.setattr(evaluator, "evaluate", evaluate_with_one_failure)
    from pathlib import Path

    app = AppTest.from_file(str(Path(__file__).parents[1] / "app.py")).run()
    next(item for item in app.button if item.label.startswith("Evaluate ")).click().run()
    assert calls == ["job-b", "job-a"]
    assert next(row for row in rows if row["id"] == "job-a")["evaluation"] is not None
    next(item for item in app.button if item.label.startswith(("Evaluate ", "Retry "))).click().run()
    assert calls == ["job-b", "job-a", "job-b"]
    assert all(row["evaluation"] is not None for row in rows)
