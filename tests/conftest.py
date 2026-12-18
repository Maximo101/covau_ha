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


def _ensure_voluptuous_stub() -> None:
    if "voluptuous" in sys.modules:
        return
    try:
        import voluptuous  # noqa: F401
    except ModuleNotFoundError:
        vol_mod = types.ModuleType("voluptuous")

        class Required:
            """Stub voluptuous.Required."""

            def __init__(self, key: str, default: Any = None) -> None:
                self.schema = key
                self.default = default

            def __hash__(self) -> int:
                return hash(self.schema)

            def __eq__(self, other: object) -> bool:
                return isinstance(other, Required) and self.schema == other.schema

        class Optional(Required):
            """Stub voluptuous.Optional."""

        class Schema:
            """Stub voluptuous.Schema."""

            def __init__(self, schema: dict[Any, Any]) -> None:
                self.schema = schema

            def __call__(self, data: Any) -> Any:
                return data

        vol_mod.Required = Required  # type: ignore[attr-defined]
        vol_mod.Optional = Optional  # type: ignore[attr-defined]
        vol_mod.Schema = Schema  # type: ignore[attr-defined]
        sys.modules["voluptuous"] = vol_mod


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
    ha_selector = _make_mod("homeassistant.helpers.selector")
    ha_update_coord = _make_mod("homeassistant.helpers.update_coordinator")
    ha_components = _make_mod("homeassistant.components")
    ha_button = _make_mod("homeassistant.components.button")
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
    ha_helpers.selector = ha_selector  # type: ignore[attr-defined]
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

    class _AbortFlow(Exception):
        """Stub AbortFlow."""

        def __init__(self, reason: str) -> None:
            super().__init__(reason)
            self.reason = reason

    class ConfigFlow:
        """Stub ConfigFlow."""

        def __init_subclass__(cls, *, domain: str = "", **kwargs: Any) -> None:
            super().__init_subclass__(**kwargs)
            cls.domain = domain

        def __init__(self) -> None:
            self.hass: Any = None
            self._unique_id: str | None = None
            self._existing_unique_ids: set[str] = set()
            self._reauth_entry: ConfigEntry[Any] | None = None
            self._reconfigure_entry: ConfigEntry[Any] | None = None

        async def async_set_unique_id(self, unique_id: str) -> None:
            self._unique_id = unique_id

        def _abort_if_unique_id_configured(self) -> None:
            if self._unique_id in self._existing_unique_ids:
                raise _AbortFlow("already_configured")

        def _abort_if_unique_id_mismatch(self, *, reason: str = "wrong_account") -> None:
            entry = self._reconfigure_entry
            if entry is not None and entry.data.get("account_no") != self._unique_id:
                raise _AbortFlow(reason)

        def _get_reauth_entry(self) -> ConfigEntry[Any]:
            assert self._reauth_entry is not None
            return self._reauth_entry

        def _get_reconfigure_entry(self) -> ConfigEntry[Any]:
            assert self._reconfigure_entry is not None
            return self._reconfigure_entry

        def async_create_entry(
            self, *, title: str, data: dict[str, Any]
        ) -> dict[str, Any]:
            return {"type": "create_entry", "title": title, "data": data}

        def async_show_form(
            self,
            *,
            step_id: str,
            data_schema: Any = None,
            errors: dict[str, str] | None = None,
            description_placeholders: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": errors or {},
                "description_placeholders": description_placeholders or {},
            }

        def async_update_reload_and_abort(
            self,
            entry: ConfigEntry[Any],
            *,
            data_updates: dict[str, Any],
        ) -> dict[str, Any]:
            entry.data.update(data_updates)
            return {"type": "abort", "reason": "updated", "data": dict(entry.data)}

    class OptionsFlow:
        """Stub OptionsFlow."""

        config_entry: ConfigEntry[Any]

        def async_create_entry(
            self, *, title: str, data: dict[str, Any]
        ) -> dict[str, Any]:
            return {"type": "create_entry", "title": title, "data": data}

        def async_show_form(
            self,
            *,
            step_id: str,
            data_schema: Any = None,
            errors: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": errors or {},
            }

    ha_config_entries.ConfigEntry = ConfigEntry  # type: ignore[attr-defined]
    ha_config_entries.ConfigFlow = ConfigFlow  # type: ignore[attr-defined]
    ha_config_entries.ConfigFlowResult = dict  # type: ignore[attr-defined]
    ha_config_entries.OptionsFlow = OptionsFlow  # type: ignore[attr-defined]
    ha_config_entries.AbortFlow = _AbortFlow  # type: ignore[attr-defined]

    class Platform(StrEnum):
        BUTTON = "button"
        SENSOR = "sensor"

    class EntityCategory(StrEnum):
        CONFIG = "config"
        DIAGNOSTIC = "diagnostic"

    class UnitOfEnergy(StrEnum):
        KILO_WATT_HOUR = "kWh"

    ha_const.Platform = Platform  # type: ignore[attr-defined]
    ha_const.EntityCategory = EntityCategory  # type: ignore[attr-defined]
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

    class _SelectorStub:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.args = args
            self.kwargs = kwargs

    class TextSelectorType(StrEnum):
        PASSWORD = "password"

    class NumberSelectorMode(StrEnum):
        BOX = "box"

    class SelectSelectorMode(StrEnum):
        DROPDOWN = "dropdown"

    ha_selector.TextSelector = _SelectorStub  # type: ignore[attr-defined]
    ha_selector.TextSelectorConfig = _SelectorStub  # type: ignore[attr-defined]
    ha_selector.TextSelectorType = TextSelectorType  # type: ignore[attr-defined]
    ha_selector.NumberSelector = _SelectorStub  # type: ignore[attr-defined]
    ha_selector.NumberSelectorConfig = _SelectorStub  # type: ignore[attr-defined]
    ha_selector.NumberSelectorMode = NumberSelectorMode  # type: ignore[attr-defined]
    ha_selector.BooleanSelector = _SelectorStub  # type: ignore[attr-defined]
    ha_selector.SelectSelector = _SelectorStub  # type: ignore[attr-defined]
    ha_selector.SelectSelectorConfig = _SelectorStub  # type: ignore[attr-defined]
    ha_selector.SelectSelectorMode = SelectSelectorMode  # type: ignore[attr-defined]

    class SensorDeviceClass(StrEnum):
        DATE = "date"
        ENERGY = "energy"
        MONETARY = "monetary"

    class SensorStateClass(StrEnum):
        MEASUREMENT = "measurement"
        TOTAL = "total"
        TOTAL_INCREASING = "total_increasing"

    class ButtonEntity:
        """Stub ButtonEntity."""

    ha_button.ButtonEntity = ButtonEntity  # type: ignore[attr-defined]

    class SensorEntity:
        """Stub SensorEntity."""

    ha_sensor.SensorDeviceClass = SensorDeviceClass  # type: ignore[attr-defined]
    ha_sensor.SensorStateClass = SensorStateClass  # type: ignore[attr-defined]
    ha_sensor.SensorEntity = SensorEntity  # type: ignore[attr-defined]

    ha_dt.DEFAULT_TIME_ZONE = timezone.utc  # type: ignore[attr-defined]
    ha_dt.now = lambda: datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)  # type: ignore[attr-defined]


_ensure_aiohttp_stub()
_ensure_voluptuous_stub()
_ensure_homeassistant_stubs()
