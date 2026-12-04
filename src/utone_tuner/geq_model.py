"""How each graphic EQ band changes the response.

The tuner treats the GEQ as linear in dB: a band set to ``g`` dB changes the response by ``g * shape(f)``.
The default shapes are peaking filters at the nominal 1/3-octave frequencies with Q 4.3.
``utone-tuner calibrate-geq`` replaces them with shapes measured through a loopback cable.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from soundcraft_api.core.converters import GEQ_FREQUENCIES

DEFAULT_Q = 4.3
REFERENCE_GAIN_DB = 6.0
BANDS = len(GEQ_FREQUENCIES)


def peaking_db(freqs: np.ndarray, f0: float, gain_db: float, q: float, fs: float = 48000.0) -> np.ndarray:
    """Magnitude (dB) of an RBJ peaking biquad."""
    a = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * f0 / fs
    alpha = np.sin(w0) / (2 * q)
    b = np.array([1 + alpha * a, -2 * np.cos(w0), 1 - alpha * a])
    den = np.array([1 + alpha / a, -2 * np.cos(w0), 1 - alpha / a])
    z = np.exp(-1j * 2 * np.pi * np.asarray(freqs) / fs)
    h = (b[0] + b[1] * z + b[2] * z**2) / (den[0] + den[1] * z + den[2] * z**2)
    return 20 * np.log10(np.abs(h))


@dataclass(frozen=True)
class GeqModel:
    """``shapes[:, i]`` is the change in dB per dB of gain on band ``i``, sampled at ``freqs``."""

    freqs: np.ndarray
    shapes: np.ndarray
    source: str = "default"

    @classmethod
    def default(cls, freqs: np.ndarray, q: float = DEFAULT_Q) -> GeqModel:
        shapes = np.stack(
            [peaking_db(freqs, f0, REFERENCE_GAIN_DB, q) / REFERENCE_GAIN_DB for f0 in GEQ_FREQUENCIES], 1
        )
        return cls(np.asarray(freqs), shapes, f"peaking Q={q}")

    def on(self, freqs: np.ndarray) -> np.ndarray:
        """Shapes resampled onto ``freqs`` (log-frequency interpolation)."""
        x, xp = np.log(freqs), np.log(self.freqs)
        return np.stack([np.interp(x, xp, self.shapes[:, i]) for i in range(BANDS)], 1)

    def apply(self, freqs: np.ndarray, gains_db: np.ndarray) -> np.ndarray:
        return self.on(freqs) @ np.asarray(gains_db, dtype=float)

    def save(self, path: Path) -> None:
        data = {
            "source": self.source,
            "band_hz": list(GEQ_FREQUENCIES),
            "freqs": self.freqs.round(3).tolist(),
            "shapes": self.shapes.round(5).T.tolist(),
        }
        path.write_text(json.dumps(data))

    @classmethod
    def load(cls, path: Path) -> GeqModel:
        data = json.loads(path.read_text())
        return cls(np.array(data["freqs"]), np.array(data["shapes"]).T, data.get("source", str(path)))

    @classmethod
    def load_or_default(cls, path: Path | None, freqs: np.ndarray) -> GeqModel:
        if path is not None and path.exists():
            return cls.load(path)
        return cls.default(freqs)
