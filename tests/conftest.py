"""A live soundcraft-api in front of a fake mixer, and a fake room that plays through the mixer's GEQ."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Sequence

import numpy as np
import pytest
import uvicorn
from scipy.signal import lfilter
from soundcraft_api.client import Client
from soundcraft_api.core import converters as cv
from soundcraft_api.core.config import Settings as ApiSettings
from soundcraft_api.core.mixer import MixerClient
from soundcraft_api.server import build_app
from soundcraft_ui_mock import default_state

FS = 48000


class FakeMixer(MixerClient):
    """MixerClient without a socket. The app's lifespan start()/stop() are no-ops."""

    def __init__(self) -> None:
        super().__init__("test", tick_sec=0.01)
        self.state.update(default_state("ui12"))
        self.status = "open"
        self.synced.set()

    def _send(self, message: str) -> None:
        pass

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    def geq(self, target: str) -> list[float]:
        prefix = "m.eq.peak.l." if target == "master" else f"a.{int(target[3:]) - 1}.eq.peak."
        return [cv.value_to_geq_db(self.get_float(f"{prefix}{i}", 0.5)) for i in range(31)]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LiveServer:
    def __init__(self, app) -> None:
        self.port = free_port()
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> LiveServer:
        self.thread.start()
        deadline = time.monotonic() + 5
        while not self.server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("uvicorn did not start")
            time.sleep(0.01)
        return self

    def __exit__(self, *_exc: object) -> None:
        self.server.should_exit = True
        self.thread.join(5)


def peaking(f0: float, gain_db: float, q: float, fs: int = FS) -> tuple[list[float], list[float]]:
    a = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * f0 / fs
    alpha = np.sin(w0) / (2 * q)
    return [1 + alpha * a, -2 * np.cos(w0), 1 - alpha * a], [1 + alpha / a, -2 * np.cos(w0), 1 - alpha / a]


class FakeRoom:
    """Plays through the mixer's current GEQ (peaking filters, Q 4.3), a speaker with bumps, and noise."""

    samplerate = FS

    def __init__(self, mixer: FakeMixer, target: str, bumps: Sequence[tuple[float, float, float]], delay: int = 300):
        self.mixer = mixer
        self.target = target
        self.bumps = list(bumps)
        self.delay = delay
        self.rng = np.random.default_rng(0)
        self.calls = 0

    def playrec(self, signal: np.ndarray, inputs: Sequence[int]) -> np.ndarray:
        self.calls += 1
        x = np.asarray(signal, dtype=float) * 0.5
        for hz, g in zip(cv.GEQ_FREQUENCIES, self.mixer.geq(self.target), strict=True):
            if g != 0:
                x = lfilter(*peaking(hz, g, 4.3), x)
        for f0, g, q in self.bumps:
            x = lfilter(*peaking(f0, g, q), x)
        x = np.concatenate([np.zeros(self.delay), x])[: len(signal)]
        x = x + self.rng.normal(0, 1e-4, len(x))
        return np.repeat(x[:, None], len(inputs), axis=1)


@pytest.fixture
def mixer() -> FakeMixer:
    return FakeMixer()


@pytest.fixture
def api(mixer: FakeMixer):
    settings = ApiSettings(raise_rate_db_per_sec=200.0, dyn_raise_rate_per_sec=10.0, ramp_tick_sec=0.01)
    with LiveServer(build_app(settings, mixer)) as server, Client(f"http://127.0.0.1:{server.port}") as client:
        yield client
