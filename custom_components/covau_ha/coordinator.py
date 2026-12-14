"""Data update coordinator for CovaU HA."""

from __future__ import annotations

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
    build_tariff_schedule,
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

_SERVICE_LABEL_MAP: dict[str, str] = {
    "power": "Power",
    "electricity": "Power",
    "elec": "Power",
    "gas": "Gas",
    "water": "Water",
}


def _service_label(account: dict[str, Any]) -> str:
    """Return a clean service label (e.g. 'Power', 'Gas') without PII."""
    raw_text = str(account.get("text") or "").strip()
    prefix = raw_text.split("-", 1)[0].strip().lower() if raw_text else ""
    return _SERVICE_LABEL_MAP.get(prefix, "Energy Service")


def _build_device_name(
    account: dict[str, Any],
    accounts: list[dict[str, Any]],
    seq_product_item_id: str,
) -> str:
    """Return the clean Home Assistant device name for a service."""
    label = _service_label(account)
    same_type_ids = [
        str(item.get("id") or "")
        for item in accounts
        if isinstance(item, dict)
        and item.get("id")
        and _service_label(item) == label
    ]
    if len(same_type_ids) > 1 and seq_product_item_id in same_type_ids:
        index = same_type_ids.index(seq_product_item_id) + 1
        return f"CovaU {label} {index}"
    return f"CovaU {label}"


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
        self.password: str = entry.data[CONF_PASSWORD]
        self.client = client or CovauClient(
            session=async_create_clientsession(hass)
        )
        self._customer: dict[str, Any] | None = None
        self._customer_loaded = False
        self._rate_details_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
        self._last_stats_import: dict[str, tuple[float, dict[str, Any]]] = {}
        self._tariff_schedule_cache: dict[
            str, tuple[float, dict[str, dict[str, str]]]
        ] = {}

    async def async_shutdown(self) -> None:
        """Close resources."""
        await self.client.close()

    async def _ensure_authenticated(self) -> None:
        """Log in if we don't currently have a valid session."""
        if self.client.is_authenticated and await self.client.ping():
            return
        await self.client.authenticate(self.account_no, self.password)

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch CovaU data, retrying once on session expiry."""
        try:
            return await self._fetch_all()
        except CovauSessionExpired:
            _LOGGER.debug("CovaU session expired mid-cycle, re-authenticating")
            try:
                await self.client.authenticate(self.account_no, self.password)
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

                if interval_rows:
                    learned = build_tariff_schedule(interval_rows)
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
        # or Off mode), sample the last 2 finalised days once per 12 hours.
        sample_rows: list[dict[str, Any]] = []
        for days_back in (2, 1):
            sample_day = today - timedelta(days=days_back)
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

        schedule = build_tariff_schedule(sample_rows)
        self._tariff_schedule_cache[seq_product_item_id] = (now_monotonic, schedule)
        return schedule

    async def _fetch_all(self) -> dict[str, Any]:
        await self._ensure_authenticated()

        if not self._customer_loaded:
            self._customer = await self.client.get_customer()
            self._customer_loaded = True

        accounts = await self.client.get_customer_accounts()
        if not isinstance(accounts, list):
            _LOGGER.warning(
                "CovaU lookup/customer-account returned unexpected shape: %r",
                accounts,
            )
            accounts = []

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
            device_name = _build_device_name(account, accounts, seq_product_item_id)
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
                },
                "daily_usage_totals": build_daily_usage_summary(daily_readings),
                "statistics": stats_summary,
            }

        return {
            "customer": self._customer,
            "services": services,
            "last_update": time.time(),
        }
