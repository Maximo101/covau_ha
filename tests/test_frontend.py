"""Unit tests for CovaU HA bundled frontend card registration."""

from __future__ import annotations

import asyncio
import sys
import types
from typing import Any
from unittest.mock import AsyncMock

from homeassistant.core import HomeAssistant

from custom_components.covau_ha.frontend import (
    CARD_URL_BASE,
    CARD_VERSION,
    async_register_frontend,
    get_card_file_path,
)


def test_bundled_card_file_exists() -> None:
    path = get_card_file_path()
    assert path.is_file()
    content = path.read_text(encoding="utf-8")
    assert "covau-usage-card" in content
    assert "covau-usage-card-editor" in content


def test_register_frontend_is_idempotent(monkeypatch: Any) -> None:
    registered_urls: list[str] = []

    http_mod = types.ModuleType("homeassistant.components.http")
    frontend_mod = types.ModuleType("homeassistant.components.frontend")

    class _StaticPathConfig:
        def __init__(self, url_path: str, path: str, cache_headers: bool) -> None:
            self.url_path = url_path
            self.path = path
            self.cache_headers = cache_headers

    http_mod.StaticPathConfig = _StaticPathConfig  # type: ignore[attr-defined]
    frontend_mod.add_extra_js_url = lambda hass, url: registered_urls.append(url)  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "homeassistant.components.http", http_mod)
    monkeypatch.setitem(sys.modules, "homeassistant.components.frontend", frontend_mod)

    hass = HomeAssistant()
    hass.data = {}  # type: ignore[attr-defined]
    hass.http = types.SimpleNamespace(  # type: ignore[attr-defined]
        async_register_static_paths=AsyncMock()
    )

    first = asyncio.run(async_register_frontend(hass))
    second = asyncio.run(async_register_frontend(hass))

    assert first is True
    assert second is True
    assert hass.http.async_register_static_paths.await_count == 1  # type: ignore[attr-defined]
    assert registered_urls == [f"{CARD_URL_BASE}?v={CARD_VERSION}"]


def test_register_frontend_skips_gracefully_without_http() -> None:
    hass = HomeAssistant()
    hass.data = {}  # type: ignore[attr-defined]

    assert asyncio.run(async_register_frontend(hass)) is False
