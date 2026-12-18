"""Diagnostics support for CovaU HA."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.core import HomeAssistant

from . import CovauConfigEntry
from .api import redact_sensitive

_REFERENCE_DIGITS_RE = re.compile(r"\b\d{5,}\b")


def _redact_coordinator_data(raw_data: dict[str, Any]) -> dict[str, Any]:
    """Redact sensitive fields, service IDs, and addresses from coordinator data."""
    redacted = redact_sensitive(raw_data)
    if not isinstance(redacted, dict):
        return {}

    raw_transactions = redacted.get("transactions")
    if isinstance(raw_transactions, list):
        sanitised_transactions: list[Any] = []
        for tx in raw_transactions:
            if isinstance(tx, dict):
                tx_copy = dict(tx)
                descr = tx_copy.get("descr")
                if isinstance(descr, str):
                    if descr.lower().startswith("invoice"):
                        tx_copy["descr"] = "Invoice - **REDACTED**"
                    else:
                        tx_copy["descr"] = _REFERENCE_DIGITS_RE.sub(
                            "**REDACTED**", descr
                        )
                sanitised_transactions.append(tx_copy)
            else:
                sanitised_transactions.append(tx)
        redacted["transactions"] = sanitised_transactions

    raw_services = redacted.get("services")
    if isinstance(raw_services, dict):
        anonymised_services: dict[str, Any] = {}
        for idx, service in enumerate(raw_services.values(), start=1):
            if isinstance(service, dict):
                service_copy = dict(service)
                account = service_copy.get("account")
                if isinstance(account, dict):
                    account_copy = dict(account)
                    if "id" in account_copy:
                        account_copy["id"] = "**REDACTED**"
                    if "text" in account_copy:
                        account_copy["text"] = "**REDACTED**"
                    service_copy["account"] = account_copy
                anonymised_services[f"service_{idx}"] = service_copy
            else:
                anonymised_services[f"service_{idx}"] = service
        redacted["services"] = anonymised_services

    return redacted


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
            "data": _redact_coordinator_data(raw_data),
        },
    }
