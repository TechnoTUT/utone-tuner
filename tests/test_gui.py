"""The GUI server against soundcraft-api (fake mixer) and a simulated room."""

import time

import pytest
from fastapi.testclient import TestClient

from utone_tuner.config import MeasureConfig, OutputConfig, Profile
from utone_tuner.gui import build_app, geq_target_of

from .conftest import FakeRoom


def profile() -> Profile:
    return Profile(
        outputs=[OutputConfig(name="speaker1", geq="master", lf_cutoff_hz=60)],
        measure=MeasureConfig(sweep_sec=1.0),
    )


@pytest.fixture
def gui(api, mixer, tmp_path):
    app = build_app(
        profile(),
        lambda: FakeRoom(mixer, "master", [(125, 9, 4), (3000, 5, 2)]),
        api_url=api.url,
        results_dir=tmp_path / "results",
        static_dir=tmp_path / "no-web",
    )
    with TestClient(app) as client:
        yield client


def wait_for(client: TestClient, cond, timeout: float = 60.0) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        state = client.get("/api/state").json()
        if cond(state):
            return state
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out: {state['run']}")
        time.sleep(0.05)


def test_geq_target_of():
    assert geq_target_of("m.eq.peak.l.3") == "master"
    assert geq_target_of("a.0.eq.peak.12") == "aux1"
    assert geq_target_of("a.3.eq.bypass") == "aux4"
    assert geq_target_of("i.0.eq.b1.gain") is None


def test_geq_follows_the_mixer(gui, api):
    state = wait_for(gui, lambda s: "master" in s["geq"])
    assert state["api"]["connected"]
    assert state["geq"]["master"]["gains_db"] == [0.0] * 31
    assert len(state["geq"]["master"]["curve_db"]) == len(state["grid_hz"])

    with gui.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "state"
        api.set_geq_band("master", 10, -6)
        while True:
            msg = ws.receive_json()
            if msg["type"] == "geq" and msg["data"]["gains_db"][9] == -6:
                break
    curve = msg["data"]["curve_db"]
    assert min(curve) == pytest.approx(-6, abs=0.3)


def test_tune_from_the_browser(gui, mixer, tmp_path):
    assert gui.post("/api/tune", json={"output": "nope"}).status_code == 404
    assert gui.post("/api/tune", json={"output": "speaker1"}).status_code == 200
    assert gui.post("/api/tune", json={"output": "speaker1"}).status_code == 409

    state = wait_for(gui, lambda s: s["run"]["status"] not in ("running", "waiting"))
    run, responses = state["run"], state["responses"]
    assert run["status"] == "done" and run["kept"]
    assert run["after_rms_db"] < run["before_rms_db"]
    assert responses["noise"] and responses["before"] and responses["target"]
    first = responses["iterations"][0]
    assert {"gains_db", "predicted", "measured", "rms_db"} <= first.keys()
    assert (tmp_path / "results").exists()
    wait_for(gui, lambda s: s["geq"]["master"]["gains_db"] != [0.0] * 31)


def test_stop_while_waiting_for_the_mic(gui, api, mixer):
    api.set_geq_band("master", 20, -4)
    api.wait_fades()
    old = mixer.geq("master")
    assert gui.post("/api/tune", json={"output": "speaker1", "positions": 2}).status_code == 200
    state = wait_for(gui, lambda s: s["run"]["status"] == "waiting")
    assert state["run"]["prompt"] == {"index": 0, "total": 2}

    gui.post("/api/tune/continue")
    wait_for(gui, lambda s: s["run"]["prompt"] == {"index": 1, "total": 2})
    gui.post("/api/tune/stop")
    state = wait_for(gui, lambda s: s["run"]["status"] not in ("running", "waiting"))
    assert state["run"]["status"] == "cancelled"
    api.wait_fades()
    assert mixer.geq("master") == pytest.approx(old, abs=0.06)
    assert mixer.get("i.0.mute") == 0


def test_page_without_build(gui):
    r = gui.get("/")
    assert r.status_code == 503 and "npm" in r.text


def test_shutdown_needs_the_token(api, mixer, tmp_path):
    calls = []
    app = build_app(
        profile(),
        lambda: FakeRoom(mixer, "master", []),
        api_url=api.url,
        static_dir=tmp_path,
        shutdown=lambda: calls.append(1),
        shutdown_token="s3cret",
    )
    with TestClient(app) as client:
        assert client.post("/api/shutdown").status_code == 403
        assert client.post("/api/shutdown", headers={"X-Shutdown-Token": "nope"}).status_code == 403
        assert calls == []
        assert client.post("/api/shutdown", headers={"X-Shutdown-Token": "s3cret"}).status_code == 200
        assert calls == [1]


def test_shutdown_is_off_without_a_token(gui):
    assert gui.post("/api/shutdown").status_code == 404
