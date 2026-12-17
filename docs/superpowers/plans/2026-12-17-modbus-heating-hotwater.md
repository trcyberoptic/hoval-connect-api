# Local Modbus TCP mode for Heat Pump, Heating, Hot Water, Buffer & Smart Grid — Implementation Plan

> **For agentic workers:** Implement task-by-task with TDD (failing tests first, then implementation, then `pytest` + `ruff`). Phase 1 (Tasks 1–8) is strictly **read-only** for all non-HV circuits. Do **not** begin Phase 2 (Tasks 9–12) until Phase 1 has been verified against a real Hoval heat-pump gateway and the owner approves live write testing.

**Goal:** Extend `hoval_connect`'s dependency-free local Modbus TCP layer (currently HomeVent `HV` only) to support heat generators (`BL`), heating circuits (`HK` on `WEZ` and `HKW`), domestic hot water (`WW`), buffer tanks (`PS` and direct `WPF`), and Smart Grid over the same single `HovalModbusClient` connection — in both **hybrid** (drop-in over existing cloud unique IDs) and **local-only** modes.

**Architecture:** Extract shared pure register decoders into `modbus_common.py`, add pure stdlib-only register maps and decoders in `modbus_wez.py` (WEZ `1..16` + HKW `257..272`) and `modbus_ps.py` (PS `129..144`), and introduce a unified `HovalModbusPoller` facade (sharing one `HovalModbusClient` lock/connection) that serves `HV`, `WEZ`, `HKW`, and `PS`. Generalise `coordinator.py` from HV-only topology/overlay to per-circuit-type Modbus readings and `MODBUS_BACKED_KEYS_BY_TYPE`, reviving `hk_control_state` and preserving cloud-only BL electric-heater sensors in hybrid mode.

**Tech Stack:** Python (HA ≥ 2024.11), stdlib `asyncio` / `struct`, Home Assistant DataUpdateCoordinator & entity platforms, pytest (HA stubbed via `sys.modules`), ruff.

**Spec:** `docs/superpowers/specs/2026-12-17-modbus-heating-hotwater-design.md`

## Global Constraints

- No new requirements: `manifest.json` keeps `"requirements": []`; no `pymodbus` import anywhere (`TestModbusIsDependencyFree`).
- **One TCP connection per gateway:** all circuit types share the single `HovalModbusClient` instance.
- Existing HV-only and cloud-only entries keep identical entity IDs, unique IDs (`{plant_id}_{path}_{key}` / `{plant_id}_{key}`), and cloud request counts.
- Cloud polling floor stays 15 min; `USER_AGENT` / `INTEGRATION_VERSION` untouched; no calls to `/api/telemetry-data/snapshots/live/`.
- **Phase 1 is strictly read-only for WEZ/HKW/PS:** never send FC06 to any register outside `modbus_hv.HV_WRITES` in Tasks 1–8.
- Never compute WEZ `18722+` or `27483+` register addresses with a single linear stride; use the verified lookup tables (WEZ `1→2` stride is `61` then `38`; WEZ `6`/`7` deviate by `±1` in `27483+`).
- Run tests from repo root with `python -m pytest tests/ -v`; lint unscoped with `ruff check .` and `ruff format --check .`.

## Review Focus

