"""Deterministic salary conversion and eligibility using dated reference rates."""

import json
import math
import re
import threading
import time
from dataclasses import dataclass
from datetime import date
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


RATE_API = "https://api.frankfurter.dev/v2/providers/ecb/rate"
RATE_SOURCE = "Frankfurter ECB reference rates"
MINIMUM_RATE_CACHE_SECONDS = 6 * 60 * 60
_RATE_CACHE: dict[str, tuple[float, "ExchangeRate"]] = {}
_RATE_CACHE_LOCK = threading.Lock()

CURRENCY_SYMBOLS = {
    "€": "EUR", "£": "GBP", "₹": "INR", "US$": "USD", "CA$": "CAD", "C$": "CAD",
    "AU$": "AUD", "A$": "AUD", "NZ$": "NZD", "CHF": "CHF",
}


@dataclass(frozen=True)
class ExchangeRate:
    base: str
    quote: str
    rate: float
    date: str | None
    source: str = RATE_SOURCE


@dataclass(frozen=True)
class SalaryAssessment:
    eligibility: str
    salary_eligible: bool
    notes: str
    conversion_rate: float | None = None
    conversion_date: str | None = None
    conversion_source: str | None = None
    annual_inr_min: float | None = None
    annual_inr_max: float | None = None


class ExchangeRateUnavailable(RuntimeError):
    pass


def _currency_code(value: str | None) -> str | None:
    raw = (value or "").strip()
    if raw in CURRENCY_SYMBOLS:
        return CURRENCY_SYMBOLS[raw]
    upper = raw.upper()
    match = re.fullmatch(r"([A-Z]{3})(?:\s|$|/).*", upper)
    return match.group(1) if match else None


def get_exchange_rate(currency: str) -> ExchangeRate:
    """Return today's latest available ECB reference rate for 1 currency unit to INR."""
    currency = currency.upper()
    if currency == "INR":
        return ExchangeRate("INR", "INR", 1.0, None, "Identity (INR)")
    now = time.monotonic()
    with _RATE_CACHE_LOCK:
        cached = _RATE_CACHE.get(currency)
        if cached and now - cached[0] < MINIMUM_RATE_CACHE_SECONDS:
            return cached[1]

    url = f"{RATE_API}/{quote(currency, safe='')}/INR"
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "JobSearchAgent/0.1"})
    try:
        with urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        rate = float(payload["rate"])
        rate_date = str(payload["date"])
        base = str(payload["base"]).upper()
        quote_code = str(payload["quote"]).upper()
        date.fromisoformat(rate_date)
        if base != currency or quote_code != "INR" or not math.isfinite(rate) or rate <= 0:
            raise ValueError("The exchange-rate response did not match the requested pair.")
    except (HTTPError, URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError,
            KeyError, TypeError, ValueError) as exc:
        raise ExchangeRateUnavailable(f"No verifiable {currency}/INR reference rate is available.") from exc

    result = ExchangeRate(base, quote_code, rate, rate_date)
    with _RATE_CACHE_LOCK:
        _RATE_CACHE[currency] = (time.monotonic(), result)
    return result


def clear_exchange_rate_cache() -> None:
    with _RATE_CACHE_LOCK:
        _RATE_CACHE.clear()


def _period_kind(period: str | None) -> str | None:
    text = re.sub(r"[_-]+", " ", (period or "").lower()).strip()
    if re.search(r"\b(?:annual|annually|year|yearly|per annum|p\.a\.|pa)\b|/\s*(?:yr|year)", text):
        return "annual"
    if re.search(r"\b(?:monthly|month|per month)\b|/\s*mo(?:nth)?", text):
        return "monthly"
    if re.search(r"\b(?:hourly|hour|per hour)\b|/\s*hr", text):
        return "hourly"
    return None


