import io
import json
import re
from dataclasses import replace
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

import pytest

from mmdvm_dl9mj_dash.config import Config
from mmdvm_dl9mj_dash.state import State
from mmdvm_dl9mj_dash.wavelog import NoRedirect, Wavelog, WavelogError, adif_record
from mmdvm_dl9mj_dash.web import create_app


@pytest.fixture
def config():
    return Config(
        wavelog_url="https://log.example.invalid/wavelog/index.php",
        wavelog_api_key="NEVER-EXPOSE-THIS-KEY",
    )


@pytest.fixture
def qso():
    return {
        "callsign": "dl1abc/p",
        "station_id": 7,
        "confirmed": True,
        "time_on": "2026-12-12T23:59:55Z",
        "time_off": "2026-12-13T00:02:05Z",
        "tx_frequency": "430.412500",
        "rx_frequency": "439.812500",
        "prop_mode": "INTERNET",
        "rst_sent": "59",
        "rst_rcvd": "57",
        "comment": "DMR; TS1; TG 9; DMR ID 1234567",
        "request_id": "0123456789abcdef0123456789abcdef",
    }


def fields(record):
    result, offset = {}, 0
    while record[offset:] != "<EOR>":
        match = re.match(r"<([A-Z_]+):(\d+)>", record[offset:])
        assert match
        offset += match.end()
        size = int(match[2])
        result[match[1]] = record[offset : offset + size]
        offset += size
    return result


def response(data):
    return io.BytesIO(json.dumps(data).encode())


def configured_app(config):
    state = State(config)
    state.system["callsign"] = "DL9MJ"
    app = create_app(state)
    return app, app.extensions["wavelog"]


def token(client):
    client.get("/")
    with client.session_transaction() as session:
        return {"X-CSRF-Token": session["csrf"]}


def test_dmr_adif_frequency_direction_and_midnight(qso):
    record = fields(adif_record(qso))
    assert record["CALL"] == "DL1ABC/P"
    assert record["MODE"] == "DIGITALVOICE" and record["SUBMODE"] == "DMR"
    assert record["BAND"] == record["BAND_RX"] == "70cm"
    assert record["FREQ"] == "430.412500" and record["FREQ_RX"] == "439.812500"
    assert (record["QSO_DATE"], record["TIME_ON"]) == ("20261212", "235955")
    assert (record["QSO_DATE_OFF"], record["TIME_OFF"]) == ("20261213", "000205")
    assert record["PROP_MODE"] == "INTERNET"
    assert record["RST_SENT"] == "59" and record["RST_RCVD"] == "57"
    assert record["COMMENT"] == qso["comment"]


def test_direct_rf_simplex_optional_reports_and_unicode(qso):
    qso.update(
        tx_frequency="145.5",
        rx_frequency="145.5",
        prop_mode="LOS",
        rst_sent="",
        rst_rcvd="",
        comment="DMR; Grüße",
    )
    record = fields(adif_record(qso))
    assert record["BAND"] == "2m" and record["FREQ"] == record["FREQ_RX"]
    assert record["PROP_MODE"] == "LOS"
    assert "RST_SENT" not in record and "RST_RCVD" not in record
    assert record["COMMENT_INTL"] == "DMR; Grüße"


@pytest.mark.parametrize(
    "changes",
    [
        {"confirmed": False},
        {"callsign": "262997"},
        {"callsign": "DL1ABC<EOR>"},
        {"callsign": None},
        {"time_off": "2026-12-12T20:00:00Z"},
        {"time_on": "2026-12-12T23:59:55"},
        {"time_off": "2027-01-01T00:00:00Z"},
        {"tx_frequency": "NaN"},
        {"rx_frequency": "Infinity"},
        {"tx_frequency": "14.1"},
        {"prop_mode": "SAT"},
        {"rst_rcvd": "-10"},
        {"comment": "Inject <EOR><CALL:5>DX0DX"},
        {"comment": "x" * 1001},
        {"callsign": "DL9MJ/P"},
    ],
)
def test_invalid_or_self_qso_is_rejected(qso, changes):
    qso.update(changes)
    with pytest.raises((ValueError, TypeError)):
        adif_record(qso, own_call="DL9MJ")


def test_json_api_payload_and_repeated_submission(config, qso):
    wavelog = Wavelog(config)
    wavelog.opener = Mock()
    wavelog.opener.open.return_value = response(
        {"status": "created", "adif_count": 1, "adif_errors": 0}
    )
    assert wavelog.log(qso) == {"status": "saved"}
    request = wavelog.opener.open.call_args[0][0]
    assert request.full_url == config.wavelog_url + "/api/qso"
    assert request.get_method() == "POST"
    payload = json.loads(request.data)
    assert payload["key"] == config.wavelog_api_key
    assert payload["station_profile_id"] == "7" and payload["type"] == "adif"
    assert fields(payload["string"])["SUBMODE"] == "DMR"
    assert wavelog.log(qso) == {"status": "saved", "duplicate": True}
    assert wavelog.opener.open.call_count == 1


@pytest.mark.parametrize("failure", [URLError("secret-in-error"), TimeoutError("secret-in-error")])
def test_uncertain_result_is_not_retried(config, qso, failure):
    wavelog = Wavelog(config)
    wavelog.opener = Mock()
    wavelog.opener.open.side_effect = failure
    for _ in range(2):
        with pytest.raises(WavelogError) as error:
            wavelog.log(qso)
        assert error.value.uncertain
        assert "secret-in-error" not in str(error.value)
    assert wavelog.opener.open.call_count == 1


