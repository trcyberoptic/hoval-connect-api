"""Binary sensor platform for Hoval Connect."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HovalConnectConfigEntry, circuit_device_info, plant_device_info
from .const import CIRCUIT_TYPE_HV, PRE_FILTER_CLEANING_CODE
from .coordinator import (
    SIGNAL_NEW_CIRCUITS,
    HovalCircuitData,
    HovalDataCoordinator,
    HovalPlantData,
    circuit_value_available,
    hv_connections,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HovalConnectConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Hoval binary sensor entities."""
    coordinator = entry.runtime_data.coordinator
    known: set[str] = set()

    def _add_new() -> None:
        entities: list[BinarySensorEntity] = []
        for plant_id, plant_data in coordinator.data.plants.items():
            uid_online = f"{plant_id}_online"
            uid_error = f"{plant_id}_error"
            if uid_online not in known:
                known.add(uid_online)
                entities.append(HovalPlantOnline(coordinator, plant_id, plant_data))
            if uid_error not in known:
                known.add(uid_error)
                entities.append(HovalPlantError(coordinator, plant_id, plant_data))
            for path, circuit in plant_data.circuits.items():
                if circuit.circuit_type == CIRCUIT_TYPE_HV:
                    cloud, modbus = hv_connections(coordinator, plant_id, path)
                    for source, status in (("cloud", cloud), ("modbus", modbus)):
                        uid = f"{plant_id}_{path}_{source}_connected"
                        if status is not None and uid not in known:
                            known.add(uid)
                            entities.append(HovalConnection(coordinator, plant_id, circuit, source))
                uid_tc = f"{plant_id}_{path}_temporary_change"
                if not coordinator.is_local and uid_tc not in known:
                    known.add(uid_tc)
                    entities.append(HovalTemporaryChange(coordinator, plant_id, path, circuit))
                uid_aq = f"{plant_id}_{path}_air_quality_guided"
                if circuit.circuit_type == CIRCUIT_TYPE_HV and uid_aq not in known:
                    known.add(uid_aq)
                    entities.append(HovalAirQualityGuided(coordinator, plant_id, path, circuit))
                uid_pf = f"{plant_id}_{path}_pre_filter_cleaning_due"
                if circuit.circuit_type == CIRCUIT_TYPE_HV and uid_pf not in known:
                    known.add(uid_pf)
                    entities.append(HovalPreFilterCleaningDue(coordinator, plant_id, path, circuit))
        if entities:
            async_add_entities(entities)

    _add_new()

    @callback
    def _on_new_circuits() -> None:
        _add_new()

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_CIRCUITS, _on_new_circuits))


class HovalConnection(CoordinatorEntity[HovalDataCoordinator], BinarySensorEntity):
    """Keep each control route visible even when the fan is unavailable."""

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: HovalDataCoordinator,
        plant_id: str,
        circuit: HovalCircuitData,
        source: str,
    ) -> None:
        super().__init__(coordinator)
        self._plant_id = plant_id
        self._path = circuit.path
        self._source = source
        self._attr_translation_key = f"{source}_connected"
        self._attr_unique_id = f"{plant_id}_{self._path}_{self._attr_translation_key}"
        self._attr_device_info = circuit_device_info(coordinator, plant_id, circuit)

    @property
    def available(self) -> bool:
        """A failed poll is a connectivity result, even without fresh measurements."""
        return self.coordinator.data is not None

    @property
    def is_on(self) -> bool | None:
        cloud, modbus = hv_connections(self.coordinator, self._plant_id, self._path)
        return cloud if self._source == "cloud" else modbus


