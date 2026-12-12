from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mmdvm_dl9mj_dash.config import Config
from mmdvm_dl9mj_dash.demo import Demo
from mmdvm_dl9mj_dash.mqtt import Receiver


def test_environment_configuration(monkeypatch):
    monkeypatch.setenv("DASH_HTTP_PORT", "8090")
    monkeypatch.setenv("DASH_LIVE_LOGS", "true")
    monkeypatch.setenv("DASH_HISTORY_SIZE", "40")
    config = Config.from_env()
    assert config.http_port == 8090 and config.live_logs and config.history_size == 40


@pytest.mark.parametrize(
    "values",
    [
        {"history_size": 0},
        {"http_port": 0},
        {"mqtt_port": 70000},
        {"watchdog_seconds": -1},
        {"host_namespace": "host/#"},
        {"info_namespace": ""},
    ],
)
def test_invalid_config_fails_early(values):
    with pytest.raises(ValueError):
        Config(**values)


def test_receiver_subscribes_before_fixed_read_only_requests(state):
    receiver = Receiver(state.config, state)
    client = Mock()
    receiver._connect(client, None, None, SimpleNamespace(is_failure=False), None)
    subscribed = [topic for topic, _ in client.subscribe.call_args[0][0]]
    assert "host/json" in subscribed and "info/json" in subscribed
    assert "host/command" not in subscribed
    client.publish.assert_not_called()
    assert receiver.request_due == float("inf")
    receiver._subscribed(client, None, 1, [SimpleNamespace(is_failure=False)], None)
    assert receiver.request_due != float("inf")
    receiver._disconnect(client, None, None, None, None)
    assert not state.connected


def test_demo_uses_same_state_adapter_without_mqtt(state):
    demo = Demo(state.config, state)
    demo.start()
    # Startup fixture is deterministic; join a short condition wait, not a radio dependency.
    with state.condition:
        assert state.condition.wait_for(lambda: state.system.get("callsign") == "DEMO", timeout=2)
    demo.stop()
    assert state.system["hardware"] == "Simulated duplex modem"
    assert not demo.thread.is_alive()
