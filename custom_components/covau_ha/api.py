"""CovaU customer portal API client.

Auth model (confirmed from HAR capture):
    POST /wp-json/covau/v1/login
        body: {"OssLogin": "<account number>", "Password": "<password>", "rememberMe": true}
    On success the portal sets four cookies via Set-Cookie:
        covauToken         (HttpOnly, ~2h)   - session token
        covauRefreshToken  (HttpOnly, ~20h)  - refresh token (POST /security/refresh)
        seqPartyId         (HttpOnly, ~2h)
        covauRememberMe    (~20h)
    No RSA/captcha step, no bearer/Authorization header - every later call just
    rides on the cookie jar, so an aiohttp.ClientSession with its own cookie
    jar handles this without any manual cookie plumbing.

Endpoints confirmed with full response shape:
    GET /wp-json/covau/v1/auth/ping
    POST /wp-json/covau/v1/security/refresh
    GET /wp-json/covau/v1/lookup/customer-account
    GET /wp-json/covau/v1/lookup/customer-parent-child
    GET /wp-json/covau/v1/Customer
    GET /wp-json/covau/v1/customer/billing
    GET /wp-json/covau/v1/Customer/transactions
    GET /wp-json/covau/v1/utility/rate-details?seqProductItemId=<id>
    GET /wp-json/covau/v1/usage/daily?seqProductItemId=<id>&startDate=YYYY-MM-DD&endDate=YYYY-MM-DD
    GET /wp-json/covau/v1/usage/interval?seqProductItemId=<id>&startDate=YYYY-MM-DD&endDate=YYYY-MM-DD
    GET /wp-json/covau/v1/usage/customer-summary?seqProductItemId=<id>

Endpoints seen in the frontend JS but NOT yet confirmed with a captured
response body:
    POST /wp-json/covau/v1/logout
    POST /wp-json/covau/v1/account/switch     (multi-account switching)
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
import logging
import re
from typing import Any

import aiohttp

from .const import BASE_URL, DEFAULT_USAGE_DAYS, REQUEST_TIMEOUT, SENSITIVE_KEYS

_LOGGER = logging.getLogger(__name__)

_SENSITIVE_KEYS_LOWER = frozenset(key.lower() for key in SENSITIVE_KEYS)

SERVICE_TYPE_MAP: dict[str, tuple[str, str]] = {
    "power": ("Power", "Electricity"),
    "electricity": ("Power", "Electricity"),
    "elec": ("Power", "Electricity"),
    "gas": ("Gas", "Gas"),
    "water": ("Water", "Water"),
}


def service_display_info(account: dict[str, Any]) -> tuple[str, str]:
    """Return a clean (label, model) tuple derived from account type without PII."""
    raw_text = str(account.get("text") or "").strip()
    prefix = raw_text.split("-", 1)[0].strip().lower() if raw_text else ""
    return SERVICE_TYPE_MAP.get(prefix, ("Energy Service", "Energy Service"))


def build_service_device_name(
    account: dict[str, Any],
    accounts: list[dict[str, Any]],
    seq_product_item_id: str,
) -> str:
    """Return the clean Home Assistant device name for a service."""
    label, _ = service_display_info(account)
    same_type_ids = [
        str(item.get("id") or "")
        for item in accounts
        if isinstance(item, dict)
        and item.get("id")
        and service_display_info(item)[0] == label
    ]
    if len(same_type_ids) > 1 and seq_product_item_id in same_type_ids:
        index = same_type_ids.index(seq_product_item_id) + 1
        return f"CovaU {label} {index}"
    return f"CovaU {label}"


class CovauApiError(Exception):
    """Base CovaU API error."""


class CovauAuthError(CovauApiError):
    """Authentication failed."""


class CovauSessionExpired(CovauAuthError):
    """The current session is not authorised (token expired)."""


def redact_sensitive(value: Any) -> Any:
    """Redact sensitive portal data for diagnostics."""
    if isinstance(value, list):
        return [redact_sensitive(item) for item in value]
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            if str(key).lower() in _SENSITIVE_KEYS_LOWER:
                redacted[key] = "**REDACTED**"
            else:
                redacted[key] = redact_sensitive(item)
        return redacted
    return value


def parse_covau_datetime(value: str) -> datetime:
    """Parse a CovaU readDatetime string ("MM/DD/YYYY HH:MM:SS").

    Confirmed month-first both from the Usage Details page JS
    (parseDateTimeMDY) and from live usage/daily data (e.g.
    "07/02/2026 00:00:00" for 2 July 2026) - despite CovaU being an AU
    site, don't swap to day-first.
    """
    date_part, _, time_part = value.partition(" ")
    month, day, year = (int(p) for p in date_part.split("/"))
    if time_part:
        hour, minute, second = (int(p) for p in time_part.split(":"))
    else:
        hour = minute = second = 0
    return datetime(year, month, day, hour, minute, second)


def parse_covau_dmy_date(value: Any) -> date | None:
    """Parse a CovaU AU date string ("DD/MM/YYYY") used by billing/transactions."""
    if not value:
        return None
    text = str(value).strip()
    if not text or text.lower() == "none":
        return None
    try:
        return datetime.strptime(text, "%d/%m/%Y").date()
    except ValueError:
        return None


def extract_last_finalised_date(
    readings: list[dict[str, Any]] | None,
    *,
    cutoff_date: date | None = None,
) -> date | None:
    """Return the most recent finalised reading date from usage/daily rows."""
    if not isinstance(readings, list):
        return None
    latest: date | None = None
    for row in readings:
        if not isinstance(row, dict):
            continue
        raw_dt = row.get("readDatetime")
        if not raw_dt:
            continue
        try:
            reading_date = parse_covau_datetime(str(raw_dt)).date()
        except (ValueError, TypeError):
            continue
        if cutoff_date is not None and reading_date >= cutoff_date:
            continue
        if latest is None or reading_date > latest:
            latest = reading_date
    return latest


def parse_covau_day_month(
    value: str | None, reference_date: date
) -> date | None:
    """Parse a CovaU day-month string ("DD Mon", no year) relative to reference_date.

    If the parsed date in reference_date.year is after reference_date (for
    example "03 Dec" when reference_date is in January), roll back to the
    previous year.
    """
    if not value:
        return None
    text = str(value).strip()
    if not text or text.lower() == "none":
        return None
    try:
        # Parse with a leap year so "29 Feb" does not fail before year resolution.
        parsed_stub = datetime.strptime(f"{text} 2000", "%d %b %Y").date()
    except ValueError:
        return None

    for year in (reference_date.year, reference_date.year - 1):
        try:
            candidate = date(year, parsed_stub.month, parsed_stub.day)
        except ValueError:
            continue
        if candidate <= reference_date:
            return candidate
    return None


def resolve_billing_cycle_start(
    usage_summary: dict[str, Any] | None,
    today: date,
    *,
    default_days: int = DEFAULT_USAGE_DAYS,
) -> date:
    """Determine the billing-cycle start date for usage/daily queries.

    Prefers lastInvoiceDate from usage/customer-summary when valid and within
    120 days of today; falls back to currentDays, then default_days.
    """
    if isinstance(usage_summary, dict):
        invoice_start = parse_covau_day_month(
            usage_summary.get("lastInvoiceDate"), today
        )
        if invoice_start is not None and 0 <= (today - invoice_start).days <= 120:
            return invoice_start

        current_days = _parse_covau_amount(usage_summary.get("currentDays"))
        if current_days is not None and current_days >= 1:
            elapsed = max(int(round(current_days)) - 1, 0)
            return today - timedelta(days=elapsed)

    return today - timedelta(days=default_days)


def _slugify_usage_desc(value: str) -> str:
    """Convert a tariff usageDesc into a stable lowercase snake_case slug."""
    slug = re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")
    return slug


def parse_rate_details(
    rate_details: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Normalise utility/rate-details pricings into structured tariff rows."""
    if not isinstance(rate_details, dict):
        return []
    pricings = rate_details.get("pricings")
    if not isinstance(pricings, list):
        return []

    parsed: list[dict[str, Any]] = []
    seen_slugs: dict[str, int] = {}
    for row in pricings:
        if not isinstance(row, dict):
            continue
        usage_desc = str(row.get("usageDesc") or "").strip()
        if not usage_desc:
            continue
        unit_desc = str(row.get("unitDesc") or "").strip()
        rate_ex_gst = _parse_covau_amount(row.get("unitRate"))
        rate_inc_gst = _parse_covau_amount(row.get("unitRateIncGst"))
        effective_rate = rate_inc_gst if rate_inc_gst is not None else rate_ex_gst
        if effective_rate is None:
            continue

        base_slug = _slugify_usage_desc(usage_desc)
        if not base_slug:
            continue
        count = seen_slugs.get(base_slug, 0) + 1
        seen_slugs[base_slug] = count
        slug = base_slug if count == 1 else f"{base_slug}_{count}"

        parsed.append(
            {
                "slug": slug,
                "usage_desc": usage_desc,
                "unit_desc": unit_desc,
                "unit_rate_ex_gst": rate_ex_gst,
                "unit_rate_inc_gst": rate_inc_gst,
                "effective_rate": effective_rate,
                "gst_included": rate_inc_gst is not None,
                "start_date": row.get("startDate"),
                "end_date": row.get("endDate"),
            }
        )
    return parsed


