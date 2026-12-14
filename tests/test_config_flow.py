"""Unit tests for CovaU HA config and options flows."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from homeassistant.config_entries import AbortFlow, ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.covau_ha.api import CovauApiError, CovauAuthError
from custom_components.covau_ha.config_flow import CovauConfigFlow, CovauOptionsFlow
from custom_components.covau_ha.const import (
    CONF_ACCOUNT_NO,
    CONF_GST_INCLUSIVE,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_STATISTICS_BACKFILL_DAYS,
    CONF_STATISTICS_MODE,
    STATISTICS_MODE_DAILY,
)


def _make_flow() -> CovauConfigFlow:
    flow = CovauConfigFlow()
    flow.hass = HomeAssistant()
    return flow


def test_user_flow_success() -> None:
    flow = _make_flow()
    mock_client = AsyncMock()

    with patch(
        "custom_components.covau_ha.config_flow.CovauClient",
        return_value=mock_client,
    ):
        result = asyncio.run(
            flow.async_step_user(
                {CONF_ACCOUNT_NO: "  SYNTH001  ", CONF_PASSWORD: "secret"}
            )
        )

    assert result["type"] == "create_entry"
    assert result["title"] == "CovaU (SYNTH001)"
    assert result["data"] == {
        CONF_ACCOUNT_NO: "SYNTH001",
        CONF_PASSWORD: "secret",
    }
    mock_client.authenticate.assert_awaited_once_with("SYNTH001", "secret")


def test_user_flow_invalid_auth_and_cannot_connect() -> None:
    flow = _make_flow()

    bad_auth_client = AsyncMock()
    bad_auth_client.authenticate.side_effect = CovauAuthError("bad creds")
    with patch(
        "custom_components.covau_ha.config_flow.CovauClient",
        return_value=bad_auth_client,
    ):
        res_auth = asyncio.run(
            flow.async_step_user({CONF_ACCOUNT_NO: "SYNTH001", CONF_PASSWORD: "wrong"})
        )
    assert res_auth["type"] == "form"
    assert res_auth["errors"] == {"base": "invalid_auth"}

    net_err_client = AsyncMock()
    net_err_client.authenticate.side_effect = CovauApiError("timeout")
    with patch(
        "custom_components.covau_ha.config_flow.CovauClient",
        return_value=net_err_client,
    ):
        res_net = asyncio.run(
            flow.async_step_user({CONF_ACCOUNT_NO: "SYNTH001", CONF_PASSWORD: "secret"})
        )
    assert res_net["type"] == "form"
    assert res_net["errors"] == {"base": "cannot_connect"}


def test_user_flow_aborts_if_already_configured() -> None:
    flow = _make_flow()
    flow._existing_unique_ids.add("SYNTH001")

    with pytest.raises(AbortFlow) as exc_info:
        asyncio.run(
            flow.async_step_user({CONF_ACCOUNT_NO: "SYNTH001", CONF_PASSWORD: "secret"})
        )
    assert exc_info.value.reason == "already_configured"


def test_reauth_flow_updates_password() -> None:
    flow = _make_flow()
    entry = ConfigEntry(
        entry_id="entry_1",
        data={CONF_ACCOUNT_NO: "SYNTH001", CONF_PASSWORD: "old"},
    )
    flow._reauth_entry = entry

    mock_client = AsyncMock()
    with patch(
        "custom_components.covau_ha.config_flow.CovauClient",
        return_value=mock_client,
    ):
        form = asyncio.run(flow.async_step_reauth(entry.data))
        assert form["type"] == "form"
        assert form["step_id"] == "reauth_confirm"

        result = asyncio.run(
            flow.async_step_reauth_confirm({CONF_PASSWORD: "new_secret"})
        )

    assert result["type"] == "abort"
    assert entry.data[CONF_PASSWORD] == "new_secret"


def test_reconfigure_flow_checks_account_match_and_updates() -> None:
    flow = _make_flow()
    entry = ConfigEntry(
        entry_id="entry_1",
        data={CONF_ACCOUNT_NO: "SYNTH001", CONF_PASSWORD: "old"},
    )
    flow._reconfigure_entry = entry

    with pytest.raises(AbortFlow) as exc_info:
        asyncio.run(
            flow.async_step_reconfigure(
                {CONF_ACCOUNT_NO: "OTHER999", CONF_PASSWORD: "new"}
            )
        )
    assert exc_info.value.reason == "wrong_account"

    mock_client = AsyncMock()
    with patch(
        "custom_components.covau_ha.config_flow.CovauClient",
        return_value=mock_client,
    ):
        result = asyncio.run(
            flow.async_step_reconfigure(
                {CONF_ACCOUNT_NO: "SYNTH001", CONF_PASSWORD: "updated"}
            )
        )

    assert result["type"] == "abort"
    assert entry.data[CONF_PASSWORD] == "updated"


def test_options_flow_saves_updated_options() -> None:
    entry = ConfigEntry(entry_id="entry_1", options={})
    flow: Any = CovauOptionsFlow()
    flow.config_entry = entry

    form = asyncio.run(flow.async_step_init(None))
    assert form["type"] == "form"
    assert form["step_id"] == "init"

    result = asyncio.run(
        flow.async_step_init(
            {
                CONF_SCAN_INTERVAL: 45,
                CONF_GST_INCLUSIVE: False,
                CONF_STATISTICS_MODE: STATISTICS_MODE_DAILY,
                CONF_STATISTICS_BACKFILL_DAYS: 21,
            }
        )
    )
    assert result["type"] == "create_entry"
    assert result["data"] == {
        CONF_SCAN_INTERVAL: 45,
        CONF_GST_INCLUSIVE: False,
        CONF_STATISTICS_MODE: STATISTICS_MODE_DAILY,
        CONF_STATISTICS_BACKFILL_DAYS: 21,
    }