1. **Multi-unit WEZ quirks (WEZ 1 vs 2..8, WEZ 6 & 7 ±1 shift)** — pin every single unit in unit tests against the verified Hoval CSV addresses (Task 2).
2. **Absent sub-circuits (`HK2`/`HK3`/`SF2`/`WPF`/`31707`)** — exception 2 on one optional register must degrade only that field/circuit to `None` and be cached for `slow_ttl`, never failing the whole WEZ poll (Tasks 2 & 4).
3. **BL electric-heater preservation in hybrid mode** — hybrid must keep fetching 15-min cloud `live-values` for `BL` circuits (so `*_el_heater` entities stay alive) while overlaying Modbus fields every 30 s (Task 5).
4. **Revived `hk_control_state` continuity** — exact v1.0.18 `key`, `translation_key`, `icon`, and existing 23 state keys preserved, extended with Hoval's 3 new codes (`24`, `25`, `27`) (Task 6).
5. **Local-only setup budget (< 60 s)** — default discovery probe set (`WEZ 1`, `HV 513..528`, `PS 143`, `PS 129`, `HKW 257`) succeeds on a heat-pump-only gateway with no HV unit attached (Task 7).
6. **Phase 2 write safety** — `WW` ecoMode writes `6` (not `5`), `HK` ecoMode writes `5`; Smart Grid (`27545`) writes are refused unless `DP 38013` (`sg + 1`) reads `2` (`Systembus`); hybrid `climate`/`water_heater` `set_temperature` keeps using cloud temporary changes (Tasks 9–12).

---

## Phase 1 — Read-Only Support (BL, HK, WW, PS, WPF, AF1)

### Task 1: Shared Modbus decoders & fault-code helper (`modbus_common.py`)

**Files:**
- Create: `custom_components/hoval_connect/modbus_common.py`
- Modify: `custom_components/hoval_connect/modbus_hv.py` (re-use shared primitives, zero behaviour change)
- Test: `tests/test_modbus_common.py`, `tests/test_modbus_hv.py`

**Interfaces:**
- Produces pure helpers (stdlib only, no HA imports):
  - `decode_u8(word: int) -> int | None` (`255` → `None`)
  - `decode_u8_tenths(word: int) -> float | None` (`255` → `None`, else `round(word / 10, 1)` — for COP/JAZ)
  - `decode_s8_word(word: int) -> int | None` (sign-extended `S16` for mixer `-100..+100`; `0x8000`/`0x7FFF` → `None`)
  - `decode_s16_scaled(word: int, decimals: int) -> float | None` (`0x8000`/`0x7FFF` → `None`)
  - `decode_u32(high: int, low: int) -> int | None` (`0xFFFFFFFF` → `None`)
  - `decode_s32(high: int, low: int) -> int | None` (`0x80000000`/`0x7FFFFFFF` → `None`)
  - `decode_u32_mwh(high: int, low: int) -> float | None` (`0xFFFFFFFF` → `None`, else `round(val / 1000, 3)`)
  - `decode_s32_tenths(high: int, low: int) -> float | None` (for `WPF` `27493` and V2.39+ flow `31707`)
  - `decode_automaton_fault(word: int) -> str | None` (`255` → `"none"`, `64..127` → `"W01".."W64"`, `128..191` → `"B01".."B64"`, `192..254` → `"E01".."E63"`, else `None`)
  - `decode_error_entries(entries: list[list[int] | None] | None) -> tuple[int, ...] | None`

- [ ] **Step 1:** Write failing unit tests in `tests/test_modbus_common.py` covering every primitive, negative S16/S32/S8 values, sentinels, MWh rounding, and automaton fault boundaries (`63`, `64`, `74` → `"W11"`, `127`, `128`, `191`, `192` → `"E01"`, `254`, `255` → `"none"`).
- [ ] **Step 2:** Implement `modbus_common.py` and switch `modbus_hv.py` to import shared helpers from it.
- [ ] **Step 3:** Update `TestModbusIsDependencyFree.test_modbus_modules_make_no_cloud_calls` in `tests/test_source_contracts.py` to cover `modbus_common.py`.
- [ ] **Step 4:** Run `python -m pytest tests/test_modbus_common.py tests/test_modbus_hv.py tests/test_source_contracts.py -v` and `ruff check .`.

---

### Task 2: WEZ (`1..16`) & HKW (`257..272`) register maps and decoders (`modbus_wez.py`)

**Files:**
- Create: `custom_components/hoval_connect/modbus_wez.py`
- Test: `tests/test_modbus_wez.py`

