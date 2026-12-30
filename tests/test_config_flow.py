"""Tests for config-flow schema logic (no Home Assistant required)."""

from __future__ import annotations

import contextlib
import sys
from unittest.mock import MagicMock

# test_api.py/test_coordinator.py stub voluptuous with a MagicMock via
# sys.modules. This file needs the REAL voluptuous (it is installed as a test
# dep), so purge a stale mock before importing — order-independent either way.
if isinstance(sys.modules.get("voluptuous"), MagicMock):
    del sys.modules["voluptuous"]
import voluptuous as vol  # noqa: E402

# Mock homeassistant modules so we can import without HA installed
ha_mock = MagicMock()
sys.modules.setdefault("homeassistant", ha_mock)
sys.modules.setdefault("homeassistant.config_entries", ha_mock)
sys.modules.setdefault("homeassistant.const", ha_mock)
sys.modules.setdefault("homeassistant.data_entry_flow", ha_mock)
sys.modules.setdefault("homeassistant.helpers.selector", ha_mock)
sys.modules.setdefault("homeassistant.core", ha_mock)
sys.modules.setdefault("homeassistant.exceptions", ha_mock)
sys.modules.setdefault("homeassistant.helpers", ha_mock)
sys.modules.setdefault("homeassistant.helpers.update_coordinator", ha_mock)
sys.modules.setdefault("homeassistant.helpers.aiohttp_client", ha_mock)
sys.modules.setdefault("homeassistant.helpers.device_registry", ha_mock)
sys.modules.setdefault("homeassistant.helpers.dispatcher", ha_mock)
sys.modules.setdefault("homeassistant.util", ha_mock)
sys.modules.setdefault("homeassistant.util.dt", ha_mock)

from custom_components.hoval_connect.api import HovalApiError  # noqa: E402
from custom_components.hoval_connect.config_flow import _api_error_key  # noqa: E402


class TestApiErrorKey:
    """403 is an authorisation answer, not a connection failure.

    Issue #11: the login worked, `/api/my-plants` answered 403, and the dialog
    said "unable to connect, please try again later" — which sent the reporter
    looking at their network while the cause sat in their Hoval account. A 403
    never fixes itself on retry, so it must not share a message with one that
    might.
    """

    def test_403_gets_its_own_error(self):
        assert _api_error_key(HovalApiError("nope", status=403)) == "no_plant_access"

    def test_gateway_block_wins_over_the_account_message(self):
        """Both arrive as 403. Only one of them is about the user's account, and
        telling a gateway-blocked user to check their plant assignment is what
        v1.0.7 did to the issue #11 reporters."""
        err = HovalApiError("nope", status=403, gateway_blocked=True)
        assert _api_error_key(err) == "gateway_blocked"

    def test_gateway_block_on_a_non_403_still_wins(self):
        """The gateway is free to answer with any status; the body is the tell."""
        err = HovalApiError("nope", status=406, gateway_blocked=True)
        assert _api_error_key(err) == "gateway_blocked"

    def test_other_statuses_stay_cannot_connect(self):
        for status in (400, 404, 429, 500, 502, 599):
            err = HovalApiError("nope", status=status)
            assert _api_error_key(err) == "cannot_connect", status

    def test_missing_status_stays_cannot_connect(self):
        """Transport failures carry no status and really are connection problems."""
        assert _api_error_key(HovalApiError("boom")) == "cannot_connect"


# ---------------------------------------------------------------------------
# Flow behaviour (menu, local setup, reconfigure, options)
#
# The module-level stubs above are MagicMocks, so subclassing ConfigFlow there
# yields a MagicMock, not a class. The flow tests therefore load the component
# under a private package name with small functional Home Assistant stand-ins.
# ---------------------------------------------------------------------------
import asyncio  # noqa: E402
import importlib.util  # noqa: E402
from pathlib import Path  # noqa: E402
from types import ModuleType, SimpleNamespace  # noqa: E402

import pytest  # noqa: E402


class _Abort(Exception):
    def __init__(self, reason):
        self.reason = reason


class _FakeConfigFlow:
    def __init_subclass__(cls, domain=None, **kwargs):
        super().__init_subclass__(**kwargs)

    def __init__(self):
        self.hass = SimpleNamespace()
        self.unique_id = None
        self.entries = []
        self.reconfigure_entry = None

    def async_show_form(self, *, step_id, data_schema=None, errors=None, **kw):
        return {"type": "form", "step_id": step_id, "data_schema": data_schema, "errors": errors}

    def async_show_menu(self, *, step_id, menu_options, **kw):
        return {"type": "menu", "step_id": step_id, "menu_options": menu_options}

    def async_create_entry(self, *, title, data, options=None, **kw):
        return {
            "type": "create_entry",
            "title": title,
            "data": data,
            "options": options,
            "unique_id": self.unique_id,
        }

    async def async_set_unique_id(self, unique_id):
        self.unique_id = unique_id

    def _abort_if_unique_id_configured(self):
        if any(e.unique_id == self.unique_id for e in self.entries):
            raise _Abort("already_configured")

    def _async_current_entries(self):
        return self.entries

    def async_abort(self, *, reason, **kw):
        return {"type": "abort", "reason": reason}

    def _get_reconfigure_entry(self):
        return self.reconfigure_entry

    def async_update_reload_and_abort(self, entry, **kw):
        return {"type": "abort", "reason": "reconfigure_successful", "entry": entry, **kw}


class _FakeOptionsFlow:
    def async_show_menu(self, *, step_id, menu_options, **kw):
        return {"type": "menu", "step_id": step_id, "menu_options": menu_options}

    def async_show_form(self, *, step_id, data_schema=None, errors=None, **kw):
        return {"type": "form", "step_id": step_id, "data_schema": data_schema, "errors": errors}

    def async_create_entry(self, *, title, data):
        return {"type": "create_entry", "title": title, "data": data}


class _Section:
    """Match Home Assistant's nested section validation and expose UI metadata."""

    def __init__(self, schema, options):
        self.schema = schema
        self.options = options

    def __call__(self, value):
        return self.schema(value)


