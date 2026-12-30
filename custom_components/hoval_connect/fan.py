"""Fan platform for Hoval Connect (HV ventilation speed control)."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HovalConnectConfigEntry, circuit_device_info
from .api import HovalApiError, HovalAuthError
from .const import (
    CIRCUIT_TYPE_HV,
    HV_AIR_VOLUME_MAX,
    HV_AIR_VOLUME_MIN,
    OPERATION_MODE_REGULAR,
    OPERATION_MODE_STANDBY,
    TURN_ON_RESUME,
    clamp_hv_air_volume,
)
from .coordinator import (
    SIGNAL_NEW_CIRCUITS,
    HovalCircuitData,
    HovalDataCoordinator,
    circuit_control_available,
    hv_connections,
)
from .modbus import HovalModbusError
from .modbus_hv import VALUE_BY_PROGRAM
from .options import get_override_duration, get_turn_on_mode

_LOGGER = logging.getLogger(__name__)

DEBOUNCE_SECONDS = 1.5


def _percentage_value(value: str | float | None) -> float | None:
    """Convert a reading to a percentage, leaving missing or invalid values unknown."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if 0 <= number <= 100 else None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HovalConnectConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Hoval fan entities."""
    coordinator = entry.runtime_data.coordinator
    known: set[str] = set()

    def _add_new() -> None:
        entities: list[HovalFan] = []
        for plant_id, plant_data in coordinator.data.plants.items():
            for path, circuit in plant_data.circuits.items():
                uid = f"{plant_id}_{path}_fan"
                if circuit.circuit_type != CIRCUIT_TYPE_HV or uid in known:
                    continue
                known.add(uid)
                entities.append(HovalFan(coordinator, entry, plant_id, path, circuit))
        if entities:
            async_add_entities(entities)

    _add_new()

    @callback
    def _on_new_circuits() -> None:
        _add_new()

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_CIRCUITS, _on_new_circuits))