**Interfaces:**
- Constants & lookup tables:
  - `WEZ_UNIT_IDS = range(1, 17)`, `HKW_UNIT_IDS = range(257, 273)`
  - `WEZ_BL_BASES: dict[int, int]` (8 entries for WEZ `1..8`: `18722, 18783, 18821, 18859, 18897, 18935, 18973, 19011`)
  - `WEZ_EXT_TABLE: dict[int, tuple[int, int, int]]` (16 entries `(sf2_base, wpf_reg, sg_reg)` explicitly pinning WEZ `6` → `(27833, 27843, 27894)` and WEZ `7` → `(27902, 27913, 27965)`)
  - Address helpers: `wez_main_base(u)`, `wez_hk_secondary(u, fn)`, `wez_power_base(u)`, `wez_jaz_reg(u)`, `wez_bl_base(u)`, `wez_ext_bases(u)`, `wez_error_base(u)`, `hkw_main_base(u)`, `hkw_hk_secondary(u, fn)`, `hkw_error_base(u)`, `WEZ1_FLOW_V239_REG = 31707`
  - Enums:
    - `HK_PROGRAM_BY_VALUE = {0: "standby", 1: "week1", 2: "week2", 4: "constant", 5: "ecoMode", 7: "manual", 8: "manual"}` (plus raw code preserved)
    - `WW_PROGRAM_BY_VALUE = {0: "standby", 1: "week1", 2: "week2", 4: "constant", 6: "ecoMode"}`
    - `HK_CONTROL_STATE_BY_VALUE: dict[int, str]` (all 23 v1.0.18 keys + `24`, `25`, `27`)
    - `WW_CONTROL_STATE_BY_VALUE: dict[int, str]` (`0..9, 12, 13`)
    - `SMART_GRID_MODES = ("normal", "preferred", "locked", "forced_consumption")`
    - `SMART_GRID_TRIGGERS = ("off", "input_contacts", "systembus", "available_power")`
- Frozen dataclasses:
  - `HkModbusReading` (program, normal_temp_setpoint, eco_temp_setpoint, room_temp_target, room_temp_actual, flow_temp_actual, flow_temp_target, outside_temperature, control_state, mixer_position, mixer_pump_running)
  - `WwModbusReading` (program, normal_temp_setpoint, eco_temp_setpoint, temp_target, temp_top, temp_bottom, control_state, thermal_energy_mwh)
  - `BlModbusReading` (fa_status_code, temp_target, temp_actual, return_temperature, modulation, compressor_running, fault_code, electrical_power_kw, thermal_power_kw, cop, seasonal_cop, flow_rate_lpm, buffer_temp_wpf, operating_hours, operating_hours_over_50, operation_cycles, electrical_energy_mwh, heat_energy_mwh, cooling_energy_mwh, active_errors)
  - `SmartGridModbusReading` (mode, trigger)
- Pure decoders accepting raw register slices/dicts (with `None` for any optional register that returned exception 2).

- [ ] **Step 1:** Write failing unit tests in `tests/test_modbus_wez.py`:
  - Parametrised address checks verifying every Hoval Dec 2026 YAML register for WEZ 1, plus WEZ 2, WEZ 6, WEZ 7, WEZ 8, WEZ 16, and HKW 257, 258, 272.
  - Boundary rejection for invalid unit IDs (`0`, `17`, `256`, `273`) and `fn` (`-1`, `3`).
  - Decoder tests for `HK`, `WW`, `BL`, `SmartGrid`: negative outdoor temp, `18724` `0.1 °C` scaling, negative mixer `-100..+100`, `WW` ecoMode = `6` vs `HK` ecoMode = `5`, `WPF` `S32` `0.1 °C`, `31707` vs `18741` flow fallback, unfitted `SF2`/`Raum-Ist`/`WPF` returning `None`, all fault-code bands.
- [ ] **Step 2:** Implement `custom_components/hoval_connect/modbus_wez.py`.
- [ ] **Step 3:** Add `modbus_wez.py` to `TestModbusIsDependencyFree` in `tests/test_source_contracts.py`.
- [ ] **Step 4:** Run `python -m pytest tests/test_modbus_wez.py tests/test_source_contracts.py -v` and `ruff check .`.

