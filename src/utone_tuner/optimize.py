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
    smoothness: float = 0.3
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
    """Weighted RMS deviation from the target after the best level offset. Returns (rms, offset)."""
    w = target.weight(response.freqs)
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
    gain per band, not a change. A free level offset absorbs the unknown absolute level.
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
    desired = target.curve(f) - bare_db

    lo_hz, hi_hz = target.band_range
    active = [i for i, hz in enumerate(GEQ_FREQUENCIES) if lo_hz <= hz <= hi_hz]
    sw = np.sqrt(weight)
    a = np.column_stack([shapes[:, active], np.ones_like(f)]) * sw[:, None]
    b = desired * sw
    # smoothness rows: (g_i - g_{i+1}) ~ 0, scaled to the number of frequency points
    k = len(active)
    if k > 1:
        scale = np.sqrt(lim.smoothness * np.sum(weight) / k)
        d = np.zeros((k - 1, k + 1))
        for r in range(k - 1):
            d[r, r], d[r, r + 1] = scale, -scale
        a = np.vstack([a, d])
        b = np.concatenate([b, np.zeros(k - 1)])
    lb = np.r_[np.full(k, lim.max_cut_db), -np.inf]
    ub = np.r_[np.full(k, lim.max_boost_db), np.inf]
    sol = lsq_linear(a, b, bounds=(lb, ub))

    gains = np.zeros(BANDS)
    gains[active] = np.round(sol.x[:k] / lim.step_db) * lim.step_db
    gains = np.clip(gains, lim.max_cut_db, lim.max_boost_db)
    predicted = Response(f, bare.db + shapes @ gains)
    rms, offset = deviation_rms(predicted, target)
    return Solution([float(g) for g in gains], offset, predicted, rms)
