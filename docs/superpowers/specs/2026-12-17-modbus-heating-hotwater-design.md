# Local Modbus TCP mode for Heat Pump, Heating, Hot Water, Buffer & Smart Grid — design

Date: 2026-12-17. Status: draft, awaiting owner review.

## Intent and why

Version 2.0.0 added local Modbus TCP support for **HomeVent (HV)** ventilation units behind the TopTronic E gateway (`TTE-GW`), leaving heating circuits (`HK`), domestic hot water (`WW`), heat generators (`BL`), and buffer tanks (`PS`) cloud-only because only an HV unit could be verified live at the time.

On 2026-12-15 Hoval published official *Hoval Integrate – Home Assistant* YAML templates (Art.-Nr. `4222955`, `LIESMICH.txt` dated `2026-12-05`, tested against Home Assistant `2026.12.0` and TTE-GW firmware `≥ V2.39`). Those templates confirm the exact Modbus TCP registers, scaling, status-code mappings, and writable registers for a Hoval heat pump plant (`BL`, `HK`, `WW`, `PS` / `WPF`, and Smart Grid `Vorzugsbetrieb`).

Running Hoval's YAML alongside `hoval_connect`'s local Modbus mode is **not possible**: the TTE-GW gateway serves **only one Modbus TCP client at a time** (measured). A user with both a heat pump and a HomeVent must therefore either give up local HV support or give up local heat-pump data unless one client handles all circuit types.

Extending `hoval_connect`'s own Modbus layer to cover `WEZ` (`BL`/`HK`/`WW`/`WPF`/`AF1`/Smart Grid), `HKW` (extension `HK`), and `PS` brings:

