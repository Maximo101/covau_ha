"""Unit tests for CovauCoordinator."""

from __future__ import annotations

import asyncio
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
from custom_components.covau_ha.const import CONF_ACCOUNT_NO, CONF_PASSWORD
from custom_components.covau_ha.coordinator import CovauCoordinator


def _make_entry() -> ConfigEntry:
    return ConfigEntry(
        entry_id="entry_test_1",
        title="CovaU (SYNTH001)",
        data={CONF_ACCOUNT_NO: "SYNTH001", CONF_PASSWORD: "secret"},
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
        {"category": "Peak", "readValue": "10.0", "netAmount": "4.00"},
    ]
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
    client.get_customer.side_effect = [
        CovauSessionExpired("expired"),
        {"customerName": "Synthetic User"},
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


def test_coordinator_caches_customer_and_rate_details() -> None:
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

    assert client.get_customer.await_count == 1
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
    client.get_customer.side_effect = CovauApiError("connection reset")
    coordinator = CovauCoordinator(HomeAssistant(), _make_entry(), client=client)

    with pytest.raises(UpdateFailed, match="Unable to fetch CovaU data"):
        asyncio.run(coordinator._async_update_data())
