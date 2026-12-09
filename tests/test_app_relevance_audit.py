from pathlib import Path

from streamlit.testing.v1 import AppTest

import db
from models import CandidateProfile, JobListing


def test_relevance_audit_is_visible_and_flags_are_saved_separately(monkeypatch):
    listing = JobListing(
        id="audit-job", source="test", title="Python Developer", company="Example",
        location="Bengaluru, India", description="Python backend work. " * 10,
        url="https://example.com/job", role_category="Direct match", discovery_keywords=["tag:python"],
    )
    row = listing.model_dump() | {"tags": [], "evaluation": None, "status": "New"}
    monkeypatch.setattr(db, "list_jobs", lambda: [row])
    monkeypatch.setattr(db, "load_profile", lambda: CandidateProfile())
    monkeypatch.setattr(db, "get_job_counts", lambda: {
        "direct": 1, "adjacent": 0, "unrelated": 0, "geography_ineligible": 0,
        "sent_to_llm": 0, "sources": [],
    })
    monkeypatch.setattr(db, "list_relevance_feedback", lambda: [])
    saved = []
    monkeypatch.setattr(db, "save_relevance_feedback", lambda *args: saved.append(args))

    app = AppTest.from_file(str(Path(__file__).parents[1] / "app.py")).run()
    assert any(item.value == "Relevance Audit" for item in app.header)
    assert any(item.label.startswith("Direct matches (1)") for item in app.expander)
    next(item for item in app.button if item.label == "Save audit flag").click().run()

    assert saved == [("audit-job", "False positive", "")]
    assert any("Audit flag saved" in item.value for item in app.success)
