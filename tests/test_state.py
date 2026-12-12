import copy
import json

import pytest

from mmdvm_dl9mj_dash.state import number, timestamp


@pytest.mark.parametrize(
    "value",
    [
        "2024-01-01T00:00:00.000Z",
        "2024-01-01T00:00:00Z",
        "2024-01-01T00:00:00+00:00",
        "2024-01-01T02:00:00+02:00",
    ],
)
def test_mqtt_timestamp_preserves_utc_event_time(value):
    assert timestamp(value, fallback=0) == 1704067200


@pytest.mark.parametrize("value", [None, "invalid", "2024-01-01T00:00:00"])
def test_missing_invalid_or_naive_timestamp_uses_fallback(value):
    assert timestamp(value, fallback=123) == 123


def send(state, data, namespace="host", retained=False):
    state.ingest(f"{namespace}/json", json.dumps(data), retained)


def test_rf_start_metrics_end_keep_identity(state, rf_call):
    for event in rf_call[:3]:
        send(state, event)
    active = state.snapshot()["slots"][1]
    assert active["status"] == "active"
    assert active["call"]["ber"] == 0.4
    assert active["call"]["rssi"] == -75
    send(state, rf_call[3])
    snapshot = state.snapshot()
    assert snapshot["slots"][1]["status"] == "idle"
    call = snapshot["history"][0]
    assert (call["callsign"], call["dmr_id"], call["destination"], call["origin"]) == (
        "TEST1",
        1234567,
        9,
        "rf",
    )
    assert (call["duration"], call["ber"], call["rssi"]) == (5.04, 0.3, -76)
    assert snapshot["slots"][2]["status"] == "unknown"


def test_parallel_slots_and_private_late_entry(state, rf_call):
    send(state, rf_call[0])
    event = copy.deepcopy(rf_call[0])
    event["DMR"].update(slot=2, source="network", action="late_entry", group="no", dst_id=1234)
    send(state, event)
    send(state, rf_call[-1])
    slot = state.snapshot()["slots"][2]
    assert slot["status"] == "active"
    assert slot["call"]["late_entry"] and not slot["call"]["group"]
    assert slot["call"]["destination"] == 1234


@pytest.mark.parametrize("action", ["end", "lost", "timeout"])
def test_terminal_events_without_identity_or_metrics(state, rf_call, clock, action):
    send(state, rf_call[0])
    clock.advance(3)
    send(state, {"DMR": {"slot": 1, "action": action}})
    assert state.snapshot()["slots"][1]["status"] == "idle"
    assert state.history[0]["result"] == action
    assert state.history[0]["duration"] == 3


def test_watchdog_becomes_unknown_not_confirmed_idle(state, rf_call, clock):
    send(state, rf_call[0])
    clock.advance(9)
    state.expire()
    assert state.slots[1]["status"] == "active"
    clock.advance(1)
    state.expire()
    assert state.slots[1]["status"] == "unknown"
    assert state.history[0]["result"] == "watchdog"
    state.expire()
    assert len(state.history) == 1


def test_metric_refreshes_watchdog_only_its_slot(state, rf_call, clock):
    send(state, rf_call[0])
    clock.advance(9)
    send(state, rf_call[1])
    clock.advance(2)
    state.expire()
    assert state.slots[1]["status"] == "active"


def test_disconnect_reconnect_requires_fresh_status(state, rf_call, info):
    send(state, info, "info")
    send(state, rf_call[0])
    state.set_connected(False)
    snapshot = state.snapshot()
    assert all(slot["status"] == "disconnected" for slot in snapshot["slots"].values())
    assert snapshot["cpu"] == {}
    state.set_connected(True)
    snapshot = state.snapshot()
    assert all(slot["status"] == "unknown" for slot in snapshot["slots"].values())
    assert snapshot["processes"]["MMDVM-Host"]["status"] == "unknown"
    assert snapshot["cpu"] == {}


def test_retained_activity_does_not_create_ghost_calls(state, rf_call):
    send(state, rf_call[0], retained=True)
    assert state.slots[1]["status"] == "unknown"
    assert not state.history


def test_duplicate_and_out_of_order_packets(state, rf_call):
    send(state, rf_call[0])
    send(state, rf_call[0])
    assert not state.history
    send(state, rf_call[-1])
    send(state, rf_call[0])
    send(state, rf_call[-1])
    assert len(state.history) == 1
    assert state.slots[1]["status"] == "idle"


def test_history_and_logs_are_bounded(state):
    for i in range(50):
        send(
            state,
            {
                "DMR": {
                    "slot": 1,
                    "action": "start",
                    "source": "rf",
                    "group": "yes",
                    "src_id": i + 1,
                    "dst_id": 9,
                }
            },
        )
        send(state, {"DMR": {"slot": 1, "action": "end"}})
        state.ingest("host/log", f"M: 2026-10-28 12:00:00.000 Transmission {i}")
    assert len(state.history) == 3
    assert len(state.logs) == 3
    assert state.history[0]["dmr_id"] == 50