def normalize_usage_category(raw_category: Any) -> str | None:
    """Normalise a CovaU usage category string into a canonical key.

    Mirrors the normalizeCategory() helper in the Usage Details portal JS
    while keeping multi-tier off-peak categories ("Off Peak - EV",
    "Off Peak - Free") distinct.
    """
    category = "".join(
        ch for ch in str(raw_category or "").lower() if ch.isalnum()
    )
    if category == "peak":
        return "peak"
    if category == "offpeak":
        return "off_peak"
    if category in ("offpeakev", "evoffpeak"):
        return "off_peak_ev"
    if category in ("offpeakfree", "freeusage"):
        return "off_peak_free"
    if category == "standardfit":
        return "standard_fit"
    if category == "daily":
        return "daily"
    return None


CONSUMPTION_TARIFF_LABELS: dict[str, str] = {
    "peak": "Peak",
    "off_peak": "Off-Peak",
    "off_peak_ev": "EV Off-Peak",
    "off_peak_free": "Free Usage",
}


def _fill_missing_hours(hour_map: dict[int, str]) -> dict[int, str]:
    """Fill unobserved hours (e.g. daytime solar export hours) from neighbours."""
    if not hour_map:
        return {}
    filled = dict(hour_map)
    for hour in range(24):
        if hour in filled:
            continue
        prev_cat: str | None = None
        next_cat: str | None = None
        for offset in range(1, 24):
            if prev_cat is None and (hour - offset) % 24 in hour_map:
                prev_cat = hour_map[(hour - offset) % 24]
            if next_cat is None and (hour + offset) % 24 in hour_map:
                next_cat = hour_map[(hour + offset) % 24]
            if prev_cat is not None and next_cat is not None:
                break
        if prev_cat == next_cat and prev_cat is not None:
            filled[hour] = prev_cat
        elif "off_peak" in (prev_cat, next_cat):
            filled[hour] = "off_peak"
        elif prev_cat is not None:
            filled[hour] = prev_cat
        elif next_cat is not None:
            filled[hour] = next_cat
    return filled