def _hourly_annual_multiplier(description: str) -> float | None:
    text = re.sub(r"<[^>]+>", " ", description or "").lower()
    hours_per_year = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:hours?|hrs?)\s*(?:per|/)\s*year\b", text)
    if hours_per_year:
        return float(hours_per_year.group(1))
    weekly_hours = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:hours?|hrs?)\s*(?:per|/)\s*week\b", text)
    weeks_per_year = re.search(r"\b(\d+(?:\.\d+)?)\s*weeks?\s*(?:per|/)\s*year\b", text)
    if weekly_hours and weeks_per_year:
        return float(weekly_hours.group(1)) * float(weeks_per_year.group(1))
    return None


def normalize_salary(job, minimum_ctc_lpa: float, rate_provider=get_exchange_rate) -> SalaryAssessment:
    """Assess salary without inferring a currency, rate, pay period, or work schedule."""
    minimum_inr = minimum_ctc_lpa * 100_000
    low, high = job.salary_min, job.salary_max
    if low is None and high is None:
        return SalaryAssessment("Unclear", True, "Salary is undisclosed; no salary-based rejection was applied.")
    if any(value is not None and (not math.isfinite(float(value)) or float(value) < 0) for value in (low, high)):
        return SalaryAssessment("Unclear", True, "The advertised salary values are invalid or incomplete.")
    if low is not None and high is not None and low > high:
        return SalaryAssessment("Unclear", True, "The listed salary range is inconsistent; eligibility needs review.")

    currency = _currency_code(job.salary_currency)
    if currency is None:
        return SalaryAssessment("Unclear", True, "Salary currency is missing or ambiguous; it was not converted.")
    period = _period_kind(job.salary_period)
    if period is None:
        return SalaryAssessment("Unclear", True, f"Pay frequency '{job.salary_period or 'not stated'}' cannot be annualized reliably.")
    if period == "hourly":
        multiplier = _hourly_annual_multiplier(job.description)
        if multiplier is None:
            return SalaryAssessment(
                "Unclear", True,
                "Hourly pay is listed, but the posting does not state enough annual working hours to compare it with ₹7 LPA.",
            )
    else:
        multiplier = 12.0 if period == "monthly" else 1.0

    try:
        exchange = rate_provider(currency)
    except ExchangeRateUnavailable as exc:
        return SalaryAssessment("Unclear", True, f"{exc} Salary eligibility is unclear; review the posting.")
    except Exception:
        return SalaryAssessment("Unclear", True, "The reference exchange rate could not be verified; review salary eligibility.")

    annual_min = float(low) * multiplier * exchange.rate if low is not None else None
    annual_max = float(high) * multiplier * exchange.rate if high is not None else None
    range_max = annual_max if annual_max is not None else annual_min
    if range_max is not None and range_max < minimum_inr:
        eligibility = "Ineligible"
    elif annual_min is not None and annual_min >= minimum_inr:
        eligibility = "Eligible"
    else:
        eligibility = "Unclear"

    amount_text = f"Converted annual range: ₹{annual_min:,.0f}" if annual_min is not None else "Converted annual minimum: not stated"
    amount_text += f"–₹{annual_max:,.0f}" if annual_max is not None else "– upper bound not stated"
    rate_text = (f"Rate: 1 {currency} = {exchange.rate:.8g} INR, dated {exchange.date} ({exchange.source})"
                 if exchange.date else f"Rate: 1 INR = {exchange.rate:.8g} INR ({exchange.source}; no external date)")
    note = f"{amount_text}. {rate_text}; pay frequency: {period}. Minimum: ₹{minimum_inr:,.0f}/year."
    if period == "hourly":
        note += f" Annualized using {multiplier:g} hours/year explicitly stated in the listing."
    if eligibility == "Unclear":
        note += " The range does not establish that all offered pay meets the minimum, so review rather than reject."
    elif eligibility == "Ineligible":
        note += " The advertised annualized pay is below the minimum expectation."
    return SalaryAssessment(
        eligibility, eligibility != "Ineligible", note, exchange.rate, exchange.date, exchange.source,
        annual_min, annual_max,
    )
