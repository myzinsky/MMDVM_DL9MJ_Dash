def main() -> None:
    import argparse
    from dataclasses import replace

    from waitress import serve

    from .config import Config
    from .demo import Demo
    from .mqtt import Receiver
    from .state import State
    from .web import create_app

    parser = argparse.ArgumentParser(description="Read-only MMDVM MQTT dashboard")
    parser.add_argument(
        "--demo", action="store_true", help="Simulate activity without connecting to MQTT"
    )
    args = parser.parse_args()
    try:
        config = Config.from_env()
    except ValueError as exc:
        parser.error(str(exc))
    if args.demo:
        config = replace(config, demo=True)
    state = State(config)
    receiver = Demo(config, state) if config.demo else Receiver(config, state)
    receiver.start()
    print(
        f"MMDVM Dashboard: http://{config.http_host}:{config.http_port}"
        + (" (DEMO — simulated data)" if config.demo else ""),
        flush=True,
    )
    try:
        serve(
            create_app(state),
            host=config.http_host,
            port=config.http_port,
            threads=12,
            connection_limit=32,
            channel_timeout=60,
            clear_untrusted_proxy_headers=True,
        )
    finally:
        receiver.stop()
