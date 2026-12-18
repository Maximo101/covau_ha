"""Unit tests for CovauCoordinator."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.covau_ha.api import (
    CovauApiError,
    CovauAuthError,
    CovauSessionExpired,
)
from custom_components.covau_ha.const import (
    CONF_ACCOUNT_NO,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_STATISTICS_BACKFILL_DAYS,
    CONF_STATISTICS_MODE,
    STATISTICS_MODE_DAILY,
    STATISTICS_MODE_HOURLY,
    STATISTICS_MODE_OFF,
)
from custom_components.covau_ha.coordinator import CovauCoordinator


def _make_entry(options: dict[str, Any] | None = None) -> ConfigEntry:
    return ConfigEntry(
        entry_id="entry_test_1",
        title="CovaU (SYNTH001)",
        data={CONF_ACCOUNT_NO: "SYNTH001", CONF_PASSWORD: "secret"},
        options=options
        if options is not None
        else {CONF_STATISTICS_MODE: STATISTICS_MODE_OFF},
    )


def _make_client() -> Any:
    client = AsyncMock()
    client.is_authenticated = True
    client.ping.return_value = True
    client.get_customer.return_value = {"customerName": "Synthetic User"}
    client.get_customer_accounts.return_value = [
        {"id": "100001", "code": "", "text": "POWER - 1 Test St"}
    ]
    client.get_rate_details.return_value = {
        "siteDetails": {"tcoDesc": "Test Plan"},
        "pricings": [],
    }
    client.get_usage_summary.return_value = {
        "unitsPerDay": "50.0",
        "costPerDay": "$5.00",
        "currentCost": "$25.00",
        "projectedCost": "$150.00",
        "lastInvoiceAmount": "$140.00",
        "periodDays": "30",
        "currentDays": "5",
        "uomCode": "KWh",
    }
    client.get_usage_daily.return_value = [
        {
            "category": "Peak",
            "readDatetime": "12/13/2026 00:00:00",
            "readValue": "10.0",
            "netAmount": "4.00",
        },
    ]
    client.get_billing.return_value = {
        "billCycle": "Actual Reads Only",
        "customerBalance": "0.0000",
        "invoiceDate": "03/12/2026",
        "invoiceDueDate": "22/12/2026",
        "invoiceAmount": "210.00",
        "lastReceiptAmount": "210.00",
        "lastReceiptDate": "04/12/2026",
    }
    client.get_transactions.return_value = [
        {
            "transId": "9001",
            "transDesc": "REC9001",
            "transType": "Receipt",
            "transDate": "04/12/2026",
            "amount": "-210.0000",
            "descr": "Receipt - BPAY",
        }
    ]
    client.refresh_session.return_value = {"success": False}
    return client


def test_coordinator_fetches_services() -> None:
    client = _make_client()
    coordinator = CovauCoordinator(HomeAssistant(), _make_entry(), client=client)

    data = asyncio.run(coordinator._async_update_data())

    assert "100001" in data["services"]
    service = data["services"]["100001"]
    assert service["usage_summary"]["unitsPerDay"] == 50.0
    assert service["daily_usage_totals"]["peak"] == 10.0
    assert "last_update" in data


def test_coordinator_retries_once_on_session_expired() -> None:
    client = _make_client()
    client.get_customer_accounts.side_effect = [
        CovauSessionExpired("expired"),
        [{"id": "100001", "code": "", "text": "POWER - 1 Test St"}],
    ]
    coordinator = CovauCoordinator(HomeAssistant(), _make_entry(), client=client)

    data = asyncio.run(coordinator._async_update_data())

    assert client.authenticate.await_count == 1
    assert "100001" in data["services"]


def test_coordinator_invalid_credentials_triggers_reauth_without_retry() -> None:
    client = _make_client()
    client.is_authenticated = False
    client.authenticate.side_effect = CovauAuthError("Invalid credentials")
    coordinator = CovauCoordinator(HomeAssistant(), _make_entry(), client=client)

    with pytest.raises(ConfigEntryAuthFailed):
        asyncio.run(coordinator._async_update_data())

    assert client.authenticate.await_count == 1


def test_coordinator_caches_rate_details_and_skips_customer_pii() -> None:
    client = _make_client()
    client.get_rate_details.return_value = {
        "siteDetails": {"tcoDesc": "Test Plan"},
        "pricings": [
            {
                "usageDesc": "Daily Supply Charge",
                "unitDesc": "c/Day",
                "unitRate": "100.00",
                "unitRateIncGst": "110.000",
                "startDate": "01/08/2026",
                "endDate": None,
            }
        ],
    }
    coordinator = CovauCoordinator(HomeAssistant(), _make_entry(), client=client)

    first = asyncio.run(coordinator._async_update_data())
    second = asyncio.run(coordinator._async_update_data())

    assert client.get_customer.await_count == 0
    assert "customer" not in first
    assert client.get_rate_details.await_count == 1
    assert client.get_usage_summary.await_count == 2
    assert client.get_usage_daily.await_count == 2
    assert len(first["services"]["100001"]["rates"]) == 1
    assert len(second["services"]["100001"]["rates"]) == 1
    assert "usage_period" in second["services"]["100001"]
    assert "start_date" in second["services"]["100001"]["usage_period"]
    assert "end_date" in second["services"]["100001"]["usage_period"]


def test_coordinator_network_error_raises_update_failed() -> None:
    client = _make_client()
    client.get_customer_accounts.side_effect = CovauApiError("connection reset")
    coordinator = CovauCoordinator(HomeAssistant(), _make_entry(), client=client)

    with pytest.raises(UpdateFailed, match="Unable to fetch CovaU data"):
        asyncio.run(coordinator._async_update_data())


def test_coordinator_respects_options_and_throttles_hourly_stats() -> None:
    client = _make_client()
    client.get_usage_interval.return_value = [
        {
            "category": "Peak",
            "readDatetime": "12/13/2026 17:00:00",
            "readValue": "1.2500",
        }
    ]
    entry = _make_entry(
        options={
            CONF_SCAN_INTERVAL: 60,
            CONF_STATISTICS_MODE: STATISTICS_MODE_HOURLY,
            CONF_STATISTICS_BACKFILL_DAYS: 2,
        }
    )
    coordinator = CovauCoordinator(HomeAssistant(), entry, client=client)

    assert coordinator.update_interval == timedelta(minutes=60)
    assert coordinator.statistics_mode == STATISTICS_MODE_HOURLY
    assert coordinator.statistics_backfill_days == 2

    first = asyncio.run(coordinator._async_update_data())
    second = asyncio.run(coordinator._async_update_data())

    # 2 finalised days fetched once, then throttled for 6 hours on the second poll
    assert client.get_usage_interval.await_count == 2
    assert first["services"]["100001"]["statistics"]["mode"] == STATISTICS_MODE_HOURLY
    assert second["services"]["100001"]["statistics"]["mode"] == STATISTICS_MODE_HOURLY


def test_coordinator_daily_stats_mode_uses_no_interval_calls() -> None:
    client = _make_client()
    client.get_usage_interval.return_value = [
        {
            "category": "Peak",
            "readDatetime": "12/13/2026 17:00:00",
            "readValue": "1.0",
        }
    ]
    entry = _make_entry(options={CONF_STATISTICS_MODE: STATISTICS_MODE_DAILY})
    coordinator = CovauCoordinator(HomeAssistant(), entry, client=client)

    first = asyncio.run(coordinator._async_update_data())
    second = asyncio.run(coordinator._async_update_data())

    # Daily mode samples 1 weekday + 1 weekend day once per 12h, then caches it
    assert client.get_usage_interval.await_count == 2
    assert first["services"]["100001"]["statistics"]["mode"] == STATISTICS_MODE_DAILY
    assert second["services"]["100001"]["statistics"]["mode"] == STATISTICS_MODE_DAILY


def test_coordinator_uses_refresh_token_before_full_relogin() -> None:
    client = _make_client()
    client.refresh_session.return_value = {"success": True}
    client.get_customer_accounts.side_effect = [
        CovauSessionExpired("expired"),
        [{"id": "100001", "code": "", "text": "POWER - 1 Test St"}],
    ]
    coordinator = CovauCoordinator(HomeAssistant(), _make_entry(), client=client)

    data = asyncio.run(coordinator._async_update_data())

    assert client.refresh_session.await_count == 1
    assert client.authenticate.await_count == 0
    assert "100001" in data["services"]


def test_coordinator_does_not_cache_empty_rate_details_or_schedule() -> None:
    client = _make_client()
    client.get_rate_details.return_value = None
    client.get_usage_interval.return_value = []
    coordinator = CovauCoordinator(HomeAssistant(), _make_entry(), client=client)

    asyncio.run(coordinator._async_update_data())
    asyncio.run(coordinator._async_update_data())

    # Empty responses should be retried on the next poll instead of cached for 12h
    assert client.get_rate_details.await_count == 2
    assert client.get_usage_interval.await_count == 4


def test_coordinator_fetches_billing_and_handles_non_fatal_billing_error() -> None:
    client = _make_client()
    coordinator = CovauCoordinator(HomeAssistant(), _make_entry(), client=client)

    data = asyncio.run(coordinator._async_update_data())
    assert data["billing"]["customerBalance"] == 0.0
    assert data["billing"]["invoiceDueDate"] == "2026-12-22"
    assert data["transactions"][0]["amount"] == -210.0
    assert data["services"]["100001"]["usage_period"]["last_finalised_date"] == "2026-12-13"

    # Billing endpoint failure should not break service polling
    client.get_billing.side_effect = CovauApiError("temporary 503")
    data2 = asyncio.run(coordinator._async_update_data())
    assert data2["billing"] is None
    assert "100001" in data2["services"]


def test_coordinator_shutdown_logs_out_and_force_refresh_clears_caches() -> None:
    client = _make_client()
    coordinator = CovauCoordinator(HomeAssistant(), _make_entry(), client=client)
    coordinator._rate_details_cache["100001"] = (1.0, {"pricings": []})
    coordinator._last_stats_import["100001"] = (1.0, {"mode": "hourly"})
    coordinator._tariff_schedule_cache["100001"] = (1.0, {"weekday": {"0": "peak"}})
    coordinator.async_request_refresh = AsyncMock()  # type: ignore[method-assign]

    asyncio.run(coordinator.async_force_refresh_all())
    assert coordinator._rate_details_cache == {}
    assert coordinator._last_stats_import == {}
    assert coordinator._tariff_schedule_cache == {}
    coordinator.async_request_refresh.assert_awaited_once()

    asyncio.run(coordinator.async_shutdown())
    client.logout.assert_awaited_once()
    client.close.assert_awaited_once()
