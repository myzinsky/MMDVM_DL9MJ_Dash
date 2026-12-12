import json
from pathlib import Path

import pytest

from mmdvm_dl9mj_dash.config import Config
from mmdvm_dl9mj_dash.state import State


class Clock:
    value = 1000

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def state(clock):
    state = State(
        Config(history_size=3, log_size=3, watchdog_seconds=10, stale_seconds=20, live_logs=True),
        clock=clock,
        wall=lambda: 1793188800 + clock.value,
    )
    state.set_connected(True)
    return state


@pytest.fixture
def rf_call():
    return json.loads((Path(__file__).parent / "fixtures/rf_call.json").read_text())


@pytest.fixture
def info():
    return json.loads((Path(__file__).parent / "fixtures/info.json").read_text())