def test_info_allowlist_does_not_expose_secrets(state, info):
    send(state, info, "info")
    snapshot = state.snapshot()
    raw = json.dumps(snapshot)
    assert "DO-NOT-EXPOSE" not in raw
    assert "UARTPort" not in raw
    assert snapshot["system"]["rx_frequency"] == 430000000
    assert snapshot["system"]["dmr_id"] == 123456700
    assert snapshot["cpu"]["temperature"] == 56.92
    assert snapshot["processes"]["DMRGateway"]["status"] == "running"


def test_process_absent_and_telemetry_stale(state, info, rf_call, clock):
    send(state, info, "info")
    send(state, rf_call[0])
    send(state, {"Programs": None}, "info")
    assert state.snapshot()["processes"]["MMDVM-Host"]["status"] == "stopped"
    assert state.slots[1]["status"] == "disconnected"
    clock.advance(21)
    state.expire()
    snapshot = state.snapshot()
    assert snapshot["cpu"] == {}
    assert snapshot["processes"]["MMDVM-Host"]["status"] == "unknown"
    assert snapshot["addresses"]  # Requested every 300s, not every telemetry interval.
    state.expire()  # Repeated expiry must also work after a stale marker was set.


def test_gateway_retained_links_do_not_confuse_other_networks_with_bm(state, info):
    send(state, {"link": {"network": "BM", "action": "linking"}}, "dmr-gateway", retained=True)
    send(state, info, "info")
    send(state, {"link": {"network": "Other", "action": "failed"}}, "dmr-gateway")
    assert state.snapshot()["brandmeister"] == "connected"
    send(state, {"link": {"network": "BM", "action": "failed", "reason": "auth"}}, "dmr-gateway")
    assert state.snapshot()["brandmeister"] == "disconnected"


def test_gateway_legacy_status_and_no_traffic_inference(state, info, rf_call):
    send(state, info, "info")
    send(state, rf_call[0])
    assert state.snapshot()["brandmeister"] == "unknown"
    send(state, {"status": {"message": "Logged into DMR Network: BM"}}, "dmr-gateway")
    assert state.snapshot()["brandmeister"] == "connected"


def test_debug_and_sensitive_logs_are_not_retained(state):
    for message in (
        "D: 2026-10-28 12:00:00.000 packet dump",
        "I: 2026-10-28 12:00:00.000 Password=TOPSECRET",
        "M: 2026-10-28 12:00:00.000 AuthKey: TOPSECRET",
    ):
        state.ingest("host/log", message)
    assert not state.logs
    state.ingest("host/log", "M: 2026-10-28 12:00:00.000 MMDVM-Host-20261028 is starting")
    assert state.snapshot()["processes"]["MMDVM-Host"]["version"] == "20261028"


@pytest.mark.parametrize(
    "payload",
    [
        b"\xff",
        b"{",
        b"[]",
        b"null",
        b'"test"',
        b'{"DMR": []}',
        b'{"DMR": {"slot": 0}}',
        b'{"DMR": {"slot": true, "action":"start"}}',
        b'{"DMR": {"slot": [], "action":"end"}}',
        b'{"CPU": {"temperature": NaN}}',
        b'{"Programs": [null, {"name": []}]}',
        b'{"Addresses": [null, false]}',
        b'{"MMDVM-Host": {"General": {"Id": {}}}}',
        b'{"unknown": {"secret":"HIDDEN"}}',
    ],
)
def test_malformed_and_unknown_messages_do_not_break_receiver(state, payload):
    for topic in ("host/json", "info/json", "dmr-gateway/json", "unrelated/json"):
        state.ingest(topic, payload)
    json.dumps(state.snapshot(), allow_nan=False)
    assert "HIDDEN" not in json.dumps(state.snapshot())


def test_reject_oversized_payload_and_nonfinite_numbers(state):
    state.ingest("info/json", b"x" * 262145)
    assert number("NaN") is None
    assert number("Infinity") is None
    assert number(True) is None
    assert state.slots[1]["status"] == "unknown"


def test_snapshots_are_detached_from_live_state(state, rf_call):
    send(state, rf_call[0])
    snapshot = state.snapshot()
    snapshot["slots"][1]["call"]["callsign"] = "CHANGED"
    assert state.slots[1]["call"]["callsign"] == "TEST1"


def test_network_config_churn_is_bounded_and_removes_disabled_networks(state):
    for i in range(50):
        send(
            state,
            {
                "DMRGateway": {
                    "DMR Network 1": {
                        "Name": f"Network {i}",
                        "Enabled": "1",
                        "Address": "example.invalid",
                    }
                }
            },
            "info",
        )
    assert len(state.networks) == 1
    assert "Network 49" in state.networks
    send(state, {"DMRGateway": {"DMR Network 1": {"Enabled": "0"}}}, "info")
    assert not state.networks


def test_discarded_debug_logs_do_not_trigger_browser_updates(state):
    revision = state.revision
    state.ingest("host/log", "D: 2026-10-28 12:00:00.000 ignored packet dump")
    assert state.revision == revision


def test_invalid_duration_uses_elapsed_fallback(state, rf_call, clock):
    send(state, rf_call[0])
    clock.advance(5)
    send(state, {"DMR": {"slot": 1, "action": "end", "duration": 1e10}})
    assert state.history[0]["duration"] == 5
