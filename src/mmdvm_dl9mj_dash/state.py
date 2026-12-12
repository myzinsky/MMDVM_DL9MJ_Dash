"""Translate verified upstream messages into bounded, browser-safe state."""

import copy
import json
import math
import re
import threading
import time
from collections import deque
from datetime import datetime

from .config import Config

PROGRAMS = ("MMDVM-Host", "DMRGateway", "MMDVM-Info", "MMDVM-Display")
SENSITIVE = re.compile(
    r"password|passwd|secret|token|auth|credential|api.?key|username|\bpwd\b", re.IGNORECASE
)


def text(value, limit=160):
    return value[:limit] if isinstance(value, str) else None


def number(value, low=0, high=1e12):
    if isinstance(value, bool) or not isinstance(value, (str, float, int)):
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) and low <= value <= high else None
    except (ValueError, OverflowError):
        return None


def integer(value, low=0, high=4294967295):
    value = number(value, low, high)
    return int(value) if value is not None and value.is_integer() else None


def timestamp(value, fallback):
    if isinstance(value, str):
        try:
            # Python 3.9 requires an explicit UTC offset instead of the MQTT suffix Z.
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                return parsed.timestamp()
        except (ValueError, OverflowError):
            pass
    return fallback


def empty_slot(slot, status="unknown"):
    return {"slot": slot, "status": status, "call": None}


