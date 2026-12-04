"""Test signals and the analysis that turns a recording into a frequency response."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

F_MIN = 20.0
F_MAX = 20000.0
POINTS_PER_OCTAVE = 48


@dataclass(frozen=True)
class Response:
    """A magnitude response on a log-spaced frequency grid."""

    freqs: np.ndarray
    db: np.ndarray

    def interp(self, freqs: np.ndarray) -> np.ndarray:
        return np.interp(np.log(freqs), np.log(self.freqs), self.db)


def log_grid(f_min: float = F_MIN, f_max: float = F_MAX, per_octave: int = POINTS_PER_OCTAVE) -> np.ndarray:
    n = int(round(np.log2(f_max / f_min) * per_octave)) + 1
    return np.geomspace(f_min, f_max, n)


def log_sweep(fs: int, duration: float, f1: float = F_MIN, f2: float = F_MAX, fade: float = 0.02) -> np.ndarray:
    """Exponential (logarithmic) sine sweep with short raised-cosine fades at both ends, peak 1.0."""
    n = int(round(duration * fs))
    t = np.arange(n) / fs
    k = np.log(f2 / f1)
    sweep = np.sin(2 * np.pi * f1 * duration / k * (np.exp(t * k / duration) - 1))
    nf = max(1, int(fade * fs))
    ramp = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, nf))
    sweep[:nf] *= ramp
    sweep[-nf:] *= ramp[::-1]
    return sweep


def impulse_response(
    recording: np.ndarray, sweep: np.ndarray, fs: int, f1: float = F_MIN, f2: float = F_MAX
) -> np.ndarray:
    """Deconvolve a recording of ``sweep`` into an impulse response (regularized spectral division).

    Outside ``f1``..``f2`` the sweep has no energy, so the division is regularized there. The regularization
    rises gradually over half an octave so that the band edges do not ring far into the impulse response.
    """
    n = 1 << int(np.ceil(np.log2(len(recording) + len(sweep))))
    rec_f = np.fft.rfft(recording, n)
    sw_f = np.fft.rfft(sweep, n)
    freqs = np.fft.rfftfreq(n, 1 / fs)
    power = np.abs(sw_f) ** 2
    in_band = (freqs >= f1) & (freqs <= f2)
    floor = power[in_band].mean() if in_band.any() else power.mean()
    with np.errstate(divide="ignore"):
        outside = np.maximum(np.log2(f1 / np.maximum(freqs, 1e-9)), np.log2(np.maximum(freqs, 1e-9) / f2))
    eps = 10 ** (-6 + 6 * np.clip(outside / 0.5, 0, 1)) * floor
    # The regularization acts as a zero-phase band-pass whose ringing before the peak would be cut by
    # window_ir. Give it minimum phase so that all of its ringing comes after the peak.
    band = power / (power + eps)
    system = rec_f * np.conj(sw_f) / (power + eps) / np.maximum(band, 1e-12)
    return np.fft.irfft(system * _minimum_phase(band, n), n)


def _minimum_phase(mag: np.ndarray, n: int) -> np.ndarray:
    """Minimum-phase spectrum with magnitude ``mag`` (rfft layout, FFT length ``n``), via the real cepstrum."""
    log_mag = np.log(np.maximum(mag, 1e-12))
    cep = np.fft.irfft(log_mag, n)
    fold = np.zeros(n)
    fold[0] = cep[0]
    fold[1 : n // 2] = 2 * cep[1 : n // 2]
    fold[n // 2] = cep[n // 2]
    return np.exp(np.fft.rfft(fold, n))


def window_ir(ir: np.ndarray, fs: int, pre_ms: float = 5.0, length_ms: float = 500.0) -> np.ndarray:
    """Cut the impulse response around its peak with half-Hann fades."""
    peak = int(np.argmax(np.abs(ir)))
    pre = int(pre_ms * fs / 1000)
    length = int(length_ms * fs / 1000)
    start = max(0, peak - pre)
    seg = ir[start : start + pre + length].copy()
    n_in = peak - start
    if n_in > 0:
        seg[:n_in] *= np.sin(np.linspace(0, np.pi / 2, n_in)) ** 2
    n_out = len(seg) // 4
    if n_out > 0:
        seg[-n_out:] *= np.cos(np.linspace(0, np.pi / 2, n_out)) ** 2
    return seg


def spectrum_db(ir: np.ndarray, fs: int, n_fft: int | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Linear-frequency magnitude spectrum in dB."""
    n = n_fft or max(1 << 16, 1 << int(np.ceil(np.log2(len(ir)))))
    mag = np.abs(np.fft.rfft(ir, n))
    return np.fft.rfftfreq(n, 1 / fs), 20 * np.log10(np.maximum(mag, 1e-12))


def smooth(freqs: np.ndarray, db: np.ndarray, fraction: float = 6, grid: np.ndarray | None = None) -> Response:
    """Fractional-octave smoothing (power average) onto a log grid."""
    grid = log_grid() if grid is None else grid
    power = 10 ** (db / 10)
    csum = np.concatenate([[0.0], np.cumsum(power)])
    half = 2 ** (1 / (2 * fraction))
    lo = np.searchsorted(freqs, grid / half, side="left")
    hi = np.searchsorted(freqs, grid * half, side="right")
    hi = np.maximum(hi, lo + 1)
    hi = np.minimum(hi, len(freqs))
    lo = np.minimum(lo, hi - 1)
    mean = (csum[hi] - csum[lo]) / (hi - lo)
    return Response(grid, 10 * np.log10(np.maximum(mean, 1e-24)))


def median_db_octaves(freqs: np.ndarray, db: np.ndarray, octaves: float) -> np.ndarray:
    """Moving median of dB values over ``octaves``. Narrow peaks and dips do not move it."""
    logf = np.log2(freqs)
    out = np.empty_like(db)
    for i, f in enumerate(logf):
        out[i] = np.median(db[np.abs(logf - f) <= octaves / 2])
    return out


def recording_to_response(recording: np.ndarray, sweep: np.ndarray, fs: int, fraction: float = 6) -> Response:
    ir = window_ir(impulse_response(recording, sweep, fs), fs)
    freqs, db = spectrum_db(ir, fs)
    return smooth(freqs, db, fraction)


def peak_dbfs(x: np.ndarray) -> float:
    return float(20 * np.log10(max(float(np.max(np.abs(x))), 1e-12)))


def rms_dbfs(x: np.ndarray) -> float:
    return float(20 * np.log10(max(float(np.sqrt(np.mean(np.square(x)))), 1e-12)))
