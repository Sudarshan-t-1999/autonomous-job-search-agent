from db import list_jobs, list_relevance_feedback, save_jobs, save_relevance_feedback
from models import JobListing
from relevance_audit import audit_summary, classification_reason, target_role


def _job(identifier, title, category, description, url=None):
    return {
        "id": identifier,
        "title": title,
        "company": "Example",
        "location": "Bengaluru, India",
        "source": "test",
        "url": url or f"https://example.com/{identifier}",
        "role_category": category,
        "description": description,
        "discovery_keywords": ["title:python"],
    }


def test_target_role_audit_buckets_primary_roles_and_adjacent_other():
    assert target_role(_job("1", "GenAI Engineer", "Direct match", "Build LLM tools")) == "AI / GenAI Engineer"
    assert target_role(_job("2", "LLM Application Developer", "Direct match", "Build RAG")) == "LLM Engineer"
    assert target_role(_job("3", "Python Backend Developer", "Direct match", "FastAPI")) == "Backend Developer"
    assert target_role(_job("4", "Data Scientist", "Direct match", "Statistics")) == "Data Scientist"
    assert target_role(_job("5", "MLOps Engineer", "Adjacent match", "Deploy models")) == "Other relevant roles"


def test_audit_summary_reports_per_role_description_gaps_and_exact_url_duplicates():
    jobs = [
        _job("1", "Python Developer", "Direct match", "Python services " * 12, "https://example.com/post?source=a"),
        _job("2", "Backend Developer", "Adjacent match", "Short description", "https://example.com/post?source=b"),
        _job("3", "Account Executive", "Unrelated", "Sell services"),
    ]
    summary = audit_summary(jobs)
    assert summary["by_role"]["Python Developer"] == {"direct": 1, "adjacent": 0}
    assert summary["by_role"]["Backend Developer"] == {"direct": 0, "adjacent": 1}
    assert summary["insufficient_descriptions"] == 2
    assert summary["duplicate_url_listings"] == 1
    assert summary["expired_status"] == "Not verified"
    assert "Saved as Adjacent match" in classification_reason(jobs[1])


def test_feedback_is_persisted_without_changing_saved_classification(tmp_path):
    path = tmp_path / "audit.db"
    listing = JobListing(id="job-1", source="test", title="Python Developer", company="Example",
                         url="https://example.com", role_category="Direct match")
    save_jobs([listing], path)
    save_relevance_feedback("job-1", "False positive", "Description was about sales", path)

    assert list_jobs(path)[0]["role_category"] == "Direct match"
    feedback = list_relevance_feedback(path)
    assert len(feedback) == 1
    assert feedback[0]["flag"] == "False positive"
    assert feedback[0]["notes"] == "Description was about sales"


def test_feedback_flag_validation(tmp_path):
    try:
        save_relevance_feedback("job-1", "Delete listing", path=tmp_path / "audit.db")
    except ValueError as exc:
        assert "Unsupported" in str(exc)
    else:
        raise AssertionError("Only false positive and false negative flags should be accepted")
