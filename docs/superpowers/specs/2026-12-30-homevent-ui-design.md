# HomeVent controls and connection setup

The optional card takes one HomeVent fan entity and an optional title. It finds the program
selector and connection diagnostics by device, integration and translation key. A renamed
selector keeps working. A missing selector disables only the program list.

## Interaction

- Changing the slider edits a draft. A new program, mode, duration or target invalidates that
  draft. Humidity updates leave it alone. The Home Assistant editor preview is read-only.
- Cloud and hybrid entries show a temporary action. Only the reported end time can establish
  when an override ends. After that time the card waits for a fresh reading. Ending a change
  calls the existing reset action on the fan.
- Local entries require explicit confirmation of the persistent change to constant mode.
  Choosing a different program leaves the constant setpoint saved.
- A successful call to the fan service can precede its delayed write. The fan reports the
  pending percentage and the result of the last slider command. Only the owning request can
  clear or fail the pending state. A failed write may have reached the device, so the card
  makes no automatic retry.

## Data and compatibility

The fan exposes actual and target air volume separately. A Modbus reading does not prove a
target. Connection diagnostics use the coordinator snapshot and remain visible when Home
Assistant omits the attributes of an unavailable fan. Only routes used by that circuit create
diagnostic entities. The existing plant online sensor keeps its meaning.

The integration serves one static module when HTTP loads. Registration as a dashboard resource
is opt-in. No dashboard, authentication data, polling intervals or installed resources are
modified on startup. The new forms translate selector choices and flatten advanced fields at
the UI boundary. Stored option keys, entity IDs and program values remain compatible.