---

### Task 3: PS (`129..144`) register map and decoder (`modbus_ps.py`)

**Files:**
- Create: `custom_components/hoval_connect/modbus_ps.py`
- Test: `tests/test_modbus_ps.py`

**Interfaces:**
- `PS_UNIT_IDS = range(129, 145)`, `PS_DEFAULT_UNIT_ID = 143`, `PS_BLOCK_LEN = 4`
- `ps_block_base(unit_id: int) -> int` (`16516 + 62 * (unit_id - 129)`; `143` → `17384`)
- `ps_error_base(unit_id: int) -> int` (`16471 + 62 * (unit_id - 129)`; `143` → `17339`)
- `PS_CONTROL_STATE_BY_VALUE: dict[int, str]` (`0..4, 6..9`)
- `PsModbusReading` (control_state, target_temperature, temp_top, temp_bottom, active_errors)
- `decode_ps(block: list[int], errors: list[list[int] | None] | None) -> PsModbusReading`

- [ ] **Step 1:** Write failing unit tests in `tests/test_modbus_ps.py` pinning units `129`, `143` (`17384..17387`), `144`, sentinel temperatures, and all control states.
- [ ] **Step 2:** Implement `custom_components/hoval_connect/modbus_ps.py` and add to `TestModbusIsDependencyFree`.
- [ ] **Step 3:** Run `python -m pytest tests/test_modbus_ps.py tests/test_source_contracts.py -v`.

---

### Task 4: Unified gateway poller with per-circuit discovery and fast/slow tiers (`modbus_poller.py`)

**Files:**
- Create: `custom_components/hoval_connect/modbus_poller.py`
- Modify: `custom_components/hoval_connect/modbus_hv.py` (keep `HovalModbusPoller` working for existing tests/callers, or delegate to shared helpers)
- Test: `tests/test_modbus_poller.py`

**Interfaces:**
- `DiscoveredPlant` dataclass: `hv_units: list[int]`, `wez_circuits: dict[str, str]` (path → type `HK`/`WW`/`BL`), `hkw_circuits: dict[str, str]`, `ps_units: list[int]`, `wez_units: list[int]`.
- `PlantModbusSnapshot` dataclass: `circuits: dict[str, HvModbusReading | HkModbusReading | WwModbusReading | BlModbusReading | PsModbusReading | None]`, `smart_grid: dict[int, SmartGridModbusReading]`, `gateway_clock: GatewayClockRead | None`.
- `GatewayModbusPoller(client: HovalModbusClient, *, slow_ttl: float = 300.0, energy_ttl: float = 900.0)`:
  - `async discover_for_paths(paths: dict[str, str]) -> set[str]` (hybrid: probe ONLY the units named by the cloud circuit list).
  - `async discover_local(*, extended: bool = False) -> DiscoveredPlant` (default fast probe set: `WEZ 1`, `HV 513..528`, `PS 143`, `PS 129`, `HKW 257`; optional `extended=True` scans full ranges).
  - `async poll(targets: dict[str, str]) -> PlantModbusSnapshot`:
    - Resilient sub-block reads on WEZ/HKW; remembers optional registers that returned exception 2 until `slow_ttl` expires so absent `SF2`/`WPF`/`31707` are not re-polled every 30 s.
    - Reads fast blocks every tick, maintenance/error/clock/SmartGrid-trigger on `slow_ttl` (5 min), and cumulative MWh/hours/cycles/JAZ on `energy_ttl` (15 min).
    - Keeps existing HV `write()`, `invalidate_slow()`, `slow_generation()` working identically.

