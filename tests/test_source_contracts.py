"""Source contracts: pin live-value keys and port decisions that runtime tests can't reach.

These read the component source as text. Crude, but they run without
homeassistant installed and fail loudly if a port regresses a key decision.
"""

from __future__ import annotations

import pathlib

_BASE = pathlib.Path("custom_components/hoval_connect")


def _read(module_name: str) -> str:
    return (_BASE / module_name).read_text(encoding="utf-8")


class TestClimateLiveValueKeys:
    def test_current_temperature_prefers_room_temp_actual(self):
        src = _read("climate.py")
        assert '"roomTempActual"' in src
        # legacy keys stay as fallbacks
        assert '"actualTemperature"' in src

    def test_target_temperature_prefers_room_temp_target(self):
        src = _read("climate.py")
        assert '"roomTempTarget"' in src
        assert '"targetTemperature"' in src

    def test_hvac_action_reads_circuit_dto_status(self):
        # Status comes from the circuit list's `circuitStatus`, never from
        # live-values — that payload has no status key at all (verified live).
        src = _read("climate.py")
        assert "circuit.circuit_status" in src
        assert 'live_values.get("status")' not in src

    def test_pending_temperature_survived_the_port(self):
        assert "_pending_temperature" in _read("climate.py")


class TestConfigFlowHardening:
    def test_validation_has_outer_timeout(self):
        src = _read("config_flow.py")
        assert "asyncio.timeout(_VALIDATION_TIMEOUT_S)" in src
        assert src.count("asyncio.timeout(_VALIDATION_TIMEOUT_S)") == 2  # user + reauth

    def test_reauth_pins_account(self):
        assert "wrong_account" in _read("config_flow.py")

    def test_wrong_account_translated_everywhere(self):
        import json

        for f in ("strings.json", "translations/en.json", "translations/de.json"):
            data = json.loads(_read(f))
            assert "wrong_account" in data["config"]["error"], f


class TestSensorAdditions:
    def test_new_sensor_keys_exist(self):
        src = _read("sensor.py")
        for key in (
            "room_temp_actual",
            "operating_hours_el_heater",
            "operation_cycles_el_heater",
            "heat_amount_el_heater",
            "energy_el_heater",
            "el_heater_active",
        ):
            assert f'key="{key}"' in src, key

    def test_total_increasing_negative_guard(self):
        src = _read("sensor.py")
        assert "if is_counter and num < 0" in src
        # Unit-less counters (operation cycles) must not escape through the
        # string branch before the guard.
        assert "native_unit_of_measurement is None and not is_counter" in src

    def test_new_keys_translated_everywhere(self):
        import json

        for f in ("strings.json", "translations/en.json", "translations/de.json"):
            sensors = json.loads(_read(f))["entity"]["sensor"]
            for key in ("room_temp_actual", "energy_el_heater", "el_heater_active"):
                assert key in sensors, f"{key} missing in {f}"


class TestTemporaryChangeExposed:
    """The cloud reports a running override in the circuit DTO's `temporaryChange`.

    It went unparsed until 2026-08-09, which is why the bundled Blueprint had to
    track a boost with its own input_boolean/input_datetime helpers.
    """

    def test_coordinator_parses_the_field(self):
        src = _read("coordinator.py")
        assert 'circuit.get("temporaryChange")' in src
        assert "temporary_change_end" in src

    def test_binary_sensor_reports_it(self):
        src = _read("binary_sensor.py")
        assert "circuit.temporary_change_end is not None" in src

    def test_end_time_is_a_timestamp_sensor(self):
        src = _read("sensor.py")
        assert 'key="temporary_change_end"' in src
        assert "SensorDeviceClass.TIMESTAMP" in src

    def test_both_sensor_classes_coerce_timestamps(self):
        """A TIMESTAMP sensor returning a str raises in HA and the entity is dropped.

        v1.0.2 shipped the circuit-level timestamp description while only the
        plant-level class coerced, so the entity died at setup with
        `'str' object has no attribute 'tzinfo'`.
        """
        src = _read("sensor.py")
        assert src.count("return _coerce_timestamp(val)") == 2

    def test_translated_everywhere(self):
        import json

        for f in ("strings.json", "translations/en.json", "translations/de.json"):
            data = json.loads(_read(f))
            assert "temporary_change" in data["entity"]["binary_sensor"], f
            assert "temporary_change_end" in data["entity"]["sensor"], f