class HovalPlantOnline(CoordinatorEntity[HovalDataCoordinator], BinarySensorEntity):
    """Binary sensor for plant online status."""

    _attr_has_entity_name = True
    _attr_translation_key = "plant_online"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(
        self,
        coordinator: HovalDataCoordinator,
        plant_id: str,
        plant_data: HovalPlantData,
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self._plant_id = plant_id
        self._attr_unique_id = f"{plant_id}_online"
        self._attr_device_info = plant_device_info(plant_data)

    @property
    def available(self) -> bool:
        """Return if entity is available (cloud-fed unless running local-only)."""
        return super().available and (self.coordinator.data.cloud_ok or self.coordinator.is_local)

    @property
    def is_on(self) -> bool | None:
        """Return true if the plant is online."""
        plant = self.coordinator.data.plants.get(self._plant_id)
        if plant is None:
            return None
        return plant.is_online


class HovalPlantError(CoordinatorEntity[HovalDataCoordinator], BinarySensorEntity):
    """Binary sensor for plant error status."""

    _attr_has_entity_name = True
    _attr_translation_key = "plant_error"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(
        self,
        coordinator: HovalDataCoordinator,
        plant_id: str,
        plant_data: HovalPlantData,
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self._plant_id = plant_id
        self._attr_unique_id = f"{plant_id}_error"
        self._attr_device_info = plant_device_info(plant_data)

    @property
    def available(self) -> bool:
        """Return if entity is available (cloud-fed unless running local-only)."""
        return super().available and (self.coordinator.data.cloud_ok or self.coordinator.is_local)

    @property
    def is_on(self) -> bool | None:
        """Return true if the plant has an active error; None without event data."""
        plant = self.coordinator.data.plants.get(self._plant_id)
        if plant is None:
            return None
        # A plant that stays offline comes back without its events, and "off"
        # would then hide an open error. Local-only errors come from Modbus.
        if not (plant.has_error or plant.events_known or self.coordinator.is_local):
            return None
        return plant.has_error


class HovalTemporaryChange(CoordinatorEntity[HovalDataCoordinator], BinarySensorEntity):
    """Whether a temporary change (boost / override) is running on this circuit.

    The cloud reports the override itself, so automations that start one do not
    need to remember that they did — this replaces the input_boolean/input_datetime
    bookkeeping the bundled summer-boost Blueprint used to require.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "temporary_change"
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(
        self,
        coordinator: HovalDataCoordinator,
        plant_id: str,
        circuit_path: str,
        circuit_data: HovalCircuitData,
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self._plant_id = plant_id
        self._circuit_path = circuit_path
        self._attr_unique_id = f"{plant_id}_{circuit_path}_temporary_change"
        self._attr_device_info = circuit_device_info(coordinator, plant_id, circuit_data)

    @property
    def _circuit(self) -> HovalCircuitData | None:
        plant = self.coordinator.data.plants.get(self._plant_id)
        if plant is None:
            return None
        return plant.circuits.get(self._circuit_path)

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return super().available and circuit_value_available(
            self.coordinator.data, self._circuit, "temporary_change"
        )

    @property
    def is_on(self) -> bool | None:
        """Return true while an override is active."""
        circuit = self._circuit
        if circuit is None:
            return None
        return circuit.temporary_change_end is not None

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        """Expose the override's target value and type while one is running."""
        circuit = self._circuit
        if circuit is None or circuit.temporary_change_end is None:
            return None
        return {
            "value": circuit.temporary_change_value,
            "type": circuit.temporary_change_type,
            "end": circuit.temporary_change_end,
        }


class HovalAirQualityGuided(CoordinatorEntity[HovalDataCoordinator], BinarySensorEntity):
    """Whether the ventilation is guided by air quality (HV only).

    Read from `airQuality.isAirQualityGuided` on the circuit list. It replaced
    the raw datapoint 39600 when Hoval asked for snapshots/live to go (#24).
    """

    _attr_has_entity_name = True
    _attr_translation_key = "air_quality_guided"
    _attr_icon = "mdi:air-filter"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: HovalDataCoordinator,
        plant_id: str,
        circuit_path: str,
        circuit_data: HovalCircuitData,
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self._plant_id = plant_id
        self._circuit_path = circuit_path
        self._attr_unique_id = f"{plant_id}_{circuit_path}_air_quality_guided"
        self._attr_device_info = circuit_device_info(coordinator, plant_id, circuit_data)

    @property
    def _circuit(self) -> HovalCircuitData | None:
        plant = self.coordinator.data.plants.get(self._plant_id)
        if plant is None:
            return None
        return plant.circuits.get(self._circuit_path)

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return super().available and circuit_value_available(
            self.coordinator.data, self._circuit, "air_quality_guided"
        )

    @property
    def is_on(self) -> bool | None:
        """Return true while air quality guides the ventilation."""
        circuit = self._circuit
        return None if circuit is None else circuit.is_air_quality_guided


class HovalPreFilterCleaningDue(CoordinatorEntity[HovalDataCoordinator], BinarySensorEntity):
    """Whether the unit shows its pre-filter cleaning reminder (HV only, issue #31).

    A Modbus-served circuit reads the unit's active error codes, which clear
    within minutes of the acknowledge; any other circuit uses the cloud's open
    plant events.

    ponytail: cloud events are matched on the code alone, so with several HV
    units in one plant all of them show due. Match on `sourcePath` once its
    format is known.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "pre_filter_cleaning_due"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_icon = "mdi:air-filter"

    def __init__(
        self,
        coordinator: HovalDataCoordinator,
        plant_id: str,
        circuit_path: str,
        circuit_data: HovalCircuitData,
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self._plant_id = plant_id
        self._circuit_path = circuit_path
        self._attr_unique_id = f"{plant_id}_{circuit_path}_pre_filter_cleaning_due"
        self._attr_device_info = circuit_device_info(coordinator, plant_id, circuit_data)

    @property
    def _circuit(self) -> HovalCircuitData | None:
        plant = self.coordinator.data.plants.get(self._plant_id)
        if plant is None:
            return None
        return plant.circuits.get(self._circuit_path)

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return super().available and circuit_value_available(
            self.coordinator.data, self._circuit, "pre_filter_cleaning_due"
        )

    @property
    def is_on(self) -> bool | None:
        """Return true while the reminder is open; None while its source is unknown."""
        plant = self.coordinator.data.plants.get(self._plant_id)
        circuit = self._circuit
        if plant is None or circuit is None:
            return None
        if circuit.modbus is not None:
            errors = circuit.modbus.active_errors
            return None if errors is None else PRE_FILTER_CLEANING_CODE in errors
        if not plant.events_known:
            return None
        return any(
            event is not None and event.is_active and event.code == PRE_FILTER_CLEANING_CODE
            for event in (*plant.events, plant.latest_event)
        )
