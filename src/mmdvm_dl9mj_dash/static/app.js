"use strict";
const $ = (selector) => document.querySelector(selector);
const unknown = "—";
const historyLimit = 15;
const shown = (value) => value === null || value === undefined || value === "" ? unknown : String(value);
const title = (value) => value ? value[0].toUpperCase() + value.slice(1).replaceAll("_", " ") : "Unknown";
const numeric = (value, digits, unit = "") => Number.isFinite(value) ? value.toFixed(digits) + unit : unknown;
const destination = (call) => call ? `${call.group ? "TG" : "Private"} ${shown(call.destination)}` : unknown;
let state = null, receivedAt = 0, streamConnected = false, historyKey = "", logKey = "";
const wavelogEnabled = document.body.dataset.wavelogEnabled === "true";
let qsoRequestId = "", qsoSaving = false, stationProfiles = null;

try {
  const saved = localStorage.getItem("mmdvm-theme");
  if (["light", "dark"].includes(saved)) document.documentElement.dataset.theme = saved;
} catch (_) { /* Theme also works with browser storage disabled. */ }
$("#theme").addEventListener("click", () => {
  const dark = document.documentElement.dataset.theme === "dark" ||
    (!document.documentElement.dataset.theme && matchMedia("(prefers-color-scheme: dark)").matches);
  const theme = dark ? "light" : "dark";
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem("mmdvm-theme", theme); } catch (_) { /* Optional preference. */ }
});

