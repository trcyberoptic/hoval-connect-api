"""The optional HomeVent module is independent of config entries and dashboards."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from tests.test_lifecycle_runtime import (
    _ConfigEntry,
    runtime,  # noqa: F401
)


@dataclass
class _StaticPathConfig:
    url_path: str
    path: str
    cache_headers: bool


@pytest.mark.asyncio
async def test_optional_card_registered_once_when_http_loads(runtime, monkeypatch):  # noqa: F811
    ctx = runtime()
    when_setup = ctx.component.ha_setup.async_when_setup

    # No HTTP server or frontend required to set up entries, including reloads.
    assert await ctx.component.async_setup(ctx.hass, {})
    entry = _ConfigEntry()
    assert await ctx.component.async_setup_entry(ctx.hass, entry)
    assert await ctx.component.async_unload_entry(ctx.hass, entry)
    assert await ctx.component.async_setup_entry(ctx.hass, entry)
    when_setup.assert_called_once_with(ctx.hass, "http", ctx.component._async_register_card)

    # HA invokes the callback only once the optional HTTP component is available.
    http = ModuleType("homeassistant.components.http")
    http.StaticPathConfig = _StaticPathConfig
    monkeypatch.setitem(sys.modules, http.__name__, http)
    ctx.hass.http = SimpleNamespace(async_register_static_paths=AsyncMock())
    await when_setup.call_args.args[2](ctx.hass, "http")
    card = Path(ctx.component.__file__).parent / "frontend" / "hoval-homevent-card.js"
    assert card.is_file()
    ctx.hass.http.async_register_static_paths.assert_awaited_once_with(
        [_StaticPathConfig("/hoval_connect/hoval-homevent-card.js", str(card), False)]
    )
