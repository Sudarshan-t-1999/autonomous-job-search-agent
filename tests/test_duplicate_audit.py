from duplicate_audit import find_possible_duplicates


def test_likely_duplicate_is_flagged_without_mutating_listings():
    jobs = [
        {"id": "1", "title": "Senior Python Backend Engineer", "company": "Example Inc", "location": "Bengaluru, India", "description": "Build and maintain Python APIs using FastAPI, PostgreSQL, Docker, and cloud services."},
        {"id": "2", "title": "Senior Python Backend Engineer", "company": "Example", "location": "Bengaluru, India", "description": "Build and maintain Python APIs using FastAPI, PostgreSQL, Docker, and cloud services."},
    ]
    pairs = find_possible_duplicates(jobs)
    assert len(pairs) == 1
    assert len(jobs) == 2
    assert jobs[0]["id"] == "1" and jobs[1]["id"] == "2"


def test_same_company_distinct_roles_are_not_flagged():
    jobs = [
        {"id": "1", "title": "Python Backend Engineer", "company": "Example Ltd", "location": "Bengaluru", "description": "Build APIs and backend services with Python and FastAPI."},
        {"id": "2", "title": "Data Scientist", "company": "Example", "location": "Bengaluru", "description": "Develop machine learning models and perform statistical analysis of customer data."},
    ]
    assert find_possible_duplicates(jobs) == []


def test_same_title_different_vacancies_location_or_description_stay_distinct():
    jobs = [
        {"id": "1", "title": "Python Backend Engineer", "company": "Example", "location": "Bengaluru", "description": "Build APIs with Python and FastAPI."},
        {"id": "2", "title": "Python Backend Engineer", "company": "Example", "location": "London", "description": "Build distributed payment systems using Java and Kafka."},
    ]
    assert find_possible_duplicates(jobs) == []
