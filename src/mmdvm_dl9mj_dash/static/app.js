"use strict";
const $ = (selector) => document.querySelector(selector);
const unknown = "—";
const shown = (value) => value === null || value === undefined || value === "" ? unknown : String(value);
const title = (value) => value ? value[0].toUpperCase() + value.slice(1).replaceAll("_", " ") : "Unknown";
const numeric = (value, digits, unit = "") => Number.isFinite(value) ? value.toFixed(digits) + unit : unknown;
const destination = (call) => call ? `${call.group ? "TG" : "Private"} ${shown(call.destination)}` : unknown;
let state = null, receivedAt = 0, streamConnected = false, historyKey = "", logKey = "";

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
function renderSlots() {
  if (!state) return;
  for (const n of [1, 2]) {
    const slot = state.slots[n], card = $(`#slot-${n}`), call = slot.call;
    const status = streamConnected ? slot.status : "disconnected";
    const active = status === "active" && call;
    card.dataset.status = status;
    card.dataset.origin = active ? call.origin : "";
    card.querySelector(".slot-status").textContent = active ? `${call.origin === "rf" ? "RF" : "Network"} · Active` : title(status);
    card.querySelector(".slot-callsign").textContent = active ? (call.callsign || shown(call.dmr_id)) : {
      idle: "Listening", unknown: "Waiting for status", disconnected: "Disconnected",
    }[status] || "Waiting for status";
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
  const key = `${state.history.map((call) => `${call.id}:${call.result}`).join(",")}|${origin}|${slot}`;
  if (key === historyKey) return;
  historyKey = key;
  const calls = state.history.filter((call) => (!origin || call.origin === origin) && (!slot || String(call.slot) === slot));
  $("#history-count").textContent = `${calls.length} / ${state.history.length}`;
  const rows = document.createDocumentFragment();
  for (const call of calls) {
    const row = document.createElement("tr");
    const fields = [localTime(call.timestamp), call.callsign, call.dmr_id, `TS${call.slot}`, destination(call),
      call.origin === "rf" ? "RF" : "Network", numeric(call.duration, 1, " s"), numeric(call.ber, 1, "%"),
      numeric(call.rssi, 0, " dBm"), title(call.result)];
    for (const [index, value] of fields.entries()) row.append(node("td", value, index === 5 ? `origin-${call.origin}` : ""));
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
