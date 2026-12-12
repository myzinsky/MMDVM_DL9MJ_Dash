"""One reconnecting MQTT client; only three fixed read-only requests are published."""

import threading
import time

import paho.mqtt.client as mqtt


class Receiver:
    def __init__(self, config, state):
        self.config, self.state = config, state
        self.stop_event = threading.Event()
        self.request_due = float("inf")
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.max_queued_messages_set(8)
        self.client.reconnect_delay_set(min_delay=1, max_delay=60)
        if config.mqtt_username:
            self.client.username_pw_set(config.mqtt_username, config.mqtt_password)
        self.client.on_connect = self._connect
        self.client.on_disconnect = self._disconnect
        self.client.on_message = self._message
        self.client.on_subscribe = self._subscribed
        self.thread = threading.Thread(
            target=self._maintain, name="dashboard-watchdog", daemon=True
        )

    def start(self):
        self.client.connect_async(self.config.mqtt_host, self.config.mqtt_port, keepalive=30)
        self.client.loop_start()
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.client.disconnect()
        self.client.loop_stop()
        self.thread.join(timeout=3)
        self.state.set_connected(False)

    def _connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            self.state.set_connected(False)
            return
        self.state.set_connected(True)
        self.request_due = float("inf")
        namespaces = (
            self.config.host_namespace,
            self.config.info_namespace,
            self.config.gateway_namespace,
            self.config.display_namespace,
        )
        client.subscribe([(f"{ns}/{kind}", 0) for ns in namespaces for kind in ("json", "log")])

    def _subscribed(self, client, userdata, mid, reason_codes, properties):
        # Subscribe before requesting; otherwise the first config response can be missed.
        if any(code.is_failure for code in reason_codes):
            self.state.set_connected(False)
            return
        self.request_due = time.monotonic()

    def _disconnect(self, client, userdata, flags, reason_code, properties):
        self.request_due = float("inf")
        self.state.set_connected(False)

    def _message(self, client, userdata, message):
        self.state.ingest(message.topic, message.payload, message.retain)

    def _maintain(self):
        while not self.stop_event.wait(1):
            self.state.expire()
            if self.state.connected and time.monotonic() >= self.request_due:
                topic = f"{self.config.info_namespace}/command"
                for request in (
                    f"Config {self.config.host_config}",
                    "Config DMRGateway",
                    "Addresses",
                ):
                    self.client.publish(topic, request, qos=0, retain=False)
                self.request_due = time.monotonic() + self.config.request_seconds
