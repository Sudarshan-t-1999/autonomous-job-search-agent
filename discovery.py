from db import load_profile, save_jobs
from models import JobListing
from role_classifier import classify_geography, classify_remote_eligibility, classify_role, classify_salary, plain_text
from sources.jobicy import fetch_jobs as fetch_jobicy
from sources.jobsforce_india import fetch_jobs as fetch_jobsforce_india
from sources.remoteok import fetch_jobs as fetch_remoteok

SOURCES = (
    ("JobsForce India", fetch_jobsforce_india),
    ("Jobicy", fetch_jobicy),
    ("Remote OK", fetch_remoteok),
)


def should_evaluate(job: dict) -> bool:
    # Suitability evaluation must explicitly record hard geographic/salary
    # exclusions for relevant roles; only unrelated roles are omitted.
    return job["role_category"] in {"Direct match", "Adjacent match"}


def _classify(job: JobListing, minimum_ctc_lpa: float) -> JobListing:
    job.description = plain_text(job.description)
    job.role_category = classify_role(job.title, job.description)
    if job.remote_eligibility == "Unknown":
        job.remote_eligibility = classify_remote_eligibility(job.location, job.description)
    job.geographic_eligibility = classify_geography(job.location, job.description)
    job.salary_eligibility = classify_salary(
        job.salary_min, job.salary_max, job.salary_currency, job.salary_period, minimum_ctc_lpa
    )
    return job


def discover_all() -> dict:
    """Fetch each supported source, classify before persistence/evaluation, and report per-source counts."""
    report = {"sources": [], "jobs": []}
    minimum_ctc_lpa = load_profile().minimum_ctc_lpa
    for source_name, fetch in SOURCES:
        try:
            jobs = [_classify(job, minimum_ctc_lpa) for job in fetch()]
            inserted = save_jobs(jobs)
            source_report = {
                "source": source_name,
                "fetched": len(jobs),
                "inserted": inserted,
                "direct": sum(job.role_category == "Direct match" for job in jobs),
                "adjacent": sum(job.role_category == "Adjacent match" for job in jobs),
                "unrelated": sum(job.role_category == "Unrelated" for job in jobs),
                "geography_ineligible": sum(job.geographic_eligibility == "Ineligible" for job in jobs),
                "examples": [
                    {"title": job.title, "company": job.company, "role_category": job.role_category,
                     "source": source_name, "url": job.url}
                    for job in jobs[:3]
                ],
            }
            report["jobs"].extend(jobs)
        except Exception as exc:
            source_report = {"source": source_name, "fetched": 0, "inserted": 0, "error": str(exc),
                             "direct": 0, "adjacent": 0, "unrelated": 0, "geography_ineligible": 0,
                             "examples": []}
        report["sources"].append(source_report)

    for category in ("Direct match", "Adjacent match", "Unrelated"):
        examples = [job for job in report["jobs"] if job.role_category == category][:3]
        report[category] = [
            {"title": job.title, "company": job.company, "source": job.source, "url": job.url}
            for job in examples
        ]
    report["total_fetched"] = len(report["jobs"])
    report["direct"] = sum(item["direct"] for item in report["sources"])
    report["adjacent"] = sum(item["adjacent"] for item in report["sources"])
    report["unrelated"] = sum(item["unrelated"] for item in report["sources"])
    report["geography_ineligible"] = sum(item["geography_ineligible"] for item in report["sources"])
    report["inserted"] = sum(item["inserted"] for item in report["sources"])
    return report