class _Select:
    def __init__(self, config):
        self.config = config

    def __call__(self, value):
        return vol.In(self.config["options"])(value)


@pytest.fixture
def flow_mod(monkeypatch):
    component = Path(__file__).resolve().parents[1] / "custom_components" / "hoval_connect"
    # Other test modules stub these with a MagicMock at collection time.
    for name in ("voluptuous", "aiohttp"):
        if isinstance(sys.modules.get(name), MagicMock):
            monkeypatch.delitem(sys.modules, name)
    fake_ce = ModuleType("homeassistant.config_entries")
    fake_ce.ConfigFlow = _FakeConfigFlow
    fake_ce.ConfigFlowResult = dict
    fake_ce.OptionsFlowWithReload = _FakeOptionsFlow
    fake_session = ModuleType("homeassistant.helpers.aiohttp_client")
    fake_session.async_get_clientsession = lambda hass: object()
    fake_dr = ModuleType("homeassistant.helpers.device_registry")
    fake_dr.DeviceInfo = dict
    fake_def = ModuleType("homeassistant.data_entry_flow")
    fake_def.section = _Section
    fake_selector = ModuleType("homeassistant.helpers.selector")
    fake_selector.SelectSelectorConfig = dict
    fake_selector.SelectSelector = _Select
    for name, mod in (
        ("homeassistant", ModuleType("homeassistant")),
        ("homeassistant.config_entries", fake_ce),
        ("homeassistant.data_entry_flow", fake_def),
        ("homeassistant.helpers.selector", fake_selector),
        ("homeassistant.helpers", ModuleType("homeassistant.helpers")),
        ("homeassistant.helpers.aiohttp_client", fake_session),
        ("homeassistant.helpers.device_registry", fake_dr),
    ):
        monkeypatch.setitem(sys.modules, name, mod)
    pkg_name = "_flow_component"
    pkg = ModuleType(pkg_name)
    pkg.__path__ = [str(component)]
    monkeypatch.setitem(sys.modules, pkg_name, pkg)
    loaded = {}
    for module_name in ("const", "options", "api", "compat", "modbus", "modbus_hv", "config_flow"):
        name = f"{pkg_name}.{module_name}"
        spec = importlib.util.spec_from_file_location(name, component / f"{module_name}.py")
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        loaded[module_name] = module
    mod = loaded["config_flow"]

    state = SimpleNamespace(discover=[520], closed=0, created=[])

    class FakeClient:
        def __init__(self, host, port=502, unit_id=1, **kw):
            state.created.append((host, port, unit_id))

        async def close(self):
            state.closed += 1

    class FakePoller:
        def __init__(self, client, **kw):
            pass

        async def discover(self):
            result = state.discover
            if isinstance(result, BaseException):
                raise result
            return result

    monkeypatch.setattr(mod, "HovalModbusClient", FakeClient)
    monkeypatch.setattr(mod, "HovalModbusPoller", FakePoller)
    mod.state = state
    mod.modbus_error = loaded["modbus"].HovalModbusError
    return mod


def _run(coro):
    return asyncio.run(coro)


def _flow(mod):
    return mod.HovalConnectConfigFlow()


def test_user_step_offers_cloud_hybrid_and_local_menu(flow_mod):
    result = _run(_flow(flow_mod).async_step_user())
    assert result["type"] == "menu"
    assert result["menu_options"] == ["cloud", "hybrid", "local"]


def test_cloud_step_keeps_existing_behaviour(flow_mod, monkeypatch):
    class Api:
        def __init__(self, session, email, password):
            pass

        async def get_plants(self):
            return {}

    monkeypatch.setattr(flow_mod, "HovalConnectApi", Api)
    flow = _flow(flow_mod)
    form = _run(flow.async_step_cloud())
    assert form["type"] == "form" and form["step_id"] == "cloud"
    result = _run(flow.async_step_cloud({"email": "A@B.c", "password": "pw"}))
    assert result["type"] == "create_entry"
    assert result["unique_id"] == "a@b.c"
    assert result["data"] == {"email": "A@B.c", "password": "pw"}


def _submit_gateway(step, host, **advanced):
    """Submit the real form, including any defaults in the collapsed section."""
    form = _run(step())
    values = form["data_schema"]({"host": host, "advanced": advanced})
    return _run(step(values))


def test_local_step_creates_entry_when_units_found(flow_mod):
    flow = _flow(flow_mod)
    form = _run(flow.async_step_local())
    assert form["step_id"] == "local"
    assert list(form["data_schema"].schema) == ["host", "advanced"]
    assert form["data_schema"].schema["advanced"].options == {"collapsed": True}
    result = _run(flow.async_step_local(form["data_schema"]({"host": "gw.local"})))
    assert result["options"] == {"modbus_scan_interval": 30}
    assert result["type"] == "create_entry"
    assert result["data"] == {"mode": "local", "host": "gw.local", "port": 502, "unit_id": 1}
    assert result["unique_id"] == "modbus:gw.local:502:1"
    assert result["title"] == "Hoval gw.local"
    assert flow_mod.state.closed == 1


def test_local_step_no_units(flow_mod):
    flow_mod.state.discover = []
    result = _submit_gateway(_flow(flow_mod).async_step_local, "gw", port=502, unit_id=1)
    assert result["type"] == "form"
    assert result["errors"] == {"base": "modbus_no_units"}
    assert flow_mod.state.closed == 1


@pytest.mark.parametrize("kind", ["modbus", "os", "timeout"])
def test_local_step_cannot_connect(flow_mod, kind):
    flow_mod.state.discover = {
        "modbus": flow_mod.modbus_error("boom"),
        "os": OSError("down"),
        "timeout": TimeoutError(),
    }[kind]
    result = _submit_gateway(_flow(flow_mod).async_step_local, "gw", port=502, unit_id=1)
    assert result["errors"] == {"base": "modbus_cannot_connect"}
    assert flow_mod.state.closed == 1


def test_local_step_no_answer_when_connected_but_timing_out(flow_mod):
    flow_mod.state.discover = flow_mod.modbus_error("timed out", no_answer=True)
    result = _submit_gateway(_flow(flow_mod).async_step_local, "gw", port=502, unit_id=1)
    assert result["errors"] == {"base": "modbus_no_answer"}
    assert flow_mod.state.closed == 1


