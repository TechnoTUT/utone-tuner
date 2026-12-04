"""Target curves: flat within the speaker's working range."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

TargetKind = Literal["full_range", "subwoofer"]


@dataclass(frozen=True)
class Target:
    """Where the response should be flat, and how it rolls off outside that range.

    - ``full_range``: rolls off below ``lf_cutoff_hz`` and is flat up to ``hf_limit_hz``.
    - ``subwoofer``: flat from ``lf_cutoff_hz`` to ``hf_cutoff_hz`` and rolls off above it.
    """

    kind: TargetKind = "full_range"
    lf_cutoff_hz: float = 80.0
    lf_slope_db_oct: float = 24.0
    hf_cutoff_hz: float = 100.0
    hf_slope_db_oct: float = 24.0
    hf_limit_hz: float = 16000.0

    @classmethod
    def for_kind(cls, kind: TargetKind, **overrides: float) -> Target:
        base = {"lf_cutoff_hz": 30.0} if kind == "subwoofer" else {}
        return cls(kind=kind, **{**base, **overrides})

    @property
    def band_range(self) -> tuple[float, float]:
        """Frequencies whose GEQ bands the tuner may move."""
        lo = self.lf_cutoff_hz * 2 ** (-1 / 6)
        hi = self.hf_cutoff_hz * 2 ** (1 / 6) if self.kind == "subwoofer" else self.hf_limit_hz
        return lo, hi

    def curve(self, freqs: np.ndarray) -> np.ndarray:
        f = np.asarray(freqs, dtype=float)
        db = np.zeros_like(f)
        below = f < self.lf_cutoff_hz
        db[below] = -self.lf_slope_db_oct * np.log2(self.lf_cutoff_hz / f[below])
        if self.kind == "subwoofer":
            above = f > self.hf_cutoff_hz
            db[above] = -self.hf_slope_db_oct * np.log2(f[above] / self.hf_cutoff_hz)
        return db

    def weight(self, freqs: np.ndarray) -> np.ndarray:
        """1 in the passband, 0.3 within one octave of the roll-off, 0 elsewhere."""
        f = np.asarray(freqs, dtype=float)
        lo = self.lf_cutoff_hz
        hi = self.hf_cutoff_hz if self.kind == "subwoofer" else self.hf_limit_hz
        w = np.where((f >= lo) & (f <= hi), 1.0, 0.0)
        w = np.where((f >= lo / 2) & (f < lo), 0.3, w)
        if self.kind == "subwoofer":
            w = np.where((f > hi) & (f <= hi * 2), 0.3, w)
        return w
