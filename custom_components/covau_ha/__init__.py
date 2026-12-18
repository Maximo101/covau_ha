"""CovaU HA integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import DOMAIN
from .coordinator import CovauCoordinator
from .frontend import async_register_frontend

type CovauConfigEntry = ConfigEntry[CovauCoordinator]

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BUTTON]


def _async_cleanup_legacy_device(
    hass: HomeAssistant, entry: CovauConfigEntry
) -> None:
    """Remove the old single-account device once its entities have migrated."""
    device_registry = dr.async_get(hass)
    legacy_device = device_registry.async_get_device(
        identifiers={(DOMAIN, entry.entry_id)}
    )
    if legacy_device is None:
        return

    entity_registry = er.async_get(hass)
    if not er.async_entries_for_device(
        entity_registry, legacy_device.id, include_disabled_entities=True
    ):
        device_registry.async_remove_device(legacy_device.id)


async def _async_update_listener(
    hass: HomeAssistant, entry: CovauConfigEntry
) -> None:
    """Reload the integration when options are updated."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(hass: HomeAssistant, entry: CovauConfigEntry) -> bool:
    """Set up CovaU HA from a config entry."""
    await async_register_frontend(hass)

    coordinator = CovauCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _async_cleanup_legacy_device(hass, entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: CovauConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.async_shutdown()
    return unload_ok
