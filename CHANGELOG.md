# Changelog

All notable changes to this integration are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). The text of a release's section is also the body of its
GitHub release (see `.github/workflows/release.yml`).

## [2.3.0] - 2026-12-31

### How to update

Restart Home Assistant after updating. Existing entries and dashboards keep working.
To use the optional **Hoval HomeVent** card, add `/hoval_connect/hoval-homevent-card.js` as a
JavaScript module under **Settings > Dashboards > ⋮ > Resources** and reload your browser.
Add the card to a dashboard and choose your fan.

Towards Hoval's cloud the integration still identifies as `hoval-connect-api/1.1.0`
([#24](https://github.com/trcyberoptic/hoval-connect-api/issues/24)), and polls the cloud on the
same schedule as 2.2.4.

**Deutsch** – Die optionale HomeVent-Karte zeigt Luftmenge, Luftfeuchte und Programm.
Sie unterscheidet zwischen temporären Änderungen und dem Speichern im Konstantbetrieb.
Zum Einrichten nach dem Neustart unter **Einstellungen > Dashboards > ⋮ > Ressourcen** die
Adresse oben als JavaScript-Modul hinzufügen, den Browser neu laden und die Karte hinzufügen.
Ausserdem zeigen *Modulation*, *Aktuelle Leistung Heizen* und *FA Status* in Pausen der Wärmepumpe
jetzt auch dann 0 bzw. «Aus», wenn sie weiterhin «heating» meldet.

### Added

- HomeVent dashboard card in German and English with separate measured and target values,
  end time and cancellation of active overrides, and feedback for delayed or failed commands.
- Separate Cloud and Modbus connection diagnostics for each applicable ventilation circuit.
  The card shows when Hoval reports the plant offline using the linked plant's Online sensor.
  Hybrid users can still change programs and turn the fan on or off during a cloud outage.

### Changed

- Setup explains the effects of all three connection modes. Gateway details and polling intervals
  are under **Advanced**. Cloud accounts have separate actions to add, edit or disable Modbus.
- General settings and selectable durations, intervals and startup options follow the UI language.
- The fan checks the route again before sending a delayed speed command and reports a failed write
  instead of silently reverting on the card.

### Fixed

- **Heat generator values read zero during a break on more heat pumps**
  ([#35](https://github.com/trcyberoptic/hoval-connect-api/issues/35)). 2.2.4 relied on the status
  "off", but some heat pumps keep reporting "heating" while they rest. When Hoval's cloud leaves
  the value out, *Modulation* and *Current output heating* now also show 0, and *Heat generator FA
  status* shows *Off*, if the target temperature is 0 or if the plant has already sent that value
  since Home Assistant started. A value that a plant never sends still shows *unknown* while the
  heat generator is running.

## [2.2.4] - 2026-12-29

### How to update

Install the update under **Settings > Updates**, then **restart Home Assistant completely**. Towards
Hoval's cloud the integration still identifies as `hoval-connect-api/1.1.0`
([#24](https://github.com/trcyberoptic/hoval-connect-api/issues/24)), and polls the cloud on the
same schedule as 2.2.3.

**Kurz auf Deutsch:** Ist die Wärmepumpe oder der Heizkessel aus, zeigen *Modulation* und *Aktuelle
Leistung Heizen* jetzt 0 und der *FA Status* «Aus» statt «Unbekannt». Update unter **Einstellungen >
Updates** installieren und Home Assistant komplett neu starten.

### Fixed

- **Heat generator values read zero instead of *unknown* while it is off**
  ([#35](https://github.com/trcyberoptic/hoval-connect-api/issues/35)). Hoval's cloud leaves these
  values out and only reports the status "off". *Modulation* now shows 0 %, *Current output heating*
  0 kW, and *Heat generator FA status* shows *Off*. If the cloud delivers no data, they still show
  *unknown*. Two effects to know about: averages in the long-term statistics of *Modulation* and
  *Current output heating* now include the time when the heat generator is off, and on plants whose
  cloud never reports a heating output, that sensor shows 0 kW while off and *unknown* while running.

### Changed

- **The FA status text "Heatpump off" is now "Off"** (German "Aus" instead of "WP AUS"), so it also
  fits gas and oil boilers. The state itself is still `hp_off`, so automations keep working.

## [2.2.3] - 2026-12-29

### How to update

Install the update under **Settings > Updates**, then **restart Home Assistant completely**. Towards
Hoval's cloud the integration still identifies as `hoval-connect-api/1.1.0`
([#24](https://github.com/trcyberoptic/hoval-connect-api/issues/24)), and polls the cloud on the
same schedule as 2.2.2.

**Kurz auf Deutsch:** Manche Firewalls lassen die Anmeldung bei Hoval hängen. Die Integration gibt
jetzt nach 10 Sekunden auf und versucht es so noch einmal, dass auch diese Firewalls die Anmeldung
durchlassen. Update unter **Einstellungen > Updates** installieren und Home Assistant komplett neu
starten.

### Fixed

- **The login gets through firewalls that hang modern TLS connections**
  ([#35](https://github.com/trcyberoptic/hoval-connect-api/issues/35)). Home Assistant offers a
  post-quantum key when it opens an encrypted connection. The first message then no longer fits into
  one network packet, and some firewalls let the connection hang (Sophos describes this in
  [KBA-000009276](https://support.sophos.com/support/s/article/KBA-000009276?language=en_US)). If a
  login fails to connect, the integration now repeats it with a small first message, and keeps using
  the variant that works. The connection is encrypted and verified as before. Hoval's login server
  does not use the post-quantum key anyway.

### Changed

- **A login that hangs is retried after 10 seconds instead of 30.** Setup now has time for three
  login attempts instead of little more than one. If all of them fail, the log names the server and
  the reason, also outside of setup.

## [2.2.2] - 2026-12-23

### How to update

Install the update under **Settings > Updates**, then **restart Home Assistant completely**. Towards
Hoval's cloud the integration still identifies as `hoval-connect-api/1.1.0`
([#24](https://github.com/trcyberoptic/hoval-connect-api/issues/24)), and polls the cloud on the
same schedule as 2.2.1.

**Kurz auf Deutsch:** Bricht die Einrichtung wegen Zeitüberschreitung ab, steht jetzt im Protokoll,
welcher Hoval-Server nicht geantwortet hat. Die Einrichtung sagt ausserdem klar, dass lokales Modbus
zurzeit nur mit HomeVent-Geräten funktioniert. Update unter **Einstellungen > Updates** installieren
und Home Assistant komplett neu starten.

### Fixed

- **A setup that times out now says which Hoval server did not answer**
  ([#35](https://github.com/trcyberoptic/hoval-connect-api/issues/35)). The dialog refers to the Home
  Assistant log for the failed step, but the log only said "timed out after 30 s". It now names the
  login server or the cloud server with the plant list, during setup and when signing in again.
- **Setup waits 45 seconds instead of 30.** Hoval's cloud has been seen to need just over 30 seconds
  to answer the plant list request with an error. Setup gave up at that moment, so the actual answer
  never reached the log.

### Changed

- **Setup states that local Modbus works with HomeVent ventilation units only**
  ([#34](https://github.com/trcyberoptic/hoval-connect-api/issues/34)). Owners of a boiler or heat
  pump without a HomeVent were told to check the unit id and the wiring, which could not help. The
  first dialog and the error message now name the limit and point to the cloud account.

## [2.2.1] - 2026-12-22

### How to update

Install the update under **Settings > Updates**, then **restart Home Assistant completely**. Towards
Hoval's cloud the integration still identifies as `hoval-connect-api/1.1.0`
([#24](https://github.com/trcyberoptic/hoval-connect-api/issues/24)), and polls the cloud on the
same schedule as 2.2.0.

**Kurz auf Deutsch:** *Fehler* und *Aktive Ereignisse* melden keine Entwarnung mehr, während die
Anlage offline ist, sondern *unbekannt*. Update unter **Einstellungen > Updates** installieren und
Home Assistant komplett neu starten.

### Fixed

- ***Error* and *Active events* no longer report "all clear" while the plant is offline.** When
  Hoval's cloud reported the plant offline for two polls in a row (about 30 minutes), *Error*
  switched to *off* and *Active events* to 0, even with an open message such as the pre-filter
  reminder. Both now show *unknown* until the plant is back online. They also show *unknown* if the
  cloud has not delivered any event data since the start, like *Pre-filter cleaning due*. An
  automation that triggers when *Error* changes to *off* therefore no longer fires in these cases.

## [2.2.0] - 2026-12-21

### How to update

Install the update under **Settings > Updates**, then **restart Home Assistant completely**. Towards
Hoval's cloud the integration still identifies as `hoval-connect-api/1.1.0`
([#24](https://github.com/trcyberoptic/hoval-connect-api/issues/24)), and polls the cloud on the
same schedule as 2.1.2.

**Kurz auf Deutsch:** Neu gibt es für HomeVent-Geräte den Binärsensor *Vorfilterreinigung fällig*,
auch ohne Modbus. Update unter **Einstellungen > Updates** installieren und Home Assistant komplett
neu starten.

### Added

- **Binary sensor *Pre-filter cleaning due* for HomeVent units**
  ([#31](https://github.com/trcyberoptic/hoval-connect-api/issues/31)). It is on while the unit shows
  its pre-filter cleaning reminder (Hoval code 511, "Vorfilterreinigung"), so you can use it for
  notifications and dashboards. With a local Modbus gateway it reads the unit's active error codes;
  without one it uses the plant events from Hoval's cloud and follows the 15-minute poll. It shows
  *unknown* when the cloud has not delivered any event data since the start, instead of a misleading
  *off*. The *Error* sensor is unchanged and still turns on for this reminder too.

## [2.1.2] - 2026-12-20

### How to update

Install the update under **Settings > Updates**, then **restart Home Assistant completely**. Nothing
else changes. Towards Hoval's cloud the integration still identifies as `hoval-connect-api/1.1.0`
([#24](https://github.com/trcyberoptic/hoval-connect-api/issues/24)), and polls the cloud on the
same schedule as 2.1.1.

**Kurz auf Deutsch:** Update unter **Einstellungen > Updates** installieren und Home Assistant
komplett neu starten. Sonst ändert sich nichts.

### Fixed

- **An early-expired ID token during the plant access token fetch no longer suspends cloud polling
  or prompts for re-authentication.** When `GET /v1/plants/{id}/settings` returned `HTTP 401` on a
  cached ID token, the client treated the token rejection like a rejected login, stopped cloud
  updates in hybrid mode and started a re-authentication flow even though the stored credentials
  were still valid. It now refreshes the ID token at the login server and retries the plant token
  fetch once, matching the data-endpoint `401` path.
- **No `DeviceInfo` deprecation warnings on Home Assistant 2026.12 and later.** Home Assistant
  2026.12 turned `DeviceInfo` from a `TypedDict` into a dataclass and deprecates reading
  `__required_keys__`/`__optional_keys__` and assigning `info["via_device_id"]` (removed in
  2027.12). Field detection now uses `dataclasses.fields()` when `DeviceInfo` is a dataclass, and
  circuit device links are passed directly to the `DeviceInfo(...)` constructor.

## [2.1.1] - 2026-12-18

### How to update

Install the update under **Settings > Updates**, then **restart Home Assistant completely**. If 2.1.0
failed to set up, the entry and all its entities come back after the restart; nothing else is
needed. Towards Hoval's cloud the integration still identifies as `hoval-connect-api/1.1.0`
([#24](https://github.com/trcyberoptic/hoval-connect-api/issues/24)), and polls the cloud exactly as
2.1.0 does.

**Kurz auf Deutsch:** 2.1.0 startete bei niemandem. Update unter **Einstellungen > Updates**
installieren und Home Assistant komplett neu starten, danach ist alles wieder da.

### Fixed

- **2.1.0 failed to set up on every installation**
  ([#32](https://github.com/trcyberoptic/hoval-connect-api/issues/32)), with or without Modbus. The
  new CO₂ ppm sensor used a device class that Home Assistant does not have (`CARBON_DIOXIDE` instead
  of `CO2`). Home Assistant reads it when it loads the sensor platform, so the whole entry stopped
  with `AttributeError: type object 'SensorDeviceClass' has no attribute 'CARBON_DIOXIDE'` and every
  entity was unavailable. A new test checks each device class the integration uses against the names
  Home Assistant 2024.11 and 2026.12 both provide.
- **No deprecation warning for the ppm unit on Home Assistant 2026.8 and later.** The ppm sensors take
  their unit from `UnitOfRatio` where Home Assistant has it (2026.7 and later), and the old constant
  on earlier versions.

## [2.1.0] - 2026-12-17

### How to update

Install the update under **Settings > Updates**, then **restart Home Assistant completely**. Nothing
else changes. Towards Hoval's cloud the integration still identifies as `hoval-connect-api/1.1.0`,
the only version Hoval has admitted so far
([#24](https://github.com/trcyberoptic/hoval-connect-api/issues/24)), and polls the cloud exactly as
2.0.x does.

**Kurz auf Deutsch:** Update unter **Einstellungen > Updates** installieren und Home Assistant
komplett neu starten. Sonst ändert sich nichts.

### Added

- **Raw CO₂ and VOC sensors in ppm for HomeVent units over Modbus TCP.** Decodes datapoints `37607`
  (CO₂ extract air), `37609` (VOC extract air, also exposed by Hoval's official Home Assistant YAML),
  and `37612` (VOC outside air) directly from the existing 13-register maintenance block — no extra
  Modbus requests, refreshed every 5 minutes alongside the existing CO₂ percentage sensor. Entities
  (`hv_co2_extract_ppm`, `hv_voc_extract_ppm`, `hv_voc_outside_ppm`) are created only on units with
  a fitted air-quality sensor; units without one stay clean.

## [2.0.1] - 2026-12-15

### How to update

Install the update under **Settings > Updates**, then **restart Home Assistant completely**. Nothing
else changes. Towards Hoval's cloud the integration still identifies as `hoval-connect-api/1.1.0`,
the only version Hoval has admitted so far
([#24](https://github.com/trcyberoptic/hoval-connect-api/issues/24)), and polls the cloud exactly as
2.0.0 does.

**Kurz auf Deutsch:** Update unter **Einstellungen > Updates** installieren und Home Assistant
komplett neu starten. Sonst ändert sich nichts.

### Fixed

- **No deprecation warnings on Home Assistant 2026.11.** The heating circuit (climate) and the hot
  water (water heater) entities now also provide the temperature unit and the current and target
  temperature under the new `native_*` names. Home Assistant 2026.11 logged one warning per entity
  type because the old names stop working in 2027.11. Home Assistant 2024.11 to 2026.10 keeps
  reading the old names, which stay.

## [2.0.0] - 2026-11-23

### How to update

1. Install the update under **Settings > Updates**, or in HACS (called *Marketplace* and built in
   from Home Assistant 2026.11).
2. **Restart Home Assistant completely.** Reloading the integration is not enough.
3. That is all for an existing setup. Entity IDs, history, automations and the summer-boost blueprint
   stay as they are. The cloud is still polled at most every 15 minutes.

**Optional: local Modbus TCP for HomeVent (HV) ventilation units.** Home Assistant then reads the unit
directly from the TopTronic E gateway every 30 seconds, also when the cloud is down or blocked.

- On the controller panel, open **Service > TTE-GW > Modbus > Einstellungen**, switch **Aktiv** on
  and set **Mode = TCP**. Modbus is off by default.
- In Home Assistant, open **Settings > Devices & services > Hoval Connect > Configure** and enter the
  gateway's IP address, port 502 and unit id 1.
- The gateway answers only one Modbus client. Stop other tools that poll it (for example Loxone).
- With Modbus, the sensors that 1.1.0 removed come back under their old entity IDs: control status,
  operating selection, air-quality control, and CO₂/VOC on units with an air-quality sensor.

Details: README, section "Local Modbus TCP".

**After the update, check these entities:**

- *Status* now shows translated values (heating, cooling, active, inactive, ventilation). The stored
  states do not change, so automations that compare them keep working. A value outside this list now
  shows as unknown.
- *Operating selection* (with Modbus): 1.0.x showed "eco" when the unit ran "constant". 2.0.0 shows the correct
  value, so the old history of this sensor can disagree with the new values.

**Coming from 2.0.0-beta.1:** install the update as usual. **To go back to 1.1.0:** HACS (Marketplace) > Hoval
Connect > three-dot menu > Redownload > select `v1.1.0` > restart Home Assistant.

**Kurz auf Deutsch:** Update unter **Einstellungen > Updates** installieren (oder in HACS, ab Home
Assistant 2026.11 «Marketplace») und Home Assistant komplett neu starten. Bestehende
Einrichtungen laufen ohne weitere Schritte weiter. Optional gibt es einen lokalen Modbus-Betrieb für
HomeVent-Lüftungen: am Bedienteil **Service > TTE-GW > Modbus > Einstellungen** öffnen, **Aktiv**
einschalten und **Mode = TCP** setzen, dann in Home Assistant **Einstellungen > Geräte & Dienste >
Hoval Connect > Konfigurieren** die Adresse des Gateways eintragen (Port 502, Unit-ID 1).

### Overview

Version 2.0.0 adds a local mode and includes everything since v1.1.0.

**Towards Hoval's cloud, 2.0.0 identifies as `hoval-connect-api/1.1.0`**, the only version Hoval has
admitted so far ([#24](https://github.com/trcyberoptic/hoval-connect-api/issues/24)). Its cloud requests are those of 1.1.0 or
fewer: the same 15-minute minimum and hourly slow data, and no `live-values` for units that Modbus
serves. It will send its own version once Hoval admits 2.x. Whenever the cloud is blocked, the local
Modbus mode keeps the ventilation working.

### Added

- **Local Modbus TCP mode for HomeVent (HV) ventilation units** behind Hoval's TopTronic E gateway
  (TTE-GW). Values are read every 10, 30, 60 or 120 seconds (default 30) without the cloud. Setup
  offers three options: **Hoval Connect cloud account** (as before), **Cloud account + local Modbus
  (hybrid)** and **Local gateway (Modbus TCP, no account)**. See the README section "Local Modbus TCP".
- **Hybrid as a drop-in.** An existing cloud entry gets a gateway in its options (**Configure**).
  Entity IDs, history, long-term statistics and automations stay. Modbus serves the ventilation
  values and controls; the cloud still supplies program names, weather, events and the temporary
  change.
- **Sensors from v1.0.x are back for HV units, under their old entity IDs and with their old
  history:** control status, operating selection, air-quality control, and CO₂/VOC where a sensor is
  fitted.
- **New entities (HV, via Modbus):** exhaust fan target, weeks until maintenance, pre-filter
  cleaning interval, active error code, *Gateway clock offset* (diagnostic, plant level), number
  entities for the constant and eco air volume and the target humidity, and buttons to acknowledge
  maintenance and filter cleaning.
- **Controls over Modbus:** the program select and fan on/off are written to the gateway at once
  and read back. In hybrid mode the fan percentage still sets a cloud temporary change, so the
  summer-boost blueprint keeps working. In local mode it switches to the constant program with that
  air volume.
- **Resilience in hybrid mode.** The plant and its HV circuits are stored in the config entry. If the
  cloud is down or blocks the integration, or Home Assistant restarts while it is, the Modbus
  entities keep working; cloud-only entities become unavailable. The cloud is retried only at its
  own slow interval. A rejected login starts re-authentication once and stops further logins.
- **Setup hints.** The dialogs explain that Modbus is off by default and how to switch it on at the
  panel (**Service > TTE-GW > Modbus > Einstellungen**: *Aktiv* on, *Mode* = TCP). "Gateway not
  reachable" and "reachable but no Modbus answer" are separate errors.
- **One client at a time.** The gateway answers only one Modbus client. A second entry for a gateway
  that another entry already uses is refused (`gateway_in_use`). While the options check a changed
  gateway address, the integration releases its own connection for a moment.
- **Status sensors from the circuit list** as coarse stand-ins for datapoints the cloud no longer
  offers (no extra request): *Status* is now an enum (heating, cooling, active, inactive,
  ventilation), *Room air quality* (poor, medium, good; only on HV units that report an air-quality
  sensor), *Heating/cooling control* (HK, diagnostic) and *Holiday end* (HK and WW, timestamp). The
  value sets come from the Hoval Connect app; none has been seen on a real plant yet.

### Changed

- **User-Agent stays `hoval-connect-api/1.1.0`** (see above). The version Home Assistant and HACS
  show is 2.0.0.
- **Fewer cloud requests in hybrid mode.** `live-values` are no longer fetched for units that
  Modbus serves. Cloud-only entries send the same requests as v1.1.0.
- **Local entries skip cloud-only entities.** A local-only entry has no weather, week names or
  temporary change; *Online* and *Error* come from the gateway.

### Fixed

- **Operating selection mapping.** v1.0.x decoded the operating selection as 3 = constant and
  4 = eco. Hoval's datapoint list says 4 = constant and 5 = eco, which 2.0.0 follows. The history of
  that sensor from v1.0.x may show "eco" where the unit actually ran "constant".
- **User-Agent canary in CI** counts a 401 from the backend as accepted (the request passed the
  gateway), instead of reporting a false block.

### Notes

- HV (ventilation) units only. Heating, hot-water and other circuits stay cloud-only.
- The acknowledge register (datapoint 21054) is marked read-only in Hoval's list although its
  comment describes acknowledging with 7 or 8. This has not been verified on a real maintenance.
  The gateway also echoes writes it ignores, so a confirmed button press proves nothing; check the
  *Weeks until maintenance* sensor and the Home Assistant log.
- CO₂ and VOC are only available on units with an air-quality sensor.
- Writes over Modbus (program, fan, air volumes, humidity) are read back from the gateway, but it
  is not yet verified that they reach the unit's own controller and display panel.

## Earlier releases

Releases before 2.0.0 are listed on [GitHub Releases](https://github.com/trcyberoptic/hoval-connect-api/releases).

[2.1.1]: https://github.com/trcyberoptic/hoval-connect-api/compare/v2.1.0...v2.1.1
[2.1.0]: https://github.com/trcyberoptic/hoval-connect-api/compare/v2.0.1...v2.1.0
[2.0.1]: https://github.com/trcyberoptic/hoval-connect-api/compare/v2.0.0...v2.0.1
[2.0.0]: https://github.com/trcyberoptic/hoval-connect-api/compare/v1.1.0...v2.0.0