class TestNoRawDatapoints:
    """Hoval asked on 2026-11-19 for `snapshots/live` to be dropped completely
    (#24). Its reappearance anywhere in the component would break that deal."""

    def test_snapshot_endpoint_is_never_called(self):
        import re

        # A string literal starting with the path is a request; comments that
        # explain why the endpoint is gone use backticks and stay allowed.
        literal = re.compile(r"""(?:f|r|b)?["']/api/telemetry-data""")
        for path in sorted(_BASE.glob("*.py")):
            src = path.read_text(encoding="utf-8")
            assert not literal.search(src), path.name
            assert "get_datapoints" not in src, path.name

    def test_retired_sensors_are_removed_from_the_registry(self):
        src = _read("sensor.py")
        assert "_remove_retired_sensors(ent_reg, entry.entry_id, coordinator.has_modbus)" in src
        assert "is_retired_circuit_sensor(entity.unique_id)" in src
        assert 'entity.domain == "sensor"' in src

    def test_retired_sensors_have_no_description_or_translation(self):
        import ast
        import json

        # Retired keys that Modbus serves again (MODBUS_BACKED_KEYS) get their
        # description and translation back; the others must stay gone.
        tree = ast.parse(_read("const.py"))
        sets = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
                if name in ("RETIRED_CIRCUIT_SENSOR_KEYS", "MODBUS_BACKED_KEYS"):
                    sets[name] = set(ast.literal_eval(node.value.args[0]))
        keys = sets["RETIRED_CIRCUIT_SENSOR_KEYS"] - sets["MODBUS_BACKED_KEYS"]
        assert keys == {"hk_control_state"}
        sensor_src = _read("sensor.py")
        for key in keys:
            assert f'key="{key}"' not in sensor_src, key
        for key in sets["RETIRED_CIRCUIT_SENSOR_KEYS"] & sets["MODBUS_BACKED_KEYS"]:
            assert f'key="{key}"' in sensor_src, key
        for f in ("strings.json", "translations/en.json", "translations/de.json"):
            entity = json.loads(_read(f))["entity"]
            assert not keys & set(entity["sensor"]), f
            assert sets["RETIRED_CIRCUIT_SENSOR_KEYS"] & sets["MODBUS_BACKED_KEYS"] <= set(
                entity["sensor"]
            ), f
            assert "air_quality_guided" in entity["binary_sensor"], f
            assert "pre_filter_cleaning_due" in entity["binary_sensor"], f


class TestRetryCoversNonStandardStatuses:
    def test_retry_is_a_range_not_an_enumeration(self):
        """Hoval's gateway emits 599; enumerating codes reintroduced the outage bug."""
        src = _read("api.py")
        assert "def _is_retryable_status" in src
        assert "_RETRYABLE_STATUS_CODES" not in src

    def test_token_endpoints_share_the_retry_path(self):
        """Both token calls must go through the retrying helper.

        They were the only requests in the client with no retry budget and no
        timeout of their own: one 429/5xx at the IDP aborted setup with a bare
        `cannot_connect`, and at runtime cost a whole coordinator refresh.
        """
        src = _read("api.py")
        assert "async def _fetch_json_with_retry" in src
        # once per token endpoint (IDP login + plant access token), plus the def
        assert src.count("_fetch_json_with_retry") == 3
        # No status may reach raise_for_status() again: it folded every HTTP
        # error into "Connection error", which reads like a dead network.
        assert "resp.raise_for_status()" not in src

    def test_token_requests_pass_their_own_timeout(self):
        """Without one they inherit aiohttp's 5-minute default; `_request`'s
        timeout does not cover the token fetch nested inside `_headers()`."""
        src = _read("api.py")
        # _request + the plant token call
        assert src.count("aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)") == 2
        assert src.count("aiohttp.ClientTimeout(total=LOGIN_TIMEOUT)") == 1