def build_tariff_schedule(
    readings: list[dict[str, Any]] | None,
) -> dict[str, dict[str, str]]:
    """Learn a 24-hour weekday/weekend consumption tariff map from interval data.

    Returns {"weekday": {"0": "off_peak_ev", ...}, "weekend": {"0": ...}}
    using string hour keys for JSON/diagnostics compatibility.
    """
    if not isinstance(readings, list):
        return {}

    counts_all: dict[int, Counter[str]] = {hour: Counter() for hour in range(24)}
    counts_by_type: dict[str, dict[int, Counter[str]]] = {
        "weekday": {hour: Counter() for hour in range(24)},
        "weekend": {hour: Counter() for hour in range(24)},
    }

    for row in readings:
        if not isinstance(row, dict):
            continue
        category = normalize_usage_category(row.get("category"))
        if category not in CONSUMPTION_TARIFF_LABELS:
            continue
        raw_dt = row.get("readDatetime")
        if not raw_dt:
            continue
        try:
            dt_val = parse_covau_datetime(str(raw_dt))
        except (ValueError, TypeError):
            continue
        day_type = "weekend" if dt_val.weekday() >= 5 else "weekday"
        counts_all[dt_val.hour][category] += 1
        counts_by_type[day_type][dt_val.hour][category] += 1

    base_all = {
        hour: counter.most_common(1)[0][0]
        for hour, counter in counts_all.items()
        if counter
    }
    if not base_all:
        return {}
    filled_all = _fill_missing_hours(base_all)

    schedule: dict[str, dict[str, str]] = {}
    for day_type in ("weekday", "weekend"):
        observed = {
            hour: counter.most_common(1)[0][0]
            for hour, counter in counts_by_type[day_type].items()
            if counter
        }
        day_hours: dict[str, str] = {}
        for hour in range(24):
            day_hours[str(hour)] = observed.get(hour, filled_all[hour])
        schedule[day_type] = day_hours
    return schedule


def merge_tariff_schedules(
    existing: dict[str, dict[str, str]] | None,
    new_readings: list[dict[str, Any]] | None,
) -> dict[str, dict[str, str]]:
    """Merge newly observed interval hours into an existing learned tariff schedule.

    Prevents single-day incremental fetches (e.g. Tuesday-only rows) from
    overwriting previously learned weekend hours or vice versa.
    """
    if not isinstance(existing, dict) or not existing:
        return build_tariff_schedule(new_readings)
    if not isinstance(new_readings, list) or not new_readings:
        return existing

    counts_by_type: dict[str, dict[int, Counter[str]]] = {
        "weekday": {hour: Counter() for hour in range(24)},
        "weekend": {hour: Counter() for hour in range(24)},
    }
    saw_any = False
    for row in new_readings:
        if not isinstance(row, dict):
            continue
        category = normalize_usage_category(row.get("category"))
        if category not in CONSUMPTION_TARIFF_LABELS:
            continue
        raw_dt = row.get("readDatetime")
        if not raw_dt:
            continue
        try:
            dt_val = parse_covau_datetime(str(raw_dt))
        except (ValueError, TypeError):
            continue
        day_type = "weekend" if dt_val.weekday() >= 5 else "weekday"
        counts_by_type[day_type][dt_val.hour][category] += 1
        saw_any = True

    if not saw_any:
        return existing

    merged: dict[str, dict[str, str]] = {}
    for day_type in ("weekday", "weekend"):
        base_hours = dict(existing.get(day_type) or {})
        for hour, counter in counts_by_type[day_type].items():
            if counter:
                base_hours[str(hour)] = counter.most_common(1)[0][0]
        if base_hours:
            merged[day_type] = base_hours
    return merged or existing


def is_consumption_energy_rate(rate: dict[str, Any]) -> bool:
    """Return True if a parsed tariff row is a consumption kWh usage rate."""
    unit_desc = str(rate.get("unit_desc") or "").strip().lower()
    if "kwh" not in unit_desc:
        return False
    slug = str(rate.get("slug") or "")
    return not (
        "feed_in" in slug
        or "fit" in slug
        or "supply" in slug
        or "daily" in slug
    )


_is_consumption_energy_rate = is_consumption_energy_rate


def is_fit_energy_rate(rate: dict[str, Any]) -> bool:
    """Return True if a parsed tariff row is a solar feed-in kWh rate."""
    unit_desc = str(rate.get("unit_desc") or "").strip().lower()
    if "kwh" not in unit_desc:
        return False
    slug = str(rate.get("slug") or "")
    if "supply" in slug or "daily" in slug:
        return False
    return "feed_in" in slug or "fit" in slug