- [ ] **Step 1:** Write failing unit tests in `tests/test_modbus_poller.py` with `FakeClient` and `FakeTime`:
  - Hybrid `discover_for_paths` probes only units in cloud list (zero full-range scan).
  - Local `discover_local` finds a heat-pump-only plant (`WEZ 1` + `PS 143`, zero HV units) and a combined `WEZ 1` + `HKW 257` + `PS 143` + `HV 520` plant.
  - Missing `HK2`/`HK3`/`SF2`/`WPF`/`31707` (exception 2) are skipped cleanly and cached for `slow_ttl` without breaking `HK1`/`WW`/`BL`.
  - Fallback from `31707` (exception 2) to `18741` (`U16`, `0.01 L/min`) on older gateways.
  - Fast vs `slow_ttl` vs `energy_ttl` request counts verified.
  - Busy (exception 6) and transport errors propagate properly instead of falsely marking a unit absent.
- [ ] **Step 2:** Implement `modbus_poller.py` and add to `TestModbusIsDependencyFree`.
- [ ] **Step 3:** Run `python -m pytest tests/test_modbus_poller.py tests/test_modbus_hv.py -v`.

---

### Task 5: Coordinator hybrid merge, topology persistence & BL electric-heater preservation

**Files:**
- Modify: `custom_components/hoval_connect/const.py` (add `MODBUS_BACKED_KEYS_BY_TYPE`, extend `BOILER_FA_STATES` with codes `73, 96, 97, 98, 99`, add `HK_CONTROL_STATES` / `WW_CONTROL_STATES` / `PS_CONTROL_STATES`)
- Modify: `custom_components/hoval_connect/coordinator.py`
- Test: `tests/test_modbus_coordinator.py`, `tests/test_coordinator.py`

**Key details:**
- `apply_modbus_reading(circuit, reading)` handles `HvModbusReading`, `HkModbusReading`, `WwModbusReading`, `BlModbusReading`, and `PsModbusReading`, populating the exact existing `live_values` keys (`roomTempActual`, `roomTempTarget`, `outgoingTempActual`, `outgoingTempTarget`, `outsideTemperature`, `tempActual`, `tempTarget`, `returnTemperature`, `operatingHours`, `operatingHoursOver50`, `operationCycles`, `heatAmount`, `totalEnergy`, `currentEnergyOutput`, `modulation`, `faStatus`, `tempSf1Actual`, `tempSf2Actual`, `bufferTarget`, `bufferActualPF1`, `bufferActualPF2`).
- **BL electric-heater preservation (G5):** In `_async_fetch_cloud`, skip cloud `live-values` only for Modbus-served `HV`, `HK`, `WW`, `PS` circuits — keep the 15-min cloud `live-values` fetch for `BL` circuits, and in `apply_modbus_reading` only overwrite the Modbus-owned `BL` keys, leaving `operatingHoursElHeater` / `operationCyclesElHeater` / `heatAmountElHeater` / `energyElHeater` / `elHeaterActive` untouched!
- `circuit_value_available(data, circuit, key)` checks `key in MODBUS_BACKED_KEYS_BY_TYPE.get(circuit.circuit_type, frozenset())`.
- `topology_from_data` stores `{path: {"type": c.circuit_type, "name": c.name}}` for all Modbus-capable circuit types (`HV`, `HK`, `WW`, `BL`, `PS`); `data_from_topology` still accepts legacy v2.0.0 `{path: name}` (defaulting type to `HV`).
- `_async_fetch_local` creates devices/circuits for all discovered `HV`, `HK`, `WW`, `BL`, `PS` circuits (no longer failing with `"No HV unit answered"` when a heat pump answers without HV!).

- [ ] **Step 1:** Write failing coordinator tests in `tests/test_modbus_coordinator.py`:
  - Hybrid overlay for `HK`, `WW`, `BL`, `PS` preserves cloud-only fields (esp. BL `*_el_heater` keys!) while updating Modbus fields every tick.
  - Hybrid cloud-down keeps Modbus-backed `HK`/`WW`/`BL`/`PS` keys available while BL `*_el_heater` keys go unavailable.
  - Gateway failure blanks only Modbus-backed keys (no silent fallback to stale cloud live-values).
  - Stored topology round-trip supports both legacy `{path: name}` (HV) and new `{path: {"type", "name"}}` formats.
  - Local-only mode boots cleanly with a heat-pump-only gateway (zero HV units).
