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
            "sites": [{"siteId": "999001", "siteIdentifier": "NMI1234567"}],
        },
        "transactions": [
            {
                "transId": "9001",
                "transDesc": "REC9001",
                "transType": "Receipt",
                "transDate": "2026-12-04",
                "amount": -200.0,
                "descr": "Receipt - BPAY Ref 12345678",
            },
            {
                "transId": "9002",
                "transDesc": "INV9002",
                "transType": "Invoice",
                "transDate": "2026-12-03",
                "amount": 200.0,
                "descr": "Invoice - 202612/999999",
            },
        ],
        "services": {
            "100001": {
                "account": {
                    "id": "100001",
                    "code": "",
                    "text": "POWER - 123 Synthetic St SUBURB",
                },
                "usage_summary": {
                    "siteId": "999001",
                    "seqProductItemId": "100001",
                    "unitsPerDay": 25.0,
                },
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
        diag["coordinator"]["data"]["customer"]["sites"][0]["siteIdentifier"]
        == "**REDACTED**"
    )

    services = diag["coordinator"]["data"]["services"]
    assert "100001" not in services
    assert "service_1" in services
    svc = services["service_1"]
    assert svc["account"]["id"] == "**REDACTED**"
    assert svc["account"]["text"] == "**REDACTED**"
    assert svc["usage_summary"]["siteId"] == "**REDACTED**"
    assert svc["usage_summary"]["seqProductItemId"] == "**REDACTED**"
    assert svc["usage_summary"]["unitsPerDay"] == 25.0

    txs = diag["coordinator"]["data"]["transactions"]
    assert txs[0]["transId"] == "**REDACTED**"
    assert txs[0]["descr"] == "Receipt - BPAY Ref **REDACTED**"
    assert txs[1]["transId"] == "**REDACTED**"
    assert txs[1]["descr"] == "Invoice - **REDACTED**"