class TestUserAgentOverride:
    """Hoval's Azure Application Gateway 403s any User-Agent containing
    "homeassistant" (issue #11). HA sets exactly that as a session default, so
    every call site must override it per request."""

    def test_all_three_header_sites_set_it(self):
        src = _read("api.py")
        # _headers() for every _request, plus the two token endpoints that build
        # their own header dicts and never pass through _headers().
        assert src.count('"User-Agent": USER_AGENT') == 3

    def test_the_canary_reads_the_shipped_string(self):
        """The canary must import const.py, never repeat the User-Agent.

        A hardcoded copy would keep passing after the next version bump while
        vouching for a string no user sends — a green canary that proves nothing
        is worse than none, because it is believed.
        """
        wf = (pathlib.Path(".github") / "workflows" / "ua-canary.yml").read_text(encoding="utf-8")
        assert "const.USER_AGENT" in wf
        assert "custom_components/hoval_connect/const.py" in wf
        # No literal of the shipped identifier anywhere in the job.
        assert "hoval-connect-api/" not in wf

    def test_the_canary_has_a_control_probe(self):
        """Without a UA that is *expected* to be refused, a green run cannot tell
        "we are still allowed through" from "this probe stopped working"."""
        wf = (pathlib.Path(".github") / "workflows" / "ua-canary.yml").read_text(encoding="utf-8")
        assert "CONTROL_UA" in wf
        assert "HomeAssistant/" in wf

    def test_the_canary_does_not_alarm_on_transport_failures(self):
        """One unreachable run must not mail the maintainer. An alarm that cries
        wolf gets filtered, and then the real block goes unread."""
        wf = (pathlib.Path(".github") / "workflows" / "ua-canary.yml").read_text(encoding="utf-8")
        assert "inconclusive" in wf
        # Exactly one failure exit, reserved for the shipped UA being blocked.
        assert wf.count("raise SystemExit(1)") == 1

    def test_the_canary_counts_a_backend_401_as_accepted(self):
        """Since 2026-11-19 /v3/api-docs needs a login and answers 401. Requiring
        200 turned every run into a silent, green "inconclusive", so a new block
        would never have mailed anyone. The gateway's refusal is its HTML page,
        which the signature check catches first."""
        wf = (pathlib.Path(".github") / "workflows" / "ua-canary.yml").read_text(encoding="utf-8")
        assert "status in (200, 401)" in wf
        assert wf.index("SIGNATURE in body.lower()") < wf.index("status in (200, 401)")

    def test_the_example_client_sets_it_too(self):
        """examples/hoval_client.py uses `requests`, whose default User-Agent
        (`python-requests/...`) the same gateway refuses — a reader following
        the README would hit the very 403 this release fixes."""
        src = (pathlib.Path("examples") / "hoval_client.py").read_text(encoding="utf-8")
        assert "USER_AGENT" in src
        assert src.count('"User-Agent": USER_AGENT') == 3

    def test_user_agent_sends_the_admitted_version(self):
        """Hoval admits client versions by the version in the User-Agent (#24).

        Only 1.1.0 is admitted, so 2.x identifies as 1.1.0 (owner decision
        2026-11-23, disclosed in CHANGELOG.md). Changing this string locks out
        every user until Hoval admits the new value.
        """
        const_src = _read("const.py")
        assert 'f"hoval-connect-api/{USER_AGENT_VERSION} ' in const_src
        assert 'USER_AGENT_VERSION = "1.1.0"' in const_src

    def test_version_matches_the_manifest(self):
        """INTEGRATION_VERSION must equal the manifest's version."""
        import json
        import re

        const_src = _read("const.py")
        m = re.search(r'INTEGRATION_VERSION = "([^"]+)"', const_src)
        assert m, "INTEGRATION_VERSION not found in const.py"
        manifest_version = json.loads(_read("manifest.json"))["version"]
        assert m.group(1) == manifest_version, (
            f"const.py INTEGRATION_VERSION {m.group(1)} != manifest.json {manifest_version}"
        )

    def test_it_stays_honest(self):
        const_src = _read("const.py")
        assert "hoval-connect-api/" in const_src
        assert "github.com/trcyberoptic/hoval-connect-api" in const_src
        # Never impersonate a browser or Hoval's own app to get through.
        for disguise in ("Mozilla/", "Chrome/", "Safari/", "okhttp"):
            assert disguise not in const_src, disguise


