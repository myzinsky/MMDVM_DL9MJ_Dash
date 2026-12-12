# MQTT protocol used by this dashboard

Inspected on 2026-12-12. The adapter follows G4KLX source code, not the
old MMDVMHost log-file format. All names below are case-sensitive.

## Sources

The following upstream commit IDs were recorded during inspection:

| Repository | Commit | Relevant source |
| --- | --- | --- |
| MMDVM-Host | `84afb18238186f0e2091f9e4556d020ec5e8fadd` | [Log.cpp](https://github.com/g4klx/MMDVM-Host/blob/84afb18238186f0e2091f9e4556d020ec5e8fadd/Log.cpp), [DMRSlot.cpp](https://github.com/g4klx/MMDVM-Host/blob/84afb18238186f0e2091f9e4556d020ec5e8fadd/DMRSlot.cpp), [MMDVM-Host.cpp](https://github.com/g4klx/MMDVM-Host/blob/84afb18238186f0e2091f9e4556d020ec5e8fadd/MMDVM-Host.cpp), [MQTTConnection.cpp](https://github.com/g4klx/MMDVM-Host/blob/84afb18238186f0e2091f9e4556d020ec5e8fadd/MQTTConnection.cpp) |
| MMDVM-Display | `478ba9110fbdf4b8dd2598de4b4a0b5c6e61e9f2` | [MMDVM-Display.cpp](https://github.com/g4klx/MMDVM-Display/blob/478ba9110fbdf4b8dd2598de4b4a0b5c6e61e9f2/MMDVM-Display.cpp) |
| MMDVM-Info | `69d6c092baf7ecb9cfbb9420b930c6afb04838bb` | [MMDVM-Info.cpp](https://github.com/g4klx/MMDVM-Info/blob/69d6c092baf7ecb9cfbb9420b930c6afb04838bb/MMDVM-Info.cpp), [ReadConfig.cpp](https://github.com/g4klx/MMDVM-Info/blob/69d6c092baf7ecb9cfbb9420b930c6afb04838bb/ReadConfig.cpp), [ReadCPU.cpp](https://github.com/g4klx/MMDVM-Info/blob/69d6c092baf7ecb9cfbb9420b930c6afb04838bb/ReadCPU.cpp), [ReadPrograms.cpp](https://github.com/g4klx/MMDVM-Info/blob/69d6c092baf7ecb9cfbb9420b930c6afb04838bb/ReadPrograms.cpp), [ReadAddresses.cpp](https://github.com/g4klx/MMDVM-Info/blob/69d6c092baf7ecb9cfbb9420b930c6afb04838bb/ReadAddresses.cpp) |
| DMRGateway | `dba831cc441d77b4e9743d198ce3971543b18f66` | [Log.cpp](https://github.com/g4klx/DMRGateway/blob/dba831cc441d77b4e9743d198ce3971543b18f66/Log.cpp), [DMRGateway.cpp](https://github.com/g4klx/DMRGateway/blob/dba831cc441d77b4e9743d198ce3971543b18f66/DMRGateway.cpp), [DMRNetwork.cpp](https://github.com/g4klx/DMRGateway/blob/dba831cc441d77b4e9743d198ce3971543b18f66/DMRNetwork.cpp) |

The running hotspot's configuration response types, address responses and retained
gateway link event were also checked through its existing SSH tunnel. RF fixtures
are synthetic examples derived from the source; they are not recorded radio traffic.
Upstream may have features newer than a particular installed binary; unavailable
data stays unknown.

## Topics

`MQTTConnection.cpp` prefixes a topic without `/` with the component's configured
MQTT name. A topic that already contains `/` is used as supplied.

| Default topic | Content | Dashboard behavior |
| --- | --- | --- |
| `host/json` | JSON object with a typed top-level key | DMR calls, mode, BER, RSSI, modem |
| `info/json` | JSON object with a typed top-level key | Configuration, CPU, processes, addresses |
| `dmr-gateway/json` | `link` or `status` object | Last reported network connection status |
| `display/json` | Display status | Reserved; no inferred radio state |
| `<component>/log` | Plain UTF-8 severity/timestamp/message | Startup versions; optional bounded log view |
| `info/command` | Plain UTF-8 request | Only fixed read-only requests below |

The dashboard subscribes to exact `json` and `log` topics, never command topics.
It does not publish to `host/command`, `dmr-gateway/command`, or display inputs.

## Host messages

`Log.cpp::WriteJSON` wraps each event in its type:

```json
{"DMR":{"timestamp":"2026-10-28T12:00:00.000Z","source":"rf","action":"start","slot":1,"src_id":1234567,"dst_id":9,"group":"yes","src_info":"TEST1"}}
```

| Field | Type / values | Meaning |
| --- | --- | --- |
| `timestamp` | UTC ISO 8601 string | Event time |
| `slot` | Integer 1 or 2 | Independent timeslot |
| `action` | `start`, `late_entry`, `end`, `lost`, `timeout` | Call lifecycle |
| `source` | `rf` or `network` | Origin; normally present on start/late entry |
| `src_id`, `dst_id` | Integers | Source and destination IDs |
| `src_info` | String | Host lookup information, displayed as supplied |
| `group` | String `yes` or `no` | Talkgroup or private call; **not a JSON boolean** |
| `duration` | Number, seconds | Usually present on voice end/loss |
| `ber` | Number, percent | End-of-call BER where supplied |
| `rssi` | Object with `min`, `max`, `ave` | Optional RF RSSI in dBm |

End/loss/timeout events may have only `timestamp`, `action` and `slot`. They do not
reliably repeat the source, destination or origin. The dashboard joins them to the
current call on that slot and uses upstream duration when present. Otherwise it
uses elapsed monotonic time since observation. Late-entry elapsed time is only the
observed part until a final upstream duration arrives. `rejected` and `csbk`
events are not voice call starts. Data-call starts may include `frames`.

```json
{"DMR":{"timestamp":"2026-10-28T12:00:05.000Z","action":"end","slot":1,"duration":5.04,"ber":0.3,"rssi":{"min":-80,"max":-70,"ave":-76}}}
{"BER":{"timestamp":"2026-10-28T12:00:01.000Z","mode":"DMR","slot":1,"value":0.4}}
{"RSSI":{"timestamp":"2026-10-28T12:00:01.000Z","mode":"DMR","slot":1,"value":-75}}
{"MMDVM":{"timestamp":"2026-10-28T12:00:06.000Z","mode":"idle"}}
{"Modem":{"open":true,"protocol":2,"description":"Modem firmware description"}}
```

RSSI/BER update only the currently active slot. Zero is a valid measurement.
Host `idle` confirms both slots idle. `error`/`lockout` invalidate active state.
Transient retained host events are ignored, so stale retained starts cannot create
ghost calls. Duplicate starts and older explicitly timestamped call events are ignored.

## Info messages and requests

```json
{"CPU":{"load":0.44,"temperature":56.92}}
{"Programs":[{"name":"MMDVM-Host","pid":101},{"name":"DMRGateway","pid":102}]}
{"Addresses":[{"ipv4":"192.0.2.10","ipv6":"fe80::123","name":"eth0"}]}
{"MMDVM-Host":{"General":{"Callsign":"TEST","Id":"123456700","Duplex":"1"},"Modem":{"RXFrequency":"430000000","TXFrequency":"439000000"},"DMR":{"ColorCode":"1"}}}
```

Configuration values returned by `ReadConfig.cpp` are **strings**. Frequencies are
in Hz. The dashboard converts a small allowlist into typed public values. It never
stores or forwards the raw configuration. `Programs: null` means no configured
programs were found; process absence is shown as stopped. This assumes MMDVM-Info
is configured to monitor the four named components. `MMDVMHost` is accepted as an
alias for `MMDVM-Host` in process reports.

After SUBACK, then every 300 seconds by default, publish these plain strings to
`info/command` (QoS 0, not retained), as MMDVM-Display does:

```text
Config MMDVM-Host
Config DMRGateway
Addresses
```

The host config name is configurable to match MMDVM-Info's `[Configs]` entry.
CPU and process reports are pushed on MMDVM-Info's own refresh timers. No file on
the Pi is read by this dashboard. CPU/process telemetry expires after 180 seconds
by default; addresses after the larger of that interval and two request intervals.

## Gateway connection events

```json
{"link":{"timestamp":"2026-10-28T12:00:00.000Z","action":"linking","network":"BM","reason":"network"}}
{"link":{"timestamp":"2026-10-28T12:00:10.000Z","action":"failed","network":"BM","reason":"timeout"}}
{"status":{"timestamp":"2026-10-28T12:00:00.000Z","message":"Logged into DMR Network: BM"}}
```

Despite its name, `linking` is emitted when `isConnected()` becomes true; `unlinked`
means disconnected. Newer sources also emit `failed`. Link messages are retained;
this is the **last reported state**, not an independent heartbeat or a connection
test performed by the dashboard. One shared gateway JSON topic retains only its
last event, so multi-network startup status can be incomplete. Known older status
messages also update existing network entries.

Networks are identified from enabled DMRGateway configuration entries. BrandMeister
is recognized from an explicit BrandMeister/BM name or BM hostname pattern. An
unrecognized custom name/hostname leaves BrandMeister unknown; all configured
networks still appear individually. Traffic is never used to infer subscriptions,
connection health, or talkgroup names.

## MQTT logs and unavailable fields

`Log.cpp` publishes strings like `M: 2026-10-28 12:00:00.000 message` on `log`.
Severity letters are `D M I W E F`; timestamp is UTC. These are MQTT messages,
not filesystem logs. Debug records are discarded. Records mentioning credential
fields are discarded in full. Other records are bounded and included only when
live logs are enabled. Known startup records supply software versions; the
dashboard does not claim to know versions of programs already running before it
subscribed. Modem details similarly depend on an observed `Modem` announcement.

Unknown, missing, malformed and oversized payloads are ignored. A missing call end
expires via a monotonic watchdog to **unknown**, never to a falsely confirmed idle.
Broker disconnection marks slots disconnected; reconnection starts them unknown.
History includes end/lost/timeout and incomplete calls marked with their actual
termination reason (`watchdog`, `disconnected`, `superseded`, etc.). No names or
subscriptions are invented, and no existing service is restarted to obtain data.