def test_local_step_duplicate_aborts(flow_mod):
    first = _flow(flow_mod)
    created = _submit_gateway(first.async_step_local, "GW.local", port=502, unit_id=1)
    second = _flow(flow_mod)
    second.entries = [SimpleNamespace(unique_id=created["unique_id"])]
    with pytest.raises(_Abort) as exc:
        _submit_gateway(second.async_step_local, "gw.LOCAL", port=502, unit_id=1)
    assert exc.value.reason == "already_configured"


def test_reconfigure_local_updates_host(flow_mod):
    flow = _flow(flow_mod)
    flow.reconfigure_entry = SimpleNamespace(
        entry_id="e1",
        unique_id="modbus:old:502:1",
        data={"mode": "local", "host": "old", "port": 502, "unit_id": 1},
    )
    flow.entries = [flow.reconfigure_entry]
    form = _run(flow.async_step_reconfigure())
    assert form["type"] == "form" and form["step_id"] == "reconfigure"
    result = _submit_gateway(flow.async_step_reconfigure, "new", port=503, unit_id=2)
    assert result["reason"] == "reconfigure_successful"
    assert result["unique_id"] == "modbus:new:503:2"
    assert result["data_updates"] == {"host": "new", "port": 503, "unit_id": 2}


def test_reconfigure_rejects_address_of_another_entry(flow_mod):
    flow = _flow(flow_mod)
    mine = SimpleNamespace(
        entry_id="e1",
        unique_id="modbus:old:502:1",
        data={"mode": "local", "host": "old", "port": 502, "unit_id": 1},
    )
    other = SimpleNamespace(entry_id="e2", unique_id="modbus:new:502:1", data={})
    flow.reconfigure_entry = mine
    flow.entries = [mine, other]
    result = _submit_gateway(flow.async_step_reconfigure, "new", port=502, unit_id=1)
    assert result["type"] == "abort" and result["reason"] == "already_configured"


def test_reconfigure_cloud_aborts(flow_mod):
    flow = _flow(flow_mod)
    flow.reconfigure_entry = SimpleNamespace(unique_id="a@b.c", data={"email": "a@b.c"})
    result = _run(flow.async_step_reconfigure())
    assert result == {"type": "abort", "reason": "reconfigure_not_supported"}


def _options_flow(mod, data, options=None, plants=None, others=()):
    flow = mod.HovalConnectOptionsFlow()
    entry = SimpleNamespace(entry_id="me", data=data, options=options or {})
    flow.hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_entries=lambda domain: [entry, *others])
    )
    if plants is not None:
        entry.runtime_data = SimpleNamespace(
            coordinator=SimpleNamespace(
                data=SimpleNamespace(
                    plants={pid: SimpleNamespace(name=name) for pid, name in plants.items()}
                )
            )
        )
    flow.config_entry = entry
    return flow


_CLOUD = {"email": "a@b.c", "password": "x"}


def _schema_keys(form):
    return {str(k) for k in form["data_schema"].schema}


@pytest.mark.parametrize(
    ("stored", "actions"),
    [
        ({}, ["general", "add_gateway"]),
        ({"modbus_host": "gw"}, ["general", "gateway", "disable_modbus"]),
    ],
)
def test_options_menu_matches_current_mode(flow_mod, stored, actions):
    flow = _options_flow(flow_mod, _CLOUD, options=stored)
    menu = _run(flow.async_step_init())
    assert menu == {"type": "menu", "step_id": "init", "menu_options": actions}
    for action in actions:
        assert _run(getattr(flow, f"async_step_{action}")())["type"] == "form"


def test_cloud_options_do_not_show_gateway_fields_or_probe_it(flow_mod):
    flow = _options_flow(flow_mod, _CLOUD)
    form = _run(flow.async_step_general())
    assert _schema_keys(form) == {"turn_on_mode", "override_duration", "advanced"}
    assert form["data_schema"].schema["advanced"].options == {"collapsed": True}
    result = _run(flow.async_step_general(form["data_schema"]({})))
    assert result["data"] == {
        "turn_on_mode": "resume",
        "override_duration": "endOfPhase",
        "scan_interval": 900,
    }
    assert flow_mod.state.created == []


def test_cloud_options_validate_modbus(flow_mod):
    flow = _options_flow(flow_mod, _CLOUD, options={"scan_interval": 1800})
    form = _run(flow.async_step_add_gateway())
    assert list(form["data_schema"].schema) == ["host", "advanced"]
    assert form["data_schema"].schema["advanced"].options == {"collapsed": True}
    user_input = form["data_schema"](
        {
            "host": " gw.local ",
            "advanced": {"port": "1502", "unit_id": "0", "modbus_scan_interval": "120"},
        }
    )
    flow_mod.state.discover = []
    result = _run(flow.async_step_gateway(user_input))
    assert result["type"] == "form" and result["errors"] == {"base": "modbus_no_units"}
    assert result["data_schema"]({}) == {**user_input, "host": "gw.local"}
    flow_mod.state.discover = [520]
    result = _run(flow.async_step_gateway(result["data_schema"]({})))
    assert result["type"] == "create_entry"
    assert result["data"] == {
        "scan_interval": 1800,
        "modbus_host": "gw.local",
        "modbus_port": 1502,
        "modbus_unit_id": 0,
        "modbus_scan_interval": 120,
    }
    assert flow_mod.state.closed == 2


def test_empty_gateway_address_shows_field_error_without_disabling_modbus(flow_mod):
    flow = _options_flow(flow_mod, _CLOUD, options=dict(_STORED_GATEWAY))
    result = _submit_gateway(flow.async_step_gateway, "  ")
    assert result["errors"] == {"host": "missing_host"}
    assert flow.config_entry.options == _STORED_GATEWAY
    assert flow_mod.state.created == []


