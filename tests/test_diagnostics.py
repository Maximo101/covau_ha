"""Unit tests for CovaU HA diagnostics."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.covau_ha.const import CONF_ACCOUNT_NO, CONF_PASSWORD
from custom_components.covau_ha.diagnostics import async_get_config_entry_diagnostics


def test_diagnostics_redacts_sensitive_fields() -> None:
    entry = ConfigEntry(
        entry_id="entry_diag_1",
        title="CovaU (SYNTH001)",
        data={CONF_ACCOUNT_NO: "SYNTH001", CONF_PASSWORD: "super-secret-password"},
        options={},
    )
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.data = {
        "customer": {
            "customerName": "Synthetic Person",
            "emailAddress": "person@example.invalid",
            "mobileNo": "0400000000",
        },
        "services": {
            "100001": {
                "usage_summary": {
                    "siteId": "999001",
                    "unitsPerDay": 25.0,
                }
            }
        },
        "last_update": 1700000000.0,
    }
    entry.runtime_data = coordinator

    diag = asyncio.run(async_get_config_entry_diagnostics(HomeAssistant(), entry))

    assert diag["entry"]["data"][CONF_ACCOUNT_NO] == "**REDACTED**"
    assert diag["entry"]["data"][CONF_PASSWORD] == "**REDACTED**"
    assert diag["coordinator"]["service_count"] == 1
    assert diag["coordinator"]["data"]["customer"]["customerName"] == "**REDACTED**"
    assert diag["coordinator"]["data"]["customer"]["emailAddress"] == "**REDACTED**"
    assert (
        diag["coordinator"]["data"]["services"]["100001"]["usage_summary"]["siteId"]
        == "**REDACTED**"
    )
    assert (
        diag["coordinator"]["data"]["services"]["100001"]["usage_summary"][
            "unitsPerDay"
        ]
        == 25.0
    )