- [ ] **Step 2:** Implement the changes in `const.py` and `coordinator.py`.
- [ ] **Step 3:** Run `python -m pytest tests/test_modbus_coordinator.py tests/test_coordinator.py tests/test_coordinator_runtime.py -v`.

---

### Task 6: Sensors, binary sensors, revived `hk_control_state`, and translations

**Files:**
- Modify: `custom_components/hoval_connect/sensor.py`
- Modify: `custom_components/hoval_connect/binary_sensor.py`
- Modify: `custom_components/hoval_connect/strings.json`
- Modify: `custom_components/hoval_connect/translations/en.json`
- Modify: `custom_components/hoval_connect/translations/de.json`
- Test: `tests/test_modbus_entities.py`, `tests/test_source_contracts.py`

**Entities added/revived (Phase 1, read-only):**
- **Revived (`HK`, Modbus-only):** `hk_control_state` (exact v1.0.18 key, `SensorDeviceClass.ENUM`, `icon="mdi:state-machine"`, all 23 v1.0.18 states + `away_heating`, `away_cooling`, `smart_grid_preferred_cooling`). Update `_remove_retired_sensors()` so `hk_control_state` is retained when Modbus is configured.
- **New `HK` (Modbus-only):** `hk_mixer_position` (`%`, diagnostic) + binary sensor `hk_mixer_pump` (`BinarySensorDeviceClass.RUNNING`).
- **New `WW` (Modbus-only):** `ww_control_state` (enum), `ww_thermal_energy` (`MWh`, `ENERGY`, `TOTAL_INCREASING`).
- **New `BL` (Modbus-only):** `bl_electrical_power` (`kW`, `POWER`), `bl_cooling_energy` (`MWh`, `ENERGY`, `TOTAL_INCREASING`), `bl_cop` (`measurement`), `bl_seasonal_cop` (JAZ, `measurement`), `bl_flow_rate` (`L/min`, `VOLUME_FLOW_RATE`), `bl_fault_code` (diagnostic string/enum), `bl_buffer_temp_wpf` (`°C`, `exists_fn` when fitted), + binary sensor `bl_compressor_running` (`BinarySensorDeviceClass.RUNNING`).
- **Updated `BL` (cloud + Modbus):** extend `bl_fa_status` options & translations with the 5 new Hoval Dec 2026 codes (`flow_source_circuit`, `electrical_power_limit`, `compressor_oil_preheat`, `cold_start`, `machine_not_configured`).
- **New `PS` (Modbus-only):** `ps_control_state` (enum).
- **New plant-level (Modbus-only, diagnostic):** `smart_grid_mode` (enum, read-only in Phase 1, with `trigger` attribute from `DP 38013`).

- [ ] **Step 1:** Write failing tests in `tests/test_modbus_entities.py` (including pinning the revived `hk_control_state` against v1.0.18, hassfest snake_case state-key validation, enum options == translation state keys across `strings.json`/`en.json`/`de.json`, `exists_fn` gating for `bl_buffer_temp_wpf` and `ww_temp_bottom`, and local-only vs hybrid availability).
- [ ] **Step 2:** Implement entity descriptions in `sensor.py`, `binary_sensor.py`, and translations in `strings.json`, `translations/en.json`, `translations/de.json`.
- [ ] **Step 3:** Update `TestNoRawDatapoints.test_retired_sensors_have_no_description_or_translation` in `tests/test_source_contracts.py` (now all retired sensors are revived by Modbus when Modbus is active, and still cleaned up on cloud-only entries!).
- [ ] **Step 4:** Run `python -m pytest tests/test_modbus_entities.py tests/test_source_contracts.py -v`.

---