def test_disable_modbus_requires_confirmation_and_keeps_general_settings(flow_mod):
    stored = {**_STORED_GATEWAY, "modbus_plant_id": "P2", "unrelated": 1}
    flow = _options_flow(flow_mod, _CLOUD, options=stored)
    confirm = _run(flow.async_step_disable_modbus())
    assert confirm["type"] == "form" and confirm["step_id"] == "disable_modbus"
    assert stored["modbus_host"] == "gw.local"
    result = _run(flow.async_step_disable_modbus(confirm["data_schema"]({})))
    assert result["data"] == {k: v for k, v in stored.items() if not k.startswith("modbus_")}
    assert flow_mod.state.created == []


def test_cloud_options_plant_selector_only_with_several_plants(flow_mod):
    for plants in (None, {"p1": "Home"}):
        flow = _options_flow(flow_mod, _CLOUD, plants=plants)
        assert "modbus_plant_id" not in _schema_keys(_run(flow.async_step_gateway()))
        assert "modbus_plant_id" not in _submit_gateway(flow.async_step_gateway, "gw")["data"]
    flow = _options_flow(flow_mod, _CLOUD, plants={"p1": "Home", "p2": "Cabin"})
    form = _run(flow.async_step_gateway())
    assert list(form["data_schema"].schema) == ["host", "modbus_plant_id", "advanced"]
    user_input = form["data_schema"]({"host": "gw", "modbus_plant_id": "p2"})
    assert _run(flow.async_step_gateway(user_input))["data"]["modbus_plant_id"] == "p2"


def test_local_options_offer_turn_on_mode_and_modbus_interval_only(flow_mod):
    local = {"mode": "local", "host": "gw", "port": 502, "unit_id": 1}
    flow = _options_flow(flow_mod, local)
    form = _run(flow.async_step_init())
    assert form["step_id"] == "general"
    assert _schema_keys(form) == {"turn_on_mode", "advanced"}
    user_input = form["data_schema"](
        {"turn_on_mode": "week1", "advanced": {"modbus_scan_interval": "60"}}
    )
    result = _run(flow.async_step_general(user_input))
    assert result["data"] == {"turn_on_mode": "week1", "modbus_scan_interval": 60}
    assert flow_mod.state.created == []


@pytest.mark.parametrize("plants", [None, {"P1": "Home"}])
def test_cloud_options_keep_stored_plant_binding_when_selector_hidden(flow_mod, plants):
    stored = {**_STORED_GATEWAY, "modbus_plant_id": "P2"}
    flow = _options_flow(flow_mod, _CLOUD, options=stored, plants=plants)
    result = _submit_gateway(flow.async_step_gateway, "new.local")
    assert result["data"] == {**stored, "modbus_host": "new.local"}


@pytest.mark.parametrize(
    ("duration", "slug"),
    [("FOUR", "four_hours"), ("MIDNIGHT", "midnight"), ("endOfPhase", "end_of_phase")],
)
@pytest.mark.parametrize("interval", [900, "1800", 3600])
def test_translated_choices_round_trip_saved_values(flow_mod, duration, slug, interval):
    stored = {
        **_STORED_GATEWAY,
        "turn_on_mode": "week2",
        "override_duration": duration,
        "scan_interval": interval,
    }
    flow = _options_flow(flow_mod, _CLOUD, options=stored)
    form = _run(flow.async_step_general())
    defaults = form["data_schema"]({})
    assert defaults == {
        "turn_on_mode": "week2",
        "override_duration": slug,
        "advanced": {"scan_interval": str(interval)},
    }
    result = _run(flow.async_step_general(defaults))
    assert result["data"] == {**stored, "scan_interval": int(interval)}
    assert isinstance(result["data"]["scan_interval"], int)
    assert flow_mod.state.created == []


def test_invalid_intervals_and_addresses_are_rejected_by_forms(flow_mod):
    flow = _options_flow(flow_mod, _CLOUD)
    general = _run(flow.async_step_general())
    with pytest.raises(vol.Invalid):
        general["data_schema"]({"advanced": {"scan_interval": "45"}})
    gateway = _run(flow.async_step_gateway())
    for invalid in (
        {"port": 0},
        {"port": 65536},
        {"unit_id": -1},
        {"unit_id": 256},
        {"modbus_scan_interval": "45"},
    ):
        with pytest.raises(vol.Invalid):
            gateway["data_schema"]({"host": "gw", "advanced": invalid})


def test_options_flow_error_keys_are_translated_in_options_error():
    """HA resolves option-flow errors from options.error, not config.error."""
    import json
    import re

    src = Path("custom_components/hoval_connect/config_flow.py").read_text(encoding="utf-8")
    flow_src = src[src.index("class HovalConnectOptionsFlow") :]
    keys = set(re.findall(r'errors\["base"\] = "([a-z_]+)"', flow_src))
    keys |= {
        "modbus_cannot_connect",
        "modbus_no_answer",
        "modbus_no_units",
    }  # returned via _modbus_error_key
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        data = json.loads(Path("custom_components/hoval_connect", name).read_text(encoding="utf-8"))
        missing = keys - set(data["options"].get("error", {}))
        assert not missing, (name, missing)


HYBRID_OPTIONS = {
    "turn_on_mode": "resume",
    "override_duration": "endOfPhase",
    "scan_interval": 900,
    "modbus_host": "gw.local",
    "modbus_port": 502,
    "modbus_unit_id": 1,
    "modbus_scan_interval": 60,
}
_STORED_GATEWAY = {
    "turn_on_mode": "resume",
    "override_duration": "endOfPhase",
    "scan_interval": 900,
    "modbus_host": "gw.local",
    "modbus_port": 502,
    "modbus_unit_id": 1,
    "modbus_scan_interval": 30,
}


def test_cloud_options_unchanged_gateway_is_not_probed(flow_mod):
    """I5: saving unrelated options must not open a second connection to the gateway;
    with the gateway briefly offline (or allowing one client) saving would fail."""
    flow = _options_flow(flow_mod, _CLOUD, options=dict(_STORED_GATEWAY))
    flow_mod.state.discover = flow_mod.modbus_error("gateway offline")
    result = _submit_gateway(flow.async_step_gateway, " gw.local ", modbus_scan_interval="60")
    assert result["type"] == "create_entry"
    assert result["data"]["modbus_scan_interval"] == 60
    assert result["data"]["modbus_host"] == "gw.local"
    assert flow_mod.state.created == []


