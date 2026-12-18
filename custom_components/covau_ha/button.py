"""Button platform for CovaU HA."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import CovauConfigEntry
from .const import DOMAIN
from .coordinator import CovauCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CovauConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up CovaU button entities from a config entry."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            CovauRefreshDataButton(coordinator, entry),
            CovauReimportStatisticsButton(coordinator, entry),
        ]
    )


class CovauAccountButtonBase(CoordinatorEntity[CovauCoordinator], ButtonEntity):
    """Base button attached to the CovaU Account device."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: CovauCoordinator, entry: CovauConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_account_{self._key}"

    @property
    def _key(self) -> str:
        raise NotImplementedError

    @property
    def device_info(self) -> DeviceInfo:
        """Attach button to the CovaU Account device."""
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self._entry.entry_id}_account")},
            name="CovaU Account",
            manufacturer="CovaU",
            model="Account",
        )


class CovauRefreshDataButton(CovauAccountButtonBase):
    """Button to trigger an immediate CovaU data poll."""

    _attr_translation_key = "refresh_data"
    _attr_icon = "mdi:refresh"
    _key = "refresh_data"

    async def async_press(self) -> None:
        """Request an immediate coordinator refresh."""
        await self.coordinator.async_request_refresh()


class CovauReimportStatisticsButton(CovauAccountButtonBase):
    """Button to clear tariff/statistics throttles and force a full re-import."""

    _attr_translation_key = "reimport_statistics"
    _attr_icon = "mdi:database-refresh"
    _key = "reimport_statistics"

    async def async_press(self) -> None:
        """Clear cached tariffs and statistics throttles, then refresh."""
        await self.coordinator.async_force_refresh_all()
