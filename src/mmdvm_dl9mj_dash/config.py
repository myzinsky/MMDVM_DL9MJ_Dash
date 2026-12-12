"""Small, environment-based configuration. No machine-specific paths required."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    mqtt_host: str = "127.0.0.1"
    mqtt_port: int = 1883
    mqtt_username: str = ""
    mqtt_password: str = ""
    host_namespace: str = "host"
    gateway_namespace: str = "dmr-gateway"
    info_namespace: str = "info"
    display_namespace: str = "display"
    host_config: str = "MMDVM-Host"
    http_host: str = "127.0.0.1"
    http_port: int = 8080
    history_size: int = 200
    log_size: int = 100
    watchdog_seconds: int = 240
    stale_seconds: int = 180
    request_seconds: int = 300
    live_logs: bool = False
    demo: bool = False

    def __post_init__(self):
        for field in ("mqtt_port", "http_port"):
            if not 1 <= getattr(self, field) <= 65535:
                raise ValueError(f"{field} must be between 1 and 65535")
        for field in ("history_size", "log_size"):
            if not 1 <= getattr(self, field) <= 5000:
                raise ValueError(f"{field} must be between 1 and 5000")
        for field in ("watchdog_seconds", "stale_seconds", "request_seconds"):
            if getattr(self, field) < 1:
                raise ValueError(f"{field} must be positive")
        for field in ("host_namespace", "gateway_namespace", "info_namespace", "display_namespace"):
            value = getattr(self, field)
            if not value or any(c in value for c in "+#\x00\r\n") or value.endswith("/"):
                raise ValueError(f"Invalid {field}")
        if not self.host_config or any(c in self.host_config for c in "\r\n\x00"):
            raise ValueError("Invalid host_config")

    @classmethod
    def from_env(cls):
        values = {}
        for name, field in cls.__dataclass_fields__.items():
            value = os.getenv(f"DASH_{name.upper()}")
            if value is not None:
                if isinstance(field.default, bool):
                    if value.lower() not in ("1", "0", "true", "false", "yes", "no"):
                        raise ValueError(f"DASH_{name.upper()} must be true or false")
                    values[name] = value.lower() in ("1", "true", "yes")
                elif isinstance(field.default, int):
                    values[name] = int(value)
                else:
                    values[name] = value
        return cls(**values)
