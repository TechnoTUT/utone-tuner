import numpy as np
from soundcraft_api.core.converters import GEQ_FREQUENCIES

from utone_tuner.geq_model import GeqModel, peaking_db
from utone_tuner.optimize import Limits, deviation_rms, optimize
from utone_tuner.signals import Response, log_grid
from utone_tuner.target import Target

F = log_grid()
MODEL = GeqModel.default(F)
TARGET = Target.for_kind("full_range", lf_cutoff_hz=80)


def speaker(*bumps: tuple[float, float, float]) -> Response:
    """A full-range speaker with peaks/dips, at an arbitrary level."""
    db = TARGET.curve(F) - 12.0
    for f0, g, q in bumps:
        db = db + peaking_db(F, f0, g, q)
    return Response(F, db)


def test_cuts_a_room_mode_and_flattens():
    measured = speaker((125, 8, 4), (2500, 4, 2))
    before, _ = deviation_rms(measured, TARGET)
    sol = optimize(measured, TARGET, MODEL)
    gains = dict(zip(GEQ_FREQUENCIES, sol.gains_db, strict=True))
    assert gains[125] <= -4
    assert min(gains[2000], gains[2500], gains[3150]) <= -1.5
    assert sol.rms_error_db < before / 2
    assert sol.offset_db < -11 and sol.offset_db > -13


def test_limits_are_respected():
    measured = speaker((1000, -9, 1.0), (200, 14, 3))
    lim = Limits(max_boost_db=3.0)
    sol = optimize(measured, TARGET, MODEL, lim)
    assert max(sol.gains_db) <= 3.0 and min(sol.gains_db) >= -15.0
    assert all(abs(g / 0.5 - round(g / 0.5)) < 1e-9 for g in sol.gains_db)


def test_bands_outside_the_speaker_range_stay_flat():
    sub = Target.for_kind("subwoofer", lf_cutoff_hz=35, hf_cutoff_hz=100)
    measured = Response(F, sub.curve(F) + peaking_db(F, 60, 6, 3) + peaking_db(F, 1000, 6, 1))
    sol = optimize(measured, sub, MODEL)
    gains = dict(zip(GEQ_FREQUENCIES, sol.gains_db, strict=True))
    assert gains[63] < 0
    assert all(g == 0 for hz, g in gains.items() if hz > 130 or hz < 25)


def test_narrow_dip_is_not_boosted():
    measured = speaker((400, -15, 12))
    filled = dict(zip(GEQ_FREQUENCIES, optimize(measured, TARGET, MODEL).gains_db, strict=True))
    unfilled = optimize(measured, TARGET, MODEL, Limits(dip_tolerance_db=100)).gains_db
    assert dict(zip(GEQ_FREQUENCIES, unfilled, strict=True))[400] == 3.0  # would hit the boost limit
    assert filled[400] <= 1.5  # only the shallow edges of the dip are left


def test_current_gains_are_taken_into_account():
    measured = speaker((125, 8, 4))
    first = optimize(measured, TARGET, MODEL)
    corrected = Response(F, measured.db + MODEL.apply(F, np.array(first.gains_db)))
    second = optimize(corrected, TARGET, MODEL, current_gains_db=first.gains_db)
    assert np.allclose(second.gains_db, first.gains_db, atol=0.5)


def test_low_snr_regions_are_ignored():
    measured = speaker((8000, 10, 2))
    noise = Response(F, np.where(F > 5000, measured.db + 5, measured.db - 60))
    sol = optimize(measured, TARGET, MODEL, noise=noise)
    gains = dict(zip(GEQ_FREQUENCIES, sol.gains_db, strict=True))
    assert gains[8000] > -2
