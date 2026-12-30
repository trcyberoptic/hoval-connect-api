# HomeVent UI implementation and verification

1. Share the gateway form across setup, options and local reconfiguration. Use a separate
   confirmed action to disable Modbus. Exercise existing entries, hidden plant bindings, invalid
   addresses, defaults, translated values and unchanged gateway addresses.
2. Derive per-circuit connectivity and fan attributes from the existing snapshot. Test partial
   outages, stale values, failed and superseded writes, and local constant setpoints.
3. Serve the optional module once and use only Home Assistant actions for writes. Test the
   module without a frontend dependency, then drive its controls in a browser.

## Repeatable checks

- Run `python -m pytest tests/ -q`, `ruff check .` and `ruff format --check .` from the repo root.
- Run `node --check custom_components/hoval_connect/frontend/hoval-homevent-card.js`.
- Run `python tests/frontend/homevent_card.py` with Python Playwright and Chromium or Edge.
  This optional test uses a mock Home Assistant object with the packaged card in an offline
  browser. Open `examples/homevent-demo.html` to inspect the simulated states interactively.

## Remaining live checks

Verify the resource loads in a real dashboard and the translated editor and gateway forms
render on the target Home Assistant version. Compare the card with the fan, diagnostics and
program selector on one device. The offline checks establish the service payloads and state
transitions. They cannot establish how a physical controller responds.