class State:
    def __init__(self, config: Config, clock=time.monotonic, wall=time.time):
        self.config, self.clock, self.wall = config, clock, wall
        self.condition = threading.Condition(threading.RLock())
        self.revision = 0
        self.connected = False
        self.slots = {n: empty_slot(n) for n in (1, 2)}
        self.history = deque(maxlen=config.history_size)
        self.logs = deque(maxlen=config.log_size)
        self.system = {}
        self.networks = {}
        self.versions = {}
        self.cpu = {}
        self.addresses = []
        self.programs = None
        self.seen = {}
        self.started = {}
        self.touched = {}
        self.last_event = {}
        self.call_sequence = 0
        self.ignored = 0

    def _changed(self):
        self.revision += 1
        self.condition.notify_all()

    def set_connected(self, connected):
        with self.condition:
            if self.connected == connected:
                return
            for n in (1, 2):
                self._finish(n, "disconnected")
                self.slots[n] = empty_slot(n, "unknown" if connected else "disconnected")
            self.connected = connected
            # A reconnect must not re-use process/liveness observations from the old session.
            self.seen.clear()
            self.programs = None
            for network in self.networks.values():
                network["status"] = "unknown"
            self._changed()

    def ingest(self, topic, payload, retained=False):
        """Unknown data never becomes a raw API field or a log of its own."""
        if len(payload) > 262144:
            return
        try:
            raw = payload.decode("utf-8") if isinstance(payload, bytes) else payload
            with self.condition:
                namespaces = {
                    self.config.host_namespace: "host",
                    self.config.gateway_namespace: "gateway",
                    self.config.info_namespace: "info",
                    self.config.display_namespace: "display",
                }
                namespace, _, kind = topic.rpartition("/")
                component = namespaces.get(namespace)
                if component is None:
                    return
                if kind == "log":
                    if not self._log(component, raw):
                        return
                elif kind == "json":
                    obj = json.loads(raw, parse_constant=lambda _: None)
                    if not isinstance(obj, dict):
                        return
                    if component == "host" and not retained:
                        self._host(obj)
                    elif component == "info":
                        self._info(obj)
                    elif component == "gateway":
                        self._gateway(obj)
                self._changed()
        except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
            with self.condition:
                self.ignored += 1

    def _host(self, obj):
        event = obj.get("DMR")
        if isinstance(event, dict):
            self._dmr(event)
        for key in ("BER", "RSSI"):
            metric = obj.get(key)
            if not isinstance(metric, dict) or metric.get("mode") != "DMR":
                continue
            n = integer(metric.get("slot"), 1, 2)
            if n is not None and self.slots[n]["call"] is not None:
                value = number(metric.get("value"), -200 if key == "RSSI" else 0, 100)
                if value is not None:
                    self.slots[n]["call"][key.lower()] = value
                    self.touched[n] = self.clock()
        mode = obj.get("MMDVM")
        if isinstance(mode, dict):
            value = mode.get("mode")
            if value in ("idle", "lockout", "error"):
                for n in (1, 2):
                    self._finish(n, "interrupted")
                    self.slots[n] = empty_slot(n, "idle" if value == "idle" else "unknown")
        modem = obj.get("Modem")
        if isinstance(modem, dict):
            description = text(modem.get("description"))
            if description:
                self.system["hardware"] = description
            protocol = integer(modem.get("protocol"))
            if protocol is not None:
                self.system["modem_protocol"] = protocol

    def _dmr(self, event):
        n = integer(event.get("slot"), 1, 2)
        if n is None:
            return
        action = event.get("action")
        if action not in ("start", "late_entry", "end", "lost", "timeout"):
            return
        # QoS retransmissions and old, explicitly timestamped packets must not create ghost calls.
        stamp = timestamp(event.get("timestamp"), self.wall())
        if "timestamp" in event and stamp < self.last_event.get(n, float("-inf")):
            return
        if action in ("start", "late_entry"):
            source = event.get("source")
            src_id = integer(event.get("src_id"), 1)
            dst_id = integer(event.get("dst_id"), 1)
            group = event.get("group")
            if source not in ("rf", "network") or dst_id is None or group not in ("yes", "no"):
                return
            current = self.slots[n]["call"]
            if current and current["timestamp"] == stamp and current["dmr_id"] == src_id:
                return
            self._finish(n, "superseded")
            self.call_sequence += 1
            self.slots[n] = {
                "slot": n,
                "status": "active",
                "call": {
                    "id": self.call_sequence,
                    "timestamp": stamp,
                    "callsign": text(event.get("src_info")),
                    "dmr_id": src_id,
                    "slot": n,
                    "destination": dst_id,
                    "group": group == "yes",
                    "origin": source,
                    "duration": 0,
                    "ber": None,
                    "rssi": None,
                    "late_entry": action == "late_entry",
                    "result": None,
                },
            }
            self.started[n] = self.touched[n] = self.clock()
        else:
            current = self.slots[n]["call"]
            if current:
                for key in ("duration", "ber"):
                    value = number(event.get(key), 0, 86400 if key == "duration" else 100)
                    if value is not None:
                        current[key] = value
                rssi = event.get("rssi")
                if isinstance(rssi, dict):
                    value = number(rssi.get("ave"), -200, 100)
                    if value is not None:
                        current["rssi"] = value
            self._finish(
                n, action, duration_provided=number(event.get("duration"), 0, 86400) is not None
            )
            self.slots[n] = empty_slot(n, "idle")
        self.last_event[n] = stamp

    def _finish(self, n, result, duration_provided=False):
        call = self.slots[n]["call"]
        if call is not None:
            if not duration_provided:
                call["duration"] = max(0, self.clock() - self.started[n])
            call["result"] = result
            self.history.appendleft(copy.deepcopy(call))
            self.slots[n]["call"] = None
        self.started.pop(n, None)
        self.touched.pop(n, None)

    def _info(self, obj):
        cpu = obj.get("CPU")
        if isinstance(cpu, dict):
            self.cpu = {
                key: number(cpu.get(key), -50 if key == "temperature" else 0)
                for key in ("temperature", "load", "frequency")
            }
            self.seen["cpu"] = self.clock()
        if "Programs" in obj and (obj["Programs"] is None or isinstance(obj["Programs"], list)):
            self.programs = {}
            for item in (obj["Programs"] or [])[:64]:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                name = "MMDVM-Host" if name == "MMDVMHost" else name
                if isinstance(name, str) and name in PROGRAMS:
                    pid = integer(item.get("pid"), 1)
                    if pid:
                        self.programs[name] = pid
            self.seen["programs"] = self.clock()
            if "MMDVM-Host" not in self.programs:
                for n in (1, 2):
                    self._finish(n, "host_stopped")
                    self.slots[n] = empty_slot(n, "disconnected")
            else:
                for n in (1, 2):
                    if self.slots[n]["status"] == "disconnected":
                        self.slots[n] = empty_slot(n)
        if isinstance(obj.get("Addresses"), list):
            self.addresses = [
                {key: text(item.get(key), 80) for key in ("name", "ipv4", "ipv6")}
                for item in obj["Addresses"][:16]
                if isinstance(item, dict)
            ]
            self.seen["addresses"] = self.clock()
        host = obj.get(self.config.host_config)
        if isinstance(host, dict):
            # Explicit allowlist: never store the raw config, even if upstream exclusions are absent.
            mapping = {
                "General": {
                    "Callsign": ("callsign", text),
                    "Id": ("dmr_id", integer),
                    "Duplex": ("duplex", lambda v: integer(v, 0, 1)),
                },
                "Modem": {
                    "RXFrequency": ("rx_frequency", integer),
                    "TXFrequency": ("tx_frequency", integer),
                },
                "DMR": {"ColorCode": ("color_code", lambda v: integer(v, 0, 15))},
                "DMR Network": {
                    "Slot1": ("slot1_enabled", lambda v: integer(v, 0, 1)),
                    "Slot2": ("slot2_enabled", lambda v: integer(v, 0, 1)),
                },
            }
            for section, fields in mapping.items():
                if isinstance(host.get(section), dict):
                    for key, (target, convert) in fields.items():
                        value = convert(host[section].get(key))
                        if value is not None:
                            self.system[target] = value
        gateway = obj.get("DMRGateway")
        if isinstance(gateway, dict):
            networks = {}
            for i in range(1, 17):
                network = gateway.get(f"DMR Network {i}")
                if not isinstance(network, dict):
                    continue
                name, address = text(network.get("Name"), 80), text(network.get("Address"), 160)
                if name and integer(network.get("Enabled"), 0, 1) == 1:
                    old = self.networks.get(name, {})
                    bm = bool(
                        re.search(
                            r"(^|[.\s_-])(brandmeister|bm\d*)([.\s_-]|$)",
                            f"{name} {address or ''}",
                            re.IGNORECASE,
                        )
                    )
                    networks[name] = {
                        "name": name,
                        "address": address,
                        "brandmeister": bm,
                        "status": old.get("status", "unknown"),
                        "timestamp": old.get("timestamp"),
                    }
            self.networks = networks

    def _gateway(self, obj):
        link = obj.get("link")
        if isinstance(link, dict):
            name, action = text(link.get("network"), 80), link.get("action")
            if name and action in ("linking", "unlinked", "failed"):
                if name not in self.networks and len(self.networks) < 16:
                    self.networks[name] = {"name": name, "address": None, "brandmeister": False}
                if name in self.networks:
                    self.networks[name].update(
                        status="connected" if action == "linking" else "disconnected",
                        timestamp=timestamp(link.get("timestamp"), self.wall()),
                    )
        # Legacy gateway status JSON is MQTT protocol data, not a parsed filesystem log.
        status = obj.get("status")
        if isinstance(status, dict):
            message = text(status.get("message"), 250) or ""
            for prefix, value in (
                ("Logged into DMR Network: ", "connected"),
                ("Failed connection into DMR Network: ", "disconnected"),
                ("Connection closing into DMR Network: ", "disconnected"),
                ("Failed login into DMR Network: ", "disconnected"),
            ):
                if message.startswith(prefix):
                    name = message[len(prefix) :][:80]
                    if name in self.networks:
                        self.networks[name].update(status=value, timestamp=self.wall())

    def _log(self, component, raw):
        # Debug output can include packet dumps. Never retain or forward it.
        match = re.match(r"^([MIWEF]): (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+) (.*)$", raw)
        if not match or SENSITIVE.search(raw):
            return
        severity, stamp, message = match.groups()
        version = re.search(
            r"\b(MMDVM-Host|DMRGateway|MMDVM-Info|MMDVM-Display)[- ](\d{8})\b", message
        )
        if version:
            self.versions[version[1]] = version[2]
        if self.config.live_logs:
            self.logs.appendleft(
                {
                    "component": component,
                    "severity": severity,
                    "timestamp": timestamp(stamp.replace(" ", "T") + "Z", self.wall()),
                    "message": message[:500],
                }
            )
        return bool(version) or self.config.live_logs

    def expire(self):
        with self.condition:
            changed = False
            for n in (1, 2):
                if (
                    n in self.touched
                    and self.clock() - self.touched[n] >= self.config.watchdog_seconds
                ):
                    self._finish(n, "watchdog")
                    self.slots[n] = empty_slot(n, "unknown")
                    changed = True
            # Notify browsers exactly once when periodically reported data becomes stale.
            for key, seen in list(self.seen.items()):
                if seen is not None and self.clock() - seen >= self._ttl(key):
                    self.seen[key] = None
                    if key == "programs" and self.connected:
                        for n in (1, 2):
                            if self.slots[n]["status"] == "disconnected":
                                self.slots[n] = empty_slot(n)
                    changed = True
            if changed:
                self._changed()

    def _ttl(self, key):
        # Addresses are requested less often than CPU/process telemetry is published.
        if key == "addresses":
            return max(self.config.stale_seconds, 2 * self.config.request_seconds)
        return self.config.stale_seconds

    def snapshot(self):
        with self.condition:
            now = self.clock()
            fresh = {
                key: self.connected and value is not None and now - value < self._ttl(key)
                for key, value in self.seen.items()
            }
            processes = {}
            for name in PROGRAMS:
                status = "disconnected" if not self.connected else "unknown"
                if fresh.get("programs") and self.programs is not None:
                    status = "running" if name in self.programs else "stopped"
                processes[name] = {
                    "status": status,
                    "pid": (self.programs or {}).get(name),
                    "version": self.versions.get(name),
                }
            slots = copy.deepcopy(self.slots)
            for n, slot in slots.items():
                if slot["call"]:
                    slot["call"]["duration"] = max(0, now - self.started[n])
            networks = copy.deepcopy(list(self.networks.values()))
            for network in networks:
                if not self.connected or processes["DMRGateway"]["status"] == "stopped":
                    network["status"] = "disconnected"
            bm = [n["status"] for n in networks if n["brandmeister"]]
            bm_status = "unknown"
            if "connected" in bm:
                bm_status = "connected"
            elif bm and all(status == "disconnected" for status in bm):
                bm_status = "disconnected"
            if not self.connected:
                bm_status = "disconnected"
            return {
                "revision": self.revision,
                "demo": self.config.demo,
                "mqtt_connected": self.connected,
                "generated_at": self.wall(),
                "system": copy.deepcopy(self.system),
                "cpu": copy.deepcopy(self.cpu) if fresh.get("cpu") else {},
                "addresses": copy.deepcopy(self.addresses) if fresh.get("addresses") else [],
                "processes": processes,
                "networks": networks,
                "brandmeister": bm_status,
                "slots": slots,
                "history": copy.deepcopy(list(self.history)),
                "logs": copy.deepcopy(list(self.logs)),
                "live_logs": self.config.live_logs,
            }