class TestGatewayBlockIsDistinguishable:
    """v1.0.7 answered a gateway block with `no_plant_access`, sending issue #11's
    reporters to check an account setting that was never the problem."""

    def test_api_detects_the_block_page(self):
        src = _read("api.py")
        assert "def _is_gateway_block" in src
        assert "microsoft-azure-application-gateway" in src.lower()
        assert "gateway_blocked" in src

    def test_config_flow_checks_it_before_the_403_branch(self):
        src = _read("config_flow.py")
        gw = src.index("err.gateway_blocked")
        status_403 = src.index("err.status == 403")
        assert gw < status_403, "gateway check must come first — a block is also a 403"

    def test_translated_everywhere(self):
        import json

        for f in ("strings.json", "translations/en.json", "translations/de.json"):
            assert "gateway_blocked" in json.loads(_read(f))["config"]["error"], f


class TestFailuresNameTheirCause:
    """A refresh failure must say what broke, in the line HA actually prints."""

    def test_update_failed_carries_the_cause(self):
        # DataUpdateCoordinator logs str(UpdateFailed); `raise ... from err`
        # alone leaves the HTTP status in a traceback nobody sees at INFO.
        src = _read("coordinator.py")
        assert 'UpdateFailed(f"Error fetching Hoval data: {err}")' in src

    def test_api_errors_name_the_endpoint(self):
        """`API request failed: HTTP 403` alone cannot be acted on (issue #11)."""
        src = _read("api.py")
        assert 'f"API request failed: HTTP {resp.status} on {method} {path}"' in src

    def test_error_body_is_logged_above_debug(self):
        """The 4xx/5xx body carries the cloud's own reason; a bug reporter does
        not have debug logging on."""
        src = _read("api.py")
        assert '_LOGGER.debug("API error body' not in src
        assert '"API %s %s → HTTP %s, body: %s"' in src

    def test_403_has_its_own_dialog_error(self):
        """A 403 is an authorisation answer — retrying never helps, so it must
        not share `cannot_connect`'s "try again later" wording."""
        import json

        src = _read("config_flow.py")
        assert "def _api_error_key" in src
        assert "err.status == 403" in src
        assert '"no_plant_access"' in src
        for f in ("strings.json", "translations/en.json", "translations/de.json"):
            assert "no_plant_access" in json.loads(_read(f))["config"]["error"], f

    def test_cannot_connect_points_at_the_log(self):
        """`cannot_connect` covers six distinct causes; the dialog has to tell
        the user where the distinguishing detail is (issue #11 arrived without
        it and could not be diagnosed from the message alone)."""
        import json

        for f, needle in (
            ("strings.json", "log"),
            ("translations/en.json", "log"),
            ("translations/de.json", "Protokoll"),
        ):
            msg = json.loads(_read(f))["config"]["error"]["cannot_connect"]
            assert needle in msg, f


class TestControlRefreshBlocksUntilFresh:
    """async_control_and_refresh must not return before fresh data arrived.

    v1.0.0 made the post-control refresh a fire-and-forget task; entities
    clear their _pending_* optimistic state when the call returns, so the
    UI snapped back to stale data for ~2-4 s after every control action.
    The bundled summer-boost Blueprint read that dip as a manual override,
    released its latch, re-boosted, and spammed a notification every few
    seconds. The lock must still be released before the settle+refresh.
    """

    def test_refresh_awaited_not_fire_and_forget(self):
        src = _read("coordinator.py")
        body = src.split("async def async_control_and_refresh", 1)[1].split(
            "async def _async_update_data", 1
        )[0]
        assert "async_create_task" not in body
        assert "await self.async_request_refresh()" in body


class TestOverrideLifecycle:
    def test_override_has_ttl(self):
        src = _read("coordinator.py")
        assert "_MODE_OVERRIDE_TTL_S" in src

    def test_overrides_pruned_at_end_not_cleared(self):
        """Overrides are pruned at the END of a successful poll, and only the
        ones set BEFORE the poll began. An unconditional clear() (at the start
        OR the end) races with control actions: an override set while a poll
        is in flight would be wiped by that poll's pre-change data snapshot.
        """
        src = _read("coordinator.py")
        body = src.split("async def _async_update_data", 1)[1]
        assert "_mode_override.clear()" not in body
        # Poll-start timestamp taken before the fetch, compared during pruning.
        assert "poll_start = time.monotonic()" in body
        assert "entry[1] >= poll_start" in body


