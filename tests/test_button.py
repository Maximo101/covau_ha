"""Unit tests for CovaU HA button entities."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant

from custom_components.covau_ha.button import (
    CovauRefreshDataButton,
    CovauReimportStatisticsButton,
    async_setup_entry,
)
from custom_components.covau_ha.const import DOMAIN


def test_button_setup_and_press_actions() -> None:
    entry = ConfigEntry(entry_id="entry_btn_1", title="CovaU (SYNTH001)")
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.async_request_refresh = AsyncMock()
    coordinator.async_force_refresh_all = AsyncMock()
    entry.runtime_data = coordinator

    added = []
    asyncio.run(async_setup_entry(HomeAssistant(), entry, added.extend))

    assert len(added) == 2
    refresh_btn = next(e for e in added if isinstance(e, CovauRefreshDataButton))
    reimport_btn = next(
        e for e in added if isinstance(e, CovauReimportStatisticsButton)
    )

    assert refresh_btn._attr_unique_id == "entry_btn_1_account_refresh_data"
    assert refresh_btn._attr_entity_category == EntityCategory.DIAGNOSTIC
    assert refresh_btn.device_info.identifiers == {(DOMAIN, "entry_btn_1_account")}
    assert refresh_btn.device_info.name == "CovaU Account"

    assert reimport_btn._attr_unique_id == "entry_btn_1_account_reimport_statistics"
    assert reimport_btn._attr_entity_category == EntityCategory.DIAGNOSTIC

    asyncio.run(refresh_btn.async_press())
    coordinator.async_request_refresh.assert_awaited_once()

    asyncio.run(reimport_btn.async_press())
    coordinator.async_force_refresh_all.assert_awaited_once()