@pytest.mark.parametrize(
    "body",
    [
        {"status": "failed"},
        {"status": "created", "adif_count": 0},
        {"status": "created", "adif_errors": 1},
        "not-a-result",
    ],
)
def test_do_not_claim_success_for_unconfirmed_results(config, qso, body):
    wavelog = Wavelog(config)
    wavelog._request = Mock(return_value=body)
    with pytest.raises(WavelogError):
        wavelog.log(qso)
    with pytest.raises(WavelogError):
        wavelog.log(qso)
    assert wavelog._request.call_count == 1


def test_profile_discovery_only_returns_public_fields(config):
    wavelog = Wavelog(config)
    wavelog.opener = Mock()
    wavelog.opener.open.return_value = response(
        [
            {
                "station_id": "7",
                "station_profile_name": "Home",
                "station_active": "1",
                "secret": "HIDDEN",
            },
            {"station_id": "8", "station_profile_name": "Portable", "station_active": None},
            {"station_id": "²"},
            None,
        ]
    )
    stations = wavelog.stations()
    assert stations == [
        {"id": 7, "name": "Home", "active": True},
        {"id": 8, "name": "Portable", "active": False},
    ]
    request = wavelog.opener.open.call_args[0][0]
    assert request.get_method() == "GET" and "/api/station_info/" in request.full_url
    assert "HIDDEN" not in json.dumps(stations)


def test_fixed_profile_needs_no_lookup_and_is_enforced(config, qso):
    wavelog = Wavelog(replace(config, wavelog_station_id=12))
    wavelog._request = Mock()
    assert wavelog.stations()[0]["id"] == 12
    with pytest.raises(ValueError):
        wavelog.log(qso)
    wavelog._request.assert_not_called()


@pytest.mark.parametrize("code", [301, 302, 307, 400, 401, 403, 429, 500])
def test_http_errors_do_not_expose_keys_or_upstream_details(config, qso, code):
    wavelog = Wavelog(config)
    wavelog.opener = Mock()
    wavelog.opener.open.side_effect = HTTPError(
        config.wavelog_api_key, code, "UPSTREAM-SECRET", {}, None
    )
    with pytest.raises(WavelogError) as error:
        wavelog.log(qso)
    assert config.wavelog_api_key not in str(error.value)
    assert "UPSTREAM-SECRET" not in str(error.value)
    assert (
        NoRedirect().redirect_request(None, None, code, "", {}, "https://elsewhere.invalid") is None
    )


def test_bounded_request_memory(config, qso):
    wavelog = Wavelog(config)
    wavelog._request = Mock(return_value={"status": "created", "adif_count": 1})
    for index in range(300):
        qso["request_id"] = f"request-{index:016d}"
        wavelog.log(qso)
    assert len(wavelog.requests) == 256


def test_web_save_requires_csrf_confirmation_and_hides_secrets(config, qso):
    app, wavelog = configured_app(config)
    wavelog.opener = Mock()
    wavelog.opener.open.return_value = response(
        {"status": "created", "adif_count": 1, "adif_errors": 0}
    )
    with app.test_client() as client:
        headers = token(client)
        assert client.post("/api/wavelog/qso", json=qso).status_code == 403
        foreign = dict(headers, Origin="https://other.invalid")
        assert client.post("/api/wavelog/qso", json=qso, headers=foreign).status_code == 403
        assert (
            client.post(
                "/api/wavelog/qso", json={**qso, "confirmed": False}, headers=headers
            ).status_code
            == 400
        )
        assert client.post("/api/wavelog/qso", json=[], headers=headers).status_code == 400
        wavelog.opener.open.assert_not_called()
        result = client.post("/api/wavelog/qso", json=qso, headers=headers)
        assert result.status_code == 200 and result.json["status"] == "saved"
        for path in ("/", "/api/state"):
            assert config.wavelog_api_key.encode() not in client.get(path).data
        assert config.wavelog_api_key.encode() not in result.data


def test_demo_mode_never_submits(config, qso):
    app, wavelog = configured_app(replace(config, demo=True))
    wavelog.opener = Mock()
    with app.test_client() as client:
        result = client.post("/api/wavelog/qso", json=qso, headers=token(client))
        assert result.status_code == 403
    wavelog.opener.open.assert_not_called()


def test_logging_disabled_without_config(qso):
    app, _ = configured_app(Config())
    with app.test_client() as client:
        assert b'data-wavelog-enabled="false"' in client.get("/").data
        assert client.post("/api/wavelog/qso", json=qso).status_code == 503
        assert client.get("/api/wavelog/stations").status_code == 503


def test_wavelog_environment(monkeypatch):
    monkeypatch.setenv("DASH_WAVELOG_URL", "https://log.example.invalid")
    monkeypatch.setenv("DASH_WAVELOG_API_KEY", "NEVER-PRINT-THIS")
    monkeypatch.setenv("DASH_WAVELOG_STATION_ID", "7")
    config = Config.from_env()
    assert config.wavelog_station_id == 7
    assert "NEVER-PRINT-THIS" not in repr(config)


@pytest.mark.parametrize(
    "values",
    [
        {"wavelog_url": "https://log.example.invalid"},
        {"wavelog_api_key": "key"},
        {"wavelog_url": "file:///etc/passwd", "wavelog_api_key": "key"},
        {"wavelog_url": "https://user:pass@log.invalid", "wavelog_api_key": "key"},
        {"wavelog_url": "https://log.invalid?key=secret", "wavelog_api_key": "key"},
        {"wavelog_url": "http://log.invalid:0", "wavelog_api_key": "key"},
        {"wavelog_station_id": -1},
    ],
)
def test_invalid_wavelog_configuration(values):
    with pytest.raises(ValueError):
        Config(**values)