class TestWaterHeater:
    def test_platform_registered(self):
        assert "Platform.WATER_HEATER" in _read("__init__.py")

    def test_uses_v4_duration_constant_not_lowercase_midnight(self):
        src = _read("water_heater.py")
        assert "DURATION_MIDNIGHT" in src
        assert (
            '"midnight"' not in src
        )  # fork's v3 literal would silently degrade on our v4 body builder

    def test_no_duplicate_reset_service(self):
        assert "reset_ww_boost" not in _read("water_heater.py")

    def test_translated_everywhere(self):
        import json

        for f in ("strings.json", "translations/en.json", "translations/de.json"):
            data = json.loads(_read(f))
            assert "hot_water" in data["entity"]["water_heater"], f


class TestProgramSelect:
    def test_ww_circuits_get_select(self):
        assert "CIRCUIT_TYPE_WW" in _read("select.py")

    def test_program_key_validated_before_send(self):
        src = _read("select.py")
        assert "VALID_API_PROGRAMS" in src

    def test_disambiguation_survived(self):
        assert 'f"{default} ({api_key})"' in _read("select.py")


class TestOssScannerImage:
    """The OSS Scanner audits the image .oss-scanner/Dockerfile builds, with no network."""

    def test_installs_every_ci_test_dependency(self):
        # A package CI installs but the image lacks cannot be fetched during the
        # scan, so the scanner could not run the tests the threat model points it to.
        import re

        wf = (pathlib.Path(".github") / "workflows" / "lint.yml").read_text(encoding="utf-8")
        dockerfile = (pathlib.Path(".oss-scanner") / "Dockerfile").read_text(encoding="utf-8")
        ci = re.search(r"pip install ([^\n]+)", wf)
        image = re.search(r"^RUN pip install ([^\n]+)", dockerfile, re.MULTILINE)
        assert ci and image
        missing = set(ci.group(1).split()) - set(image.group(1).split())
        assert not missing, f".oss-scanner/Dockerfile lacks CI's test packages: {sorted(missing)}"


class TestModbusIsDependencyFree:
    def test_no_pymodbus_anywhere(self):
        for path in _BASE.glob("*.py"):
            assert "pymodbus" not in path.read_text(encoding="utf-8").lower(), path.name

    def test_manifest_has_no_requirements(self):
        assert '"requirements": []' in _read("manifest.json")

    def test_modbus_modules_make_no_cloud_calls(self):
        for name in ("modbus.py", "modbus_hv.py"):
            src = _read(name)
            assert "aiohttp" not in src, name
            assert "/v3/" not in src, name


def _changelog_section(changelog: str, version: str) -> str:
    """Body of the '## [version]' section, as release.yml extracts it ('' if absent)."""
    body: list[str] = []
    inside = False
    for line in changelog.splitlines():
        if line.startswith(f"## [{version}]"):
            inside = True
        elif inside and line.startswith("## "):
            break
        elif inside:
            body.append(line)
    return "\n".join(body).strip()


class TestReleaseNotes:
    """Release notes come from CHANGELOG.md, so every version needs a non-empty section there."""

    def test_section_helper_rejects_missing_and_empty_sections(self):
        text = "# Log\n\n## [2.0.0] - Unreleased\n\n## [1.0.0]\n\n- old\n"
        assert _changelog_section(text, "2.0.0") == ""
        assert _changelog_section(text, "3.0.0") == ""
        assert _changelog_section(text, "1.0.0") == "- old"

    def test_changelog_has_a_section_for_the_manifest_version(self):
        import json

        version = json.loads(_read("manifest.json"))["version"]
        changelog = pathlib.Path("CHANGELOG.md").read_text(encoding="utf-8")
        assert _changelog_section(changelog, version), (
            f"CHANGELOG.md lacks a non-empty '## [{version}]' section"
        )

    def test_release_workflow_reads_the_changelog(self):
        wf = (pathlib.Path(".github") / "workflows" / "release.yml").read_text(encoding="utf-8")
        assert "CHANGELOG.md" in wf
        assert "::error::CHANGELOG.md" in wf

    def test_release_workflow_marks_hyphenated_versions_as_prereleases(self):
        """v2.0.0-beta.1 must be a pre-release and never "Latest", or HACS would
        offer a test build to every user as an update."""
        wf = (pathlib.Path(".github") / "workflows" / "release.yml").read_text(encoding="utf-8")
        assert "prerelease: ${{ contains(steps.version.outputs.version, '-') }}" in wf
        assert (
            "make_latest: ${{ contains(steps.version.outputs.version, '-') && 'false' || 'true' }}"
            in wf
        )


