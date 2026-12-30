// Optional Home Assistant dashboard module. No build step or direct device access.
const TAG = "hoval-homevent-card";
const DOMAIN = "hoval_connect";
const strings = {
  en: {
    title: "Ventilation", local: "Local", hybrid: "Hybrid", cloud: "Cloud", preview: "Preview",
    on: "Turn on", off: "Standby", program: "Program", actual: "Air volume", humidity: "Humidity",
    connected: "connected", disconnected: "offline", unknown: "unknown",
    target: "Target", draft: "New target", pending: "Sending", setting: "Set speed",
    unavailable: "Ventilation unavailable", missing: "Select a Hoval Connect fan.",
    check: "Check the connection and the entity in Home Assistant.",
    offline: "Home Assistant disconnected", noCloud: "Cloud control unavailable",
    plantOffline: "Hoval last reported the system as offline",
    noOverride: "Temporary changes unavailable",
    limited: "Power and program selection still work over Modbus.",
    standby: "Ventilation in standby", resume: "Turn it on or choose a program.",
    permanent: "Saving activates constant mode",
    persistent: "The new constant setpoint stays saved even after switching programs.",
    save: "Save permanently", temporary: "Temporary change", apply: "Apply temporarily",
    endOfPhase: "Until the end of the current phase", FOUR: "For 4 hours", MIDNIGHT: "Until midnight",
    until: "Temporary until", ends: "The underlying program then takes over.",
    reset: "End now", cancel: "Cancel", expired: "End time reached",
    refresh: "Waiting for the next cloud reading.", working: "Sending command…",
    failed: "Could not confirm the change. Check the device before trying again.",
    failedSpeed: "Last speed change failed", noProgram: "Program unavailable",
    durationUnknown: "Duration depends on the integration settings.",
  },
  de: {
    title: "Lüftung", local: "Lokal", hybrid: "Hybrid", cloud: "Cloud", preview: "Vorschau",
    on: "Einschalten", off: "Standby", program: "Programm", actual: "Luftmenge", humidity: "Luftfeuchte",
    connected: "verbunden", disconnected: "offline", unknown: "unbekannt",
    target: "Sollwert", draft: "Neuer Wert", pending: "Angefordert", setting: "Einstellen",
    unavailable: "Lüftung nicht verfügbar", missing: "Einen Lüfter von Hoval Connect auswählen.",
    check: "Verbindung und Entität in Home Assistant prüfen.",
    offline: "Home Assistant nicht verbunden", noCloud: "Cloud-Steuerung nicht verfügbar",
    plantOffline: "Hoval hat die Anlage zuletzt als offline gemeldet",
    noOverride: "Temporäre Änderungen nicht verfügbar",
    limited: "Ein/Aus und Programmwahl funktionieren weiterhin über Modbus.",
    standby: "Lüftung im Standby", resume: "Zum Starten einschalten oder ein Programm wählen.",
    permanent: "Speichern aktiviert den Konstantbetrieb",
    persistent: "Der neue Sollwert bleibt auch nach einem Programmwechsel gespeichert.",
    save: "Dauerhaft speichern", temporary: "Temporäre Änderung", apply: "Temporär übernehmen",
    endOfPhase: "Bis zum Ende der aktuellen Phase", FOUR: "Für 4 Stunden", MIDNIGHT: "Bis Mitternacht",
    until: "Temporär bis", ends: "Danach übernimmt wieder das eingestellte Programm.",
    reset: "Jetzt beenden", cancel: "Abbrechen", expired: "Endzeit erreicht",
    refresh: "Nächste Cloud-Aktualisierung steht aus.", working: "Befehl wird übermittelt…",
    failed: "Änderung nicht bestätigt. Vor erneutem Senden den Gerätestatus prüfen.",
    failedSpeed: "Letzte Änderung der Luftmenge fehlgeschlagen", noProgram: "Programm nicht verfügbar",
    durationUnknown: "Die Dauer ist in den Einstellungen der Integration festgelegt.",
  },
};

// Keep the original select values for calls and automations. The integration
// returns options in API_PROGRAMS order, with custom names on the two weeks.
function programLabels(options, german) {
  if (!german) return options;
  const defaults = ["Week 1", "Week 2", "Eco mode", "Standby", "Constant"];
  const translated = ["Woche 1", "Woche 2", "Sparbetrieb", "Standby", "Konstantbetrieb"];
  const labels = options.map((value, i) => value === defaults[i] ? translated[i] : value);
  // A custom name may match a translated default. Never offer ambiguous labels.
  return new Set(labels).size === options.length ? labels : options;
}

