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


def build_daily_usage_summary(
    readings: list[dict[str, Any]] | None,
) -> dict[str, float]:
    """Sum readValue/netAmount by category for a set of usage/daily readings.

    Categories are normalised to lowercase-alnum before matching, mirroring
    the normalizeCategory() function in the Usage Details page JS, so
    "Off-Peak", "OffPeak", "off peak" etc all collapse to the same key.

    A fourth category, "Daily" (the daily supply charge), also appears in
    live data alongside Peak/Off Peak/Standard FiT. Its readValue is always
    "0.0000" (it's a flat charge, not a usage quantity) but its netAmount is
    the real daily supply charge in AUD, so it's tracked here as a cost-only
    total rather than folded into a usage figure.
    """
    totals: dict[str, float] = {
        "peak": 0.0,
        "off_peak": 0.0,
        "standard_fit": 0.0,
        "peak_cost": 0.0,
        "off_peak_cost": 0.0,
        # Solar export nets a negative netAmount (a credit against the
        # bill), so this total is naturally negative-or-zero.
        "standard_fit_credit": 0.0,
        "supply_charge_cost": 0.0,
    }
    if not isinstance(readings, list):
        # CovaU returns something other than a JSON array when there's no
        # usage data yet for the account (e.g. a dict like
        # {"success": false, "message": "..."}) rather than an empty [].
        # Treat anything non-list as "no readings" instead of crashing.
        return totals
    for reading in readings:
        if not isinstance(reading, dict):
            continue
        category = "".join(
            ch for ch in str(reading.get("category") or "").lower() if ch.isalnum()
        )
        value = float(reading.get("readValue") or 0)
        cost = float(reading.get("netAmount") or 0)
        if category == "peak":
            totals["peak"] += value
            totals["peak_cost"] += cost
        elif category == "offpeak":
            totals["off_peak"] += value
            totals["off_peak_cost"] += cost
        elif category == "standardfit":
            totals["standard_fit"] += value
            totals["standard_fit_credit"] += cost
        elif category == "daily":
            totals["supply_charge_cost"] += cost
    return totals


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
        end_date: date | None = None,
    ) -> list[dict[str, Any]] | None:
        """Return daily usage readings for a site over the given window.

        NOTE: readDatetime is MM/DD/YYYY (US month-first order) despite this
        being an AU site - parse accordingly, don't assume DD/MM/YYYY.
        """
        resolved_end = end_date or date.today()
        start_date = resolved_end - timedelta(days=days)
        return await self._request_json(
            "GET",
            "/wp-json/covau/v1/usage/daily",
            params={
                "seqProductItemId": seq_product_item_id,
                "startDate": start_date.isoformat(),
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
