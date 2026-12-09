from pathlib import Path

from streamlit.runtime import secrets as secrets_runtime
from streamlit.runtime.secrets import Secrets
from streamlit.errors import StreamlitSecretNotFoundError
from streamlit.testing.v1 import AppTest

import evaluator
import db
from models import CandidateProfile, JobListing


def test_gemini_key_uses_streamlit_secret_before_environment(monkeypatch):
    monkeypatch.setattr(evaluator, "_read_gemini_secret", lambda: "  secret-test-value  ")
    monkeypatch.setenv("GEMINI_API_KEY", "environment-gemini")
    monkeypatch.setenv("LLM_API_KEY", "environment-shared")

    assert evaluator.configured_api_key("gemini") == "secret-test-value"
    assert evaluator.api_key_available("gemini") is True


def test_gemini_key_falls_back_to_gemini_then_shared_environment_key(monkeypatch):
    monkeypatch.setattr(evaluator, "_read_gemini_secret", lambda: None)
    monkeypatch.setenv("GEMINI_API_KEY", "environment-gemini")
    monkeypatch.setenv("LLM_API_KEY", "environment-shared")
    assert evaluator.configured_api_key("gemini") == "environment-gemini"

    monkeypatch.delenv("GEMINI_API_KEY")
    assert evaluator.configured_api_key("gemini") == "environment-shared"


def test_missing_or_inaccessible_secrets_falls_back_without_exposing_value(monkeypatch):
    def inaccessible():
        raise PermissionError("secrets file unavailable")

    monkeypatch.setattr(evaluator, "_read_gemini_secret", inaccessible)
    monkeypatch.setenv("LLM_API_KEY", "environment-shared")
    assert evaluator.configured_api_key("gemini") == "environment-shared"
    assert evaluator.api_key_available("gemini") is True


def test_missing_secrets_file_falls_back_to_environment(monkeypatch):
    def missing():
        raise StreamlitSecretNotFoundError("No local secrets file")

    monkeypatch.setattr(evaluator, "_read_gemini_secret", missing)
    monkeypatch.setenv("GEMINI_API_KEY", "environment-gemini")
    assert evaluator.configured_api_key("gemini") == "environment-gemini"


def test_reads_gemini_key_from_streamlit_secrets_toml(monkeypatch, tmp_path):
    secrets_file = tmp_path / ".streamlit" / "secrets.toml"
    secrets_file.parent.mkdir()
    secrets_file.write_text('GEMINI_API_KEY = "toml-test-value"\n', encoding="utf-8")

    original_get_option = secrets_runtime.config.get_option
    monkeypatch.setattr(
        secrets_runtime.config,
        "get_option",
        lambda name: [str(secrets_file)] if name == "secrets.files" else original_get_option(name),
    )
    monkeypatch.setattr(Secrets, "_maybe_install_file_watchers", lambda self: None)
    monkeypatch.setattr(evaluator.st, "secrets", Secrets())
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    assert evaluator.configured_api_key("gemini") == "toml-test-value"
    assert evaluator.api_key_available("gemini") is True


def test_gitignore_excludes_local_streamlit_secrets():
    gitignore = Path(__file__).parents[1] / ".gitignore"
    assert ".streamlit/secrets.toml" in gitignore.read_text(encoding="utf-8").splitlines()


def test_dashboard_reports_key_availability_without_rendering_the_secret(monkeypatch):
    listing = JobListing(id="status-check", source="test", title="Python Developer", company="Example",
                         url="https://example.com", role_category="Direct match")
    row = listing.model_dump() | {"tags": [], "evaluation": None, "status": "New"}
    monkeypatch.setattr(evaluator, "_read_gemini_secret", lambda: "do-not-render-this-secret")
    monkeypatch.setattr(db, "load_profile", lambda: CandidateProfile())
    monkeypatch.setattr(db, "list_jobs", lambda: [row])
    monkeypatch.setattr(db, "get_job_counts", lambda: {
        "direct": 1, "adjacent": 0, "unrelated": 0, "geography_ineligible": 0,
        "sent_to_llm": 0, "sources": [],
    })
    monkeypatch.setattr(db, "list_relevance_feedback", lambda: [])
    monkeypatch.setattr(db, "list_evaluation_history", lambda: [])

    app = AppTest.from_file(str(Path(__file__).parents[1] / "app.py")).run()
    captions = [item.value for item in app.caption]
    assert "LLM API key: Available" in captions
    assert all("do-not-render-this-secret" not in caption for caption in captions)
from pathlib import Path

