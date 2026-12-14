"""Pytest configuration and lightweight stubs for running without full Home Assistant."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
import sys
import types
from typing import Any, Generic, TypeVar

T = TypeVar("T")


def _ensure_aiohttp_stub() -> None:
    if "aiohttp" in sys.modules:
        return
    try:
        import aiohttp  # noqa: F401
    except ModuleNotFoundError:
        aiohttp_mod = types.ModuleType("aiohttp")

        class ClientError(Exception):
            """Stub aiohttp.ClientError."""

        class ClientResponseError(ClientError):
            """Stub aiohttp.ClientResponseError."""

            def __init__(
                self,
                request_info: Any = None,
                history: Any = (),
                *,
                status: int = 500,
                message: str = "",
            ) -> None:
                super().__init__(message)
                self.request_info = request_info
                self.history = history
                self.status = status
                self.message = message

        @dataclass
        class ClientTimeout:
            """Stub aiohttp.ClientTimeout."""

            total: float | None = None

        class ClientSession:
            """Stub aiohttp.ClientSession."""

            def __init__(self, *args: Any, **kwargs: Any) -> None:
                self.closed = False

            async def close(self) -> None:
                self.closed = True

            def request(self, *args: Any, **kwargs: Any) -> Any:
                raise NotImplementedError

        aiohttp_mod.ClientError = ClientError  # type: ignore[attr-defined]
        aiohttp_mod.ClientResponseError = ClientResponseError  # type: ignore[attr-defined]
        aiohttp_mod.ClientTimeout = ClientTimeout  # type: ignore[attr-defined]
        aiohttp_mod.ClientSession = ClientSession  # type: ignore[attr-defined]
        sys.modules["aiohttp"] = aiohttp_mod


def _ensure_homeassistant_stubs() -> None:
    if "homeassistant" in sys.modules:
        return
    try:
        import homeassistant  # noqa: F401
    except ModuleNotFoundError:
        pass
    else:
        return

    def _make_mod(name: str) -> types.ModuleType:
        mod = types.ModuleType(name)
        sys.modules[name] = mod
        return mod

    ha = _make_mod("homeassistant")
    ha_config_entries = _make_mod("homeassistant.config_entries")
    ha_const = _make_mod("homeassistant.const")
    ha_core = _make_mod("homeassistant.core")
    ha_exceptions = _make_mod("homeassistant.exceptions")
    ha_helpers = _make_mod("homeassistant.helpers")
    ha_aiohttp = _make_mod("homeassistant.helpers.aiohttp_client")
    ha_device_reg = _make_mod("homeassistant.helpers.device_registry")
    ha_entity_reg = _make_mod("homeassistant.helpers.entity_registry")
    ha_entity_plat = _make_mod("homeassistant.helpers.entity_platform")
    ha_event = _make_mod("homeassistant.helpers.event")
    ha_update_coord = _make_mod("homeassistant.helpers.update_coordinator")
    ha_components = _make_mod("homeassistant.components")
    ha_sensor = _make_mod("homeassistant.components.sensor")
    ha_util = _make_mod("homeassistant.util")
    ha_dt = _make_mod("homeassistant.util.dt")

    # Wire parent-child attributes
    ha.config_entries = ha_config_entries  # type: ignore[attr-defined]
    ha.const = ha_const  # type: ignore[attr-defined]
    ha.core = ha_core  # type: ignore[attr-defined]
    ha.exceptions = ha_exceptions  # type: ignore[attr-defined]
    ha.helpers = ha_helpers  # type: ignore[attr-defined]
    ha_helpers.device_registry = ha_device_reg  # type: ignore[attr-defined]
    ha_helpers.entity_registry = ha_entity_reg  # type: ignore[attr-defined]
    ha.components = ha_components  # type: ignore[attr-defined]
    ha.util = ha_util  # type: ignore[attr-defined]
    ha_util.dt = ha_dt  # type: ignore[attr-defined]

    class ConfigEntry(Generic[T]):
        """Stub ConfigEntry."""

        def __init__(
            self,
            *,
            entry_id: str = "test_entry",
            title: str = "CovaU (TEST0001)",
            data: dict[str, Any] | None = None,
            options: dict[str, Any] | None = None,
            version: int = 1,
        ) -> None:
            self.entry_id = entry_id
            self.title = title
            self.data = data or {}
            self.options = options or {}
            self.version = version
            self.runtime_data: Any = None

    ha_config_entries.ConfigEntry = ConfigEntry  # type: ignore[attr-defined]
    ha_config_entries.ConfigFlow = object  # type: ignore[attr-defined]
    ha_config_entries.ConfigFlowResult = dict  # type: ignore[attr-defined]
    ha_config_entries.OptionsFlow = object  # type: ignore[attr-defined]

    class Platform(StrEnum):
        SENSOR = "sensor"

    class UnitOfEnergy(StrEnum):
        KILO_WATT_HOUR = "kWh"

    ha_const.Platform = Platform  # type: ignore[attr-defined]
    ha_const.UnitOfEnergy = UnitOfEnergy  # type: ignore[attr-defined]

    class HomeAssistant:
        """Stub HomeAssistant."""

    ha_core.HomeAssistant = HomeAssistant  # type: ignore[attr-defined]
    ha_core.callback = lambda func: func  # type: ignore[attr-defined]

    class ConfigEntryAuthFailed(Exception):
        """Stub ConfigEntryAuthFailed."""

    ha_exceptions.ConfigEntryAuthFailed = ConfigEntryAuthFailed  # type: ignore[attr-defined]

    def async_create_clientsession(hass: Any) -> Any:
        import aiohttp

        return aiohttp.ClientSession()

    ha_aiohttp.async_create_clientsession = async_create_clientsession  # type: ignore[attr-defined]

    @dataclass
    class DeviceInfo:
        identifiers: set[tuple[str, str]] = field(default_factory=set)
        name: str | None = None
        manufacturer: str | None = None
        model: str | None = None

    ha_device_reg.DeviceInfo = DeviceInfo  # type: ignore[attr-defined]
    ha_device_reg.async_get = lambda hass: None  # type: ignore[attr-defined]
    ha_entity_reg.async_get = lambda hass: None  # type: ignore[attr-defined]
    ha_entity_reg.async_entries_for_device = lambda *args, **kwargs: []  # type: ignore[attr-defined]
    ha_entity_plat.AddEntitiesCallback = Any  # type: ignore[attr-defined]
    ha_event.async_track_time_change = lambda *args, **kwargs: (lambda: None)  # type: ignore[attr-defined]

    class UpdateFailed(Exception):
        """Stub UpdateFailed."""

    class DataUpdateCoordinator(Generic[T]):
        """Stub DataUpdateCoordinator."""

        def __init__(
            self,
            hass: Any,
            logger: Any,
            *,
            config_entry: Any = None,
            name: str = "",
            update_interval: Any = None,
        ) -> None:
            self.hass = hass
            self.logger = logger
            self.config_entry = config_entry
            self.name = name
            self.update_interval = update_interval
            self.data: Any = None
            self.last_update_success = True

    class CoordinatorEntity(Generic[T]):
        """Stub CoordinatorEntity."""

        def __init__(self, coordinator: Any) -> None:
            self.coordinator = coordinator

        @property
        def available(self) -> bool:
            return bool(self.coordinator.last_update_success)

    ha_update_coord.DataUpdateCoordinator = DataUpdateCoordinator  # type: ignore[attr-defined]
    ha_update_coord.CoordinatorEntity = CoordinatorEntity  # type: ignore[attr-defined]
    ha_update_coord.UpdateFailed = UpdateFailed  # type: ignore[attr-defined]

    class SensorDeviceClass(StrEnum):
        ENERGY = "energy"
        MONETARY = "monetary"

    class SensorStateClass(StrEnum):
        MEASUREMENT = "measurement"
        TOTAL = "total"
        TOTAL_INCREASING = "total_increasing"

    class SensorEntity:
        """Stub SensorEntity."""

    ha_sensor.SensorDeviceClass = SensorDeviceClass  # type: ignore[attr-defined]
    ha_sensor.SensorStateClass = SensorStateClass  # type: ignore[attr-defined]
    ha_sensor.SensorEntity = SensorEntity  # type: ignore[attr-defined]

    ha_dt.DEFAULT_TIME_ZONE = timezone.utc  # type: ignore[attr-defined]
    ha_dt.now = lambda: datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)  # type: ignore[attr-defined]


_ensure_aiohttp_stub()
_ensure_homeassistant_stubs()
