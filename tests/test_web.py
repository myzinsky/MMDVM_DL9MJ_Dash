import json

from mmdvm_dl9mj_dash.web import create_app


def test_read_only_api_security_headers_and_assets(state, info):
    state.ingest("info/json", json.dumps(info))
    app = create_app(state)
    with app.test_client() as client:
        page = client.get("/")
        assert page.status_code == 200
        assert b"Timeslot 1" in page.data and b"Timeslot 2" in page.data
        assert "script-src 'self'" in page.headers["Content-Security-Policy"]
        assert client.get("/static/style.css").status_code == 200
        assert client.get("/static/app.js").status_code == 200
        assert client.get("/static/favicon.svg").status_code == 200
        response = client.get("/api/state")
        assert response.json["system"]["callsign"] == "TEST"
        assert b"DO-NOT-EXPOSE" not in response.data
        for path in ("/", "/api/state", "/events"):
            assert client.post(path, json={"command": "restart"}).status_code == 405


def test_sse_initial_state_then_live_change_and_cleanup(state, rf_call):
    client = create_app(state).test_client()
    response = client.get("/events", buffered=False)
    assert response.mimetype == "text/event-stream"
    first = next(response.response).decode()
    assert first.startswith("data: ")
    state.ingest("host/json", json.dumps(rf_call[0]))
    second = json.loads(next(response.response).decode().removeprefix("data: "))
    assert second["slots"]["1"]["status"] == "active"
    response.close()


def test_sse_viewer_limit_releases_slot_on_disconnect(state):
    client = create_app(state).test_client()
    streams = [client.get("/events", buffered=False) for _ in range(6)]
    assert client.get("/events").status_code == 503
    streams.pop().close()
    extra = client.get("/events", buffered=False)
    assert extra.status_code == 200
    extra.close()
    for stream in streams:
        stream.close()