def _prefer_step_1(candidates: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Prefer a Step 1 rate row when a tariff tier has multiple volume steps."""
    if not candidates:
        return None
    for candidate in candidates:
        if "step_1" in str(candidate.get("slug") or ""):
            return candidate
    return candidates[0]


_TIME_WINDOW_PART_RE = re.compile(
    r"^\s*(\d{1,2})(?::(\d{2}))?\s*-\s*(\d{1,2})(?::(\d{2}))?\s*$"
)


def parse_time_windows(spec: str | None) -> list[tuple[int, int]]:
    """Parse comma- or semicolon-separated 24-hour time ranges into minute pairs.

    Accepts formats such as ``"18:00-21:00"``, ``"11-14"``, or
    ``"07:00-09:00, 17:30-21:00"`` (and ``24:00`` as end-of-day).
    Raises ``ValueError`` for invalid syntax or out-of-range times.
    """
    if spec is None:
        return []
    cleaned = str(spec).strip()
    if not cleaned:
        return []

    windows: list[tuple[int, int]] = []
    for raw_part in re.split(r"[,;]+", cleaned):
        part = raw_part.strip()
        if not part:
            continue
        match = _TIME_WINDOW_PART_RE.match(part)
        if not match:
            raise ValueError(f"Invalid time window: {part!r}")
        sh, sm_str, eh, em_str = match.groups()
        start_h = int(sh)
        start_m = int(sm_str) if sm_str is not None else 0
        end_h = int(eh)
        end_m = int(em_str) if em_str is not None else 0

        if not (0 <= start_h <= 23 and 0 <= start_m <= 59):
            raise ValueError(f"Invalid start time in window: {part!r}")
        if end_h == 24 and end_m == 0:
            end_total = 24 * 60
        elif 0 <= end_h <= 23 and 0 <= end_m <= 59:
            end_total = end_h * 60 + end_m
        else:
            raise ValueError(f"Invalid end time in window: {part!r}")

        start_total = start_h * 60 + start_m
        if start_total == end_total:
            raise ValueError(f"Time window cannot be empty: {part!r}")
        windows.append((start_total, end_total))

    if not windows:
        raise ValueError(f"Invalid time window specification: {spec!r}")
    return windows


def is_in_time_windows(
    now_local: datetime, windows: list[tuple[int, int]]
) -> bool:
    """Return True if now_local falls within any parsed (start_min, end_min) range."""
    if not windows:
        return False
    minute_of_day = now_local.hour * 60 + now_local.minute
    for start_min, end_min in windows:
        if start_min < end_min:
            if start_min <= minute_of_day < end_min:
                return True
        else:
            # Wrap-around window crossing midnight (e.g. 22:00-06:00).
            if minute_of_day >= start_min or minute_of_day < end_min:
                return True
    return False


def match_rate_for_category(
    rates: list[dict[str, Any]] | None,
    category_key: str,
) -> dict[str, Any] | None:
    """Find the matching Step 1 tariff rate row for a consumption category."""
    if not isinstance(rates, list):
        return None
    energy_rates = [
        r for r in rates if isinstance(r, dict) and _is_consumption_energy_rate(r)
    ]
    if not energy_rates:
        return None

    candidates: list[dict[str, Any]] = []
    for rate in energy_rates:
        slug = str(rate.get("slug") or "")
        if category_key == "off_peak_ev":
            if "ev_off_peak" in slug or "off_peak_ev" in slug:
                candidates.append(rate)
        elif category_key == "off_peak_free":
            if "free_usage" in slug or "off_peak_free" in slug:
                candidates.append(rate)
        elif category_key == "off_peak":
            if "off_peak" in slug and "ev" not in slug and "free" not in slug:
                candidates.append(rate)
        elif category_key == "peak":
            if "peak" in slug and "off_peak" not in slug:
                candidates.append(rate)

    if not candidates:
        return None

    # Prefer Step 1 when a tier has multiple steps (e.g. Free Usage Step 1 vs Step 2).
    for candidate in candidates:
        if "step_1" in str(candidate.get("slug") or ""):
            return candidate
    return candidates[0]


def resolve_current_tariff(
    schedule: dict[str, dict[str, str]] | None,
    rates: list[dict[str, Any]] | None,
    now_local: datetime,
    *,
    gst_inclusive: bool = True,
) -> dict[str, Any] | None:
    """Resolve the active tariff period and AUD/kWh rate for now_local."""
    if not isinstance(rates, list) or not rates:
        return None

    day_type = "weekend" if now_local.weekday() >= 5 else "weekday"
    hour_key = str(now_local.hour)

    category_key: str | None = None
    matched_rate: dict[str, Any] | None = None
    schedule_day_type = day_type

    if isinstance(schedule, dict) and isinstance(schedule.get(day_type), dict):
        category_key = schedule[day_type].get(hour_key)
        if category_key:
            matched_rate = match_rate_for_category(rates, category_key)

    # Flat-rate fallback if there is only a single consumption kWh rate on the plan.
    if matched_rate is None:
        energy_rates = [
            r for r in rates if isinstance(r, dict) and _is_consumption_energy_rate(r)
        ]
        if len(energy_rates) == 1:
            matched_rate = energy_rates[0]
            category_key = "flat"
            schedule_day_type = "flat"
        else:
            return None

    extracted = _extract_rate_values(
        matched_rate, gst_inclusive=gst_inclusive, absolute=False
    )
    if extracted is None:
        return None
    rate_cents, rate_dollars, gst_included = extracted

    period_label = (
        "Flat Rate"
        if category_key == "flat"
        else CONSUMPTION_TARIFF_LABELS.get(str(category_key), str(category_key))
    )

    return {
        "tariff_period": period_label,
        "category": category_key,
        "usage_desc": matched_rate.get("usage_desc"),
        "rate_cents_per_kwh": rate_cents,
        "rate_dollars_per_kwh": rate_dollars,
        "gst_included": gst_included,
        "schedule_day_type": schedule_day_type,
        "active_hour": now_local.hour,
    }


def _extract_rate_values(
    matched_rate: dict[str, Any],
    *,
    gst_inclusive: bool,
    absolute: bool = False,
) -> tuple[float, float, bool] | None:
    """Return (rate_cents_per_kwh, rate_dollars_per_kwh, gst_included) for a rate row."""
    if gst_inclusive:
        raw_rate = matched_rate.get("unit_rate_inc_gst")
        if raw_rate is None:
            raw_rate = matched_rate.get("unit_rate_ex_gst")
            gst_included = False
        else:
            gst_included = True
    else:
        raw_rate = matched_rate.get("unit_rate_ex_gst")
        if raw_rate is None:
            raw_rate = matched_rate.get("unit_rate_inc_gst")
            gst_included = True
        else:
            gst_included = False

    if raw_rate is None:
        return None

    value = abs(float(raw_rate)) if absolute else float(raw_rate)
    unit_desc = str(matched_rate.get("unit_desc") or "").strip().lower()
    if unit_desc.startswith("c/"):
        rate_cents = round(value, 4)
        rate_dollars = round(value / 100.0, 5)
    else:
        rate_dollars = round(value, 5)
        rate_cents = round(value * 100.0, 4)
    return rate_cents, rate_dollars, gst_included


def resolve_current_fit_price(
    rates: list[dict[str, Any]] | None,
    now_local: datetime,
    *,
    gst_inclusive: bool = True,
    peak_window: str | None = None,
    low_window: str | None = None,
    low_rate_cents: float | None = None,
) -> dict[str, Any] | None:
    """Resolve the active solar Feed-in Tariff (FiT) price in positive AUD/kWh.

    Supports flat FiT plans automatically, 2-tier Peak/Off-Peak FiT plans
    (e.g. SolarMax_26) via ``peak_window``, and 3-tier plans with a midday
    zero/low-FiT window (e.g. 11:00-14:00) via ``low_window`` + ``low_rate_cents``.
    """
    if not isinstance(rates, list) or not rates:
        return None

    fit_rates = [
        r for r in rates if isinstance(r, dict) and is_fit_energy_rate(r)
    ]
    if not fit_rates:
        return None

    peak_candidates: list[dict[str, Any]] = []
    off_peak_candidates: list[dict[str, Any]] = []
    low_candidates: list[dict[str, Any]] = []
    other_candidates: list[dict[str, Any]] = []

    for rate in fit_rates:
        slug = str(rate.get("slug") or "")
        if "off_peak" in slug:
            off_peak_candidates.append(rate)
        elif "peak" in slug:
            peak_candidates.append(rate)
        elif any(
            token in slug
            for token in ("free", "zero", "solar_sponge", "sponge", "shoulder")
        ):
            low_candidates.append(rate)
        else:
            other_candidates.append(rate)

    peak_rate = _prefer_step_1(peak_candidates)
    off_peak_rate = _prefer_step_1(off_peak_candidates)
    low_api_rate = _prefer_step_1(low_candidates)
    default_rate = (
        off_peak_rate
        or _prefer_step_1(other_candidates)
        or _prefer_step_1(fit_rates)
    )
    if default_rate is None:
        return None

    try:
        parsed_peak = parse_time_windows(peak_window)
    except ValueError:
        parsed_peak = []
    try:
        parsed_low = parse_time_windows(low_window)
    except ValueError:
        parsed_low = []

    peak_spec = (peak_window or "").strip() or None
    low_spec = (low_window or "").strip() or None

    # 1. Peak FiT window
    if parsed_peak and is_in_time_windows(now_local, parsed_peak):
        matched = peak_rate or default_rate
        extracted = _extract_rate_values(
            matched, gst_inclusive=gst_inclusive, absolute=True
        )
        if extracted is None:
            return None
        rate_cents, rate_dollars, gst_included = extracted
        return {
            "fit_period": "Feed-in Peak" if peak_rate is not None else "Standard FiT",
            "usage_desc": matched.get("usage_desc"),
            "rate_cents_per_kwh": rate_cents,
            "rate_dollars_per_kwh": rate_dollars,
            "gst_included": gst_included,
            "peak_window": peak_spec,
            "low_window": low_spec,
            "active_hour": now_local.hour,
        }

    # 2. Low/Zero FiT window (e.g. midday free-energy / solar-sponge window)
    if parsed_low and is_in_time_windows(now_local, parsed_low):
        if low_rate_cents is not None:
            rate_cents = round(abs(float(low_rate_cents)), 4)
            rate_dollars = round(rate_cents / 100.0, 5)
            return {
                "fit_period": "Feed-in Zero" if rate_cents == 0 else "Feed-in Low",
                "usage_desc": (
                    low_api_rate.get("usage_desc")
                    if low_api_rate is not None
                    else "Configured Low/Zero FiT"
                ),
                "rate_cents_per_kwh": rate_cents,
                "rate_dollars_per_kwh": rate_dollars,
                "gst_included": False,
                "peak_window": peak_spec,
                "low_window": low_spec,
                "active_hour": now_local.hour,
            }
        if low_api_rate is not None:
            extracted = _extract_rate_values(
                low_api_rate, gst_inclusive=gst_inclusive, absolute=True
            )
            if extracted is not None:
                rate_cents, rate_dollars, gst_included = extracted
                return {
                    "fit_period": (
                        "Feed-in Zero" if rate_cents == 0 else "Feed-in Low"
                    ),
                    "usage_desc": low_api_rate.get("usage_desc"),
                    "rate_cents_per_kwh": rate_cents,
                    "rate_dollars_per_kwh": rate_dollars,
                    "gst_included": gst_included,
                    "peak_window": peak_spec,
                    "low_window": low_spec,
                    "active_hour": now_local.hour,
                }
        return {
            "fit_period": "Feed-in Zero",
            "usage_desc": "Configured Low/Zero FiT",
            "rate_cents_per_kwh": 0.0,
            "rate_dollars_per_kwh": 0.0,
            "gst_included": False,
            "peak_window": peak_spec,
            "low_window": low_spec,
            "active_hour": now_local.hour,
        }

    # 3. Default / Off-Peak / Flat FiT
    extracted = _extract_rate_values(
        default_rate, gst_inclusive=gst_inclusive, absolute=True
    )
    if extracted is None:
        return None
    rate_cents, rate_dollars, gst_included = extracted
    fit_period = (
        "Feed-in Off-Peak"
        if (peak_rate is not None and off_peak_rate is not None)
        else "Flat FiT"
    )
    return {
        "fit_period": fit_period,
        "usage_desc": default_rate.get("usage_desc"),
        "rate_cents_per_kwh": rate_cents,
        "rate_dollars_per_kwh": rate_dollars,
        "gst_included": gst_included,
        "peak_window": peak_spec,
        "low_window": low_spec,
        "active_hour": now_local.hour,
    }


def build_daily_usage_summary(
    readings: list[dict[str, Any]] | None,
) -> dict[str, float | None]:
    """Sum readValue/netAmount by category for a set of usage/daily readings.

    Categories are normalised via normalize_usage_category() so "Off-Peak",
    "OffPeak", and "Off Peak" collapse to the same key, while multi-tier
    plans ("Off Peak - EV", "Off Peak - Free") are tracked separately so
    they are not silently dropped.

    When CovaU omits netAmount (returns null for every reading in a category),
    the corresponding cost total is returned as None rather than a misleading
    0.0. Accounts that do populate netAmount continue to sum normally.
    """
    usage_totals: dict[str, float] = {
        "peak": 0.0,
        "off_peak": 0.0,
        "off_peak_ev": 0.0,
        "off_peak_free": 0.0,
        "standard_fit": 0.0,
    }
    cost_totals: dict[str, float] = {
        "peak_cost": 0.0,
        "off_peak_cost": 0.0,
        "off_peak_ev_cost": 0.0,
        "off_peak_free_cost": 0.0,
        # Solar export nets a negative netAmount (a credit against the
        # bill), so this total is naturally negative-or-zero.
        "standard_fit_credit": 0.0,
        "supply_charge_cost": 0.0,
    }
    has_cost: dict[str, bool] = {key: False for key in cost_totals}

    if isinstance(readings, list):
        for reading in readings:
            if not isinstance(reading, dict):
                continue
            category = normalize_usage_category(reading.get("category"))
            value = _parse_covau_amount(reading.get("readValue")) or 0.0
            cost = _parse_covau_amount(reading.get("netAmount"))

            if category == "peak":
                usage_totals["peak"] += value
                if cost is not None:
                    cost_totals["peak_cost"] += cost
                    has_cost["peak_cost"] = True
            elif category == "off_peak":
                usage_totals["off_peak"] += value
                if cost is not None:
                    cost_totals["off_peak_cost"] += cost
                    has_cost["off_peak_cost"] = True
            elif category == "off_peak_ev":
                usage_totals["off_peak_ev"] += value
                if cost is not None:
                    cost_totals["off_peak_ev_cost"] += cost
                    has_cost["off_peak_ev_cost"] = True
            elif category == "off_peak_free":
                usage_totals["off_peak_free"] += value
                if cost is not None:
                    cost_totals["off_peak_free_cost"] += cost
                    has_cost["off_peak_free_cost"] = True
            elif category == "standard_fit":
                usage_totals["standard_fit"] += value
                if cost is not None:
                    cost_totals["standard_fit_credit"] += cost
                    has_cost["standard_fit_credit"] = True
            elif category == "daily":
                if cost is not None:
                    cost_totals["supply_charge_cost"] += cost
                    has_cost["supply_charge_cost"] = True

    result: dict[str, float | None] = {
        key: round(total, 4) for key, total in usage_totals.items()
    }
    for key, total in cost_totals.items():
        result[key] = round(total, 4) if has_cost[key] else None
    return result


def _parse_covau_amount(value: Any) -> float | None:
    """Parse a CovaU numeric field that may be a string, "$"-prefixed, or
    the literal string "None" instead of a real null.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() == "none":
        return None
    text = text.replace("$", "").replace(",", "").strip()
    try:
        return float(text)
    except ValueError:
        return None


def normalize_usage_summary(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    """Coerce usage/customer-summary's stringified fields into real types.

    CovaU returns every numeric field as a string (sometimes "$"-prefixed,
    sometimes the literal "None"), so this converts unitsPerDay, costPerDay,
    lastInvoiceAmount, currentCost, projectedCost, periodDays and
    currentDays into floats (or None) before sensors read them. Date
    strings ("02 Jul", no year) and usageMessage/warningMessage are passed
    through unchanged.
    """
    if not isinstance(raw, dict):
        return raw
    normalized = dict(raw)
    for key in (
        "unitsPerDay",
        "costPerDay",
        "lastInvoiceAmount",
        "currentCost",
        "projectedCost",
        "periodDays",
        "currentDays",
    ):
        if key in normalized:
            normalized[key] = _parse_covau_amount(normalized[key])
    uom = normalized.get("uomCode")
    if isinstance(uom, str) and uom.lower() == "kwh":
        normalized["uomCode"] = "kWh"
    return normalized


def normalize_billing(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    """Normalise customer/billing numeric amounts and DD/MM/YYYY dates."""
    if not isinstance(raw, dict):
        return None
    normalized = dict(raw)
    for key in ("customerBalance", "invoiceAmount", "lastReceiptAmount"):
        if key in normalized:
            amount = _parse_covau_amount(normalized[key])
            normalized[key] = round(amount, 2) if amount is not None else None
    for key in ("invoiceDate", "invoiceDueDate", "lastReceiptDate"):
        if key in normalized:
            parsed_date = parse_covau_dmy_date(normalized[key])
            normalized[key] = parsed_date.isoformat() if parsed_date else None
    return normalized


def normalize_transactions(raw: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Normalise Customer/transactions rows into typed amounts and ISO dates."""
    if not isinstance(raw, list):
        return []
    normalized: list[dict[str, Any]] = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        item = dict(row)
        amount = _parse_covau_amount(item.get("amount"))
        item["amount"] = round(amount, 2) if amount is not None else None
        parsed_date = parse_covau_dmy_date(item.get("transDate"))
        item["transDate"] = parsed_date.isoformat() if parsed_date else None
        normalized.append(item)
    return normalized


_URL_QUERY_RE = re.compile(r"(https?://[^\s?'\"#]+)\?[^\s'\"#]+")


def _sanitise_error_text(value: Any) -> str:
    """Strip query parameters from URLs inside error messages before logging."""
    return _URL_QUERY_RE.sub(r"\1?**REDACTED**", str(value))


class CovauClient:
    """Thin async client for the CovaU customer portal REST API."""

    def __init__(
        self,
        session: aiohttp.ClientSession | None = None,
        *,
        timeout: aiohttp.ClientTimeout | None = None,
    ) -> None:
        """Initialise the client.

        Pass a dedicated aiohttp.ClientSession (e.g. from Home Assistant's
        async_create_clientsession) so cookies persist across calls while
        inheriting Home Assistant's SSL context and lifecycle management.
        """
        self._timeout = timeout or aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
        self._session = session or aiohttp.ClientSession(timeout=self._timeout)
        self._owns_session = session is None
        self.is_authenticated = False

    async def close(self) -> None:
        """Close the underlying session if owned by this client."""
        if self._owns_session:
            await self._session.close()

    async def _raw_request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        """Make a request without any auth-retry handling."""
        url = f"{BASE_URL}{path}"
        try:
            async with self._session.request(
                method,
                url,
                json=json_body,
                params=params,
                headers={"Accept": "application/json"},
                timeout=self._timeout,
                allow_redirects=False,
            ) as resp:
                if resp.status in (401, 403):
                    raise CovauSessionExpired(f"CovaU session expired ({resp.status})")
                if 300 <= resp.status < 400:
                    raise CovauApiError(
                        f"Unexpected redirect from CovaU ({resp.status})"
                    )
                resp.raise_for_status()
                if resp.content_length == 0:
                    return None
                return await resp.json(content_type=None)
        except CovauSessionExpired:
            raise
        except CovauApiError:
            raise
        except aiohttp.ClientResponseError as err:
            if err.status in (401, 403):
                raise CovauSessionExpired(
                    f"CovaU session expired ({err.status})"
                ) from err
            raise CovauApiError(
                f"CovaU API error ({err.status}): {_sanitise_error_text(err.message)}"
            ) from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CovauApiError(
                f"Error communicating with CovaU: {_sanitise_error_text(err)}"
            ) from err
        except ValueError as err:
            raise CovauApiError(f"Invalid JSON response from CovaU: {err}") from err

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        """Make an authenticated request, re-raising session expiry for the caller to handle."""
        try:
            return await self._raw_request_json(
                method, path, json_body=json_body, params=params
            )
        except CovauSessionExpired:
            self.is_authenticated = False
            raise

    async def authenticate(
        self,
        account_no: str,
        password: str,
        *,
        remember_me: bool = True,
    ) -> Any:
        """Log in and establish the session cookies."""
        self.is_authenticated = False
        try:
            result = await self._raw_request_json(
                "POST",
                "/wp-json/covau/v1/login",
                json_body={
                    "OssLogin": account_no,
                    "Password": password,
                    "rememberMe": remember_me,
                },
            )
        except CovauSessionExpired as err:
            raise CovauAuthError("Invalid CovaU account number or password") from err

        if isinstance(result, dict) and result.get("success") is False:
            raise CovauAuthError(
                str(result.get("message") or "Invalid CovaU account number or password")
            )
        if not isinstance(result, dict):
            raise CovauApiError("Unexpected login response from CovaU")

        self.is_authenticated = True
        return result

    async def logout(self) -> None:
        """Best-effort portal logout to revoke server-side session tokens."""
        was_authenticated = self.is_authenticated
        self.is_authenticated = False
        if not was_authenticated:
            return
        try:
            await self._raw_request_json(
                "POST", "/wp-json/covau/v1/logout", json_body={}
            )
        except (CovauSessionExpired, CovauApiError) as err:
            _LOGGER.debug("Best-effort CovaU logout failed: %s", err)

    async def ping(self) -> bool:
        """Check whether the current session is still valid."""
        try:
            result = await self._request_json("GET", "/wp-json/covau/v1/auth/ping")
        except CovauSessionExpired:
            return False
        return bool(isinstance(result, dict) and result.get("success"))

    async def get_customer(self) -> dict[str, Any] | None:
        """Return the customer profile (name, address, contacts)."""
        return await self._request_json("GET", "/wp-json/covau/v1/Customer")

    async def get_customer_accounts(self) -> list[dict[str, Any]] | None:
        """Return the list of billable sites/services on the account.

        Response shape: [{"id": "398522", "code": "", "text": "POWER - <address>"}]
        The "id" here is the seqProductItemId used by usage/rate-details endpoints.
        """
        return await self._request_json(
            "GET", "/wp-json/covau/v1/lookup/customer-account"
        )

    async def get_customer_parent_child(self) -> list[dict[str, Any]] | None:
        """Return the account/contact relationship lookup."""
        return await self._request_json(
            "GET", "/wp-json/covau/v1/lookup/customer-parent-child"
        )

    async def get_rate_details(self, seq_product_item_id: str) -> dict[str, Any] | None:
        """Return the current tariff structure for a site."""
        return await self._request_json(
            "GET",
            "/wp-json/covau/v1/utility/rate-details",
            params={"seqProductItemId": seq_product_item_id},
        )

    async def get_usage_daily(
        self,
        seq_product_item_id: str,
        *,
        days: int = DEFAULT_USAGE_DAYS,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[dict[str, Any]] | None:
        """Return daily usage readings for a site over the given window.

        NOTE: readDatetime is MM/DD/YYYY (US month-first order) despite this
        being an AU site - parse accordingly, don't assume DD/MM/YYYY.
        """
        resolved_end = end_date or date.today()
        resolved_start = (
            start_date
            if start_date is not None
            else (resolved_end - timedelta(days=days))
        )
        return await self._request_json(
            "GET",
            "/wp-json/covau/v1/usage/daily",
            params={
                "seqProductItemId": seq_product_item_id,
                "startDate": resolved_start.isoformat(),
                "endDate": resolved_end.isoformat(),
            },
        )

    async def get_usage_interval(
        self,
        seq_product_item_id: str,
        target_day: date,
    ) -> list[dict[str, Any]] | None:
        """Return hourly interval readings for a single day.

        Same shape as get_usage_daily but finer-grained categories: Peak,
        OffPeakEV, OffPeakFree, StandardFiT.
        """
        start_date = target_day
        end_date = target_day + timedelta(days=1)
        return await self._request_json(
            "GET",
            "/wp-json/covau/v1/usage/interval",
            params={
                "seqProductItemId": seq_product_item_id,
                "startDate": start_date.isoformat(),
                "endDate": end_date.isoformat(),
            },
        )

    async def get_usage_summary(
        self, seq_product_item_id: str
    ) -> dict[str, Any] | None:
        """Return the billing-cycle usage/cost summary for a site.

        IMPORTANT - "unitsPerDay" is actually the cycle-to-date TOTAL usage
        (kWh consumed so far this billing cycle), not a per-day rate.
        "currentDays" counts calendar days elapsed (including today), while
        usage/cost totals typically lag by ~1 day (finalised meter reads).
        """
        return await self._request_json(
            "GET",
            "/wp-json/covau/v1/usage/customer-summary",
            params={"seqProductItemId": seq_product_item_id},
        )

    async def get_billing(self) -> Any:
        """Return the customer billing summary."""
        return await self._request_json("GET", "/wp-json/covau/v1/customer/billing")

    async def get_transactions(self) -> Any:
        """Return customer transactions (payments/charges)."""
        return await self._request_json(
            "GET", "/wp-json/covau/v1/Customer/transactions"
        )

    async def refresh_session(self) -> dict[str, Any] | None:
        """Attempt a lightweight token refresh instead of a full re-login.

        Confirmed response shape:
            {"success": true, "rememberMe": true,
             "accessTokenExpiresAt": <ts>, "refreshTokenExpiresAt": <ts>}
        """
        result = await self._raw_request_json(
            "POST",
            "/wp-json/covau/v1/security/refresh",
            json_body={},
        )
        if isinstance(result, dict) and result.get("success") is True:
            self.is_authenticated = True
            return result
        self.is_authenticated = False
        return result if isinstance(result, dict) else None