### Task 7: Config flow & options flow update for non-HV gateways

**Files:**
- Modify: `custom_components/hoval_connect/config_flow.py`
- Modify: `custom_components/hoval_connect/strings.json`, `translations/en.json`, `translations/de.json`
- Test: `tests/test_config_flow.py`

**Details:**
- `_validate_modbus_gateway()` calls `GatewayModbusPoller(client).discover_local()` instead of `HovalModbusPoller(client).discover()`, so a heat-pump-only gateway (no HomeVent) passes setup instead of failing with `modbus_no_units`.
- Update error message copy (`modbus_no_units`) from "No HomeVent unit answered" to "No supported Hoval unit answered" (EN/DE).
- Ensure `MODBUS_VALIDATION_TIMEOUT_S = 60` still bounds the default probe set comfortably.

- [ ] **Step 1:** Write failing config-flow tests in `tests/test_config_flow.py` for a heat-pump-only gateway (`WEZ 1` answers, zero `HV` units) and an empty gateway (`modbus_no_units`).
- [ ] **Step 2:** Update `config_flow.py` and translations.
- [ ] **Step 3:** Run `python -m pytest tests/test_config_flow.py -v`.

---

### Task 8: Phase 1 documentation & live read-only verification

**Files:**
- Modify: `README.md`, `CHANGELOG.md` (when preparing a release)