function isHomeVent(hass, id) {
  const entry = hass.entities?.[id];
  return id.startsWith("fan.") && (entry ? entry.platform === DOMAIN :
    Boolean(hass.states[id]?.attributes.connection_mode));
}

function relatedEntities(registry, devices, entity) {
  const result = {};
  const device = registry?.[entity]?.device_id;
  if (!device) return result;
  const plant = devices?.[device]?.via_device_id;
  for (const [id, entry] of Object.entries(registry)) {
    if (entry.platform !== DOMAIN) continue;
    if (plant && entry.device_id === plant && id.startsWith("binary_sensor.") &&
        entry.translation_key === "plant_online") {
      result.plant = id;
    }
    if (entry.device_id !== device) continue;
    if (id.startsWith("select.") && entry.translation_key === "program") result.program = id;
    if (id.startsWith("binary_sensor.") && ["cloud_connected", "modbus_connected"].includes(entry.translation_key)) {
      result[entry.translation_key] = id;
    }
  }
  return result;
}

// HA omits extra attributes from unavailable fans. The circuit's diagnostic
// sensors can still tell us which control routes were available at the last poll.
function routeStatus(attribute, sensor) {
  if (typeof attribute === "boolean") return attribute;
  return sensor?.state === "on" ? true : sensor?.state === "off" ? false : null;
}

const template = document.createElement("template");
// Static markup only. Entity names, program options and errors never become HTML.
template.innerHTML = `
<style>
  :host {
    display:block; color:var(--primary-text-color); font-size:14px;
    --hv-accent:var(--primary-color,#0277a4);
    --hv-bg:var(--ha-card-background,var(--card-background-color,#fff));
    --hv-ink:var(--primary-text-color,#162935);
    --hv-dim:var(--secondary-text-color,#4e626f);
    --hv-tone:color-mix(in srgb,var(--hv-accent) 12%,var(--hv-bg));
    --hv-link:color-mix(in srgb,var(--hv-accent) 55%,var(--hv-ink));
  }
  * { box-sizing:border-box }
  [hidden] { display:none !important }
  ha-card {
    display:block; padding:18px; container-type:inline-size; color:var(--hv-ink);
    font-variant-numeric:tabular-nums; line-height:1.4; overflow-wrap:anywhere;
  }
  header,.row,.name,.actions,.links,#status { display:flex; align-items:center; gap:10px }
  header,.row,#status { justify-content:space-between }
  .row,.actions,.links,#status { flex-wrap:wrap }
  .name { min-width:0 }
  .icon {
    display:grid; place-items:center; width:44px; height:44px; flex:none;
    border-radius:50%; color:var(--hv-link); background:var(--hv-tone);
  }
  h2 { font-size:19px; font-weight:500; margin:0; line-height:1.25 }
  .muted,.links { font-size:13px; color:var(--hv-dim) }
  .links { margin:12px 0 14px; gap:6px 16px }
  .links span::before {
    content:""; display:inline-block; border-radius:50%; height:8px; width:8px;
    background:var(--hv-dim); margin-inline-end:6px;
  }
  .links .up::before { background:var(--success-color,#18845f) }
  .links .down::before { background:var(--error-color,#c63c33) }
  .program { padding:10px 0; border-block:1px solid var(--divider-color,#8884); margin:12px 0 }
  button,select,input { font:inherit; cursor:pointer; min-height:44px; max-width:100% }
  button,select {
    color:var(--hv-ink); background:var(--hv-bg); border:1px solid var(--divider-color,#8885);
    border-radius:10px; padding:8px 12px; font-weight:500;
  }
  button { border-radius:24px }
  button:hover:not(:disabled) { filter:brightness(.94) }
  button:focus-visible,select:focus-visible,input:focus-visible { outline:2px solid var(--hv-accent); outline-offset:2px }
  button:disabled,select:disabled,input:disabled { opacity:.55; cursor:default }
  button.primary { color:var(--hv-bg); background:var(--hv-link); border:none; padding-inline:16px }
  #power { flex:none; color:var(--hv-link); border-color:transparent; background:var(--hv-tone) }
  #program { min-width:0; flex:0 1 auto; max-width:68%; text-overflow:ellipsis }
  .metrics { display:grid; grid-template-columns:repeat(3,1fr); gap:8px; align-items:end }
  .metrics strong { display:block; font-size:23px; font-weight:500; margin-top:3px }
  #target { color:var(--hv-link) }
  input { width:100%; margin:0; accent-color:var(--hv-link) }
  .limits { font-size:12px }
  #status { margin-top:14px; background:var(--hv-tone); border-radius:12px; padding:14px }
  #status.warn { background:color-mix(in srgb,var(--warning-color,#ee9a23) 15%,var(--hv-bg)) }
  #detail { flex:1 1 165px }
  #heading { font-weight:600 }
  #note { font-size:13px; margin-top:3px }
  #error {
    color:color-mix(in srgb,var(--error-color,#c63c33) 52%,var(--hv-ink));
    margin-top:12px; font-weight:500;
  }
  @container (width < 390px) {
    .actions,.actions .primary { flex:1 1 auto }
    .actions { width:100% }
    .metrics strong { font-size:20px }
    #program { font-size:16px }
  }
  @container (width < 270px) {
    header { flex-wrap:wrap }
    #program { width:100%; max-width:100% }
    .metrics strong { font-size:18px }
  }
</style>
<ha-card>
  <header>
    <div class="name">
      <div class="icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="currentColor" width="26" height="26">
          <path d="M9.2 9.7C5 4.5 9 1 13.7 1.4c4 .3 3.2 3.2-.9 7.2a3.5 3.5 0 0 0-3.6 1.1Z"/>
          <path transform="rotate(120 12 12)" d="M9.2 9.7C5 4.5 9 1 13.7 1.4c4 .3 3.2 3.2-.9 7.2a3.5 3.5 0 0 0-3.6 1.1Z"/>
          <path transform="rotate(240 12 12)" d="M9.2 9.7C5 4.5 9 1 13.7 1.4c4 .3 3.2 3.2-.9 7.2a3.5 3.5 0 0 0-3.6 1.1Z"/>
          <circle cx="12" cy="12" r="2.4"/>
        </svg>
      </div>
      <div><h2 id="name"></h2><div class="muted" id="mode"></div></div>
    </div>
    <button type="button" id="power"></button>
  </header>
  <div class="links"><span id="cloud"></span><span id="modbus"></span></div>
  <div class="row program">
    <label for="program" id="programLabel"></label>
    <select id="program"></select>
  </div>
  <div class="metrics">
    <div><label class="muted" id="targetLabel" for="volume"></label><strong id="target"></strong></div>
    <div><span class="muted" id="actualLabel"></span><strong id="actual"></strong></div>
    <div><span class="muted" id="humidityLabel"></span><strong id="humidity"></strong></div>
  </div>
  <input type="range" id="volume" min="15" max="100" step="1" aria-describedby="heading note">
  <div class="muted row limits"><span>15 %</span><span>100 %</span></div>
  <div id="status">
    <div id="detail" role="status" aria-atomic="true"><div id="heading"></div><div id="note"></div></div>
    <div class="actions">
      <button type="button" id="cancel"></button>
      <button type="button" id="apply" class="primary"></button>
      <button type="button" id="reset" class="primary"></button>
    </div>
  </div>
  <div id="error" role="alert"></div>
</ha-card>`;

