"""CovaU customer portal API client.

Auth model (confirmed from HAR capture):
    POST /wp-json/covau/v1/login
        body: {"OssLogin": "<account number>", "Password": "<password>", "rememberMe": true}
    On success the portal sets four cookies via Set-Cookie:
        covauToken         (HttpOnly, ~2h)   - session token
        covauRefreshToken  (HttpOnly, ~20h)  - refresh token (refresh endpoint not yet captured)
        seqPartyId         (HttpOnly, ~2h)
        covauRememberMe    (~20h)
    No RSA/captcha step, no bearer/Authorization header - every later call just
    rides on the cookie jar, so an aiohttp.ClientSession with its own cookie
    jar handles this without any manual cookie plumbing.

Endpoints confirmed with full response shape:
    GET /wp-json/covau/v1/auth/ping
    GET /wp-json/covau/v1/lookup/customer-account
    GET /wp-json/covau/v1/lookup/customer-parent-child
    GET /wp-json/covau/v1/Customer
    GET /wp-json/covau/v1/utility/rate-details?seqProductItemId=<id>
    GET /wp-json/covau/v1/usage/daily?seqProductItemId=<id>&startDate=YYYY-MM-DD&endDate=YYYY-MM-DD
    GET /wp-json/covau/v1/usage/customer-summary?seqProductItemId=<id>

Endpoints seen in the frontend JS but NOT yet confirmed with a captured
response body:
    POST /wp-json/covau/v1/security/refresh   (refresh-token flow)
    POST /wp-json/covau/v1/logout
    POST /wp-json/covau/v1/account/switch     (multi-account switching)
    GET /wp-json/covau/v1/customer/billing
    GET /wp-json/covau/v1/Customer/transactions
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import logging
import re
from typing import Any

import aiohttp

from .const import BASE_URL, DEFAULT_USAGE_DAYS, REQUEST_TIMEOUT, SENSITIVE_KEYS

_LOGGER = logging.getLogger(__name__)

_SENSITIVE_KEYS_LOWER = frozenset(key.lower() for key in SENSITIVE_KEYS)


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
            ) as resp:
                if resp.status in (401, 403):
                    raise CovauSessionExpired(f"CovaU session expired ({resp.status})")
                resp.raise_for_status()
                if resp.content_length == 0:
                    return None
                return await resp.json(content_type=None)
        except CovauSessionExpired:
            raise
        except aiohttp.ClientResponseError as err:
            if err.status in (401, 403):
                raise CovauSessionExpired(
                    f"CovaU session expired ({err.status})"
                ) from err
            raise CovauApiError(
                f"CovaU API error ({err.status}): {err.message}"
            ) from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CovauApiError(f"Error communicating with CovaU: {err}") from err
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

    async def authenticate(self, account_no: str, password: str) -> Any:
        """Log in and establish the session cookies."""
        self.is_authenticated = False
        try:
            result = await self._raw_request_json(
                "POST",
                "/wp-json/covau/v1/login",
                json_body={
                    "OssLogin": account_no,
                    "Password": password,
                    "rememberMe": True,
                },
            )
        except CovauSessionExpired as err:
            raise CovauAuthError("Invalid CovaU account number or password") from err

        if isinstance(result, dict) and result.get("success") is False:
            raise CovauAuthError(
                str(result.get("message") or "Invalid CovaU account number or password")
            )

        self.is_authenticated = True
        return result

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

        Not yet wired into the coordinator's re-auth flow until the real
        response payload is captured and verified.
        """
        result = await self._raw_request_json(
            "POST",
            "/wp-json/covau/v1/security/refresh",
            json_body={},
        )
        return result if isinstance(result, dict) else None
