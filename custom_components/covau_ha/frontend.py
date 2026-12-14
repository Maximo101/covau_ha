"""Frontend Lovelace card registration for CovaU HA."""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.core import HomeAssistant

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

CARD_FILENAME = "covau-usage-card.js"
CARD_URL_BASE = f"/{DOMAIN}/{CARD_FILENAME}"
CARD_VERSION = "4"
_FRONTEND_REGISTERED_KEY = f"{DOMAIN}_frontend_registered"


def get_card_file_path() -> Path:
    """Return the filesystem path to the bundled Lovelace card module."""
    return Path(__file__).parent / "frontend" / CARD_FILENAME


async def async_register_frontend(hass: HomeAssistant) -> bool:
    """Register the bundled CovaU Usage Breakdown Lovelace card once."""
    if hass.data.get(_FRONTEND_REGISTERED_KEY):
        return True

    card_path = get_card_file_path()
    if not card_path.is_file():
        _LOGGER.warning("Bundled CovaU frontend card not found at %s", card_path)
        return False

    http = getattr(hass, "http", None)
    if http is None:
        _LOGGER.debug("HA HTTP component unavailable; skipping CovaU card registration")
        return False

    try:
        from homeassistant.components.frontend import add_extra_js_url
        from homeassistant.components.http import StaticPathConfig
    except ImportError:
        _LOGGER.debug("HA frontend/http helpers unavailable; skipping card registration")
        return False

    try:
        await http.async_register_static_paths(
            [
                StaticPathConfig(
                    CARD_URL_BASE,
                    str(card_path),
                    cache_headers=False,
                )
            ]
        )
        add_extra_js_url(hass, f"{CARD_URL_BASE}?v={CARD_VERSION}")
    except Exception as err:  # noqa: BLE001 - frontend card must not break setup.
        _LOGGER.warning("Failed to register CovaU Lovelace card: %s", err)
        return False

    hass.data[_FRONTEND_REGISTERED_KEY] = True
    _LOGGER.debug("Registered CovaU Lovelace card at %s", CARD_URL_BASE)
    return True