class HovalHomeVentCard extends HTMLElement {
  static getConfigForm() {
    return { schema: [
      { name: "entity", required: true, selector: { entity: { filter: { domain: "fan", integration: DOMAIN } } } },
      { name: "name", selector: { text: {} } },
    ] };
  }

  static getStubConfig(hass, entities = [], fallback = []) {
    const entity = [...entities, ...fallback, ...Object.keys(hass.states)].find(id => isHomeVent(hass, id));
    return entity ? { entity } : {};
  }

  getCardSize() { return 8; }
  getGridOptions() { return { columns: 12, min_columns: 6, rows: "auto" }; }

  constructor() {
    super();
    const root = this.attachShadow({ mode: "open" });
    root.append(template.content.cloneNode(true));
    const ui = this.ui = Object.fromEntries([...root.querySelectorAll("[id]")].map(el => [el.id, el]));
    ui.volume.oninput = () => {
      this.draft = ui.volume.valueAsNumber;
      this.error = false;
      this.render();
    };
    ui.cancel.onclick = () => { this.draft = undefined; this.render(); };
    ui.apply.onclick = () => this.send("fan", "set_percentage", { percentage: this.draft });
    ui.reset.onclick = () => this.send(DOMAIN, "reset_temporary_change");
    ui.power.onclick = () => this.send("fan", this.fan.state === "off" ? "turn_on" : "turn_off");
    ui.program.onchange = () =>
      this.send("select", "select_option", { option: ui.program.value }, this.related.program);
  }

  setConfig(config) {
    if (typeof config.entity !== "string" || !/^fan\.[a-z0-9_]+$/.test(config.entity)) {
      throw new Error("Hoval HomeVent · entity: fan.…");
    }
    if (config.entity !== this.config?.entity) {
      this.request = this.draft = this.context = undefined;
      this.error = false;
    }
    this.config = config;
    this.sync(true);
  }

