from db import list_evaluation_history, list_jobs, load_profile, save_evaluation, save_evaluation_failure, save_jobs, save_profile
from models import CandidateProfile, Evaluation, JobListing


def test_profile_validates_and_persists(tmp_path):
    path = tmp_path / "test.db"
    profile = CandidateProfile()
    save_profile(profile, path)
    assert load_profile(path).minimum_ctc_lpa == 7
    assert "Docker" in load_profile(path).excluded_skills


def test_job_deduplication(tmp_path):
    path = tmp_path / "test.db"
    job = JobListing(id="remoteok:1", source="Remote OK", title="Python Developer", company="Example", url="https://example.com",
                     discovery_keywords=["tag:python"])
    duplicate = job.model_copy(update={"discovery_keywords": ["tag:backend"]})
    assert save_jobs([job, duplicate], path) == 1
    assert save_jobs([job], path) == 0
    assert len(list_jobs(path)) == 1
    assert set(list_jobs(path)[0]["discovery_keywords"]) == {"tag:python", "tag:backend"}


def test_evaluation_schema_rejects_invalid_score():
    evaluation = Evaluation.model_validate({"score": 85, "recommendation": "Apply", "explanation": "Python match",
        "matching_skills": ["Python"], "gaps": [], "location_eligible": True, "salary_eligible": True})
    assert evaluation.score == 85
    try:
        Evaluation.model_validate({**evaluation.model_dump(), "score": 110})
    except ValueError:
        pass
    else:
        raise AssertionError("Out-of-range scores must fail validation")


def test_evaluation_history_timestamps_success_and_preserves_it_on_later_failure(tmp_path):
    path = tmp_path / "history.db"
    job = JobListing(id="history-1", source="test", title="Python Developer", company="Example",
                     url="https://example.com")
    save_jobs([job], path)
    result = Evaluation(score=80, recommendation="Review", explanation="Profile and role overlap.", salary_eligible=True)
    save_evaluation(job.id, result, path)
    save_evaluation_failure(job.id, "Temporary provider outage", path, raw_response='{"invalid": true}')

    stored = list_jobs(path)[0]
    assert stored["evaluation"].score == 80
    assert stored["evaluation_timestamp"]
    history = list_evaluation_history(job.id, path)
    assert [entry["status"] for entry in history] == ["failed", "succeeded"]
    assert history[0]["raw_response"] == '{"invalid": true}'
    assert history[1]["evaluation"].evaluated_at == stored["evaluation"].evaluated_at