- [ ] **Step 1:** Update `README.md` Local Modbus TCP section (scope expanded from HV-only to HV + BL/HK/WW/PS read-only, plus note on Hoval's official YAML and the 1-client gateway limit).
- [ ] **Step 2:** Run full test suite (`python -m pytest tests/ -v`) and lint (`ruff check .`, `ruff format --check .`).
- [ ] **Step 3:** Verify Phase 1 live (read-only FC03 only) against a real Hoval heat-pump gateway and record answers to the Open items in the design spec (contiguous reads, sentinels, `18724` scaling, `1.10.1` vs `1.10.0`, `31707` vs `18741`).

---

## Phase 2 — Verified Writes (Gated on Live Heat-Pump Consent & Verification)

> **Gate:** Do not execute Tasks 9–12 until a real Hoval heat pump has been read in Task 8 and the owner/tester consents to live FC06 write verification.

### Task 9: Validated write tables in `modbus_wez.py`

**Files:**
- Modify: `custom_components/hoval_connect/modbus_wez.py`, `custom_components/hoval_connect/modbus_poller.py`
- Test: `tests/test_modbus_wez.py`, `tests/test_modbus_poller.py`

**Write validation rules:**
- `HK` (`WEZ` & `HKW`):
  - `program` (`DP 3050`): `{0, 1, 2, 4, 5}` (standby, week1, week2, constant, ecoMode)
  - `normal_temp` (`DP 3051`): `100..300` (10.0–30.0 °C in tenths, `int`)
  - `eco_temp` (`DP 3053`): `50..200` (5.0–20.0 °C in tenths, `int`)
- `WW` (`WEZ`):
  - `program` (`DP 5050`): `{0, 1, 2, 4, 6}` (**ecoMode = 6**, validated against bitmask `0x57`)
  - `normal_temp` (`DP 5051`): `100..700` (10.0–70.0 °C in tenths, `int`)
  - `eco_temp` (`DP 5086`): `10..70` (whole °C, `U8`)
- `Smart Grid` (`WEZ`, `DP 38012`): `{0, 1, 2, 3}` — **refused unless `DP 38013` (`sg + 1`) reads `2` (`Systembus`)**!
- Every write performs FC06 + read-back verification (matching `modbus_hv.py`), rejecting `bool`/`float`/out-of-range before touching the wire.

- [ ] **Step 1:** Write failing validation and read-back tests (specifically asserting `WW` rejects `5` and accepts `6`, and Smart Grid rejects writes when trigger ≠ `2`).
- [ ] **Step 2:** Implement write helpers and `async_wez_write` in `modbus_wez.py` / `modbus_poller.py` / `coordinator.py`.
- [ ] **Step 3:** Run `python -m pytest tests/test_modbus_wez.py tests/test_modbus_poller.py -v`.

---

### Task 10: Route `select`, `climate`, `water_heater`, and `number` controls for HK & WW

**Files:**
- Modify: `custom_components/hoval_connect/select.py`, `climate.py`, `water_heater.py`, `number.py`
- Modify: `strings.json`, `translations/en.json`, `translations/de.json`
- Test: `tests/test_entity_controls.py`, `tests/test_modbus_entities.py`

**Routing rules (mirroring HV):**
- `HovalProgramSelect`: routes `HK` (`ecoMode → 5`) and `WW` (`ecoMode → 6`) program changes to Modbus when `circuit.modbus is not None`.
- `HovalClimate` (`HK`):
  - `async_set_hvac_mode`: writes `DP 3050` (`off → 0`, `heat → 4`, `auto → resume week1/week2`) over Modbus when served by Modbus.
  - `async_set_temperature`: **hybrid** keeps cloud temporary change (never falls back silently to permanent write!); **local-only** writes `DP 3051` (`Normal-Raumtemperatur`, `round(temp * 10)`).
  - `native_current_temperature`: uses `roomTempActual` (`DP 1`) when fitted; `None` if unfitted (never fakes `Raum-Soll` as current temperature).
- `HovalWaterHeater` (`WW`):
  - `async_set_operation_mode`: writes `DP 5050` (`off → 0`, `heat_pump → resume week1/week2`) over Modbus when served by Modbus.
  - `async_set_temperature`: **hybrid** keeps cloud temporary change until midnight; **local-only** writes `DP 5051` (`Normal-Warmwassertemperatur`, `round(temp * 10)`).
- `number.py`: adds `EntityCategory.CONFIG` setpoint numbers for Modbus-served `HK` (`normal_temp_setpoint` `10..30 °C` step `0.5`, `eco_temp_setpoint` `5..20 °C` step `0.5`) and `WW` (`normal_temp_setpoint` `10..70 °C` step `0.5`, `eco_temp_setpoint` `10..70 °C` step `1`).

- [ ] **Step 1:** Write failing control-routing tests in `tests/test_entity_controls.py` covering hybrid vs local-only `climate`, `water_heater`, `select`, and `number` (including verifying hybrid never silently writes `DP 3051`/`DP 5051` when cloud fails!).
- [ ] **Step 2:** Implement routing and new number descriptions + translations.
- [ ] **Step 3:** Run `python -m pytest tests/test_entity_controls.py tests/test_modbus_entities.py -v`.

---

### Task 11: Smart Grid control (`select` on WEZ plant)

**Files:**
- Modify: `custom_components/hoval_connect/select.py`, `strings.json`, `translations/en.json`, `translations/de.json`
- Test: `tests/test_entity_controls.py`, `tests/test_modbus_entities.py`

- [ ] **Step 1:** Write failing tests verifying a `HovalSmartGridSelect` (`normal`, `preferred`, `locked`, `forced_consumption`) is created only when a WEZ unit answers `DP 38012/38013` with `trigger == "systembus"`, and raises a clear `HomeAssistantError` if the trigger changes away from `systembus` before a write.
- [ ] **Step 2:** Implement `HovalSmartGridSelect` and translations.
- [ ] **Step 3:** Run `python -m pytest tests/test_entity_controls.py tests/test_modbus_entities.py -v`.

---

### Task 12: Live write verification & final validation

- [ ] **Step 1:** With explicit owner/tester consent on a real Hoval heat pump, test one benign write per register (`1478`, `1481`, `1496`, `1497`, `27545`), verify read-back AND physical TopTronic E panel reflection, and restore original values.
- [ ] **Step 2:** Update `README.md` and `CHANGELOG.md`.
- [ ] **Step 3:** Run full `python -m pytest tests/ -v`, `ruff check .`, `ruff format --check .`.