function node(tag, content, className) {
  const result = document.createElement(tag);
  result.textContent = shown(content);
  if (className) result.className = className;
  return result;
}
function badge(element, label, status) {
  element.textContent = label;
  element.dataset.status = status;
}
function localTime(stamp) {
  return Number.isFinite(stamp) ? new Date(stamp * 1000).toLocaleString() : unknown;
}
function callsignFrom(value) {
  if (typeof value !== "string") return null;
  return value.toUpperCase().split(/[\s,;()]+/).find((part) =>
    part.length >= 3 && part.length <= 32 && /[A-Z]/.test(part) && /[0-9]/.test(part) &&
    /^[A-Z0-9]{1,16}(?:\/[A-Z0-9]{1,16}){0,2}$/.test(part)) || null;
}
function renderCallsign(container, label, call) {
  const candidate = callsignFrom(label);
  const own = state?.system.callsign?.toUpperCase();
  const key = `${label}|${call?.id}|${own}`;
  if (container.dataset.callKey === key) return;
  container.dataset.callKey = key;
  container.textContent = shown(label);
  if (wavelogEnabled && candidate && call && !candidate.split("/").includes(own)) {
    const button = node("button", label, "callsign-button");
    button.type = "button";
    button.title = `Log a QSO with ${candidate} to Wavelog`;
    button.addEventListener("click", () => openQso(call.id, call, candidate));
    container.replaceChildren(button);
  }
}
function utcInput(stamp) {
  return new Date(stamp * 1000).toISOString().slice(0, 19);
}
function qsoMessage(message, status = "") {
  $("#qso-message").textContent = message;
  $("#qso-message").dataset.status = status;
}
async function openQso(id, fallback, candidate) {
  if (qsoSaving) return;
  const active = Object.values(state.slots).map((slot) => slot.call).find((call) => call?.id === id);
  const call = active || state.history.find((entry) => entry.id === id) || fallback;
  const start = call.timestamp, end = active ? Math.max(start, Date.now() / 1000) : start + (call.duration || 0);
  qsoRequestId = Array.from(crypto.getRandomValues(new Uint32Array(4)), (n) => n.toString(16).padStart(8, "0")).join("");
  const requestId = qsoRequestId;
  $("#qso-form").reset();
  $("#qso-form").querySelectorAll("input, select, textarea, button").forEach((el) => { el.disabled = false; });
  $("#qso-callsign").value = candidate;
  $("#qso-start").value = utcInput(start);
  $("#qso-end").value = utcInput(end);
  $("#qso-tx").value = Number.isFinite(state.system.rx_frequency) ? (state.system.rx_frequency / 1e6).toFixed(6) : "";
  $("#qso-rx").value = Number.isFinite(state.system.tx_frequency) ? (state.system.tx_frequency / 1e6).toFixed(6) : "";
  const notes = ["DMR", `TS${call.slot}`, destination(call), call.dmr_id ? `DMR ID ${call.dmr_id}` : "",
    `Heard from ${call.origin === "rf" ? "local RF" : "network"}`, state.system.callsign ? `Hotspot ${state.system.callsign}` : "",
    state.system.color_code !== undefined ? `CC ${state.system.color_code}` : "",
    `Observed transmission ${numeric((end - start), 1, " s")}`,
    Number.isFinite(call.ber) ? `Observed BER ${numeric(call.ber, 1, "%")}` : "",
    call.origin === "rf" && Number.isFinite(call.rssi) ? `Local RF RSSI ${numeric(call.rssi, 0, " dBm")}` : ""];
  $("#qso-comment").value = notes.filter(Boolean).join("; ");
  $("#qso-save").disabled = true;
  $("#qso-station").replaceChildren(new Option("Loading stations…", ""));
  qsoMessage(state.demo ? "Demo mode: logging is disabled." : "Loading Wavelog station profiles…");
  $("#qso-dialog").showModal();
  try {
    if (!stationProfiles) {
      const response = await fetch("/api/wavelog/stations");
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Could not load station profiles.");
      stationProfiles = result.stations;
    }
    if (qsoRequestId !== requestId) return;
    if (!stationProfiles.length) throw new Error("No Wavelog station profiles found. Check your API key and station setup.");
    const choices = [new Option("Choose a station profile", ""), ...stationProfiles.map((s) => new Option(s.name, String(s.id)))];
    $("#qso-station").replaceChildren(...choices);
    const activeStations = stationProfiles.filter((s) => s.active);
    if (stationProfiles.length === 1) $("#qso-station").value = String(stationProfiles[0].id);
    else if (activeStations.length === 1) $("#qso-station").value = String(activeStations[0].id);
    $("#qso-save").disabled = state.demo;
    qsoMessage(state.demo ? "Demo mode: logging is disabled." : "Review the fields, then confirm the two-way QSO.");
  } catch (error) {
    if (qsoRequestId === requestId) qsoMessage(error.message || "Could not load Wavelog station profiles.", "error");
  }
}
$("#qso-close").addEventListener("click", () => { if (!qsoSaving) $("#qso-dialog").close(); });
$("#qso-dialog").addEventListener("cancel", (event) => { if (qsoSaving) event.preventDefault(); });
$("#qso-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (qsoSaving || $("#qso-save").disabled) return;
  const data = Object.fromEntries(new FormData(event.currentTarget));
  data.confirmed = $("#qso-confirm").checked;
  data.time_on += "Z";
  data.time_off += "Z";
  data.request_id = qsoRequestId;
  qsoSaving = true;
  let finished = false;
  $("#qso-form").querySelectorAll("input, select, textarea, button").forEach((el) => { el.disabled = true; });
  qsoMessage("Saving to Wavelog…");
  try {
    const response = await fetch("/api/wavelog/qso", {method: "POST",
      headers: {"Content-Type": "application/json", "X-CSRF-Token": $("meta[name=csrf-token]").content},
      body: JSON.stringify(data)});
    const result = await response.json();
    finished = response.ok || Boolean(result.uncertain);
    if (!response.ok) throw new Error(result.error || "Wavelog did not confirm the QSO.");
    qsoMessage("QSO saved to Wavelog.", "success");
  } catch (error) {
    // A lost browser response can occur after Wavelog saved the QSO; never retry automatically.
    if (error instanceof TypeError || error instanceof SyntaxError) {
      finished = true;
      qsoMessage("Result unknown. Check your Wavelog logbook before making another submission.", "error");
    } else qsoMessage(error.message, "error");
  } finally {
    qsoSaving = false;
    $("#qso-form").querySelectorAll("input, select, textarea, button").forEach((el) => { el.disabled = false; });
    $("#qso-save").disabled = finished || state.demo;
  }
});
function renderSlots() {
  if (!state) return;
  for (const n of [1, 2]) {
    const slot = state.slots[n], card = $(`#slot-${n}`), call = slot.call;
    const status = streamConnected ? slot.status : "disconnected";
    const active = status === "active" && call;
    card.dataset.status = status;
    card.dataset.origin = active ? call.origin : "";
    card.querySelector(".slot-status").textContent = active ? `${call.origin === "rf" ? "RF" : "Network"} · Active` : title(status);
    const label = active ? (call.callsign || shown(call.dmr_id)) : {
      idle: "Listening", unknown: "Waiting for status", disconnected: "Disconnected",
    }[status] || "Waiting for status";
    renderCallsign(card.querySelector(".slot-callsign"), label, active ? call : null);
    card.querySelector(".slot-destination").textContent = active ? destination(call) :
      status === "idle" ? "Ready for the next transmission" : "Activity cannot currently be confirmed";
    card.querySelector(".source-id").textContent = active ? shown(call.dmr_id) : unknown;
    card.querySelector(".duration").textContent = active ? numeric(call.duration + (performance.now() - receivedAt) / 1000, 1, " s") : unknown;
    card.querySelector(".ber").textContent = active ? numeric(call.ber, 1, "%") : unknown;
    card.querySelector(".rssi").textContent = active ? numeric(call.rssi, 0, " dBm") : unknown;
    card.querySelector(".slot-note").textContent = active ?
      `${call.origin === "rf" ? "Received by this hotspot" : "Received from the network"}${call.late_entry ? " · Late entry" : ""}` :
      status === "unknown" ? "Waiting for a fresh status event; no idle state assumed." :
      status === "disconnected" ? "Live activity is unavailable." : "No transmission in progress.";
  }
}
function renderSystem() {
  const s = state.system;
  $("#callsign").textContent = s.callsign || "Dashboard";
  $("#hotspot-id").textContent = s.dmr_id ? `DMR ${s.dmr_id}` : "";
  document.title = `${s.callsign || "MMDVM"} · Dashboard`;
  $("#demo-banner").hidden = !state.demo;
  badge($("#mqtt-status"), state.demo ? "MQTT · Simulated" : `MQTT · ${state.mqtt_connected ? "Connected" : "Disconnected"}`,
    state.mqtt_connected ? "connected" : "disconnected");
  badge($("#bm-status"), `BrandMeister · ${title(state.brandmeister)}`, state.brandmeister);
  const system = $("#system-info");
  system.replaceChildren();
  const addresses = state.addresses.filter((a) => a.ipv4 && !a.ipv4.startsWith("127.")).map((a) => `${a.ipv4} (${a.name})`).join(", ");
  const entries = [
    ["RX frequency", Number.isFinite(s.rx_frequency) ? numeric(s.rx_frequency / 1e6, 4, " MHz") : unknown],
    ["TX frequency", Number.isFinite(s.tx_frequency) ? numeric(s.tx_frequency / 1e6, 4, " MHz") : unknown],
    ["Color code", s.color_code],
    ["Mode", s.duplex === 1 ? "Duplex" : s.duplex === 0 ? "Simplex" : unknown],
    ["CPU temperature", numeric(state.cpu.temperature, 1, " °C")],
    ["CPU load (1 min)", numeric(state.cpu.load, 2)],
    ["Local IP", addresses || unknown, true],
    ["Modem", s.hardware || "Unknown · waiting for modem announcement", true],
  ];
  for (const [label, value, wide] of entries) {
    const item = document.createElement("div");
    if (wide) item.className = "wide";
    item.append(node("dt", label), node("dd", value));
    system.append(item);
  }
  $("#cpu-summary").textContent = Object.keys(state.cpu).length ? "Live hotspot telemetry" : "Telemetry unknown or stale";
  $("#processes").replaceChildren();
  for (const [name, process] of Object.entries(state.processes)) {
    const item = document.createElement("div"), label = node("div", name, "process-name");
    item.className = "process";
    label.append(node("span", process.version ? `v${process.version}` : "Version unknown", "process-version"));
    const status = node("span", "", "badge");
    badge(status, title(process.status), process.status);
    item.append(label, status);
    $("#processes").append(item);
  }
  $("#networks").replaceChildren();
  for (const network of state.networks) {
    const line = node("p", `${network.name}${network.address ? " · " + network.address : ""} · ${title(network.status)}`, "network-line");
    line.title = `Last reported connection event: ${localTime(network.timestamp)}`;
    $("#networks").append(line);
  }
  if (!state.networks.length) $("#networks").textContent = "Waiting for network configuration and connection events.";
  else $("#networks").append(node("p", "Network status is last reported by DMRGateway.", "network-line"));
}
function renderHistory() {
  if (!state) return;
  const origin = $("#origin-filter").value, slot = $("#slot-filter").value;
  const key = `${state.history.map((call) => `${call.id}:${call.result}`).join(",")}|${origin}|${slot}|${state.system.callsign}`;
  if (key === historyKey) return;
  historyKey = key;
  const matching = state.history.filter((call) => (!origin || call.origin === origin) && (!slot || String(call.slot) === slot));
  const calls = matching.slice(0, historyLimit);
  $("#history-count").textContent = `${calls.length} / ${matching.length}`;
  const rows = document.createDocumentFragment();
  for (const call of calls) {
    const row = document.createElement("tr");
    const fields = [localTime(call.timestamp), call.callsign, call.dmr_id, `TS${call.slot}`, destination(call),
      call.origin === "rf" ? "RF" : "Network", numeric(call.duration, 1, " s"), numeric(call.ber, 1, "%"),
      numeric(call.rssi, 0, " dBm"), title(call.result)];
    for (const [index, value] of fields.entries()) {
      const cell = node("td", value, index === 5 ? `origin-${call.origin}` : "");
      if (index === 1) renderCallsign(cell, value, call);
      row.append(cell);
    }
    rows.append(row);
  }
  if (!calls.length) {
    const row = document.createElement("tr"), cell = node("td", "No matching transmissions heard yet.", "empty");
    cell.colSpan = 10;
    row.append(cell); rows.append(row);
  }
  $("#history-body").replaceChildren(rows);
}
function renderLogs() {
  if (!state) return;
  $("#logs-panel").hidden = !state.live_logs;
  if (!state.live_logs || !$("#logs-panel").open) return;
  const component = $("#component-filter").value, severity = $("#severity-filter").value;
  const key = JSON.stringify([state.logs, component, severity]);
  if (key === logKey) return;
  logKey = key;
  const lines = state.logs.filter((log) => (!component || log.component === component) && (!severity || log.severity === severity));
  $("#log-lines").replaceChildren(...lines.map((log) => node("div",
    `${localTime(log.timestamp)} [${log.component}] ${log.severity} · ${log.message}`, "log-line")));
  if (!lines.length) $("#log-lines").append(node("p", "No matching messages.", "muted"));
}
for (const id of ["#origin-filter", "#slot-filter"]) $(id).addEventListener("change", renderHistory);
for (const id of ["#component-filter", "#severity-filter"]) $(id).addEventListener("change", renderLogs);
$("#logs-panel").addEventListener("toggle", renderLogs);
const stream = new EventSource("/events");
stream.onmessage = (event) => {
  try { state = JSON.parse(event.data); } catch (_) { return; }
  receivedAt = performance.now(); streamConnected = true;
  badge($("#stream-status"), "Live updates", "connected");
  $("#updated").textContent = `Updated ${localTime(state.generated_at)}`;
  renderSystem(); renderSlots(); renderHistory(); renderLogs();
};
stream.onerror = () => {
  streamConnected = false;
  badge($("#stream-status"), "Live updates · Reconnecting", "disconnected");
  badge($("#mqtt-status"), "MQTT · Unknown", "unknown");
  badge($("#bm-status"), "BrandMeister · Unknown", "unknown");
  renderSlots();
};
setInterval(renderSlots, 1000);
