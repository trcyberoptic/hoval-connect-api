"""Opt-in offline browser smoke test: python tests/frontend/homevent_card.py.

Install Playwright for Python and Chromium or set PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH.
On Windows, an installed Edge also works. No running Home Assistant is needed.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

COMPONENT = Path(__file__).resolve().parents[2] / "custom_components/hoval_connect"
CARD = COMPONENT / "frontend" / "hoval-homevent-card.js"

MOCK_HASS = """
({mode, lang, state, fail, attrs}) => {
  const card = document.createElement('hoval-homevent-card');
  window.card = card;
  document.body.replaceChildren(card);
  card.setConfig({entity: 'fan.vent', name: 'HomeVent'});
  window.calls = [];
  const entity = (entity_id, translation_key, device_id = 'device') =>
    ({entity_id, translation_key, device_id, platform: 'hoval_connect'});
  const entities = [
    entity('fan.vent', 'ventilation'), entity('select.other', 'program', 'other'),
    entity('select.my_program', 'program'), entity('binary_sensor.remote', 'cloud_connected'),
    entity('binary_sensor.gateway', 'modbus_connected'),
    entity('binary_sensor.here', 'plant_online', 'plant'),
    entity('binary_sensor.elsewhere', 'plant_online', 'other')
  ];
  const program = {state: 'Week 1', attributes: {options:
    ['Week 1', 'Weekend', 'Eco mode', 'Standby', 'Constant']}};
  const fan = {entity_id: 'fan.vent', state, attributes: {
    percentage: 40, connection_mode: mode, cloud_connected: mode !== 'local' || null,
    modbus_connected: mode !== 'cloud' || null, air_volume_actual: 40, humidity_actual: 43,
    air_volume_target: mode === 'cloud' ? 40 : null, command_status: 'idle',
    command_percentage: null, override_duration: mode === 'local' ? null : 'endOfPhase',
    temporary_change_active: mode === 'local' ? null : false,
    temporary_change_end: null, temporary_change_value: null, ...attrs
  }};
  const hass = {
    language: lang, locale: {language: lang, time_format: '24'}, config: {time_zone: 'UTC'},
    entities: Object.fromEntries(entities.map(entry => [entry.entity_id, entry])),
    devices: {device: {via_device_id: 'plant'}},
    states: {'fan.vent': fan, 'select.my_program': {...program, entity_id: 'select.my_program'},
      'binary_sensor.remote': {state: 'on'}, 'binary_sensor.gateway': {state: 'off'},
      'binary_sensor.here': {state: 'unavailable'}, 'binary_sensor.elsewhere': {state: 'off'},
      'select.other': {...program, entity_id: 'select.other'}},
    async callService(domain, service, data) {
      window.calls.push([domain, service, data]);
      if (fail) throw new Error('Offline');
    }
  };
  window.hass = hass;
  window.updateFan = changes => {
    const state = hass.states['fan.vent'];
    hass.states = {...hass.states, 'fan.vent': {...state, attributes: {...state.attributes, ...changes}}};
    card.hass = {...hass};
  };
  card.hass = hass;
}
"""


def check_card(page: Page) -> None:
    """Drive the actual custom element with synthetic HA snapshots."""
    page.set_default_timeout(2500)
    page.set_content("<!doctype html><body></body>")
    page.evaluate("""customElements.define('ha-card', class extends HTMLElement {
        connectedCallback() { this.style.display = 'block'; }
    })""")
    page.add_script_tag(path=str(CARD), type="module")
    page.wait_for_function("!!customElements.get('hoval-homevent-card')")

    def show(mode="hybrid", *, lang="de", state="on", fail=False, **attrs):
        page.evaluate(MOCK_HASS, dict(mode=mode, lang=lang, state=state, fail=fail, attrs=attrs))
        expect(page.locator("#volume")).to_be_attached()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    volume, apply = page.locator("#volume"), page.locator("#apply")
    program, power = page.locator("#program"), page.locator("#power")
    status, error = page.locator("#status"), page.locator("#error")

    show("local")
    assert page.evaluate("card.constructor.getStubConfig(hass).entity") == "fan.vent"
    expect(program.locator("option:checked")).to_have_text("Woche 1")
    expect(program.locator("option[value='Eco mode']")).to_have_text("Sparbetrieb")
    volume.fill("58")
    page.locator("#cancel").click()
    expect(apply).to_be_hidden()
    expect(volume).to_have_value("40")
    volume.fill("70")
    expect(status).to_contain_text(re.compile("konstant|dauerhaft", re.I))
    page.evaluate("updateFan({humidity_actual: 44})")
    expect(volume).to_have_value("70")
    assert page.evaluate("calls") == []
    apply.click()
    assert page.evaluate("calls") == [
        ["fan", "set_percentage", {"entity_id": "fan.vent", "percentage": 70}]
    ]
    page.evaluate("updateFan({command_status:'failed', command_percentage:70})")
    expect(error).to_be_visible()
    expect(error).not_to_be_empty()

    show(
        temporary_change_active=True,
        temporary_change_end="2099-01-01T21:30:00Z",
        temporary_change_value=70,
        air_volume_target=70,
    )
    expect(status).to_contain_text("21:30")
    page.evaluate("card.preview = true")
    for control in (volume, program, power, page.locator("#reset")):
        expect(control).to_be_disabled()
    assert page.evaluate("calls") == []
    page.evaluate("card.preview = false")
    page.locator("#reset").click()
    assert page.evaluate("calls") == [
        ["hoval_connect", "reset_temporary_change", {"entity_id": "fan.vent"}]
    ]
    page.evaluate("updateFan({temporary_change_end:'2001-01-01T00:00:00Z'})")
    expect(page.locator("#reset")).to_be_hidden()
    expect(status).to_contain_text("Endzeit erreicht")

    show("cloud", override_duration="FOUR")
    expect(status).to_contain_text("4 Stunden")
    volume.fill("50")
    page.evaluate(
        "updateFan({connection_mode:'local', modbus_connected:true, cloud_connected:null})"
    )
    expect(apply).to_be_hidden()
    assert page.evaluate("calls") == []
    page.evaluate("updateFan({command_status:'pending',command_percentage:68})")
    expect(power).to_be_disabled()
    expect(volume).to_be_disabled()
    expect(page.locator("#target")).to_contain_text("68")

    show(cloud_connected=False, temporary_change_active=None)
    expect(page.locator("#cloud")).to_have_text("Cloud-Steuerung nicht verfügbar")
    expect(status).to_contain_text("Temporäre Änderungen nicht verfügbar")
    page.evaluate("""hass.states = {...hass.states, 'binary_sensor.here': {state:'off'}};
        card.hass = {...hass}""")
    expect(status).to_contain_text("Hoval hat die Anlage zuletzt als offline gemeldet")
    expect(status).to_contain_text("Modbus")
    expect(volume).to_be_disabled()
    expect(power).to_be_enabled()
    expect(program).to_be_enabled()
    page.evaluate("card.hass = {...hass, devices: undefined}")
    expect(status).to_contain_text("Temporäre Änderungen nicht verfügbar")
    page.evaluate("card.hass = {...hass, language: 'en'}")
    expect(status).to_contain_text("Hoval last reported the system as offline")
    page.evaluate("updateFan({cloud_connected:true})")
    expect(page.locator("#cloud")).to_have_text("Cloud verbunden")
    expect(volume).to_be_enabled()
    expect(status).not_to_contain_text("offline")
    page.evaluate("updateFan({cloud_connected:false})")
    assert page.evaluate("calls") == []
    program.select_option("Weekend")
    power.click()
    assert page.evaluate("calls") == [
        ["select", "select_option", {"entity_id": "select.my_program", "option": "Weekend"}],
        ["fan", "turn_off", {"entity_id": "fan.vent"}],
    ]

    page.set_viewport_size({"width": 720, "height": 620})
    show("cloud", lang="en", fail=True)
    volume.fill("55")
    expect(status).to_contain_text(re.compile("until|temporar|override|end of", re.I))
    apply.click()
    expect(error).to_be_visible()
    expect(error).not_to_be_empty()
    show(modbus_connected=False, state="unavailable")
    for control in (volume, program, power):
        expect(control).to_be_disabled()
    # Unavailable HA entities omit their extra attributes. Diagnostics still work.
    page.evaluate("""card.hass = {...hass, states: {...hass.states,
      'fan.vent': {state:'unavailable', attributes:{}}}}""")
    expect(page.locator("#cloud")).to_have_text("Cloud verbunden")
    expect(page.locator("#modbus")).to_have_text("Modbus offline")
    page.evaluate("""card.hass = {...hass, states: {...hass.states,
      'fan.vent': {state:'unavailable', attributes:{}},
      'binary_sensor.here': {state:'off'}, 'binary_sensor.remote': {state:'off'}}}""")
    expect(status).to_contain_text("Hoval hat die Anlage zuletzt als offline gemeldet")
    for control in (volume, program, power):
        expect(control).to_be_disabled()

    show(state="off")
    expect(volume).to_be_disabled()
    power.click()
    assert page.evaluate("calls") == [["fan", "turn_on", {"entity_id": "fan.vent"}]]


if __name__ == "__main__":
    with sync_playwright() as playwright:
        executable = os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
        if (
            not executable
            and os.name == "nt"
            and not Path(playwright.chromium.executable_path).exists()
        ):
            for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
                if root := os.getenv(key):
                    edge = Path(root) / "Microsoft/Edge/Application/msedge.exe"
                    if edge.is_file():
                        executable = str(edge)
                        break
        browser = playwright.chromium.launch(headless=True, executable_path=executable)
        page = browser.new_page(
            offline=True, viewport={"width": 320, "height": 620}, timezone_id="UTC"
        )
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        check_card(page)
        assert not errors, errors
        browser.close()
        print("HomeVent card browser checks passed")
