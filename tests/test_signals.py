import numpy as np
from scipy.signal import lfilter

from utone_tuner.geq_model import peaking_db
from utone_tuner.signals import (
    impulse_response,
    log_grid,
    log_sweep,
    peak_dbfs,
    recording_to_response,
    smooth,
    spectrum_db,
)

FS = 48000


def peaking_biquad(f0: float, gain_db: float, q: float, fs: int = FS):
    a = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * f0 / fs
    alpha = np.sin(w0) / (2 * q)
    b = [1 + alpha * a, -2 * np.cos(w0), 1 - alpha * a]
    den = [1 + alpha / a, -2 * np.cos(w0), 1 - alpha / a]
    return b, den


def test_sweep_shape():
    s = log_sweep(FS, 2.0)
    assert len(s) == 2 * FS
    assert abs(peak_dbfs(s)) < 0.01
    assert abs(s[0]) < 1e-6 and abs(s[-1]) < 1e-3


def test_delayed_gain_recovers_flat_response():
    s = log_sweep(FS, 2.0)
    rec = np.concatenate([np.zeros(1000), 0.5 * s, np.zeros(FS // 2)])
    ir = impulse_response(rec, s, FS)
    assert abs(int(np.argmax(np.abs(ir))) - 1000) <= 3
    r = recording_to_response(rec, s, FS)
    band = (r.freqs > 40) & (r.freqs < 16000)
    assert np.allclose(r.db[band], 20 * np.log10(0.5), atol=0.3)


def test_filter_is_measured():
    s = log_sweep(FS, 3.0)
    b, a = peaking_biquad(1000, 6.0, 2.0)
    rec = np.concatenate([lfilter(b, a, s), np.zeros(FS // 2)])
    r = recording_to_response(rec, s, FS, fraction=24)
    expected = peaking_db(r.freqs, 1000, 6.0, 2.0)
    band = (r.freqs > 50) & (r.freqs < 15000)
    assert np.max(np.abs(r.db[band] - expected[band])) < 0.5


def test_smoothing_keeps_level_of_flat_spectrum():
    freqs, db = spectrum_db(np.r_[1.0, np.zeros(1023)], FS)
    r = smooth(freqs, db, 6, log_grid(30, 15000))
    assert np.allclose(r.db, 0.0, atol=1e-6)