- **One shared Modbus TCP client** (`HovalModbusClient`) serving HV + heating + hot water + buffer simultaneously.
- **Automatic multi-unit CAN addressing** (WEZ `1..16`, HKW `257..272`, PS `129..144`, HV `513..528`), rather than Hoval's hardcoded factory-default YAML (`WEZ 1`, `PS 143`, `HV 520`, no HKW).
- **Drop-in hybrid continuity**: existing cloud entity unique IDs (`{plant_id}_{unit}.{fg}.{fn}_{key}`), history, and long-term statistics stay intact, while fast live values come locally every 30 s and cloud-only features (temporary changes, program names, electric-heater counters, weather, events) remain available at Hoval's 15-minute cadence.
- **Revival of `hk_control_state`** (datapoint `2051`), the last remaining sensor retired in v1.1.0 (#24), plus heat-pump metrics the cloud API does not expose at all (COP, JAZ, flow rate, electrical power, Smart Grid).

## Phased rollout (safety-first)

Writing blindly to a heating system or heat pump without live verification is risky (the same principle that kept heating out of v2.0.0). The work is therefore split into two explicit phases:

- **Phase 1 — Read-only (no heating writes):** Discovery, batched FC03 polling, hybrid overlay, and local-only sensor/status support for `WEZ` (`BL`, `HK`, `WW`, `AF1`, `WPF`), `HKW` (`HK`), and `PS`. Zero FC06 writes outside existing HV registers. Safe to ship once verified against a single real heat-pump read dump.
- **Phase 2 — Verified writes (gated on live heat-pump consent/testing):** Program select (`Betriebswahl`) and HVAC/operation mode switching for `HK` and `WW`, persistent normal/eco setpoint `number` entities, local-only `climate`/`water_heater` setpoint writes (preserving cloud temporary changes in hybrid mode), and opt-in Smart Grid control (`Vorzugsbetrieb` / mode select, gated on controller parameter `Auslöser Smart Grid Funktion == Systembus`).

## Goals

- **G1 Drop-in hybrid for BL, HK, WW, PS.** Existing cloud entries with a Modbus gateway discover and overlay `BL`, `HK`, `WW`, and `PS` circuits matching their cloud paths (`<unit>.<fg>.<fn>`). Unique IDs and entity IDs never change.
- **G2 Local-only heat-pump & combined plants.** A local-only entry (no Hoval account) can run a heat-pump-only plant (no HV required!) or a combined WP + HV plant, creating devices and entities for every answering `BL`, `HK`, `WW`, `PS`, and `HV` circuit.
- **G3 Revive `hk_control_state` (DP `2051`).** Restore under its exact v1.0.18 unique ID, translation key, and state keys (extended with Hoval's Dec 2026 codes `24`, `25`, `27`). Skip deleting it in `_remove_retired_sensors()` once Modbus serves HK circuits.
- **G4 Expose Hoval-confirmed heat-pump & storage metrics.** COP, JAZ, flow rate, current electrical power, thermal cooling & DHW energy totals, mixer position, mixer-pump state, compressor running signal, controller fault code (`Wxx`/`Bxx`/`Exx`), WW/PS control status, and direct `WPF` buffer temperature.
- **G5 Keep cloud-only BL electric-heater sensors alive in hybrid mode.** Electric-heater datapoints (`operatingHoursElHeater`, `operationCyclesElHeater`, `heatAmountElHeater`, `energyElHeater`, `elHeaterActive`) do not exist in the TTE-GW Modbus register map; hybrid mode must keep them working instead of accidentally dropping them by skipping BL `live-values`.
- **G6 One TCP client, bounded polling.** All circuit types share `HovalModbusClient` and its request lock; fast live blocks poll at the Modbus interval (default 30 s) while cumulative counters (MWh, operating hours, cycles, JAZ, error histories) poll on a slow cadence (5–15 min).
- **G7 Phase 2 safe writes.** Every writable register validated against documented bounds/bitmasks, read back after FC06, never altering hybrid cloud temporary-change semantics.

## Non-goals

- `SOL`, `SOLB`, `FRIWA`, `MWA`, `GLT` circuit types (same modular pattern can add them later).
- Modbus RTU (RS485).
- Emulating cloud temporary changes (time-bounded overrides with auto-revert) locally over Modbus.
- Writing `Raum-Ist` (DP `1`, external room sensor feed) over Modbus.
- Shipping the 4.3 MB `TTE-GW-Modbus-datapoints-german.csv` inside the component; ship only the minimal verified offset tables/formulas.
- Adding `pymodbus` or any third-party package (`manifest.json` keeps `"requirements": []`).

## Anti-goals (would be a failure even if it works)

- Changing any existing unique ID, entity ID, or behaviour of cloud-only or HV-only setups.
- Opening a second TCP connection to the gateway.
- Writing to any `HK`, `WW`, `BL`, `PS`, or Smart Grid register in Phase 1.
- Assuming a constant arithmetic stride across `WEZ 1..16` for the `18722+` or `27483+` blocks (WEZ `1→2` jumps by 61 then 38; WEZ `6` and `7` deviate by ±1 in the `27483+` block — a naive formula would address the wrong registers and risk writing to the wrong datapoint in Phase 2!).
- Trusting the CSV's `Decimal = 0` typo on register `18724` (`Wärmeerzeuger-Soll`, `max = 1000`): Hoval's official YAML confirms `scale: 0.1` (`°C`), matching `18744` (`FN=0`, `Decimal = 1`).
- Increasing cloud API requests or touching `USER_AGENT` / `INTEGRATION_VERSION`.

## Verified facts (cross-checked: Hoval Dec 2026 YAML × `TTE-GW-Modbus-datapoints-german.csv`)

1. **Circuit path alignment (`<UnitId>.<FunctionGroup>.<FunctionNumber>`):**
   - `HV`: `{513..528}.50.0` (existing)
   - `HK` on `WEZ`: `{1..16}.1.{0,1,2}` (up to 3 circuits per WEZ; factory default HC1 = `1.1.0`, HC2 = `1.1.1`)
   - `HK` on `HKW`: `{257..272}.1.{0,1,2}` (up to 3 circuits per HKW extension module)
   - `WW` on `WEZ`: `{1..16}.2.0` (factory default `1.2.0`)
   - `BL` on `WEZ`: `{1..16}.10.1` (primary heat generator; `FN=0` registers also exist on `18743..18759`, see Open)
   - `PS`: `{129..144}.21.0` (factory default **`143.21.0`**, NOT `129.21.0`!)
   - `WEZ` plant-level (`FG=0, FN=0`): `AF1` (`1477`), `Smart Grid` (`27545`), `Smart Grid trigger` (`27546`)
2. **Non-linear strides on `WEZ` (verified across all 16 units in the CSV):**
   - **WEZ Main block** (`1477..1535`, 59 registers): **exact linear stride `133`** (`base(u) = 1477 + 133 * (u - 1)` for `u ∈ 1..16`, 0 mismatches across all 32 tested datapoints × 16 units). Error history starts at `base(u) + 88` (`1565 + 133 * (u - 1)`), 5 entries × 9 registers.
   - **WEZ HK secondary registers** (`Vorlauf-Soll`, `Mischer`, `Pumpe`): **exact linear stride `3`** per WEZ + `fn` (`fn ∈ {0, 1, 2}`):
     - `Vorlauf-Soll` (`DP 1002`): `19562 + 3 * (u - 1) + fn`
     - `Mischer` (`DP 1021`, `S8` sign-extended to `S16`, `-100..+100`): `19658 + 3 * (u - 1) + fn`
     - `Pumpe` (`DP 1020`, `U8`, `0/1`): `19706 + 3 * (u - 1) + fn`
   - **WEZ BL block** (`FG=10, FN=1`, `DP 2053..8`, 21 registers): exists for **`WEZ 1..8` only**, **non-linear between WEZ 1 and WEZ 2** (WEZ 1 carries 23 extra `FG=3` plant registers at `18760..18782`):
     - Lookup table: `WEZ_BL_BASES = {1: 18722, 2: 18783, 3: 18821, 4: 18859, 5: 18897, 6: 18935, 7: 18973, 8: 19011}` (identical offsets `0..20` within every entry).
   - **WEZ Power / Electric Energy block** (`DP 23002, 23003, 23009`, 4 registers): **exact linear stride `4`** (`25611 + 4 * (u - 1)` for `u ∈ 1..16`).
   - **WEZ JAZ** (`FG=10, FN=0, DP 23008`, 1 register): **exact linear stride `1`** (`27467 + (u - 1)` for `u ∈ 1..16`).
   - **WEZ Extended block** (`WW SF2`, thermal energy totals, `COP`, `WPF`, `Smart Grid`, `Smart Grid trigger`): **non-uniform around WEZ 6 & 7!** Must use a 16-entry lookup table of `(sf2_base, wpf_reg, sg_reg)`:
     - `u = 1`: `(27483, 27493, 27545)`
     - `u = 2`: `(27553, 27563, 27615)`
     - `u = 3`: `(27623, 27633, 27685)`
     - `u = 4`: `(27693, 27703, 27755)`
     - `u = 5`: `(27763, 27773, 27825)`
     - `u = 6`: `(27833, 27843, 27894)` ← `sg` is `+61`, not `+62`!
     - `u = 7`: `(27902, 27913, 27965)` ← `sf2_base` is `-1`, `wpf` is `+11`, `sg` is `+63`!
     - `u = 8..16`: `(27973 + 70*(u-8), 27983 + 70*(u-8), 28035 + 70*(u-8))`
     - Within `sf2_base`: `+0` SF2, `+1..2` Heat MWh, `+3..4` Cool MWh, `+5..6` WW MWh, `+7` COP — identical offsets on all 16 units. `Smart Grid trigger` (`DP 38013`) is `sg_reg + 1` on all 16 units (including WEZ 6 and 7).
   - **WEZ V2.39+ Flow rate (`Aktueller Volumenstrom`):** Register `31707..31708` (`S32`, `0.1 L/min`) is confirmed in Hoval's Dec 2026 YAML for `WEZ 1` (absent from the older CSV, which ends at `30571`). Older gateways have `DP 21105` at `bl_base + 19` (`18741` on WEZ 1, `U16`, `0.01 L/min`). Read `31707` (2 regs) for `WEZ 1`; on exception 2, fall back to `bl_base + 19` (`18741`) if valid.
3. **Linear strides on `HKW (257..272)` and `PS (129..144)`:**
   - **HKW Main block**: `base(u) = 3705 + 94 * (u - 257)` (`u ∈ 257..272`), error history at `base(u) + 49`.
   - **HKW Secondary registers** (`fn ∈ {0, 1, 2}`): `Vorlauf-Soll` = `23483 + 3*(u-257) + fn`, `Mischer` = `19986 + 3*(u-257) + fn`, `Pumpe` = `20034 + 3*(u-257) + fn`.
   - **PS Buffer block**: `base(u) = 16516 + 62 * (u - 129)` (`u ∈ 129..144`; factory default `143` → `17384..17387`), 4 contiguous registers: `+0` Status (`DP 23082`), `+1` Soll (`DP 1015`), `+2` PF1 top (`DP 15`), `+3` PF2 bottom (`DP 17`). Error history at `16471 + 62 * (u - 129)`.
4. **Updated status enumerations from Hoval's Dec 2026 YAML:**
   - **`BOILER_FA_STATES` (`DP 20051`, reg `18723`):** Hoval adds 5 codes missing from `const.py`: `73` (`flow_source_circuit` / *Durchfluss WQ/GW-Kreis*), `96` (`electrical_power_limit` / *Elektrische Leistungsbegrenzung*), `97` (`compressor_oil_preheat` / *Kompressoröl vorheizen*), `98` (`cold_start` / *Kaltstart*), `99` (`machine_not_configured` / *Maschine nicht konfiguriert*).
   - **`HK_CONTROL_STATES` (`DP 2051`, reg `1501..1503`):** All 23 v1.0.18 codes match, plus 3 new codes in Hoval's Dec 2026 YAML: `24` (`away_heating` / *Abwesend Heizbetrieb*), `25` (`away_cooling` / *Abwesend Kühlbetrieb*), `27` (`smart_grid_preferred_cooling` / *Vorzugsbetrieb Smart Grid Kühlen*; `26` stays `smart_grid_preferred` so existing history keeps its key).
   - **`WW_CONTROL_STATES` (`DP 2052`, reg `1504`):** `0` off, `1` normal charging, `2` comfort charging, `3` forced throttling, `4` forced charging, `5` fault, `6` hot water draw active, `7` warning, `8` reduced charging, `9` frost protection (new in Hoval Dec 2026 YAML), `12` Smart Grid preferred, `13` Smart Grid forced consumption.
   - **`PS_CONTROL_STATES` (`DP 23082`, reg `17384`):** `0` off / no demand, `1` demand temp low, `2` charging, `3` target met / post-run, `4` target met, `6` forced energy, `7` skimming, `8` Smart Grid preferred, `9` Smart Grid forced consumption.
   - **Automaton fault code (`DP 27`, reg `1534`, `U8`):** `255` = no fault (`"none"` / `None` error), `64..127` = `W01..W64` (`code - 63`), `128..191` = `B01..B64` (`code - 127`), `192..254` = `E01..E63` (`code - 191`).
   - **Operating selection (`Betriebswahl`) difference between HK and WW:**
     - `HK` (`DP 3050`): `0` standby, `1` week1, `2` week2, `4` constant, **`5` ecoMode**, `7` manual heating, `8` manual cooling.
     - `WW` (`DP 5050`, bitmask `0x57`): `0` standby, `1` week1, `2` week2, `4` constant, **`6` ecoMode** (**not 5!**).

## Register maps (unit 1 / 257 / 143 shown)

### WEZ 1 main & secondary (`HK`, `WW`, `BL`, `AF1`)

| Area / Offset | WEZ 1 Reg | Circuit | DP | Type | Scale | W | Maps to (Phase) |
|---|---:|---|---|---|---|---|---|
| `main + 0` | 1477 | plant / HK | 0 | S16 | 0.1 °C | no | `outside_temperature` on WEZ HK circuits (P1) |
| `main + 1..3` | 1478..1480 | HK 0..2 | 3050 | LIST | – | yes | `active_program` (`0,1,2,4,5[,7,8]`) (P1 R / P2 W) |
| `main + 4,6,8` | 1481,1483,1485 | HK 0..2 | 3051 | S16 | 0.1 °C | yes (10–30) | `hk_normal_temp_setpoint` / local climate target (P1 R / P2 W) |
| `main + 5,7,9` | 1482,1484,1486 | HK 0..2 | 3053 | S16 | 0.1 °C | yes (5–20) | `hk_eco_temp_setpoint` (P1 R / P2 W) |
| `main + 16..18` | 1493..1495 | HK 0..2 | 1001 | S16 | 0.1 °C | no | `room_temp_target` (`live_values.roomTempTarget`) (P1) |
| `main + 19` | 1496 | WW 0 | 5050 | LIST | – | yes | `active_program` (`0,1,2,4,6`) (P1 R / P2 W) |
| `main + 20` | 1497 | WW 0 | 5051 | S16 | 0.1 °C | yes (10–70) | `ww_normal_temp_setpoint` / local water_heater target (P1 R / P2 W) |
| `main + 21` | 1498 | WW 0 | 5086 | U8 | 1 °C | yes (10–70) | `ww_eco_temp_setpoint` (P1 R / P2 W) |
| `main + 22` | 1499 | WW 0 | 1004 | S16 | 0.1 °C | no | `ww_temp_target` (`live_values.tempTarget`) (P1) |
| `main + 23` | 1500 | WW 0 | 4 | S16 | 0.1 °C | no | `ww_temp_top` (`live_values.tempSf1Actual`) (P1) |
| `main + 24..26` | 1501..1503 | HK 0..2 | 2051 | U8 | – | no | **`hk_control_state`** (revived v1.0.18 key!) (P1) |
| `main + 27` | 1504 | WW 0 | 2052 | U8 | – | no | `ww_control_state` (P1) |
| `main + 30..31` | 1507..1508 | BL 1 | 2081 | U32 | 1 h | no | `operating_hours` (`live_values.operatingHours`, slow) (P1) |
| `main + 33..35` | 1510..1512 | HK 0..2 | 1 | S16 | 0.1 °C | no* | `room_temp_actual` (`live_values.roomTempActual`, if fitted) (P1) |
| `main + 36..38` | 1513..1515 | HK 0..2 | 2 | S16 | 0.1 °C | no | `flow_temp_actual` (`live_values.outgoingTempActual`) (P1) |
| `main + 41..42` | 1518..1519 | BL 1 | 2080 | U32 | 1 | no | `operation_cycles` (`live_values.operationCycles`, slow) (P1) |
| `main + 57` | 1534 | BL 1 | 27 | U8 | – | no | `bl_fault_code` (`255`→none, `W/B/E` decoded) (P1) |
| `main + 58` | 1535 | BL 1 | 29 | S16 | 0.1 °C | no | `return_temperature` (`live_values.returnTemperature`) (P1) |
| `hk_vsoll` | 19562+fn | HK 0..2 | 1002 | S16 | 0.1 °C | no | `flow_temp_target` (`live_values.outgoingTempTarget`) (P1) |
| `hk_mixer` | 19658+fn | HK 0..2 | 1021 | S16 | 1 % | no | `hk_mixer_position` (`-100..+100`) (P1) |
| `hk_pump` | 19706+fn | HK 0..2 | 1020 | U8 | – | no | `hk_mixer_pump` (`binary_sensor`, running) (P1) |

*\*DP 1 is writable in Hoval's list to feed an external room thermostat; we treat it as read-only.*

### WEZ 1 heat-generator & extended blocks (`BL`, `WW`, `WPF`, Smart Grid)

| Area / Offset | WEZ 1 Reg | Circuit | DP | Type | Scale | W | Maps to (Phase) |
|---|---:|---|---|---|---|---|---|
| `bl + 1` | 18723 | BL 1 | 20051 | U8 | – | no | `bl_fa_status` (`live_values.faStatus`) (P1) |
| `bl + 2` | 18724 | BL 1 | 1007 | S16 | **0.1 °C** | no | `boiler_temp_target` (`live_values.tempTarget`) (P1) |
| `bl + 3` | 18725 | BL 1 | 7 | S16 | 0.1 °C | no | `boiler_temp_actual` (`live_values.tempActual`) (P1) |
| `bl + 4` | 18726 | BL 1 | 20052 | U8 | 1 % | no | `modulation` (`live_values.modulation`) (P1) |
| `bl + 5..6` | 18727..18728 | BL 1 | 2082 | U32 | 1 h | no | `operating_hours_over_50` (`live_values.operatingHoursOver50`, slow) (P1) |
| `bl + 15` | 18737 | BL 1 | 20053 | U8 | – | no | `bl_compressor_running` (`binary_sensor`, running) (P1) |
| `bl + 19` | 18741 | BL 1 | 21105 | U16 | 0.01 L/min | no | `bl_flow_rate` fallback when `31707` returns exc 2 (P1) |
| `pwr + 0` | 25611 | BL 1 | 23002 | S16 | 0.01 kW | no | `bl_electrical_power` (P1) |
| `pwr + 1` | 25612 | BL 1 | 23003 | S16 | 1 kW | no | `current_output_heating` (`live_values.currentEnergyOutput`) (P1) |
| `pwr + 2..3` | 25613..25614 | BL 1 | 23009 | U32 | 0.001 MWh | no | `total_energy` (`live_values.totalEnergy`, slow) (P1) |
| `jaz` | 27467 | BL 1 | 23008 | U8 | 0.1 | no | `bl_seasonal_cop` (JAZ, slow) (P1) |
| `ext + 0` | 27483 | WW 0 | 6 | S16 | 0.1 °C | no | `ww_temp_bottom` (`live_values.tempSf2Actual`, if fitted) (P1) |
| `ext + 1..2` | 27484..27485 | BL 1 | 47 | U32 | 0.001 MWh | no | `heat_amount` (`live_values.heatAmount`, slow) (P1) |
| `ext + 3..4` | 27486..27487 | BL 1 | 51 | U32 | 0.001 MWh | no | `bl_cooling_energy` (slow) (P1) |
| `ext + 5..6` | 27488..27489 | WW 0 | 55 | U32 | 0.001 MWh | no | `ww_thermal_energy` (slow) (P1) |
| `ext + 7` | 27490 | BL 1 | 45 | U8 | 0.1 | no | `bl_cop` (P1) |
| `wpf` | 27493..27494 | BL 1 / PS | 1570 | S32 | 0.1 °C | no | `bl_buffer_temp_wpf` (only when fitted) (P1) |
| `flow_v239` | 31707..31708 | BL 1 | — | S32 | 0.1 L/min | no | `bl_flow_rate` (WEZ 1, Gateway ≥ V2.39) (P1) |
| `sg + 0` | 27545 | plant/WEZ | 38012 | U8 | – | yes (0–3) | `smart_grid_mode` (P1 R diagnostic / P2 W select or switch) |
| `sg + 1` | 27546 | plant/WEZ | 38013 | U8 | – | no* | `smart_grid_trigger` (`2` = Systembus required for P2 writes) (P1) |

### HKW 257 (`HK` extension modules, units `257..272`) & PS 143 (`PS` buffer tanks, units `129..144`)

- **HKW (`u ∈ 257..272`, `fn ∈ 0..2`, path `{u}.1.{fn}`):** `base = 3705 + 94*(u - 257)`:
  - `base + 1..3`: `Betriebswahl` (`DP 3050`), `base + 4,6,8`: `Normal-Raumtemp` (`DP 3051`), `base + 5,7,9`: `Spar-Raumtemp` (`DP 3053`), `base + 10..12`: `Raum-Soll` (`DP 1001`), `base + 25..27`: `Status Heizkreisregelung` (`DP 2051`), `base + 30..32`: `Raum-Ist` (`DP 1`), `base + 33..35`: `Vorlauf-Ist` (`DP 2`).
  - Secondary: `Vorlauf-Soll` `23483 + 3*(u-257) + fn`, `Mischer` `19986 + 3*(u-257) + fn`, `Pumpe` `20034 + 3*(u-257) + fn`.
- **PS (`u ∈ 129..144`, path `{u}.21.0`):** `base = 16516 + 62*(u - 129)` (default unit `143` → `17384..17387`):
  - `base + 0`: `Status Puffer` (`DP 23082`, `U8`) → `ps_control_state`
  - `base + 1`: `Puffer-Soll` (`DP 1015`, `S16`, `0.1 °C`) → `ps_buffer_target` (`live_values.bufferTarget`)
  - `base + 2`: `Puffer PF1 / oben` (`DP 15`, `S16`, `0.1 °C`) → `ps_buffer_actual_pf1` (`live_values.bufferActualPF1`)
  - `base + 3`: `Puffer PF2 / unten` (`DP 17`, `S16`, `0.1 °C`) → `ps_buffer_actual_pf2` (`live_values.bufferActualPF2`)

## Architecture & key design decisions

### 1. Module layout (pure, HA-free Modbus modules)

Keep `modbus.py` (transport) and `modbus_hv.py` (HV) untouched in responsibility, and add two focused stdlib-only modules plus a thin unified poller:

- `modbus_common.py`: shared pure decoders (`_u8`, `_s8_word`, `_s16_tenths`, `_s16_hundredths`, `_u32`, `_s32`, `_u32_mwh`, `_decode_errors`, fault-code decoder) so `modbus_hv.py` and the new modules share one sentinel implementation.
- `modbus_wez.py`: register formulas/lookup tables, dataclasses (`HkModbusReading`, `WwModbusReading`, `BlModbusReading`, `SmartGridModbusReading`), decoders, and (Phase 2) write validators for `WEZ (1..16)` and `HKW (257..272)`.
- `modbus_ps.py`: register formula, `PsModbusReading`, decoder for `PS (129..144)`.
- `HovalModbusPoller` (either extended in `modbus_poller.py` or composed around `HovalModbusClient`): coordinates discovery and fast/slow polling across `HV`, `WEZ`, `HKW`, and `PS` over **one** `HovalModbusClient` instance.

### 2. Resilient block reading (missing sub-circuits must not break a WEZ read)

On a plant with `WEZ 1` and only 1 heating circuit (`HK1`, no `HK2`/`HK3`), reading `1477..1535` in one 59-register request may either return sentinels for `HK2`/`HK3` or return Modbus **exception 2** for the whole request (exact gateway behaviour to verify live — see Open).

Design rule: split WEZ reads into small logical groups per circuit/subsystem (and remember which optional registers answered exception 2 for a `slow_ttl` cache window so absent optional registers like `SF2`, `WPF`, `31707`, `HK2`, `HK3` are not re-probed every 30 s):

- **Fast tier (30 s):**
  - Per active `HK` (`WEZ`/`HKW`): core block + 3 secondary registers (`Vorlauf-Soll`, `Mischer`, `Pumpe`), coalesced across active `fn` on the same controller (`count = max_fn + 1`) → typically 4–5 FC03 calls for all HKs on WEZ 1.
  - Per active `WW`: `main+19..27` (9 regs) + `ext+0` (`SF2`, if supported) → 1–2 FC03 calls.
  - Per active `BL`: `bl+1..4` (4 regs) + `bl+15` (1 reg) + `main+57..58` (2 regs) + `pwr+0..1` (2 regs) + `ext+7` (COP, 1 reg) + `flow` (`31707`, 2 regs) + `wpf` (`27493`, 2 regs if fitted) → 5–7 FC03 calls (even fewer once contiguous reads like `18723..18737` = 15 regs are confirmed live!).
  - Per active `PS`: `base..base+3` (4 regs) → 1 FC03 call.
- **Slow tier (5 min, or 15 min for cumulative counters):**
  - `BL` energy & counters: `main+30..31` (hours), `main+41..42` (cycles), `bl+5..6` (hours >50%), `pwr+2..3` (el MWh), `ext+1..6` (heat/cool/WW MWh), `jaz` (`27467`), `sg+0..1` (`27545..27546`), error history, gateway clock.

Typical total for a full WP + 2 HK + WW + PS + HV plant: **~10–14 FC03 requests per 30 s tick** (~5–10 s worst case over Wi-Fi, well inside the 30 s interval).

### 3. Discovery within the 60 s setup budget

- **Hybrid mode:** No blind range scanning! The cloud circuit list gives exact `(circuit_type, path)` pairs (e.g. `1.1.0`, `1.1.1`, `1.2.0`, `1.10.1`, `143.21.0`, `520.50.0`). Discovery probes only the exact units listed by the cloud (typically 2–3 probes = ~2 s).
- **Local-only mode:** Probing all 64 possible CAN units (`16 WEZ + 16 HKW + 16 PS + 16 HV`) sequentially at 1 s per absent unit would blow past `MODBUS_VALIDATION_TIMEOUT_S = 60` s. Instead:
  1. Config-flow validation probes the fast default probe set first (`WEZ 1`, `HV 513..528`, `PS 143`, `PS 129`, `HKW 257`) — **20 probes max** (~10–20 s), succeeding as soon as *any* supported unit answers (not HV-only anymore!).
  2. Full scan of secondary units (`WEZ 2..16`, `HKW 258..272`, `PS 130..142, 144`) either runs once lazily in the background after setup or is triggered via an optional "Scan extended CAN addresses" toggle in options (to decide with owner).
  3. On a responding `WEZ` or `HKW`, sub-circuit presence (`HK1/2/3`, `WW`, `BL`) is determined by checking each circuit's primary measurement register (`Vorlauf-Ist` `DP 2` for HK, `WW-Ist SF` `DP 4` for WW, `FA-Status` `DP 20051` for BL): exception 2 or sentinel (`0x8000`/`0x7FFF`/`255`) means that sub-circuit is absent.

### 4. Hybrid merge & `MODBUS_BACKED_KEYS` scoping (critical subtlety!)

Today `MODBUS_BACKED_KEYS` is a single flat `frozenset` and `circuit.modbus` is `HvModbusReading | None`. With multiple circuit types:

- Make `circuit.modbus` a typed union (`HvModbusReading | HkModbusReading | WwModbusReading | BlModbusReading | PsModbusReading | None`) — or store per-type reading objects implementing a small `ModbusReading` protocol — and key `MODBUS_BACKED_KEYS` per circuit type (`MODBUS_BACKED_KEYS_BY_TYPE: dict[str, frozenset[str]]`) so e.g. `outside_temperature` is Modbus-backed on an HV or WEZ-HK circuit only when that circuit is `modbus_served`.
- **Cloud `live-values` skipping (G5 / G6):**
  - Skip cloud `live-values` for Modbus-served `HV`, `HK`, `WW`, and `PS` circuits (100% of their `live-values` keys come from Modbus).
  - **Do NOT skip cloud `live-values` for `BL` circuits in hybrid mode** (or skip only if the user has no electric-heater keys — keeping the 15-minute `live-values` fetch for `BL` costs at most 1 cloud request every 15 min, already within Hoval's approved 1.1.0 request envelope, and preserves all 5 `*_el_heater` sensors in hybrid mode!). Modbus still overlays all Modbus-owned `BL` keys on every 30 s tick.
- **Stored topology (`DATA_TOPOLOGY`):** Extend `topology_from_data` / `data_from_topology` to persist `{path: {"type": circuit_type, "name": name}}` (while staying backward-compatible with the existing v2.0.0 `{path: name}` dict for HV!), so a hybrid entry starting while the cloud is down restores its `BL`, `HK`, `WW`, `PS`, and `HV` circuits with their exact cloud unique IDs.
- **Retired-sensor cleanup:** Update `_remove_retired_sensors()` and `TestNoRawDatapoints` so `hk_control_state` is kept when Modbus is configured (just like the 6 revived HV sensors in v2.0.0).

### 5. Phase 1 vs Phase 2 entity & control behaviour

- **Phase 1 (Read-Only):**
  - `HovalClimate` (`HK`) and `HovalWaterHeater` (`WW`) in **hybrid mode**: display fast Modbus temperatures & active mode/action, while `async_set_temperature` and `async_set_hvac_mode` / `async_set_operation_mode` continue using the cloud API as today (`available` stays cloud-gated for write controls, or displays Modbus values read-only when cloud is down — decide carefully: in Phase 1, keeping `climate`/`water_heater` cloud-backed and surfacing all sensors over Modbus guarantees zero surprise write failures in hybrid!).
  - In **local-only mode (Phase 1)**: expose all `HK`, `WW`, `BL`, `PS` **sensors** and **binary sensors** (no writable `climate` / `water_heater` / `select` / `number` entities for non-HV circuits until Phase 2 is verified live).
- **Phase 2 (Verified Writes):**
  - **Program `select` (`HK`, `WW`):** routes to Modbus (`DP 3050` for HK, `DP 5050` for WW with `ecoMode -> 6`!) in both hybrid and local-only modes, mirroring HV.
  - **`HovalClimate` (`HK`) & `HovalWaterHeater` (`WW`):**
    - Mode changes (`off`/`auto`/`heat` or `off`/`heat_pump`) write `DP 3050` / `DP 5050` over Modbus in both modes.
    - Setpoint changes (`set_temperature`): **hybrid** keeps posting a cloud temporary change (preserving `reset_temporary_change` and automatic expiry); **local-only** writes `Normal-Raumtemperatur` (`DP 3051`, 0.1 °C, `10.0..30.0 °C`) / `Normal-Warmwassertemperatur` (`DP 5051`, 0.1 °C, `10.0..70.0 °C`), matching Hoval's official YAML and mirroring HV's hybrid-vs-local split.
    - Persistent normal/eco setpoint `number` entities (`EntityCategory.CONFIG`) for `HK` (`3051`/`3053`) and `WW` (`5051`/`5086`), mirroring HV's `number.py`.
  - **Smart Grid (`DP 38012`, reg `27545`):** Expose a plant/WEZ `select` (`normal`, `preferred`, `locked`, `forced_consumption` → `0..3`) — or a `switch` for `preferred` — **only when** `DP 38013` (`sg + 1`) reads `2` (`Systembus`), or raise a clear `HomeAssistantError` if the controller's Smart Grid trigger is not set to `Systembus`.

## Open items (to verify live on a real Hoval heat pump before shipping)

1. **Contiguous block reads on `WEZ 1`:** Does a single FC03 read across `1477..1535` (or `18722..18737`, `27483..27494`) succeed when `HK2`/`HK3`/`SF2`/`WPF` are not fitted, or does the gateway answer exception 2 if any register inside the span is absent?
2. **Absent sensor sentinels on WEZ/HK/WW/PS:** What exact raw words do unfitted `Raum-Ist` (`1510`), `SF2` (`27483`), `WPF` (`27493..27494`), `HK2` (`1514`), and `COP` (`27490` while compressor is off) return? (`0x8000` / `0x7FFF` / `0` / exception 2?)
3. **`18724` (`Wärmeerzeuger-Soll`) scaling:** Verify live that raw value is `× 10` (0.1 °C, per Hoval's YAML) and not `× 1` (per the older CSV).
4. **Cloud `BL` path (`1.10.1` vs `1.10.0`):** Confirm across real heat pumps (Belaria / UltraSource / TopGas) whether the cloud always uses `1.10.1` (matching `18722..18742`) or ever uses `1.10.0` (`18743..18759`), and verify `25612` (`Aktuelle thermische Leistung WP`, integer kW) vs `18731` (`Aktuelle Leistung Heizen`, `U32`, 0.1 kW) against the cloud's `currentEnergyOutput`.
5. **Register `31707` (`Volumenstrom`, Gateway ≥ V2.39):** Verify multi-WEZ register address (if a newer Hoval datapoint list is available) and behaviour on gateways `< V2.39` (expected: exception 2 → fallback to `18741`).
6. **Phase 2 write tests (only with owner/tester consent on a real heat pump):** Confirm FC06 + read-back on `1478` (`HK` program), `1481` (`HK` normal temp), `1496` (`WW` program, esp. `6` = ecoMode), `1497` (`WW` normal temp), and `27545` (Smart Grid `0↔1` when `27546 == 2`).
