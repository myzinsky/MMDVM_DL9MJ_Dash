# MMDVM MQTT Dashboard

Dashboard for the MQTT-based G4KLX stack on Raspberry Pi OS.
Live Last Heard, TS1/TS2 activity, system status and dark/light themes.

![MMDVM MQTT Dashboard showing Last Heard](docs/screenshot.png)

> AI-generated personal project. No maintenance or support; please use your own
> AI model if you need help. Provided as-is. Use at your own risk.
> I don't bother you with it, so you don't bother me with it :-)

## Requirements

- Raspberry Pi OS with **Python 3.9+**, Git and [uv](https://docs.astral.sh/uv/getting-started/installation/).
- Existing `mmdvm` user with access to uv and the Python interpreter.
- Running Mosquitto, MMDVM-Host, DMRGateway, MMDVM-Info and MMDVM-Display.

## Installation

```sh
sudo git clone https://github.com/myzinsky/MMDVM_DL9MJ_Dash.git /opt/MMDVM_DL9MJ_Dash
sudo chown -R mmdvm:mmdvm /opt/MMDVM_DL9MJ_Dash
```

As **`mmdvm`**, install dependencies using the system Python:

```sh
cd /opt/MMDVM_DL9MJ_Dash
uv sync --locked --no-dev --python /usr/bin/python3
```

As an **administrator**, install the configuration and service. In the environment
file, set `DASH_HTTP_HOST=0.0.0.0` to allow access from your LAN:

```sh
cd /opt/MMDVM_DL9MJ_Dash
sudo install -m 600 deploy/dashboard.env.example /etc/mmdvm-dashboard.env
sudoedit /etc/mmdvm-dashboard.env
sudo install -m 644 deploy/mmdvm-dashboard.service /etc/systemd/system/mmdvm-dashboard.service
sudo systemctl daemon-reload
sudo systemctl enable --now mmdvm-dashboard.service
systemctl status mmdvm-dashboard.service
```

Open **http://<pi-address>:8080**. Use only on a trusted LAN; there is no login or HTTPS.

Settings live in `/etc/mmdvm-dashboard.env`; see the [example](deploy/dashboard.env.example).
MQTT defaults to `127.0.0.1:1883`; keep the broker bound to localhost.
The dashboard runs as `mmdvm` and does not change or restart existing MMDVM services.
Last Heard is stored in RAM and cleared when the dashboard restarts.
The table shows the latest 15 transmissions matching the selected filters.

## Wavelog (optional)

Add your Wavelog base URL and a **read/write** API key to `/etc/mmdvm-dashboard.env`:

```ini
DASH_WAVELOG_URL=https://log.example.com
DASH_WAVELOG_API_KEY=your-api-key
# Optional fixed station profile; otherwise choose one in the dialog:
# DASH_WAVELOG_STATION_ID=1
```

Restart `mmdvm-dashboard.service`, then click a callsign in Last Heard or a live slot.
Review the station profile, UTC QSO times and your radio's TX/RX frequencies, and confirm
the two-way contact before saving. Numeric DMR IDs and your own callsign are not log links.
DMR is exported as `DIGITALVOICE` / `DMR`, with the band and selected path. The comment
includes TS, TG/private destination and DMR ID. Reports are optional; BER/RSSI are not reports.
The API key stays on the server. No QSO is submitted in demo mode.
When enabled, anyone with access to the dashboard can submit QSOs.
See the [Wavelog API](https://docs.wavelog.org/developer/api/).

## Updates

Stop the dashboard as an administrator:

```sh
sudo systemctl stop mmdvm-dashboard.service
```

As **`mmdvm`**, update the checkout and dependencies using the same interpreter:

```sh
cd /opt/MMDVM_DL9MJ_Dash
git pull --ff-only
uv sync --locked --no-dev --python /usr/bin/python3
```

Then start it again as an administrator:

```sh
sudo systemctl start mmdvm-dashboard.service
```

## License

[BSD 3-Clause](LICENSE) · Copyright (c) 2026 Prof. Dr. Matthias Jung (DL9MJ).
[MQTT protocol details](docs/MQTT_PROTOCOL.md).
