"""Data update coordinator for CovaU HA."""

from __future__ import annotations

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
    normalize_usage_summary,
    parse_rate_details,
    resolve_billing_cycle_start,
)
from .const import (
    ACCOUNT_UPDATE_INTERVAL,
    CONF_ACCOUNT_NO,
    CONF_PASSWORD,
    DOMAIN,
    RATE_DETAILS_UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)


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
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=ACCOUNT_UPDATE_INTERVAL,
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

            services[seq_product_item_id] = {
                "account": account,
                "rate_details": rate_details,
                "rates": parse_rate_details(rate_details),
                "usage_summary": usage_summary,
                "usage_period": {
                    "start_date": cycle_start.isoformat(),
                    "end_date": today.isoformat(),
                },
                "daily_usage_totals": build_daily_usage_summary(daily_readings),
            }

        return {
            "customer": self._customer,
            "services": services,
            "last_update": time.time(),
        }
