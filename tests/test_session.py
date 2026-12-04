"""Whole tuning runs against soundcraft-api (fake mixer) and a simulated room."""

import json

import numpy as np
import pytest
from soundcraft_api.core import converters as cv

from utone_tuner import report
from utone_tuner.config import MeasureConfig, OutputConfig, Profile
from utone_tuner.mixer import SetupError
from utone_tuner.session import Tuner

from .conftest import FakeRoom


def profile(tmp_path, geq: str = "master") -> Profile:
    return Profile(
        outputs=[OutputConfig(name="Speaker 1", geq=geq, lf_cutoff_hz=60)],
        measure=MeasureConfig(sweep_sec=1.0),
        geq_model=tmp_path / "geq_model.json",
    )


def test_tune_flattens_and_restores(api, mixer, tmp_path):
    # the venue had an old correction, a muted signal input, and an unmuted extra source
    api.set_geq_band("master", 10, -6)
    api.set_mute(("input", 8), True)
    api.set_eq_bypass(("input", 7), False)
    api.wait_fades()
    room = FakeRoom(mixer, "master", [(125, 9, 4), (3000, 5, 2)])

    result = Tuner(api, room, profile(tmp_path)).tune("Speaker 1")

    assert result.kept
    assert result.best.rms_db < result.before_rms_db / 2
    gains = dict(zip(cv.GEQ_FREQUENCIES, mixer.geq("master"), strict=True))
    assert gains[125] <= -4
    assert mixer.geq("master") == pytest.approx(result.best.gains_db, abs=0.06)
    assert result.old_geq_db[9] == -6
    # everything except the GEQ is back
    assert mixer.get("i.7.mute") == 1  # input 8 muted again
    assert mixer.get("i.0.mute") == 0  # other sources unmuted
    assert mixer.get("i.6.eq.bypass") == 0
    assert result.restore_errors == []

    path = report.save(result, tmp_path / "results")
    saved = json.loads((path / "gains.json").read_text())
    assert saved["gains_db"] == result.best.gains_db and saved["geq"] == "master"
    assert (path / "plot.png").stat().st_size > 0
    assert (path / "before.txt").read_text().startswith("* Speaker 1 before")


def test_failure_restores_old_geq(api, mixer, tmp_path):
    api.set_geq_band("master", 20, -4)
    api.wait_fades()
    old = mixer.geq("master")

    class BrokenRoom(FakeRoom):
        def playrec(self, signal, inputs):
            if self.calls >= 3:
                raise RuntimeError("cable pulled")
            return super().playrec(signal, inputs)

    with pytest.raises(RuntimeError, match="cable pulled"):
        Tuner(api, BrokenRoom(mixer, "master", [(125, 9, 4)]), profile(tmp_path)).tune("Speaker 1")
    api.wait_fades()
    assert mixer.geq("master") == pytest.approx(old, abs=0.06)
    assert mixer.get("i.0.mute") == 0


def test_aux_without_send_is_refused_before_measuring(api, mixer, tmp_path):
    room = FakeRoom(mixer, "aux1", [])
    with pytest.raises(SetupError, match="AUX 1"):
        Tuner(api, room, profile(tmp_path, geq="aux1")).tune("Speaker 1")
    assert room.calls == 0
    assert mixer.get("i.0.mute") == 0
    assert mixer.get("a.1.mute") == 0  # other AUX unmuted again


def test_aux_target_pulls_master_down_and_back(api, mixer, tmp_path):
    for n in (7, 8):
        api.set_aux_send(1, ("input", n), 0.0)
    api.wait_fades()
    room = FakeRoom(mixer, "aux1", [(250, 6, 3)])
    result = Tuner(api, room, profile(tmp_path, geq="aux1")).tune("Speaker 1")
    assert result.kept
    api.wait_fades()
    assert cv.fader_to_db(mixer.get_float("m.mix", 0)) == pytest.approx(0.0, abs=0.1)


def test_calibrate_geq_recovers_band_shapes(api, mixer, tmp_path):
    p = profile(tmp_path)
    model = Tuner(api, FakeRoom(mixer, "master", []), p).calibrate_geq("Speaker 1")
    f = model.freqs
    i = cv.GEQ_FREQUENCIES.index(1000)
    peak_hz = f[int(np.argmax(model.shapes[:, i]))]
    assert 900 < peak_hz < 1100
    assert model.shapes[:, i].max() == pytest.approx(1.0, abs=0.1)
    model.save(p.geq_model)
    assert p.geq_model.exists()