  set hass(hass) {
    const previous = this._hass;
    this._hass = hass;
    this.sync(previous?.entities !== hass.entities || previous?.devices !== hass.devices ||
      previous?.connected !== hass.connected ||
      previous?.language !== hass.language || previous?.locale !== hass.locale ||
      previous?.config?.time_zone !== hass.config?.time_zone);
  }

  connectedCallback() { this.sync(true); }
  disconnectedCallback() { clearTimeout(this.timer); }

  set preview(value) {
    this._preview = Boolean(value);
    this.sync(true);
  }

  get preview() { return this._preview; }

  sync(force) {
    const hass = this._hass;
    if (!this.config || !hass) return;
    const id = this.config.entity;
    if (force || !this.related) this.related = relatedEntities(hass.entities, hass.devices, id);
    const fan = hass.states[id];
    const program = hass.states[this.related.program];
    const cloud = hass.states[this.related.cloud_connected];
    const modbus = hass.states[this.related.modbus_connected];
    const plant = hass.states[this.related.plant];
    if (!force && this.fan === fan && this.program === program && this.cloud === cloud &&
        this.modbus === modbus && this.plant === plant) return;
    this.fan = fan;
    this.program = program;
    this.cloud = cloud;
    this.modbus = modbus;
    this.plant = plant;

    // Discard a draft if its meaning changes (especially temporary -> persistent).
    // Unrelated readings, such as humidity updates, must not move a slider mid-drag.
    const a = fan?.attributes || {};
    const context = [fan?.state, program?.state, a.connection_mode, a.override_duration,
      a.temporary_change_end, a.air_volume_target, a.command_status, hass.connected];
    if (context.some((value, i) => value !== this.context?.[i])) this.draft = undefined;
    this.context = context;
    this.render();
  }

  async send(domain, service, data = {}, id = this.config.entity) {
    if (this.preview || this.request || !id || this._hass.connected === false) return;
    const request = this.request = {};
    this.draft = undefined;
    this.error = false;
    this.render();
    try {
      await this._hass.callService(domain, service, { entity_id: id, ...data });
    } catch {
      // A timeout can leave the result unknown. Do not retry or expose raw errors.
      if (this.request === request) this.error = true;
    } finally {
      if (this.request === request) {
        this.request = undefined;
        this.render();
      }
    }
  }

  updateProgram(german, t, disabled) {
    const select = this.ui.program;
    const options = this.program?.attributes.options ?? [];
    const selected = this.program?.state;
    const valid = options.includes(selected);
    const labels = programLabels(options, german);
    const signature = JSON.stringify([options, labels, valid, t.noProgram]);
    if (this.programSignature !== signature) {
      this.programSignature = signature;
      const choices = options.map((value, i) => new Option(labels[i], value));
      if (!valid) {
        const empty = new Option(t.noProgram, "");
        empty.disabled = true;
        choices.unshift(empty);
      }
      select.replaceChildren(...choices);
    }
    select.value = valid ? selected : "";
    select.disabled = disabled || !options.length || selected === "unavailable";
  }

