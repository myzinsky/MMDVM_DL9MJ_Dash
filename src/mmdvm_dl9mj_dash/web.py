"""Read-only HTTP endpoints and a bounded SSE stream, with no per-client event queues."""

import json
import threading
import time

from flask import Flask, Response, jsonify, render_template


def create_app(state):
    app = Flask(__name__)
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
        return render_template("index.html")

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
