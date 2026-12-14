"""Diagnostics support for CovaU HA."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import CovauConfigEntry
from .api import redact_sensitive


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: CovauConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a CovaU HA config entry."""
    coordinator = entry.runtime_data
    raw_data = coordinator.data or {}
    services = raw_data.get("services") or {}

    return {
        "entry": {
            "entry_id": entry.entry_id,
            "version": entry.version,
            "data": redact_sensitive(dict(entry.data)),
            "options": redact_sensitive(dict(entry.options)),
        },
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "last_update": raw_data.get("last_update"),
            "service_count": len(services) if isinstance(services, dict) else 0,
            "data": redact_sensitive(raw_data),
        },
    }
