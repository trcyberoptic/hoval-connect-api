"""Config flow for Hoval Connect integration."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.data_entry_flow import section
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig

from .api import HovalApiError, HovalAuthError, HovalConnectApi
from .compat import HovalOptionsFlowBase
from .const import (
    CONF_HOST,
    CONF_MODBUS_HOST,
    CONF_MODBUS_PLANT_ID,
    CONF_MODBUS_PORT,
    CONF_MODBUS_SCAN_INTERVAL,
    CONF_MODBUS_UNIT_ID,
    CONF_MODE,
    CONF_OVERRIDE_DURATION,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    CONF_TURN_ON_MODE,
    CONF_UNIT_ID,
    DEFAULT_MODBUS_PORT,
    DEFAULT_MODBUS_UNIT_ID,
    DEFAULT_OVERRIDE_DURATION,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TURN_ON_MODE,
    DOMAIN,
    DURATION_END_OF_PHASE,
    DURATION_FOUR_HOURS,
    DURATION_MIDNIGHT,
    MODBUS_SCAN_INTERVAL_OPTIONS,
    MODBUS_VALIDATION_TIMEOUT_S,
    MODE_LOCAL,
    SCAN_INTERVAL_OPTIONS,
    TURN_ON_RESUME,
    TURN_ON_WEEK1,
    TURN_ON_WEEK2,
)
from .modbus import HovalModbusClient, HovalModbusError
from .modbus_hv import HovalModbusPoller
from .options import (
    ModbusSettings,
    get_modbus_plant_id,
    get_modbus_scan_interval,
    get_modbus_settings,
    get_override_duration,
    get_scan_interval,
    get_turn_on_mode,
    is_local_entry,
)

_LOGGER = logging.getLogger(__name__)

# Outer bound on credential validation. The per-request timeouts in the API
# client do not bound the whole get_plants() call (pagination loop, retries),
# and the config flow has no coordinator watchdog — without this a
# byte-dripping server hangs the setup dialog indefinitely.
# Must stay above REQUEST_TIMEOUT: Hoval's cloud was seen to need just over 30 s
# per attempt before answering /api/my-plants with HTTP 500. With equal limits
# the dialog gave up first, and the log never showed that answer (issue #35).
_VALIDATION_TIMEOUT_S = 45


def _api_error_key(err: HovalApiError) -> str:
    """Map an API failure to the error the dialog should show.

    Three outcomes, because they need three different actions from the user:

    - Hoval's gateway refused the client before the request reached Hoval. Not
      the account, not the network, nothing the user can fix — the integration
      needs an update. Checked first: it also arrives as a 403, and issue #11
      showed the cost of conflating it with the case below.
    - A 403 from Hoval itself: the login worked and the account was refused the
      plant list. An authorisation answer that no amount of retrying fixes.
    - Anything else: `cannot_connect`, which is the only one where "try again
      later" is honest advice.
    """
    if err.gateway_blocked:
        return "gateway_blocked"
    if err.status == 403:
        return "no_plant_access"
    return "cannot_connect"


STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required("email"): str,
        vol.Required("password"): str,
    }
)


async def _modbus_error_key(host: str, port: int, unit_id: int) -> str | None:
    """Probe the gateway; return the error key to show, or None when HV units answer.

    `modbus_no_answer` when the connection opened but the requests timed out
    (what the TTE-GW does while Modbus is switched off), `modbus_cannot_connect`
    when the gateway could not be reached at all.
    """
    client = HovalModbusClient(host, port, unit_id)
    try:
        async with asyncio.timeout(MODBUS_VALIDATION_TIMEOUT_S):
            units = await HovalModbusPoller(client).discover()
    except (HovalModbusError, OSError, TimeoutError) as err:
        _LOGGER.warning("Modbus validation of %s:%s (unit %s) failed: %r", host, port, unit_id, err)
        if isinstance(err, HovalModbusError) and err.no_answer:
            return "modbus_no_answer"
        return "modbus_cannot_connect"
    finally:
        await client.close()
    return None if units else "modbus_no_units"


def _paused_gateway(entry: Any) -> Any:
    """Context manager freeing the running entry's Modbus slot while a probe runs.

    The gateway answers one client at a time, so a probe next to the entry's
    persistent connection would connect but get no answer. The entry's client
    is paused (socket dropped, requests refused until the block ends, also on
    errors); a successful save reloads the entry anyway. No-op for an entry
    that is not loaded or has no Modbus client.
    """
    try:
        return entry.runtime_data.coordinator.modbus.client.paused()
    except AttributeError:
        return contextlib.nullcontext()


def _gateway_in_use(
    entries: Any, host: str, port: int, *, exclude_entry_id: str | None = None
) -> bool:
    """True when another entry of this domain already uses this gateway.

    The TTE-GW answers one Modbus client at a time, so a second entry for the
    same host and port could never get an answer. Local entries keep the
    gateway in `data`, cloud/hybrid entries in `options`; host compared
    case-insensitively, port as int.
    """
    wanted = (host.strip().lower(), int(port))
    for entry in entries:
        if entry.entry_id == exclude_entry_id:
            continue
        settings = get_modbus_settings(entry.data, entry.options)
        if settings is not None and (settings.host.lower(), settings.port) == wanted:
            return True
    return False


# The translated selector keys are slugs. Keep the original v4 and legacy
# strings in entry.options so upgrades and existing installations agree.
_DURATION_VALUES = {
    "end_of_phase": DURATION_END_OF_PHASE,
    "four_hours": DURATION_FOUR_HOURS,
    "midnight": DURATION_MIDNIGHT,
}
_DURATION_KEYS = {value: key for key, value in _DURATION_VALUES.items()}


def _select(key: str, choices: list[str]) -> SelectSelector:
    return SelectSelector(SelectSelectorConfig(options=choices, translation_key=key))


def _interval_field(options: Mapping[str, Any], *, modbus: bool) -> dict[Any, Any]:
    """Select selectors require string values; store integer seconds on save."""
    if modbus:
        key = CONF_MODBUS_SCAN_INTERVAL
        default = get_modbus_scan_interval(options)
        choices = MODBUS_SCAN_INTERVAL_OPTIONS
    else:
        key = CONF_SCAN_INTERVAL
        default = get_scan_interval(options)
        choices = SCAN_INTERVAL_OPTIONS
    return {vol.Required(key, default=str(default)): _select(key, [str(v) for v in choices])}


def _gateway_schema(
    defaults: Mapping[str, Any],
    plants: dict[str, str] | None = None,
    *,
    show_interval: bool = True,
) -> vol.Schema:
    """Share the gateway form across setup, reconfiguration and options."""
    fields: dict[Any, Any] = {
        vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
    }
    if plants and len(plants) > 1:
        chosen = get_modbus_plant_id(defaults)
        fields[
            vol.Required(
                CONF_MODBUS_PLANT_ID,
                default=chosen if chosen in plants else next(iter(plants)),
            )
        ] = vol.In(plants)
    advanced: dict[Any, Any] = {
        vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_MODBUS_PORT)): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=65535)
        ),
        vol.Required(
            CONF_UNIT_ID, default=defaults.get(CONF_UNIT_ID, DEFAULT_MODBUS_UNIT_ID)
        ): vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
    }
    if show_interval:
        advanced.update(_interval_field(defaults, modbus=True))
    fields[vol.Required("advanced", default=dict)] = section(
        vol.Schema(advanced), {"collapsed": True}
    )
    return vol.Schema(fields)


def _gateway_values(user_input: dict[str, Any]) -> dict[str, Any]:
    """Flatten the form only at the UI boundary, keeping persisted keys unchanged."""
    values = dict(user_input)
    values.update(values.pop("advanced"))
    values[CONF_HOST] = values[CONF_HOST].strip()
    if CONF_MODBUS_SCAN_INTERVAL in values:
        values[CONF_MODBUS_SCAN_INTERVAL] = int(values[CONF_MODBUS_SCAN_INTERVAL])
    return values


def _gateway_options(values: dict[str, Any], plants: dict[str, str]) -> dict[str, Any]:
    """Map form values to hybrid options, accepting only a visible, known plant."""
    result = {
        CONF_MODBUS_HOST: values[CONF_HOST],
        CONF_MODBUS_PORT: values[CONF_PORT],
        CONF_MODBUS_UNIT_ID: values[CONF_UNIT_ID],
        CONF_MODBUS_SCAN_INTERVAL: values[CONF_MODBUS_SCAN_INTERVAL],
    }
    if len(plants) > 1 and values.get(CONF_MODBUS_PLANT_ID) in plants:
        result[CONF_MODBUS_PLANT_ID] = values[CONF_MODBUS_PLANT_ID]
    return result


def _plant_choices(plants: Any) -> dict[str, str]:
    """Plant id -> display name from the get_plants() result (naming as in the coordinator)."""
    choices: dict[str, str] = {}
    for plant in plants if isinstance(plants, list) else []:
        plant_id = str(plant.get("plantExternalId"))
        choices[plant_id] = str(plant.get("description") or plant_id)
    return choices


def _local_unique_id(host: str, port: int, unit_id: int) -> str:
    return f"modbus:{host.lower()}:{port}:{unit_id}"


class HovalConnectConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Hoval Connect."""

    VERSION = 1

    # Carried from the hybrid login step to the gateway step.
    _hybrid_credentials: dict[str, str]
    _hybrid_plants: dict[str, str]

    @staticmethod
    def async_get_options_flow(config_entry):
        """Get the options flow handler."""
        return HovalConnectOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user choose between cloud, cloud + Modbus (hybrid) and a local gateway."""
        return self.async_show_menu(step_id="user", menu_options=["cloud", "hybrid", "local"])

    async def _async_validate_login(
        self, user_input: dict[str, Any], errors: dict[str, str]
    ) -> list[dict[str, Any]] | None:
        """Log in and list the plants; None, with `errors` set, when that fails.

        Shared by the cloud and the hybrid setup so both show the same errors.
        """
        session = async_get_clientsession(self.hass)
        api = HovalConnectApi(session, user_input["email"], user_input["password"])

        try:
            async with asyncio.timeout(_VALIDATION_TIMEOUT_S):
                return await api.get_plants()
        except TimeoutError:
            _LOGGER.warning(
                "Hoval validation timed out after %d s while waiting for %s",
                _VALIDATION_TIMEOUT_S,
                api.pending_step,
            )
            errors["base"] = "cannot_connect"
        except HovalAuthError as err:
            _LOGGER.warning("Hoval auth failed: %s", err)
            errors["base"] = "invalid_auth"
        except HovalApiError as err:
            _LOGGER.error("Hoval API error during setup: %s", err)
            errors["base"] = _api_error_key(err)
        return None

    async def async_step_cloud(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle the Hoval Connect cloud login."""
        errors: dict[str, str] = {}

        if (
            user_input is not None
            and await self._async_validate_login(user_input, errors) is not None
        ):
            await self.async_set_unique_id(user_input["email"].lower())
            self._abort_if_unique_id_configured()

            return self.async_create_entry(
                title=user_input["email"],
                data={
                    "email": user_input["email"],
                    "password": user_input["password"],
                },
            )

        return self.async_show_form(
            step_id="cloud",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_hybrid(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Cloud login of a hybrid setup; the gateway follows in `hybrid_gateway`."""
        errors: dict[str, str] = {}

        if user_input is not None:
            plants = await self._async_validate_login(user_input, errors)
            if plants is not None:
                await self.async_set_unique_id(user_input["email"].lower())
                self._abort_if_unique_id_configured()
                self._hybrid_credentials = {
                    "email": user_input["email"],
                    "password": user_input["password"],
                }
                self._hybrid_plants = _plant_choices(plants)
                return await self.async_step_hybrid_gateway()

        return self.async_show_form(
            step_id="hybrid",
            data_schema=STEP_USER_DATA_SCHEMA,
            last_step=False,
            errors=errors,
        )

    async def async_step_hybrid_gateway(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Gateway of a hybrid setup. The entry is a cloud entry whose options hold the gateway."""
        errors: dict[str, str] = {}
        credentials = self._hybrid_credentials
        plants = self._hybrid_plants

        values = _gateway_values(user_input) if user_input is not None else {}
        if values:
            host, port, unit_id = values[CONF_HOST], values[CONF_PORT], values[CONF_UNIT_ID]
            if not host:
                errors[CONF_HOST] = "missing_host"
            else:
                if _gateway_in_use(self._async_current_entries(), host, port):
                    error = "gateway_in_use"
                else:
                    error = await _modbus_error_key(host, port, unit_id)
                if error is None:
                    return self.async_create_entry(
                        title=credentials["email"],
                        data=dict(credentials),
                        options={
                            CONF_TURN_ON_MODE: DEFAULT_TURN_ON_MODE,
                            CONF_OVERRIDE_DURATION: DEFAULT_OVERRIDE_DURATION,
                            CONF_SCAN_INTERVAL: int(DEFAULT_SCAN_INTERVAL.total_seconds()),
                            **_gateway_options(values, plants),
                        },
                    )
                errors["base"] = error

        return self.async_show_form(
            step_id="hybrid_gateway",
            data_schema=_gateway_schema(values, plants),
            errors=errors,
        )

    async def async_step_local(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Set up a local-only entry that talks to the TTE-GW over Modbus TCP."""
        errors: dict[str, str] = {}
        defaults = _gateway_values(user_input) if user_input is not None else {}

        if user_input is not None:
            host, port, unit_id = defaults[CONF_HOST], defaults[CONF_PORT], defaults[CONF_UNIT_ID]
            if not host:
                errors[CONF_HOST] = "missing_host"
            else:
                await self.async_set_unique_id(_local_unique_id(host, port, unit_id))
                self._abort_if_unique_id_configured()
                if _gateway_in_use(self._async_current_entries(), host, port):
                    error = "gateway_in_use"
                else:
                    error = await _modbus_error_key(host, port, unit_id)
                if error is None:
                    return self.async_create_entry(
                        title=f"Hoval {host}",
                        data={
                            CONF_MODE: MODE_LOCAL,
                            CONF_HOST: host,
                            CONF_PORT: port,
                            CONF_UNIT_ID: unit_id,
                        },
                        options={CONF_MODBUS_SCAN_INTERVAL: defaults[CONF_MODBUS_SCAN_INTERVAL]},
                    )
                errors["base"] = error

        return self.async_show_form(
            step_id="local",
            data_schema=_gateway_schema(defaults),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the gateway address of a local entry."""
        entry = self._get_reconfigure_entry()
        if not is_local_entry(entry.data):
            return self.async_abort(reason="reconfigure_not_supported")

        errors: dict[str, str] = {}
        defaults = _gateway_values(user_input) if user_input is not None else entry.data

        if user_input is not None:
            host, port, unit_id = defaults[CONF_HOST], defaults[CONF_PORT], defaults[CONF_UNIT_ID]
            unique_id = _local_unique_id(host, port, unit_id)
            if not host:
                errors[CONF_HOST] = "missing_host"
            elif any(
                other.unique_id == unique_id and other.entry_id != entry.entry_id
                for other in self._async_current_entries()
            ):
                return self.async_abort(reason="already_configured")
            elif _gateway_in_use(
                self._async_current_entries(), host, port, exclude_entry_id=entry.entry_id
            ):
                errors["base"] = "gateway_in_use"
            else:
                async with _paused_gateway(entry):
                    error = await _modbus_error_key(host, port, unit_id)
                if error is None:
                    return self.async_update_reload_and_abort(
                        entry,
                        unique_id=unique_id,
                        title=f"Hoval {host}",
                        data_updates={CONF_HOST: host, CONF_PORT: port, CONF_UNIT_ID: unit_id},
                    )
                errors["base"] = error

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_gateway_schema(defaults, show_interval=False),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Handle reauth when tokens are rejected."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle reauth confirmation."""
        errors: dict[str, str] = {}

        if user_input is not None:
            reauth_entry = self._get_reauth_entry()
            # Pin reauth to the original account: a reauth must not silently
            # rebind the entry to a different Hoval login (unique_id is the
            # lowercased account email since the first release).
            if user_input["email"].lower() != (reauth_entry.unique_id or "").lower():
                errors["base"] = "wrong_account"
            else:
                session = async_get_clientsession(self.hass)
                api = HovalConnectApi(session, user_input["email"], user_input["password"])

                try:
                    async with asyncio.timeout(_VALIDATION_TIMEOUT_S):
                        await api.get_plants()
                except TimeoutError:
                    _LOGGER.warning(
                        "Hoval reauth validation timed out after %d s while waiting for %s",
                        _VALIDATION_TIMEOUT_S,
                        api.pending_step,
                    )
                    errors["base"] = "cannot_connect"
                except HovalAuthError:
                    errors["base"] = "invalid_auth"
                except HovalApiError as err:
                    _LOGGER.error("Hoval API error during reauth: %s", err)
                    errors["base"] = _api_error_key(err)
                else:
                    # data_updates, not data: data= would replace the whole
                    # entry data and drop a hybrid entry's stored topology.
                    return self.async_update_reload_and_abort(
                        reauth_entry,
                        data_updates={
                            "email": user_input["email"],
                            "password": user_input["password"],
                        },
                    )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )


class HovalConnectOptionsFlow(HovalOptionsFlowBase):
    """Handle options for Hoval Connect."""

    def _plant_choices(self) -> dict[str, str]:
        """Plants of the loaded cloud entry, or {} when they are not available."""
        try:
            plants = self.config_entry.runtime_data.coordinator.data.plants
            return {str(pid): str(plant.name) for pid, plant in plants.items()}
        except (AttributeError, TypeError):
            return {}

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Only cloud accounts can add or remove a local gateway."""
        if is_local_entry(self.config_entry.data):
            return await self.async_step_general(user_input)
        actions = ["general"]
        if get_modbus_settings({}, self.config_entry.options):
            actions.extend(["gateway", "disable_modbus"])
        else:
            actions.append("add_gateway")
        return self.async_show_menu(step_id="init", menu_options=actions)

    async def async_step_general(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Save behaviour and polling without touching the gateway or plant binding."""
        stored = self.config_entry.options
        local = is_local_entry(self.config_entry.data)
        if user_input is not None:
            interval = CONF_MODBUS_SCAN_INTERVAL if local else CONF_SCAN_INTERVAL
            data = {
                **stored,
                CONF_TURN_ON_MODE: user_input[CONF_TURN_ON_MODE],
                interval: int(user_input["advanced"][interval]),
            }
            if not local:
                data[CONF_OVERRIDE_DURATION] = _DURATION_VALUES[user_input[CONF_OVERRIDE_DURATION]]
            return self.async_create_entry(title="", data=data)

        fields: dict[Any, Any] = {
            vol.Required(CONF_TURN_ON_MODE, default=get_turn_on_mode(stored)): _select(
                CONF_TURN_ON_MODE, [TURN_ON_RESUME, TURN_ON_WEEK1, TURN_ON_WEEK2]
            ),
        }
        if not local:
            fields[
                vol.Required(
                    CONF_OVERRIDE_DURATION, default=_DURATION_KEYS[get_override_duration(stored)]
                )
            ] = _select(CONF_OVERRIDE_DURATION, list(_DURATION_VALUES))
        fields[vol.Required("advanced", default=dict)] = section(
            vol.Schema(_interval_field(stored, modbus=local)), {"collapsed": True}
        )
        return self.async_show_form(step_id="general", data_schema=vol.Schema(fields))

    async def async_step_add_gateway(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Use the same form for adding a new gateway and editing an existing one."""
        return await self.async_step_gateway(user_input)

    async def async_step_gateway(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Probe a changed address only. Preserve bindings when no plant list is loaded."""
        plants = self._plant_choices()
        stored = self.config_entry.options
        current = get_modbus_settings({}, stored)
        errors: dict[str, str] = {}
        if user_input is None:
            values = {
                CONF_HOST: current.host if current else "",
                CONF_PORT: current.port if current else DEFAULT_MODBUS_PORT,
                CONF_UNIT_ID: current.unit_id if current else DEFAULT_MODBUS_UNIT_ID,
                CONF_MODBUS_SCAN_INTERVAL: get_modbus_scan_interval(stored),
                CONF_MODBUS_PLANT_ID: get_modbus_plant_id(stored),
            }
        else:
            values = _gateway_values(user_input)
            host, port, unit_id = values[CONF_HOST], values[CONF_PORT], values[CONF_UNIT_ID]
            if not host:
                errors[CONF_HOST] = "missing_host"
            elif ModbusSettings(host, port, unit_id) != current:
                if _gateway_in_use(
                    self.hass.config_entries.async_entries(DOMAIN),
                    host,
                    port,
                    exclude_entry_id=self.config_entry.entry_id,
                ):
                    errors["base"] = "gateway_in_use"
                else:
                    async with _paused_gateway(self.config_entry):
                        error = await _modbus_error_key(host, port, unit_id)
                    if error:
                        errors["base"] = error
            if not errors:
                return self.async_create_entry(
                    title="", data={**stored, **_gateway_options(values, plants)}
                )

        return self.async_show_form(
            step_id="gateway", data_schema=_gateway_schema(values, plants), errors=errors
        )

    async def async_step_disable_modbus(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Require confirmation before switching a hybrid entry back to cloud only."""
        if user_input is None:
            return self.async_show_form(step_id="disable_modbus", data_schema=vol.Schema({}))
        data = dict(self.config_entry.options)
        for key in (
            CONF_MODBUS_HOST,
            CONF_MODBUS_PORT,
            CONF_MODBUS_UNIT_ID,
            CONF_MODBUS_SCAN_INTERVAL,
            CONF_MODBUS_PLANT_ID,
        ):
            data.pop(key, None)
        return self.async_create_entry(title="", data=data)