@pytest.mark.parametrize(
    ("change", "probed"),
    [
        ({"host": "gw2.local"}, ("gw2.local", 502, 1)),
        ({"port": 1502}, ("gw.local", 1502, 1)),
        ({"unit_id": 0}, ("gw.local", 502, 0)),
    ],
)
def test_cloud_options_changed_gateway_is_probed(flow_mod, change, probed):
    flow = _options_flow(flow_mod, _CLOUD, options=dict(_STORED_GATEWAY))
    flow_mod.state.discover = []
    result = _submit_gateway(flow.async_step_gateway, **{"host": "gw.local", **change})
    assert result["errors"] == {"base": "modbus_no_units"}
    assert flow_mod.state.created == [probed]


# --- Hybrid setup: cloud login, then the Modbus gateway --------------------------

_HYBRID_LOGIN = {"email": "A@B.c", "password": "pw"}
_HYBRID_GATEWAY = {
    "host": " gw.local ",
    "advanced": {"port": 502, "unit_id": 1, "modbus_scan_interval": "60"},
}
_TWO_PLANTS = [
    {"plantExternalId": "P1", "description": "House"},
    {"plantExternalId": "P2", "description": "Cabin"},
]


def _hybrid_api(monkeypatch, flow_mod, plants=None, error=None):
    class Api:
        pending_step = "somewhere"

        def __init__(self, session, email, password):
            pass

        async def get_plants(self):
            if error is not None:
                raise error
            return plants if plants is not None else [{"plantExternalId": "P1"}]

    monkeypatch.setattr(flow_mod, "HovalConnectApi", Api)


def _hybrid_to_gateway(flow_mod, flow=None):
    flow = flow or _flow(flow_mod)
    assert _run(flow.async_step_hybrid())["step_id"] == "hybrid"
    return flow, _run(flow.async_step_hybrid(_HYBRID_LOGIN))


def test_hybrid_creates_a_cloud_entry_with_modbus_options(flow_mod, monkeypatch):
    _hybrid_api(monkeypatch, flow_mod)
    flow, form = _hybrid_to_gateway(flow_mod)
    assert form["type"] == "form" and form["step_id"] == "hybrid_gateway"
    assert "modbus_plant_id" not in _schema_keys(form)

    result = _run(flow.async_step_hybrid_gateway(_HYBRID_GATEWAY))

    assert result["type"] == "create_entry"
    assert result["title"] == "A@B.c"
    assert result["unique_id"] == "a@b.c"
    # Exactly what a cloud entry gets, no extra keys and no new mode.
    assert result["data"] == {"email": "A@B.c", "password": "pw"}
    assert result["options"] == HYBRID_OPTIONS
    assert flow_mod.state.created == [("gw.local", 502, 1)]
    assert flow_mod.state.closed == 1


def test_hybrid_options_are_keys_the_options_flow_writes(flow_mod, monkeypatch):
    _hybrid_api(monkeypatch, flow_mod)
    flow, _ = _hybrid_to_gateway(flow_mod)
    options = _run(flow.async_step_hybrid_gateway(_HYBRID_GATEWAY))["options"]
    editor = _options_flow(flow_mod, _CLOUD, options=options)
    form = _run(editor.async_step_gateway())
    saved = _run(editor.async_step_gateway(form["data_schema"]({})))
    assert saved["data"] == options


@pytest.mark.parametrize(
    ("error", "key"),
    [
        ("auth", "invalid_auth"),
        ("api", "cannot_connect"),
        ("blocked", "gateway_blocked"),
        ("403", "no_plant_access"),
        ("timeout", "cannot_connect"),
    ],
)
def test_hybrid_login_errors_match_the_cloud_step(flow_mod, monkeypatch, error, key):
    errors = flow_mod
    api_error = errors.HovalApiError
    err = {
        "auth": errors.HovalAuthError("bad"),
        "api": api_error("down"),
        "blocked": api_error("blocked", gateway_blocked=True),
        "403": api_error("forbidden", status=403),
        "timeout": TimeoutError(),
    }[error]
    _hybrid_api(monkeypatch, flow_mod, error=err)
    hybrid = _run(_flow(flow_mod).async_step_hybrid(_HYBRID_LOGIN))
    cloud = _run(_flow(flow_mod).async_step_cloud(_HYBRID_LOGIN))
    assert hybrid["step_id"] == "hybrid"
    assert hybrid["errors"] == cloud["errors"] == {"base": key}


class _HangingSession:
    """Answers the login (or not) and never answers the plant list."""

    def __init__(self, login_answers):
        self.login_answers = login_answers

    def post(self, url, **kw):
        return self._response(self.login_answers)

    def request(self, method, url, **kw):
        return self._response(False)

    @contextlib.asynccontextmanager
    async def _response(self, answers):
        if not answers:
            await asyncio.sleep(60)

        async def body():
            return {"id_token": "t"}

        yield SimpleNamespace(status=200, json=body)


@pytest.mark.parametrize("reauth", [False, True])
@pytest.mark.parametrize(
    ("login_answers", "host"),
    [(False, "akwc5scsc.accounts.ondemand.com"), (True, "azure-iot-prod.hoval.com")],
)
def test_validation_timeout_names_the_pending_step(
    flow_mod, monkeypatch, caplog, login_answers, host, reauth
):
    """Issue #35: "timed out after 30 s" did not say which server was silent."""
    monkeypatch.setattr(flow_mod, "_VALIDATION_TIMEOUT_S", 0.05)
    monkeypatch.setattr(
        flow_mod, "async_get_clientsession", lambda hass: _HangingSession(login_answers)
    )
    flow = _flow(flow_mod)
    flow._get_reauth_entry = lambda: SimpleNamespace(unique_id="a@b.c")
    step = flow.async_step_reauth_confirm if reauth else flow.async_step_cloud

    result = _run(step({"email": "A@B.c", "password": "pw"}))

    assert result["errors"] == {"base": "cannot_connect"}
    (record,) = [r for r in caplog.records if "timed out" in r.getMessage()]
    assert host in record.getMessage()


