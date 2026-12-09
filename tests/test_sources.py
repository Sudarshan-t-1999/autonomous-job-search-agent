import json

from sources import jobicy, jobsforce_india


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


def test_jobicy_targeted_queries_merge_duplicate_keywords(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        return FakeResponse({"jobs": [{
            "id": 42, "jobTitle": "Python Backend Developer", "companyName": "Example",
            "jobGeo": "India", "jobDescription": "Build FastAPI services", "url": "https://example.com/42",
            "jobType": ["Full-time"],
        }]})

    monkeypatch.setattr(jobicy, "SEARCH_TAGS", ("python", "backend"))
    monkeypatch.setattr(jobicy, "urlopen", fake_urlopen)
    jobs = jobicy.fetch_jobs()
    assert len(jobs) == 1
    assert jobs[0].source == "Jobicy"
    assert jobs[0].discovery_keywords == ["tag:python", "tag:backend"]
    assert len(calls) == 2


def test_jobsforce_search_fetches_full_detail_and_retains_keyword(monkeypatch):
    calls = []

    def fake_get_json(url):
        calls.append(url)
        if url.startswith("search?") and "city=Bengaluru" in url:
            return {"results": [{
                "id": "abc", "title": "Python Developer", "summary": "Build APIs",
                "hiring": {"display": "Example"}, "location": {"city": "Bengaluru", "country": "India"},
                "url": "https://example.com/abc",
            }]}
        return {"description": "Build Python APIs with FastAPI", "responsibilities": ["Own backend services"]}

    monkeypatch.setattr(jobsforce_india, "SEARCH_TERMS", ("Python Developer",))
    monkeypatch.setattr(jobsforce_india, "_get_json", fake_get_json)
    # Keep the request URL deterministic while testing the source's normalization flow.
    monkeypatch.setattr(jobsforce_india, "API_URL", "search")
    jobs = jobsforce_india.fetch_jobs()
    assert len(jobs) == 1
    assert calls[0].startswith("search?")
    assert "search/abc" in calls
    assert "FastAPI" in jobs[0].description
    assert jobs[0].discovery_keywords == ["Python Developer"]
    assert jobs[0].company == "Example"
