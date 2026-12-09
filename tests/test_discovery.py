from discovery import should_evaluate
from models import JobListing
from role_classifier import classify_geography, classify_role, classify_salary


def test_role_classification_uses_title_and_description():
    assert classify_role("Python Backend Developer", "Build APIs with Python, FastAPI, and PostgreSQL") == "Direct match"
    assert classify_role("GenAI Engineer", "Develop LLM applications and retrieval pipelines") == "Direct match"
    assert classify_role("Data Engineer", "Build ETL pipelines and analytics data models") == "Adjacent match"
    assert classify_role("Software Engineer", "Maintain infrastructure used by machine-learning products") == "Adjacent match"


def test_unrelated_roles_are_filtered_from_llm():
    for title, description in (
        ("Account Executive", "Sell AI software to new customers"),
        ("Compliance Engineer", "GRC policies and audit controls"),
        ("HR Associate", "Recruiting and employee relations"),
        ("Frontend Software Engineer", "Build React interfaces with TypeScript"),
        ("FP&A Analyst", "Prepare forecasts and financial dashboards using SQL"),
        ("Android Developer", "Build Kotlin mobile applications"),
    ):
        job = JobListing(id=title, source="test", title=title, company="Example", url="https://example.com",
                        role_category=classify_role(title, description), description=description)
        assert job.role_category == "Unrelated"
        assert not should_evaluate(job.model_dump())


def test_geography_keeps_ambiguous_remote_separate_from_ineligible():
    assert classify_geography("Bengaluru, India") == "Eligible"
    assert classify_geography("Remote - US Only") == "Ineligible"
    assert classify_geography("Remote - US") == "Unclear"
    assert classify_geography("Anywhere") == "Eligible"
    assert classify_geography("Remote (location unspecified)", "The company has an office in India") == "Unclear"
    assert classify_geography("Remote - worldwide", "Worldwide, excluding India") == "Ineligible"


def test_salary_eligibility_keeps_undisclosed_and_applies_inr_floor():
    assert classify_salary(None, None, None, None) == "Unclear"
    assert classify_salary(50_000, 55_000, "INR", "monthly") == "Ineligible"
    assert classify_salary(80_000, 100_000, "INR", "monthly") == "Eligible"
    assert classify_salary(70_000, 90_000, "USD", "yearly") == "Unclear"


def test_evaluation_queue_includes_hard_ineligible_relevant_roles_for_explicit_skip_results():
    base = {
        "role_category": "Adjacent match",
        "geographic_eligibility": "Unclear",
        "salary_eligibility": "Unclear",
    }
    assert should_evaluate(base)
    assert should_evaluate(base | {"geographic_eligibility": "Ineligible"})
    assert should_evaluate(base | {"salary_eligibility": "Ineligible"})
    assert not should_evaluate(base | {"role_category": "Unrelated"})
