"""Find the 31 GEQ gains that bring a measured response closest to the target."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import lsq_linear
from soundcraft_api.core.converters import GEQ_FREQUENCIES

from .geq_model import BANDS, GeqModel
from .signals import Response, median_db_octaves
from .target import Target

MIN_SNR_DB = 10.0


@dataclass(frozen=True)
class Limits:
    max_boost_db: float = 3.0
    max_cut_db: float = -15.0
    # weight of the penalty on differences between neighbouring bands
    smoothness: float = 0.03
    # weight of the penalty on gains away from 0 dB
    ridge: float = 0.02
    # a dip deeper than this below its 1-octave median is not boosted
    dip_tolerance_db: float = 3.0
    step_db: float = 0.5


@dataclass(frozen=True)
class Solution:
    gains_db: list[float]
    offset_db: float
    predicted: Response
    rms_error_db: float


def deviation_rms(response: Response, target: Target, offset_db: float | None = None) -> tuple[float, float]:
    """RMS deviation from the target in the passband, after the best level offset. Returns (rms, offset)."""
    w = (target.weight(response.freqs) >= 1).astype(float)
    diff = response.db - target.curve(response.freqs)
    off = float(np.sum(w * diff) / np.sum(w)) if offset_db is None else offset_db
    return float(np.sqrt(np.sum(w * (diff - off) ** 2) / np.sum(w))), off


def fill_dips(response: Response, tolerance_db: float) -> np.ndarray:
    """Fill dips deeper than ``tolerance_db`` below the 1-octave median, so that they are not boosted."""
    wide = median_db_octaves(response.freqs, response.db, 1.0)
    return np.where(response.db < wide - tolerance_db, wide, response.db)


def optimize(
    measured: Response,
    target: Target,
    model: GeqModel,
    limits: Limits | None = None,
    current_gains_db: list[float] | None = None,
    noise: Response | None = None,
) -> Solution:
    """Solve for gains with bounded least squares.

    ``measured`` is the response with ``current_gains_db`` applied (flat if omitted). The result is the total
    gain per band, not a change.

    The absolute level is unknown, so the target is placed at the median level of the passband. The level is
    fixed before solving: if it were a free variable, boosting every band would fit as well as cutting the peaks.
    """
    lim = limits or Limits()
    f = measured.freqs
    current = np.zeros(BANDS) if current_gains_db is None else np.asarray(current_gains_db, dtype=float)
    shapes = model.on(f)

    # what the speaker does with a flat GEQ, with narrow dips filled in
    bare = Response(f, measured.db - shapes @ current)
    bare_db = fill_dips(bare, lim.dip_tolerance_db)
    weight = target.weight(f)
    if noise is not None:
        weight = weight * (measured.db - noise.interp(f) >= MIN_SNR_DB)
    passband = weight >= 1
    offset = float(np.median((bare_db - target.curve(f))[passband])) if passband.any() else 0.0
    desired = target.curve(f) + offset - bare_db

    lo_hz, hi_hz = target.band_range
    active = [i for i, hz in enumerate(GEQ_FREQUENCIES) if lo_hz <= hz <= hi_hz]
    sw = np.sqrt(weight)
    a = shapes[:, active] * sw[:, None]
    b = desired * sw
    # penalty rows, scaled to the number of frequency points: (g_i - g_{i+1}) ~ 0 and g_i ~ 0
    k = len(active)
    per_band = np.sum(weight) / max(k, 1)
    if k > 1:
        scale = np.sqrt(lim.smoothness * per_band)
        d = np.zeros((k - 1, k))
        for r in range(k - 1):
            d[r, r], d[r, r + 1] = scale, -scale
        a = np.vstack([a, d])
        b = np.concatenate([b, np.zeros(k - 1)])
    a = np.vstack([a, np.eye(k) * np.sqrt(lim.ridge * per_band)])
    b = np.concatenate([b, np.zeros(k)])
    sol = lsq_linear(a, b, bounds=(np.full(k, lim.max_cut_db), np.full(k, lim.max_boost_db)))

    gains = np.zeros(BANDS)
    gains[active] = np.round(sol.x / lim.step_db) * lim.step_db
    gains = np.clip(gains, lim.max_cut_db, lim.max_boost_db)
    predicted = Response(f, bare.db + shapes @ gains)
    rms, offset = deviation_rms(predicted, target)
    return Solution([float(g) for g in gains], offset, predicted, rms)