def test_validation_outlasts_a_single_request(flow_mod):
    """Hoval's server was seen to answer HTTP 500 after 30.0 to 30.2 s. With
    equal limits the dialog gave up first and that answer never got logged."""
    const = sys.modules["_flow_component.const"]
    assert flow_mod._VALIDATION_TIMEOUT_S >= const.REQUEST_TIMEOUT + 10


def test_validation_fits_every_login_attempt(flow_mod):
    """Issue #35: a repeated login got through where the first one hung."""
    const = sys.modules["_flow_component.const"]
    api = sys.modules["_flow_component.api"]
    pauses = sum(api._RETRY_BASE_DELAY * 2**n for n in range(api._MAX_RETRIES - 1))
    # aiohttp rounds timeouts above 5 s up to the next full second
    attempts = api._MAX_RETRIES * (const.LOGIN_TIMEOUT + 1)
    assert attempts + pauses < flow_mod._VALIDATION_TIMEOUT_S


@pytest.mark.parametrize("name", ["strings.json", "translations/en.json", "translations/de.json"])
def test_modbus_scope_is_stated_before_and_after_the_probe(name):
    """Issue #34: a boiler-only owner was sent to check unit id and wiring."""
    data = _translation(name)
    assert "HomeVent" in data["config"]["step"]["user"]["description"]
    for scope in (data["config"]["error"], data["options"]["error"]):
        assert "Cloud" in scope["modbus_no_units"] or "cloud" in scope["modbus_no_units"]


def test_hybrid_duplicate_account_aborts(flow_mod, monkeypatch):
    _hybrid_api(monkeypatch, flow_mod)
    flow = _flow(flow_mod)
    flow.entries = [SimpleNamespace(unique_id="a@b.c")]
    with pytest.raises(_Abort) as exc:
        _run(flow.async_step_hybrid(_HYBRID_LOGIN))
    assert exc.value.reason == "already_configured"


def test_hybrid_gateway_without_units(flow_mod, monkeypatch):
    _hybrid_api(monkeypatch, flow_mod)
    flow_mod.state.discover = []
    flow, _ = _hybrid_to_gateway(flow_mod)
    result = _run(flow.async_step_hybrid_gateway(_HYBRID_GATEWAY))
    assert result["type"] == "form" and result["step_id"] == "hybrid_gateway"
    assert result["errors"] == {"base": "modbus_no_units"}
    assert flow_mod.state.closed == 1


@pytest.mark.parametrize(
    ("kind", "key"),
    [
        ("no_answer", "modbus_no_answer"),
        ("refused", "modbus_cannot_connect"),
        ("os", "modbus_cannot_connect"),
        ("timeout", "modbus_cannot_connect"),
    ],
)
def test_hybrid_gateway_error_split(flow_mod, monkeypatch, kind, key):
    _hybrid_api(monkeypatch, flow_mod)
    flow_mod.state.discover = {
        "no_answer": flow_mod.modbus_error("timed out", no_answer=True),
        "refused": flow_mod.modbus_error("refused"),
        "os": OSError("unreachable"),
        "timeout": TimeoutError(),
    }[kind]
    flow, _ = _hybrid_to_gateway(flow_mod)
    result = _run(flow.async_step_hybrid_gateway(_HYBRID_GATEWAY))
    assert result["errors"] == {"base": key}


def test_hybrid_gateway_error_keeps_the_entered_values(flow_mod, monkeypatch):
    _hybrid_api(monkeypatch, flow_mod)
    flow_mod.state.discover = []
    flow, _ = _hybrid_to_gateway(flow_mod)
    result = _submit_gateway(flow.async_step_hybrid_gateway, "gw.local", port=1502)
    assert result["data_schema"]({"host": "x"})["advanced"]["port"] == 1502


def test_hybrid_two_plants_show_and_store_the_selector(flow_mod, monkeypatch):
    _hybrid_api(monkeypatch, flow_mod, plants=_TWO_PLANTS)
    flow, form = _hybrid_to_gateway(flow_mod)
    assert "modbus_plant_id" in _schema_keys(form)
    result = _run(flow.async_step_hybrid_gateway({**_HYBRID_GATEWAY, "modbus_plant_id": "P2"}))
    assert result["options"] == {**HYBRID_OPTIONS, "modbus_plant_id": "P2"}


def test_hybrid_one_plant_stores_no_plant(flow_mod, monkeypatch):
    _hybrid_api(monkeypatch, flow_mod, plants=[{"plantExternalId": "P1"}])
    flow, _ = _hybrid_to_gateway(flow_mod)
    result = _run(flow.async_step_hybrid_gateway({**_HYBRID_GATEWAY, "modbus_plant_id": "P1"}))
    assert "modbus_plant_id" not in result["options"]


def test_hybrid_gateway_ignores_unknown_plant(flow_mod, monkeypatch):
    _hybrid_api(monkeypatch, flow_mod, plants=_TWO_PLANTS)
    flow, _ = _hybrid_to_gateway(flow_mod)
    result = _run(flow.async_step_hybrid_gateway({**_HYBRID_GATEWAY, "modbus_plant_id": "nope"}))
    assert "modbus_plant_id" not in result["options"]


# --- Translations of the hybrid setup and the activation hints ---------------

_FILES = ("strings.json", "translations/en.json", "translations/de.json")


