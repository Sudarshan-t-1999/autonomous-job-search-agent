from models import JobListing
from salary_normalization import ExchangeRate, normalize_salary


def listing(**updates):
    base = JobListing(id="s", source="test", title="Python Engineer", company="A", url="https://example.org")
    return base.model_copy(update=updates)


def usd_rate(currency):
    assert currency == "USD"
    return ExchangeRate("USD", "INR", 83.25, "2026-12-03", "Test ECB reference")


def test_foreign_annual_salary_records_conversion_rate_and_date():
    result = normalize_salary(listing(salary_min=100000, salary_max=120000, salary_currency="USD", salary_period="annual"), 7, usd_rate)
    assert result.eligibility == "Eligible"
    assert result.annual_inr_min == 8_325_000
    assert result.conversion_rate == 83.25
    assert result.conversion_date == "2026-12-03"
    assert result.conversion_source == "Test ECB reference"


def test_monthly_salary_is_annualized():
    result = normalize_salary(listing(salary_min=7500, salary_max=8000, salary_currency="USD", salary_period="monthly"), 7, usd_rate)
    assert result.annual_inr_min == 7_492_500
    assert result.eligibility == "Eligible"


def test_hourly_requires_explicit_annual_hours():
    unclear = normalize_salary(listing(salary_min=30, salary_currency="USD", salary_period="hourly"), 7, usd_rate)
    assert unclear.eligibility == "Unclear"
    known = normalize_salary(listing(salary_min=30, salary_currency="USD", salary_period="hourly", description="40 hours per week, 50 weeks per year"), 7, usd_rate)
    assert known.annual_inr_min == 4_995_000
    assert known.eligibility == "Eligible"


def test_unknown_currency_or_rate_failure_is_unclear():
    job = listing(salary_min=100000, salary_currency="$", salary_period="annual")
    assert normalize_salary(job, 7).eligibility == "Unclear"
    job = listing(salary_min=100000, salary_currency="USD", salary_period="annual")
    result = normalize_salary(job, 7, lambda _: (_ for _ in ()).throw(RuntimeError("offline")))
    assert result.eligibility == "Unclear"
    assert result.salary_eligible is True


def test_salary_range_crossing_minimum_is_unclear_and_below_is_ineligible():
    crossed = normalize_salary(listing(salary_min=600000, salary_max=900000, salary_currency="INR", salary_period="annual"), 7)
    assert crossed.eligibility == "Unclear"
    low = normalize_salary(listing(salary_min=600000, salary_max=650000, salary_currency="INR", salary_period="annual"), 7)
    assert low.eligibility == "Ineligible"
    assert low.salary_eligible is False
