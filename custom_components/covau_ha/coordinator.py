"""Data update coordinator for CovaU HA."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    CovauApiError,
    CovauAuthError,
    CovauClient,
    CovauSessionExpired,
    build_daily_usage_summary,
    build_service_device_name,
    extract_last_finalised_date,
    merge_tariff_schedules,
    normalize_billing,
    normalize_transactions,
    normalize_usage_summary,
    parse_rate_details,
    resolve_billing_cycle_start,
)
from .const import (
    CONF_ACCOUNT_NO,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_STATISTICS_BACKFILL_DAYS,
    CONF_STATISTICS_MODE,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_STATISTICS_BACKFILL_DAYS,
    DEFAULT_STATISTICS_MODE,
    DOMAIN,
    INTERVAL_REQUEST_DELAY_SECONDS,
    MAX_SCAN_INTERVAL_MINUTES,
    MAX_STATISTICS_BACKFILL_DAYS,
    MIN_SCAN_INTERVAL_MINUTES,
    MIN_STATISTICS_BACKFILL_DAYS,
    RATE_DETAILS_UPDATE_INTERVAL,
    STATISTICS_IMPORT_INTERVAL,
    STATISTICS_MODE_DAILY,
    STATISTICS_MODE_HOURLY,
    STATISTICS_MODE_OFF,
    STATISTICS_MODES,
)
from .statistics import (
    aggregate_daily_readings_by_day,
    aggregate_interval_readings_by_hour,
    async_get_latest_statistic_time,
    async_import_service_statistics,
)

_LOGGER = logging.getLogger(__name__)


def _select_schedule_sample_days(today: date) -> list[date]:
    """Return up to two finalised dates covering one weekday and one weekend day."""
    weekday_day: date | None = None
    weekend_day: date | None = None
    for days_back in range(1, 8):
        candidate = today - timedelta(days=days_back)
        if candidate.weekday() >= 5:
            if weekend_day is None:
                weekend_day = candidate
        elif weekday_day is None:
            weekday_day = candidate
        if weekday_day is not None and weekend_day is not None:
            break
    return sorted(day for day in (weekday_day, weekend_day) if day is not None)


def _clamp_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    """Parse an integer option clamped to [minimum, maximum]."""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, parsed))


class CovauCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator for fetching CovaU portal data."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        *,
        client: CovauClient | None = None,
    ) -> None:
        """Initialise the coordinator."""
        options = getattr(entry, "options", None) or {}
        scan_minutes = _clamp_int(
            options.get(CONF_SCAN_INTERVAL),
            DEFAULT_SCAN_INTERVAL_MINUTES,
            MIN_SCAN_INTERVAL_MINUTES,
            MAX_SCAN_INTERVAL_MINUTES,
        )
        raw_mode = str(
            options.get(CONF_STATISTICS_MODE, DEFAULT_STATISTICS_MODE)
        ).lower()
        self.statistics_mode = (
            raw_mode if raw_mode in STATISTICS_MODES else DEFAULT_STATISTICS_MODE
        )
        self.statistics_backfill_days = _clamp_int(
            options.get(CONF_STATISTICS_BACKFILL_DAYS),
            DEFAULT_STATISTICS_BACKFILL_DAYS,
            MIN_STATISTICS_BACKFILL_DAYS,
            MAX_STATISTICS_BACKFILL_DAYS,
        )

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=scan_minutes),
        )

        self.entry = entry
        self.account_no: str = entry.data[CONF_ACCOUNT_NO]
        self.client = client or CovauClient(
            session=async_create_clientsession(hass)
        )
        self._has_authenticated_once = False
        self._rate_details_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
        self._last_stats_import: dict[str, tuple[float, dict[str, Any]]] = {}
        self._tariff_schedule_cache: dict[
            str, tuple[float, dict[str, dict[str, str]]]
        ] = {}

    async def async_shutdown(self) -> None:
        """Best-effort portal logout and close resources."""
        logout_fn = getattr(self.client, "logout", None)
        if callable(logout_fn):
            await logout_fn()
        await self.client.close()

    async def async_force_refresh_all(self) -> None:
        """Clear cached tariffs/statistics throttles and trigger a full refresh."""
        self._rate_details_cache.clear()
        self._last_stats_import.clear()
        self._tariff_schedule_cache.clear()
        await self.async_request_refresh()

    async def _try_refresh_session(self) -> bool:
        """Attempt a lightweight token refresh via /security/refresh."""
        refresh_fn = getattr(self.client, "refresh_session", None)
        if not callable(refresh_fn):
            return False
        try:
            result = await refresh_fn()
        except (CovauSessionExpired, CovauApiError) as err:
            _LOGGER.debug("CovaU session refresh failed, will re-authenticate: %s", err)
            return False
        return bool(isinstance(result, dict) and result.get("success") is True)

    async def _ensure_authenticated(self) -> None:
        """Log in or refresh the session if we don't currently have a valid one."""
        if self.client.is_authenticated and await self.client.ping():
            return
        if self._has_authenticated_once and await self._try_refresh_session():
            _LOGGER.debug("Refreshed CovaU session token without full re-login")
            return
        await self.client.authenticate(
            self.account_no, str(self.entry.data[CONF_PASSWORD])
        )
        self._has_authenticated_once = True

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch CovaU data, refreshing or re-authenticating once on session expiry."""
        try:
            return await self._fetch_all()
        except CovauSessionExpired:
            _LOGGER.debug("CovaU session expired mid-cycle, attempting refresh/re-auth")
            try:
                if not await self._try_refresh_session():
                    await self.client.authenticate(
                        self.account_no, str(self.entry.data[CONF_PASSWORD])
                    )
                    self._has_authenticated_once = True
                return await self._fetch_all()
            except CovauAuthError as err:
                raise ConfigEntryAuthFailed(
                    "Invalid CovaU credentials; please re-authenticate"
                ) from err
            except CovauApiError as err:
                raise UpdateFailed(
                    f"Unable to re-authenticate with CovaU: {err}"
                ) from err
        except CovauAuthError as err:
            raise ConfigEntryAuthFailed(
                "Invalid CovaU credentials; please re-authenticate"
            ) from err
        except CovauApiError as err:
            raise UpdateFailed(f"Unable to fetch CovaU data: {err}") from err

    async def _get_cached_rate_details(
        self, seq_product_item_id: str, now_monotonic: float
    ) -> dict[str, Any] | None:
        """Return rate details for a service, refreshing at most every 12 hours."""
        cached = self._rate_details_cache.get(seq_product_item_id)
        if (
            cached is not None
            and (now_monotonic - cached[0])
            < RATE_DETAILS_UPDATE_INTERVAL.total_seconds()
        ):
            return cached[1]
        rate_details = await self.client.get_rate_details(seq_product_item_id)
        if isinstance(rate_details, dict) and rate_details.get("pricings"):
            self._rate_details_cache[seq_product_item_id] = (now_monotonic, rate_details)
        return rate_details

    async def _maybe_import_statistics(
        self,
        *,
        seq_product_item_id: str,
        device_name: str,
        daily_readings: list[dict[str, Any]] | None,
        today: date,
        now_monotonic: float,
    ) -> dict[str, Any]:
        """Import historical Long-Term Statistics at most every 6 hours."""
        if self.statistics_mode == STATISTICS_MODE_OFF:
            return {"mode": STATISTICS_MODE_OFF, "points_imported": 0}

        cached = self._last_stats_import.get(seq_product_item_id)
        if (
            cached is not None
            and (now_monotonic - cached[0])
            < STATISTICS_IMPORT_INTERVAL.total_seconds()
        ):
            return cached[1]

        now_local = dt_util.now()
        local_tz = now_local.tzinfo or dt_util.DEFAULT_TIME_ZONE
        imported_points = 0

        try:
            if self.statistics_mode == STATISTICS_MODE_DAILY:
                buckets = aggregate_daily_readings_by_day(
                    daily_readings, local_tz, cutoff_date=today
                )
            elif self.statistics_mode == STATISTICS_MODE_HOURLY:
                default_start = today - timedelta(days=self.statistics_backfill_days)
                latest_utc = await async_get_latest_statistic_time(
                    self.hass, seq_product_item_id
                )
                if latest_utc is not None:
                    latest_local = latest_utc.astimezone(local_tz)
                    # Start on latest_local.date() so the NEM day boundary
                    # (00:00-00:55 local during AEDT) is always complete.
                    start_day = max(default_start, latest_local.date())
                else:
                    start_day = default_start

                end_day = today - timedelta(days=1)
                interval_rows: list[dict[str, Any]] = []
                cursor = start_day
                while cursor <= end_day:
                    try:
                        day_rows = await self.client.get_usage_interval(
                            seq_product_item_id, cursor
                        )
                    except CovauSessionExpired:
                        raise
                    except CovauApiError as err:
                        _LOGGER.warning(
                            "Failed to fetch CovaU interval usage for %s: %s",
                            cursor.isoformat(),
                            err,
                        )
                        day_rows = None
                    if isinstance(day_rows, list):
                        interval_rows.extend(day_rows)
                    cursor += timedelta(days=1)
                    if cursor <= end_day and INTERVAL_REQUEST_DELAY_SECONDS > 0:
                        await asyncio.sleep(INTERVAL_REQUEST_DELAY_SECONDS)

                if interval_rows:
                    existing_cached = self._tariff_schedule_cache.get(
                        seq_product_item_id
                    )
                    existing_schedule = (
                        existing_cached[1] if existing_cached is not None else None
                    )
                    learned = merge_tariff_schedules(existing_schedule, interval_rows)
                    if learned:
                        self._tariff_schedule_cache[seq_product_item_id] = (
                            now_monotonic,
                            learned,
                        )

                buckets = aggregate_interval_readings_by_hour(
                    interval_rows, local_tz, cutoff_date=today
                )
            else:
                buckets = {}

            imported_points = await async_import_service_statistics(
                self.hass,
                seq_product_item_id=seq_product_item_id,
                device_name=device_name,
                buckets_by_category=buckets,
            )
        except CovauSessionExpired:
            raise
        except Exception as err:  # noqa: BLE001 - stats import must not break polling.
            _LOGGER.warning(
                "CovaU long-term statistics import failed (non-fatal): %s", err
            )
            return {
                "mode": self.statistics_mode,
                "points_imported": 0,
            }

        summary = {
            "mode": self.statistics_mode,
            "last_import": time.time(),
            "points_imported": imported_points,
        }
        self._last_stats_import[seq_product_item_id] = (now_monotonic, summary)
        return summary

    async def _get_cached_tariff_schedule(
        self,
        seq_product_item_id: str,
        today: date,
        now_monotonic: float,
    ) -> dict[str, dict[str, str]]:
        """Return the learned 24-hour tariff schedule, refreshing at most every 12h."""
        cached = self._tariff_schedule_cache.get(seq_product_item_id)
        if (
            cached is not None
            and (now_monotonic - cached[0])
            < RATE_DETAILS_UPDATE_INTERVAL.total_seconds()
        ):
            return cached[1]

        # When hourly statistics didn't already populate the schedule (e.g. Daily
        # or Off mode), sample one finalised weekday and one weekend day per 12h.
        sample_rows: list[dict[str, Any]] = []
        for sample_day in _select_schedule_sample_days(today):
            try:
                day_rows = await self.client.get_usage_interval(
                    seq_product_item_id, sample_day
                )
            except CovauSessionExpired:
                raise
            except CovauApiError as err:
                _LOGGER.debug(
                    "Unable to sample CovaU interval usage for tariff schedule (%s): %s",
                    sample_day.isoformat(),
                    err,
                )
                day_rows = None
            if isinstance(day_rows, list):
                sample_rows.extend(day_rows)

        existing_schedule = cached[1] if cached is not None else None
        schedule = merge_tariff_schedules(existing_schedule, sample_rows)
        if schedule:
            self._tariff_schedule_cache[seq_product_item_id] = (now_monotonic, schedule)
        return schedule

    async def _fetch_billing_and_transactions(
        self,
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        """Fetch account-level billing and transactions (non-fatal on API errors)."""
        raw_billing: dict[str, Any] | None = None
        raw_transactions: list[dict[str, Any]] | None = None

        get_billing = getattr(self.client, "get_billing", None)
        if callable(get_billing):
            try:
                raw_billing = await get_billing()
            except CovauSessionExpired:
                raise
            except CovauApiError as err:
                _LOGGER.warning("Failed to fetch CovaU billing summary: %s", err)

        get_transactions = getattr(self.client, "get_transactions", None)
        if callable(get_transactions):
            try:
                raw_transactions = await get_transactions()
            except CovauSessionExpired:
                raise
            except CovauApiError as err:
                _LOGGER.warning("Failed to fetch CovaU transactions: %s", err)

        return normalize_billing(raw_billing), normalize_transactions(raw_transactions)

    async def _fetch_all(self) -> dict[str, Any]:
        await self._ensure_authenticated()

        accounts = await self.client.get_customer_accounts()
        if not isinstance(accounts, list):
            _LOGGER.warning(
                "CovaU lookup/customer-account returned unexpected type: %s",
                type(accounts).__name__,
            )
            accounts = []

        billing, transactions = await self._fetch_billing_and_transactions()

        today = dt_util.now().date()
        now_monotonic = time.monotonic()
        services: dict[str, dict[str, Any]] = {}
        for account in accounts:
            if not isinstance(account, dict):
                continue
            seq_product_item_id = str(account.get("id") or "")
            if not seq_product_item_id:
                continue

            rate_details = await self._get_cached_rate_details(
                seq_product_item_id, now_monotonic
            )
            raw_usage_summary = await self.client.get_usage_summary(seq_product_item_id)
            usage_summary = normalize_usage_summary(raw_usage_summary)
            cycle_start = resolve_billing_cycle_start(usage_summary, today)
            daily_readings = await self.client.get_usage_daily(
                seq_product_item_id,
                start_date=cycle_start,
                end_date=today,
            )
            last_finalised = extract_last_finalised_date(
                daily_readings, cutoff_date=today
            )
            device_name = build_service_device_name(
                account, accounts, seq_product_item_id
            )
            stats_summary = await self._maybe_import_statistics(
                seq_product_item_id=seq_product_item_id,
                device_name=device_name,
                daily_readings=daily_readings,
                today=today,
                now_monotonic=now_monotonic,
            )
            tariff_schedule = await self._get_cached_tariff_schedule(
                seq_product_item_id, today, now_monotonic
            )

            services[seq_product_item_id] = {
                "account": account,
                "rate_details": rate_details,
                "rates": parse_rate_details(rate_details),
                "tariff_schedule": tariff_schedule,
                "usage_summary": usage_summary,
                "usage_period": {
                    "start_date": cycle_start.isoformat(),
                    "end_date": today.isoformat(),
                    "last_finalised_date": (
                        last_finalised.isoformat() if last_finalised else None
                    ),
                },
                "daily_usage_totals": build_daily_usage_summary(daily_readings),
                "statistics": stats_summary,
            }

        return {
            "billing": billing,
            "transactions": transactions,
            "services": services,
            "last_update": time.time(),
        }