def _translation(name):
    import json

    return json.loads(Path("custom_components/hoval_connect", name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", _FILES)
def test_hybrid_steps_and_error_keys_are_translated(name):
    data = _translation(name)
    steps = data["config"]["step"]
    assert set(steps["user"]["menu_options"]) == {"cloud", "hybrid", "local"}
    assert set(steps["hybrid"]["data"]) == {"email", "password"}
    gateway = steps["hybrid_gateway"]
    expected = {"host", "modbus_plant_id"}
    assert set(gateway["sections"]["advanced"]["data"]) == {
        "port",
        "unit_id",
        "modbus_scan_interval",
    }
    assert set(gateway["data"]) == expected
    assert set(gateway["data_description"]) == expected
    for scope in (data["config"]["error"], data["options"]["error"]):
        assert {"modbus_cannot_connect", "modbus_no_answer", "modbus_no_units"} <= set(scope)


def test_en_mirrors_strings():
    assert _translation("strings.json") == _translation("translations/en.json")


@pytest.mark.parametrize("name", _FILES)
def test_menu_actions_and_form_choices_have_translations(flow_mod, name):
    """Check the actual schema keys, including choices inside collapsed sections."""
    translations = _translation(name)
    steps = translations["options"]["step"]
    flow = _options_flow(flow_mod, _CLOUD, plants={"p1": "Home", "p2": "Cabin"})
    hybrid = _options_flow(flow_mod, _CLOUD, options=_STORED_GATEWAY)
    local = _options_flow(flow_mod, {"mode": "local", "host": "gw"})
    actions = set(_run(flow.async_step_init())["menu_options"])
    actions.update(_run(hybrid.async_step_init())["menu_options"])
    assert actions == set(steps["init"]["menu_options"])
    assert steps["disable_modbus"]["description"]
    assert translations["options"]["error"]["missing_host"]
    assert translations["config"]["error"]["missing_host"]
    keys = set()
    for form in (
        _run(flow.async_step_general()),
        _run(flow.async_step_add_gateway()),
        _run(local.async_step_init()),
    ):
        step = steps[form["step_id"]]
        schema = form["data_schema"].schema
        assert set(schema) - {"advanced"} <= set(step["data"])
        advanced = schema["advanced"].schema.schema
        assert set(advanced) <= set(step["sections"]["advanced"]["data"])
        for field, selector in {**schema, **advanced}.items():
            if isinstance(selector, _Select):
                key = selector.config["translation_key"]
                assert key == field
                labels = translations["selector"][key]["options"]
                assert set(labels) == set(selector.config["options"])
                assert all(labels.values())
                keys.add(key)
    assert keys == {"turn_on_mode", "override_duration", "scan_interval", "modbus_scan_interval"}


def test_german_choices_are_localized():
    german = _translation("translations/de.json")["selector"]
    assert german["turn_on_mode"]["options"]["resume"] == "Letztes Wochenprogramm fortsetzen"
    assert german["override_duration"]["options"]["four_hours"] == "4 Stunden"
    assert german["scan_interval"]["options"]["900"] == "15 Minuten"
    assert german["modbus_scan_interval"]["options"]["30"] == "30 Sekunden"


@pytest.mark.parametrize("name", _FILES)
def test_activation_hint_is_in_every_modbus_setup_text(name):
    data = _translation(name)
    on, mode = ("«Aktiv»", "«Mode»") if name.endswith("de.json") else ('"Aktiv"', '"Mode"')
    texts = [
        data["config"]["step"]["local"]["description"],
        data["config"]["step"]["reconfigure"]["description"],
        data["config"]["step"]["hybrid_gateway"]["description"],
        data["options"]["step"]["gateway"]["description"],
        data["config"]["error"]["modbus_no_answer"],
        data["options"]["error"]["modbus_no_answer"],
    ]
    for text in texts:
        assert "Service > TTE-GW > Modbus > Einstellungen" in text
        assert on in text and mode in text and "TCP" in text and "RS485" in text
    assert "Modbus" in data["config"]["step"]["user"]["description"]
    assert "Aktiv" not in data["config"]["error"]["modbus_cannot_connect"]


def test_german_hybrid_texts_use_swiss_orthography():
    data = _translation("translations/de.json")
    new = [
        data["config"]["step"]["user"]["description"],
        data["config"]["step"]["user"]["menu_options"]["hybrid"],
        *data["config"]["step"]["hybrid"].values(),
        data["config"]["step"]["hybrid_gateway"]["description"],
        data["config"]["error"]["modbus_no_answer"],
        data["config"]["error"]["modbus_cannot_connect"],
    ]
    assert not any("ß" in text for text in new if isinstance(text, str))


# --- One Modbus client at a time (live finding 2026-11-20) ---------------------


def _entry(entry_id, data=None, options=None):
    return SimpleNamespace(
        entry_id=entry_id, unique_id=None, data=data or {}, options=options or {}
    )


_HYBRID_OTHER = _entry("h1", {"email": "x@y.z"}, {"modbus_host": "GW.local ", "modbus_port": 502})
_LOCAL_OTHER = _entry("l1", {"mode": "local", "host": "gw.local", "port": 502, "unit_id": 1})


def test_local_step_rejects_gateway_used_by_a_hybrid_entry(flow_mod):
    flow = _flow(flow_mod)
    flow.entries = [_HYBRID_OTHER]
    result = _submit_gateway(flow.async_step_local, " gw.LOCAL", port=502, unit_id=1)
    assert result["type"] == "form" and result["errors"] == {"base": "gateway_in_use"}
    assert flow_mod.state.created == []


def test_local_step_same_host_other_port_is_allowed(flow_mod):
    flow = _flow(flow_mod)
    flow.entries = [_HYBRID_OTHER]
    result = _submit_gateway(flow.async_step_local, "gw.local", port=1502, unit_id=1)
    assert result["type"] == "create_entry"


def test_hybrid_gateway_rejects_gateway_used_by_a_local_entry(flow_mod, monkeypatch):
    _hybrid_api(monkeypatch, flow_mod)
    flow, _ = _hybrid_to_gateway(flow_mod)
    flow.entries = [_LOCAL_OTHER]
    result = _run(flow.async_step_hybrid_gateway(dict(_HYBRID_GATEWAY)))
    assert result["type"] == "form" and result["errors"] == {"base": "gateway_in_use"}
    assert flow_mod.state.created == []


def test_hybrid_gateway_other_port_is_allowed(flow_mod, monkeypatch):
    _hybrid_api(monkeypatch, flow_mod)
    flow, _ = _hybrid_to_gateway(flow_mod)
    flow.entries = [_LOCAL_OTHER]
    result = _submit_gateway(flow.async_step_hybrid_gateway, "gw.local", port=1502)
    assert result["type"] == "create_entry"


def test_reconfigure_rejects_gateway_used_by_a_hybrid_entry(flow_mod):
    flow = _flow(flow_mod)
    mine = _entry("e1", {"mode": "local", "host": "old", "port": 502, "unit_id": 1})
    mine.unique_id = "modbus:old:502:1"
    flow.reconfigure_entry = mine
    flow.entries = [mine, _HYBRID_OTHER]
    result = _submit_gateway(flow.async_step_reconfigure, "gw.local", port=502, unit_id=1)
    assert result["type"] == "form" and result["errors"] == {"base": "gateway_in_use"}


def test_reconfigure_to_own_current_host_is_allowed(flow_mod):
    flow = _flow(flow_mod)
    mine = _entry("e1", {"mode": "local", "host": "gw.local", "port": 502, "unit_id": 1})
    mine.unique_id = "modbus:gw.local:502:1"
    flow.reconfigure_entry = mine
    flow.entries = [mine]
    result = _submit_gateway(flow.async_step_reconfigure, "gw.local", port=502, unit_id=2)
    assert result["reason"] == "reconfigure_successful"


def test_cloud_options_reject_gateway_of_another_entry(flow_mod):
    flow = _options_flow(
        flow_mod, _CLOUD, options=dict(_STORED_GATEWAY), others=[_entry("l2", _LOCAL_OTHER.data)]
    )
    result = _submit_gateway(flow.async_step_gateway, "GW.local ", port=503)
    assert result["type"] == "create_entry"  # other port: allowed
    result = _submit_gateway(flow.async_step_gateway, "other")
    assert result["type"] == "create_entry"
    flow = _options_flow(
        flow_mod,
        _CLOUD,
        options={**_STORED_GATEWAY, "modbus_host": "mine.local"},
        others=[_entry("l2", _LOCAL_OTHER.data)],
    )
    flow_mod.state.created.clear()
    result = _submit_gateway(flow.async_step_gateway, "GW.local ")
    assert result["type"] == "form" and result["errors"] == {"base": "gateway_in_use"}
    assert flow_mod.state.created == []


class _PausableClient:
    """Stands in for the running entry's HovalModbusClient; records pause/resume."""

    def __init__(self, order):
        self.order = order

    @contextlib.asynccontextmanager
    async def paused(self):
        self.order.append("pause")
        try:
            yield
        finally:
            self.order.append("resume")


def _loaded(order):
    return SimpleNamespace(
        coordinator=SimpleNamespace(modbus=SimpleNamespace(client=_PausableClient(order)))
    )


def _track_probes(flow_mod, order):
    original = flow_mod.HovalModbusClient

    def probing_client(*a, **kw):
        order.append("probe")
        return original(*a, **kw)

    flow_mod.HovalModbusClient = probing_client


def test_options_probe_runs_while_the_running_connection_is_paused(flow_mod):
    order = []
    flow = _options_flow(flow_mod, _CLOUD, options=dict(_STORED_GATEWAY))
    flow.config_entry.runtime_data = _loaded(order)
    _track_probes(flow_mod, order)
    result = _submit_gateway(flow.async_step_gateway, "gw2.local")
    assert result["type"] == "create_entry"
    assert order == ["pause", "probe", "resume"]


def test_options_probe_failure_still_resumes(flow_mod):
    order = []
    flow = _options_flow(flow_mod, _CLOUD, options=dict(_STORED_GATEWAY))
    flow.config_entry.runtime_data = _loaded(order)
    flow_mod.state.discover = RuntimeError("flow aborted")
    with pytest.raises(RuntimeError):
        _submit_gateway(flow.async_step_gateway, "gw2.local")
    assert order == ["pause", "resume"]
    flow_mod.state.discover = flow_mod.modbus_error("timed out", no_answer=True)
    order.clear()
    result = _submit_gateway(flow.async_step_gateway, "gw2.local")
    assert result["errors"] == {"base": "modbus_no_answer"}
    assert order == ["pause", "resume"]


def test_options_unchanged_gateway_does_not_pause(flow_mod):
    order = []
    flow = _options_flow(flow_mod, _CLOUD, options=dict(_STORED_GATEWAY))
    flow.config_entry.runtime_data = _loaded(order)
    form = _run(flow.async_step_general())
    result = _run(
        flow.async_step_general(form["data_schema"]({"advanced": {"scan_interval": "1800"}}))
    )
    assert result["data"] == {**_STORED_GATEWAY, "scan_interval": 1800}
    assert order == []


def test_reconfigure_probe_runs_while_the_running_connection_is_paused(flow_mod):
    order = []
    flow = _flow(flow_mod)
    mine = _entry("e1", {"mode": "local", "host": "gw.local", "port": 502, "unit_id": 1})
    mine.unique_id = "modbus:gw.local:502:1"
    mine.runtime_data = _loaded(order)
    flow.reconfigure_entry = mine
    flow.entries = [mine]
    _track_probes(flow_mod, order)
    # Same host, other unit id: the old entry's own connection must not block the probe.
    result = _submit_gateway(flow.async_step_reconfigure, "gw.local", port=502, unit_id=2)
    assert result["reason"] == "reconfigure_successful"
    assert order == ["pause", "probe", "resume"]


def test_reconfigure_probe_failure_resumes(flow_mod):
    order = []
    flow = _flow(flow_mod)
    mine = _entry("e1", {"mode": "local", "host": "gw.local", "port": 502, "unit_id": 1})
    mine.runtime_data = _loaded(order)
    flow.reconfigure_entry = mine
    flow.entries = [mine]
    flow_mod.state.discover = flow_mod.modbus_error("timed out", no_answer=True)
    result = _submit_gateway(flow.async_step_reconfigure, "gw.local", port=502, unit_id=1)
    assert result["errors"] == {"base": "modbus_no_answer"}
    assert order == ["pause", "resume"]


@pytest.mark.parametrize("name", _FILES)
def test_one_client_hint_and_gateway_in_use_are_translated(name):
    data = _translation(name)
    for scope in (data["config"]["error"], data["options"]["error"]):
        assert "one Modbus client at a time" in scope["modbus_no_answer"] or (
            "nur einen Modbus-Client gleichzeitig" in scope["modbus_no_answer"]
        )
        assert "Loxone" in scope["modbus_no_answer"]
        assert scope["gateway_in_use"]
    assert "ß" not in data["config"]["error"]["gateway_in_use"]
