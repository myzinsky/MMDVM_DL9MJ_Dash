"""Synthetic, labelled activity sent through the real protocol adapter. No MQTT connection."""

import json
import math
import threading
import time


class Demo:
    def __init__(self, config, state):
        self.config, self.state = config, state
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name="dashboard-demo", daemon=True)

    def send(self, namespace, obj):
        self.state.ingest(f"{namespace}/json", json.dumps(obj))

    def start(self):
        self.state.set_connected(True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.thread.join(timeout=3)
        self.state.set_connected(False)

    def _run(self):
        c = self.config
        self.send(
            c.info_namespace,
            {
                c.host_config: {
                    "General": {"Callsign": "DEMO", "Id": "1234567", "Duplex": "1"},
                    "Modem": {"RXFrequency": "430000000", "TXFrequency": "439000000"},
                    "DMR": {"ColorCode": "1"},
                    "DMR Network": {"Slot1": "1", "Slot2": "1"},
                },
                "DMRGateway": {
                    "DMR Network 1": {
                        "Enabled": "1",
                        "Name": "BrandMeister Demo",
                        "Address": "demo.invalid",
                    }
                },
            },
        )
        self.send(
            c.host_namespace,
            {
                "Modem": {"description": "Simulated duplex modem", "protocol": 2},
                "MMDVM": {"mode": "idle"},
            },
        )
        self.send(
            c.gateway_namespace, {"link": {"network": "BrandMeister Demo", "action": "linking"}}
        )
        tick = 0
        while not self.stop_event.is_set():
            if tick % 20 == 0:
                self.send(
                    c.info_namespace,
                    {
                        "CPU": {
                            "load": round(0.35 + math.sin(tick / 20) * 0.1, 2),
                            "temperature": 51.4,
                        },
                        "Addresses": [{"name": "demo0", "ipv4": "192.0.2.10", "ipv6": ""}],
                        "Programs": [
                            {"name": name, "pid": 100 + i}
                            for i, name in enumerate(
                                ("MMDVM-Host", "DMRGateway", "MMDVM-Info", "MMDVM-Display")
                            )
                        ],
                    },
                )
            phase = tick % 24
            for slot, start, end, origin in ((1, 2, 10, "rf"), (2, 6, 15, "network")):
                if phase == start:
                    self.send(
                        c.host_namespace,
                        {
                            "DMR": {
                                "action": "late_entry"
                                if slot == 2 and tick % 48 >= 24
                                else "start",
                                "slot": slot,
                                "source": origin,
                                "src_id": 1234500 + slot,
                                "src_info": f"DEMO{slot}",
                                "dst_id": 9 if slot == 1 else 99,
                                "group": "yes" if slot == 1 else "no",
                            }
                        },
                    )
                if start < phase < end and origin == "rf":
                    self.send(
                        c.host_namespace,
                        {
                            "BER": {"mode": "DMR", "slot": slot, "value": 0.2},
                            "RSSI": {"mode": "DMR", "slot": slot, "value": -72},
                        },
                    )
                if phase == end:
                    self.send(
                        c.host_namespace,
                        {
                            "DMR": {
                                "action": "end",
                                "slot": slot,
                                "duration": end - start,
                                "ber": 0.2,
                                **(
                                    {"rssi": {"min": -75, "max": -69, "ave": -72}}
                                    if origin == "rf"
                                    else {}
                                ),
                            }
                        },
                    )
            if tick % 12 == 0:
                stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()) + ".000"
                self.state.ingest(f"{c.host_namespace}/log", f"M: {stamp} Demo activity running")
            self.state.expire()
            tick += 1
            self.stop_event.wait(1)