  render() {
    const hass = this._hass, ui = this.ui;
    const german = hass.language?.startsWith("de");
    const t = german ? strings.de : strings.en;
    const a = this.fan?.attributes || {};
    const mode = a.connection_mode;
    const local = mode === "local";
    const missing = !this.fan || !isHomeVent(hass, this.config.entity);
    const connected = hass.connected !== false;
    const off = this.fan?.state === "off";
    const active = a.temporary_change_active === true && !local;
    const pending = a.command_status === "pending";
    const busy = Boolean(this.request) || pending;
    const powered = off || this.fan?.state === "on";
    const route = mode === "cloud" ? a.cloud_connected : a.modbus_connected;
    const available = !missing && connected && powered && route === true;
    // The route can be down even when Hoval responded successfully. Only the
    // parent plant's online sensor tells us that Hoval reported it offline.
    const cloud = routeStatus(a.cloud_connected, this.cloud);
    const modbus = routeStatus(a.modbus_connected, this.modbus);
    const plantOffline = !local && !missing && cloud === false && this.plant?.state === "off";
    const canControl = available && !this.preview && !busy;
    const speed = canControl && !off && (local || a.cloud_connected === true);
    if (!speed) this.draft = undefined;
    const editing = this.draft !== undefined;
    const end = active && a.temporary_change_end ? Date.parse(a.temporary_change_end) : NaN;
    const expired = end <= Date.now();
    clearTimeout(this.timer);
    if (this.isConnected && end > Date.now()) {
      this.timer = setTimeout(() => this.render(), Math.min(end - Date.now() + 50, 2147483647));
    }

    ui.name.textContent = this.config.name || a.friendly_name || t.title;
    const subtitle = this.preview ? t.preview : "HomeVent";
    ui.mode.textContent = ["local", "hybrid", "cloud"].includes(mode) ? subtitle + " · " + t[mode] : subtitle;
    ui.power.textContent = off ? t.on : t.off;
    ui.power.disabled = !canControl;
    ui.programLabel.textContent = t.program;
    this.updateProgram(german, t, !canControl);

    for (const [key, value] of [["cloud", cloud], ["modbus", modbus]]) {
      const badge = ui[key];
      badge.hidden = mode ? mode === (key === "cloud" ? "local" : "cloud") : !this[key];
      const known = connected && value !== null;
      badge.className = !known ? "" : value ? "up" : "down";
      badge.textContent = key === "cloud" && known && !value ? t.noCloud :
        (key === "cloud" ? "Cloud " : "Modbus ") +
        (!known ? t.unknown : value ? t.connected : t.disconnected);
    }

    const percent = n => Number.isFinite(n) ? n.toLocaleString(german ? "de" : "en") + " %" : "—";
    const target = expired || off ? null : a.air_volume_target;
    const value = editing ? this.draft : pending ? a.command_percentage : target;
    ui.targetLabel.textContent = editing ? t.draft : pending ? t.pending : target == null ? t.setting : t.target;
    ui.target.textContent = percent(value);
    ui.actualLabel.textContent = t.actual;
    ui.actual.textContent = percent(a.air_volume_actual);
    ui.humidityLabel.textContent = t.humidity;
    ui.humidity.textContent = percent(a.humidity_actual);
    ui.volume.disabled = !speed;
    const position = value ?? a.air_volume_actual;
    ui.volume.value = Math.max(15, Math.min(100, Math.round(position ?? 15)));
    ui.volume.setAttribute("aria-valuetext", position == null ? t.unknown : percent(ui.volume.valueAsNumber));

    ui.apply.hidden = ui.cancel.hidden = !editing;
    ui.apply.textContent = local ? t.save : t.apply;
    ui.cancel.textContent = t.cancel;
    ui.reset.hidden = !active || expired || !available || busy || editing || !a.cloud_connected;
    ui.reset.disabled = !canControl;
    ui.reset.textContent = t.reset;
    ui.status.classList.toggle("warn", !available || local || a.cloud_connected === false);
    let heading, note;
    if (!connected) {
      heading = t.offline;
    } else if (!available) {
      heading = missing ? t.missing : t.unavailable;
      note = plantOffline ? t.plantOffline : t.check;
    } else if (busy) {
      heading = t.working;
    } else if (!local && !a.cloud_connected) {
      heading = plantOffline ? t.plantOffline : t.noOverride;
      note = t.limited;
    } else if (active && !editing) {
      heading = expired ? t.expired : t.temporary;
      if (Number.isFinite(end) && !expired) {
        const timeZone = hass.locale?.time_zone === "local" ? undefined : hass.config?.time_zone;
        const locale = german ? "de" : "en";
        const day = new Intl.DateTimeFormat(locale, { timeZone });
        const today = day.format(end) === day.format(Date.now());
        const format = hass.locale?.time_format;
        const until = new Intl.DateTimeFormat(locale, {
          timeZone, hour: "2-digit", minute: "2-digit",
          hour12: format === "12" ? true : format === "24" ? false : undefined,
          ...(today ? {} : { day: "numeric", month: "short" }),
        }).format(end);
        heading = t.until + " " + until;
      }
      note = expired ? t.refresh : t.ends;
    } else if (off) {
      heading = t.standby;
      note = t.resume;
    } else if (local) {
      heading = t.permanent;
      note = t.persistent;
    } else {
      heading = t.temporary;
      note = t[a.override_duration] || t.durationUnknown;
    }
    ui.heading.textContent = heading;
    ui.note.textContent = note || "";
    ui.note.hidden = !note;
    const failed = a.command_status === "failed" && !busy;
    ui.error.hidden = !this.error && !failed;
    ui.error.textContent = this.error ? t.failed : failed ?
      t.failedSpeed + " (" + percent(a.command_percentage) + ")" : "";
  }
}

if (!customElements.get(TAG)) {
  customElements.define(TAG, HovalHomeVentCard);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: TAG, name: "Hoval HomeVent", preview: true });
}