class HovalFan(CoordinatorEntity[HovalDataCoordinator], FanEntity):
    """Hoval ventilation fan entity with percentage speed control."""

    _attr_has_entity_name = True
    _attr_translation_key = "ventilation"
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED | FanEntityFeature.TURN_ON | FanEntityFeature.TURN_OFF
    )
    _attr_speed_count = 100

    def __init__(
        self,
        coordinator: HovalDataCoordinator,
        entry: HovalConnectConfigEntry,
        plant_id: str,
        circuit_path: str,
        circuit_data: HovalCircuitData,
    ) -> None:
        """Initialize the fan entity."""
        super().__init__(coordinator)
        self._entry = entry
        self._plant_id = plant_id
        self._circuit_path = circuit_path
        self._attr_unique_id = f"{plant_id}_{circuit_path}_fan"
        self._attr_device_info = circuit_device_info(coordinator, plant_id, circuit_data)
        self._debounce_task: asyncio.Task | None = None
        self._committed_task: asyncio.Task | None = None
        self._pending_percentage: int | None = None
        self._pending_request: object | None = None
        self._failed_percentage: int | None = None

    def _clear_pending_percentage(self, request: object, *, failed: bool = False) -> None:
        """Only the request that owns the displayed value may publish its outcome."""
        if self._pending_request is request:
            self._failed_percentage = self._pending_percentage if failed else None
            self._pending_percentage = None
            self._pending_request = None
            self.async_write_ha_state()

    def _cancel_debounce(self) -> None:
        """Cancel the timer, keeping already-started writes in command order."""
        task = self._debounce_task
        if task is not None and not task.done() and task is not self._committed_task:
            task.cancel()
        self._debounce_task = None

    async def async_will_remove_from_hass(self) -> None:
        """Cancel the timer and detach any in-flight write from the removed entity."""
        self._cancel_debounce()
        self._pending_request = None
        self._pending_percentage = None
        self._failed_percentage = None
        await super().async_will_remove_from_hass()

    @property
    def _override_duration(self) -> str:
        """Get override duration enum from options."""
        return get_override_duration(self._entry.options)

    @property
    def _turn_on_mode(self) -> str:
        """Get turn-on mode from options (resume, week1, week2)."""
        return get_turn_on_mode(self._entry.options)

    @property
    def _circuit(self) -> HovalCircuitData | None:
        """Get current circuit data from coordinator."""
        plant = self.coordinator.data.plants.get(self._plant_id)
        if plant is None:
            return None
        return plant.circuits.get(self._circuit_path)

    @property
    def _modbus_served(self) -> bool:
        """True while this circuit's control goes over Modbus (a reading exists)."""
        circuit = self._circuit
        return circuit is not None and circuit.modbus is not None

    @property
    def extra_state_attributes(self) -> dict[str, str | bool | float | None]:
        """Expose the sources and confirmed readings for this fan only."""
        circuit = self._circuit
        local = self.coordinator.is_local
        cloud, modbus = hv_connections(self.coordinator, self._plant_id, self._circuit_path)
        live_connected = modbus if modbus is not None else cloud
        live = circuit.live_values if circuit and live_connected else {}

        end = circuit.temporary_change_end if cloud and circuit else None
        active = end is not None if cloud else None
        if end is not None:
            try:
                datetime.fromisoformat(end)
            except ValueError:
                end = active = None
        override = _percentage_value(circuit.temporary_change_value) if active and circuit else None

        # A Modbus reading puts the actual air volume into target_value. It
        # must not be presented as a confirmed setpoint on the card.
        target = override
        if circuit and modbus is None and cloud and target is None:
            target = _percentage_value(circuit.target_value)
        elif circuit and local and modbus and circuit.active_program == "constant":
            target = _percentage_value(circuit.constant_value)

        command_status, command_percentage = "idle", None
        if self._pending_percentage is not None:
            command_status, command_percentage = "pending", self._pending_percentage
        elif self._failed_percentage is not None:
            command_status, command_percentage = "failed", self._failed_percentage
        return {
            "connection_mode": "local" if local else "hybrid" if modbus is not None else "cloud",
            "cloud_connected": cloud,
            "modbus_connected": modbus,
            "air_volume_actual": _percentage_value(live.get("airVolume")),
            "air_volume_target": target,
            "humidity_actual": _percentage_value(live.get("humidityActual")),
            "override_duration": None if local else self._override_duration,
            "temporary_change_active": active,
            "temporary_change_end": end,
            "temporary_change_value": override,
            "command_status": command_status,
            "command_percentage": command_percentage,
        }

    def _check_speed_connection(self) -> None:
        """Check again at dispatch in case the route failed during debounce."""
        cloud, modbus = hv_connections(self.coordinator, self._plant_id, self._circuit_path)
        if cloud is False:
            hint = " (on/off and program selection still work over Modbus)" if modbus else ""
            raise HomeAssistantError(
                f"Failed to set fan speed: the Hoval cloud is not reachable{hint}"
            )
        if modbus is False:
            raise HomeAssistantError("Failed to set fan speed: the fan is unavailable")

    async def _write_registers(self, writes: list[tuple[str, int]], what: str) -> None:
        """Write Modbus registers in order; any failure becomes a HomeAssistantError."""
        for name, value in writes:
            try:
                await self.coordinator.async_hv_write(
                    self._plant_id, self._circuit_path, name, value
                )
            except (ValueError, HovalModbusError) as err:
                raise HomeAssistantError(f"Failed to {what} ({name}={value}): {err}") from err

    async def _modbus_control(self, writes_factory, what: str, mode_override: str) -> None:
        """Run Modbus writes under the circuit lock, refreshing Modbus at once.

        `writes_factory` runs inside the lock, so a resume program is resolved
        after any earlier control action has finished.
        """

        async def action() -> None:
            await self._write_registers(writes_factory(), what)

        await self.coordinator.async_control_and_refresh(
            action,
            plant_id=self._plant_id,
            circuit_path=self._circuit_path,
            mode_override=mode_override,
            cloud_action=False,
        )

    @property
    def available(self) -> bool:
        """Return if entity is available.

        A Modbus-served circuit follows its Modbus reading, any other circuit
        the cloud (unavailable while a hybrid cloud fetch fails).
        """
        circuit = self._circuit
        if circuit is None or not super().available:
            return False
        # Local-only entries have no cloud route: without a reading nothing works.
        if self.coordinator.is_local:
            return circuit.modbus is not None
        return circuit_control_available(self.coordinator.data, circuit)

    @property
    def is_on(self) -> bool | None:
        """Return true if fan is on (not in standby)."""
        circuit = self._circuit
        if circuit is None:
            return None
        if circuit.modbus is not None:
            # The immediate Modbus refresh after a write shows the real state.
            if circuit.active_program is None:
                return None
            return circuit.active_program != "standby"
        override = self.coordinator.get_mode_override(self._plant_id, self._circuit_path)
        mode = override if override is not None else circuit.operation_mode
        if mode is None:
            return None
        return mode != OPERATION_MODE_STANDBY

    @property
    def percentage(self) -> int | None:
        """Return the current speed percentage (0-100)."""
        # Show pending value immediately for responsive UI
        if self._pending_percentage is not None:
            return self._pending_percentage
        circuit = self._circuit
        if circuit is None:
            return None
        # Prefer the setpoint (target_value) over the live measurement
        # (airVolume): the slider reflects what the user has set; live
        # airVolume lags as the fan physically ramps to the new target.
        val = circuit.target_value
        if val is None:
            val = circuit.live_values.get("airVolume")
        if val is None:
            return None
        return max(0, min(100, int(float(val))))

    async def _send_percentage(self, percentage: int, request: object) -> None:
        """Actually send the percentage to the API (called after debounce).

        Keeps `_pending_percentage` set across the whole API call + refresh
        so the slider does not snap back to the stale, ~30-second-old
        coordinator data during the in-flight request. Clears it only after
        the refresh has fetched the new setpoint from Hoval.

        The value is clamped into the HV device band before sending: HA allows
        1-14 %, which the cloud rejects or handles undefined. 0 never reaches
        here (handled as turn_off in async_set_percentage).
        """
        clamped = clamp_hv_air_volume(percentage)
        if clamped != percentage:
            _LOGGER.debug(
                "Clamped requested air volume %d%% to device band %d-%d%% → %d%%",
                percentage,
                HV_AIR_VOLUME_MIN,
                HV_AIR_VOLUME_MAX,
                clamped,
            )
        failed = True
        try:
            self._check_speed_connection()
            if self.coordinator.is_local:
                # Local only: the constant program's setpoint, then select it.
                await self._modbus_control(
                    lambda: [
                        ("constant_modulation", clamped),
                        ("program", VALUE_BY_PROGRAM["constant"]),
                    ],
                    "set fan speed",
                    OPERATION_MODE_REGULAR,
                )
            else:
                await self.coordinator.async_control_and_refresh(
                    lambda: self.coordinator.api.set_temporary_change(
                        self._plant_id,
                        self._circuit_path,
                        value=clamped,
                        duration=self._override_duration,
                    ),
                    plant_id=self._plant_id,
                    circuit_path=self._circuit_path,
                    mode_override=OPERATION_MODE_REGULAR,
                )
            failed = False
        except (HovalApiError, HovalAuthError) as err:
            raise HomeAssistantError(f"Failed to set fan speed: {err}") from err
        finally:
            # Revert the optimistic value even if a write is interrupted.
            self._clear_pending_percentage(request, failed=failed)

    async def _debounced_set(self, percentage: int, request: object) -> None:
        """Wait for debounce period, then send the latest percentage.

        Runs as a fire-and-forget task, so a raised HomeAssistantError would
        only reach the event loop's unhandled-task logger. Log it at WARNING
        instead — _send_percentage has already reverted the pending state.
        """
        await asyncio.sleep(DEBOUNCE_SECONDS)
        _LOGGER.debug("Debounce complete, sending %d%%", percentage)
        # Cancelling after this point could release the control lock while
        # the cloud is still processing this write. New commands queue behind it.
        self._committed_task = asyncio.current_task()
        try:
            await self._send_percentage(percentage, request)
        except HomeAssistantError as err:
            _LOGGER.warning(
                "Setting fan speed to %d%% failed for circuit %s: %s — "
                "the slider reverts to the device's actual value",
                percentage,
                self._circuit_path,
                err,
            )
        finally:
            if self._committed_task is asyncio.current_task():
                self._committed_task = None

    async def async_set_percentage(self, percentage: int) -> None:
        """Set the speed percentage of the fan (debounced)."""
        if (
            not isinstance(percentage, int)
            or isinstance(percentage, bool)
            or not 0 <= percentage <= 100
        ):
            raise HomeAssistantError(
                f"Invalid fan percentage: {percentage!r}; expected an integer from 0 to 100"
            )
        _LOGGER.debug("async_set_percentage called: %d%%", percentage)
        if percentage == 0:
            await self.async_turn_off()
            return
        self._check_speed_connection()
        percentage = clamp_hv_air_volume(percentage)
        # Store pending value and update UI immediately
        request = self._pending_request = object()
        self._failed_percentage = None
        self._pending_percentage = percentage
        self.async_write_ha_state()
        # Cancel previous debounce timer
        self._cancel_debounce()
        # Start new debounce timer
        self._debounce_task = self.hass.async_create_task(self._debounced_set(percentage, request))

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs,
    ) -> None:
        """Turn on the fan."""
        if percentage is not None:
            await self.async_set_percentage(percentage)
            return
        self._cancel_debounce()
        self._pending_percentage = None
        self._pending_request = None
        self._failed_percentage = None
        self.async_write_ha_state()
        mode = self._turn_on_mode

        if self._modbus_served:

            def writes() -> list[tuple[str, int]]:
                program = (
                    self.coordinator.resolve_resume_program(self._plant_id, self._circuit_path)
                    if mode == TURN_ON_RESUME
                    else mode
                )
                return [("program", VALUE_BY_PROGRAM[program])]

            await self._modbus_control(writes, "turn on fan", OPERATION_MODE_REGULAR)
            return

        def action():
            if mode == TURN_ON_RESUME:
                return self.coordinator.api.reset_circuit(
                    self._plant_id,
                    self._circuit_path,
                    program=self.coordinator.resolve_resume_program(
                        self._plant_id, self._circuit_path
                    ),
                )
            return self.coordinator.api.set_program(self._plant_id, self._circuit_path, mode)

        try:
            await self.coordinator.async_control_and_refresh(
                action,
                plant_id=self._plant_id,
                circuit_path=self._circuit_path,
                mode_override=OPERATION_MODE_REGULAR,
            )
        except (HovalApiError, HovalAuthError) as err:
            raise HomeAssistantError(f"Failed to turn on fan: {err}") from err

    async def async_turn_off(self, **kwargs) -> None:
        """Turn off the fan (standby mode)."""
        self._cancel_debounce()
        request = self._pending_request = object()
        self._failed_percentage = None
        self._pending_percentage = 0
        self.async_write_ha_state()
        try:
            if self._modbus_served:
                await self._modbus_control(
                    lambda: [("program", VALUE_BY_PROGRAM["standby"])],
                    "turn off fan",
                    OPERATION_MODE_STANDBY,
                )
                return
            await self.coordinator.async_control_and_refresh(
                lambda: self.coordinator.api.set_circuit_mode(
                    self._plant_id,
                    self._circuit_path,
                    OPERATION_MODE_STANDBY,
                ),
                plant_id=self._plant_id,
                circuit_path=self._circuit_path,
                mode_override=OPERATION_MODE_STANDBY,
            )
        except (HovalApiError, HovalAuthError) as err:
            raise HomeAssistantError(f"Failed to turn off fan: {err}") from err
        finally:
            self._clear_pending_percentage(request)