class TestDeviceClassesExistInHomeAssistant:
    """v2.1.0 shipped `SensorDeviceClass.CARBON_DIOXIDE` (the member is `CO2`;
    `carbon_dioxide` is only its value). The attribute is read when sensor.py is
    imported, so every entry failed setup (#32). The test stub had copied the
    wrong name, so the runtime tests passed.

    The names below are the members present in BOTH Home Assistant 2024.11.0
    (the minimum in hacs.json) and 2026.12.2, taken from
    homeassistant/components/sensor/const.py and binary_sensor/{__init__,const}.py.
    Extend them only from Home Assistant's own source, never from a test stub.
    """

    _SENSOR = frozenset(
        {
            "APPARENT_POWER",
            "AQI",
            "ATMOSPHERIC_PRESSURE",
            "BATTERY",
            "CO",
            "CO2",
            "CONDUCTIVITY",
            "CURRENT",
            "DATA_RATE",
            "DATA_SIZE",
            "DATE",
            "DISTANCE",
            "DURATION",
            "ENERGY",
            "ENERGY_STORAGE",
            "ENUM",
            "FREQUENCY",
            "GAS",
            "HUMIDITY",
            "ILLUMINANCE",
            "IRRADIANCE",
            "MOISTURE",
            "MONETARY",
            "NITROGEN_DIOXIDE",
            "NITROGEN_MONOXIDE",
            "NITROUS_OXIDE",
            "OZONE",
            "PH",
            "PM1",
            "PM10",
            "PM25",
            "POWER",
            "POWER_FACTOR",
            "PRECIPITATION",
            "PRECIPITATION_INTENSITY",
            "PRESSURE",
            "REACTIVE_POWER",
            "SIGNAL_STRENGTH",
            "SOUND_PRESSURE",
            "SPEED",
            "SULPHUR_DIOXIDE",
            "TEMPERATURE",
            "TIMESTAMP",
            "VOLATILE_ORGANIC_COMPOUNDS",
            "VOLATILE_ORGANIC_COMPOUNDS_PARTS",
            "VOLTAGE",
            "VOLUME",
            "VOLUME_FLOW_RATE",
            "VOLUME_STORAGE",
            "WATER",
            "WEIGHT",
            "WIND_SPEED",
        }
    )
    _BINARY = frozenset(
        {
            "BATTERY",
            "BATTERY_CHARGING",
            "CO",
            "COLD",
            "CONNECTIVITY",
            "DOOR",
            "GARAGE_DOOR",
            "GAS",
            "HEAT",
            "LIGHT",
            "LOCK",
            "MOISTURE",
            "MOTION",
            "MOVING",
            "OCCUPANCY",
            "OPENING",
            "PLUG",
            "POWER",
            "PRESENCE",
            "PROBLEM",
            "RUNNING",
            "SAFETY",
            "SMOKE",
            "SOUND",
            "TAMPER",
            "UPDATE",
            "VIBRATION",
            "WINDOW",
        }
    )

    def _used(self, cls: str) -> dict[str, set[str]]:
        import re

        pattern = re.compile(rf"\b{cls}\.([A-Za-z0-9_]+)")
        used: dict[str, set[str]] = {}
        for path in sorted(_BASE.glob("*.py")):
            for name in pattern.findall(path.read_text(encoding="utf-8")):
                used.setdefault(name, set()).add(path.name)
        return used

    def test_sensor_device_classes(self):
        used = self._used("SensorDeviceClass")
        assert "CO2" in used  # guard against the regex silently matching nothing
        unknown = {name: files for name, files in used.items() if name not in self._SENSOR}
        assert not unknown, unknown

    def test_binary_sensor_device_classes(self):
        used = self._used("BinarySensorDeviceClass")
        assert "PROBLEM" in used
        unknown = {name: files for name, files in used.items() if name not in self._BINARY}
        assert not unknown, unknown
