"""Hotspot monitoring, bounded SSE, and optional explicitly confirmed Wavelog logging."""

import json
import secrets
import threading
import time

from flask import Flask, Response, jsonify, render_template, request, session

from .wavelog import Wavelog, WavelogError


def create_app(state):
    app = Flask(__name__)
    app.secret_key = secrets.token_hex(32)
    app.config.update(SESSION_COOKIE_SAMESITE="Strict", MAX_CONTENT_LENGTH=16384)
    wavelog = Wavelog(state.config)
    app.extensions["wavelog"] = wavelog
    # Leave HTTP worker threads available for pages/API alongside long-lived streams.
    streams = threading.BoundedSemaphore(6)

    @app.after_request
    def headers(response):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self'; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if not response.mimetype.startswith(("text/css", "application/javascript")):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def index():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return render_template("index.html", wavelog_enabled=wavelog.enabled, csrf=session["csrf"])

    @app.get("/api/wavelog/stations")
    def wavelog_stations():
        if not wavelog.enabled:
            return jsonify(error="Configure Wavelog URL and API key first"), 503
        try:
            return jsonify(stations=wavelog.stations())
        except WavelogError as exc:
            return jsonify(error=str(exc)), 502

    @app.post("/api/wavelog/qso")
    def wavelog_qso():
        if not wavelog.enabled:
            return jsonify(error="Configure Wavelog URL and API key first"), 503
        if state.config.demo:
            return jsonify(error="Logging is disabled in demo mode"), 403
        token = request.headers.get("X-CSRF-Token", "")
        expected = session.get("csrf", "")
        if not expected or not secrets.compare_digest(token.encode(), expected.encode()):
            return jsonify(error="Reload the dashboard before saving"), 403
        origin = request.headers.get("Origin")
        if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
            return jsonify(error="Cross-origin logging is not allowed"), 403
        if not request.is_json:
            return jsonify(error="Expected JSON QSO fields"), 415
        try:
            own_call = state.snapshot()["system"].get("callsign")
            return jsonify(wavelog.log(request.get_json(silent=True), own_call))
        except (ValueError, TypeError) as exc:
            return jsonify(error=str(exc)), 400
        except WavelogError as exc:
            message = str(exc)
            if exc.uncertain:
                message += " Check your Wavelog logbook before making another submission."
            return jsonify(error=message, uncertain=exc.uncertain), 502

    @app.get("/api/state")
    def api_state():
        return jsonify(state.snapshot())

    @app.get("/events")
    def events():
        if not streams.acquire(blocking=False):
            return Response(
                "Live viewer limit reached. Try again shortly.\n",
                status=503,
                headers={"Retry-After": "10"},
            )

        def generate():
            revision = -1
            while True:
                with state.condition:
                    changed = state.condition.wait_for(
                        lambda rev=revision: state.revision != rev, timeout=15
                    )
                    snapshot = state.snapshot() if changed else None
                if snapshot is None:
                    yield ": keepalive\n\n"
                else:
                    revision = snapshot["revision"]
                    yield (
                        "data: "
                        + json.dumps(snapshot, allow_nan=False, separators=(",", ":"))
                        + "\n\n"
                    )
                    # Coalesce bursty RF metrics into at most two snapshots/second/client.
                    time.sleep(0.5)

        response = Response(
            generate(), mimetype="text/event-stream", headers={"X-Accel-Buffering": "no"}
        )
        response.call_on_close(streams.release)
        return response

    return app
