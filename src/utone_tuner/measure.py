"""Play the sweep, record it, and turn recordings into responses."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from .audio import AudioIO
from .config import MeasureConfig
from .signals import Response, log_sweep, peak_dbfs, recording_to_response, rms_dbfs

LEAD_SEC = 0.2
TAIL_SEC = 1.0


class LevelError(RuntimeError):
    pass


@dataclass(frozen=True)
class Measurement:
    level_dbfs: float
    recording: np.ndarray
    response: Response
    peak_dbfs: float


class Measurer:
    def __init__(self, audio: AudioIO, cfg: MeasureConfig, input_channel: int) -> None:
        self.audio = audio
        self.cfg = cfg
        self.input = input_channel
        self.fs = audio.samplerate
        self.sweep = log_sweep(self.fs, cfg.sweep_sec)

    def _signal(self, level_dbfs: float | None) -> np.ndarray:
        body = np.zeros_like(self.sweep) if level_dbfs is None else self.sweep * 10 ** (level_dbfs / 20)
        return np.concatenate([np.zeros(int(LEAD_SEC * self.fs)), body, np.zeros(int(TAIL_SEC * self.fs))])

    def play(self, level_dbfs: float | None, monitor: Callable[[], None] | None = None) -> np.ndarray:
        """Play the sweep at ``level_dbfs`` (``None`` plays silence) and return the mic recording.

        ``monitor`` is called repeatedly during playback; if it raises, playback stops and the error propagates.
        """
        signal = self._signal(level_dbfs)
        if monitor is None:
            return self.audio.playrec(signal, [self.input])[:, 0]
        result: dict[str, np.ndarray | BaseException] = {}

        def worker() -> None:
            try:
                result["rec"] = self.audio.playrec(signal, [self.input])
            except BaseException as exc:  # noqa: BLE001 - re-raised in the caller's thread
                result["err"] = exc

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        try:
            while t.is_alive():
                monitor()
                time.sleep(0.1)
        except BaseException:
            stop = getattr(self.audio, "stop", None)
            if stop is not None:
                stop()
            t.join(5)
            raise
        t.join()
        if "err" in result:
            raise result["err"]  # type: ignore[misc]
        return result["rec"][:, 0]  # type: ignore[index]

    def response(self, recording: np.ndarray) -> Response:
        return recording_to_response(recording, self.sweep, self.fs, self.cfg.smoothing_fraction)

    def measure(self, level_dbfs: float, monitor: Callable[[], None] | None = None) -> Measurement:
        rec = self.play(level_dbfs, monitor)
        return Measurement(level_dbfs, rec, self.response(rec), peak_dbfs(rec))

    def noise(self) -> tuple[np.ndarray, Response]:
        rec = self.play(None)
        return rec, self.response(rec)

    def find_level(
        self, noise_recording: np.ndarray, monitor: Callable[[], None] | None = None, step_db: float = 6.0
    ) -> tuple[float, float]:
        """Raise the sweep level until the mic is in range and well above the noise. Returns (level, snr)."""
        c = self.cfg
        noise_rms = rms_dbfs(noise_recording)
        level = c.start_level_dbfs
        while True:
            rec = self.play(level, monitor)
            peak = peak_dbfs(rec)
            snr = rms_dbfs(rec) - noise_rms
            if peak > c.mic_peak_max_dbfs:
                if level <= c.start_level_dbfs:
                    raise LevelError(
                        f"最小レベル {level:.0f} dBFS でもマイク入力が大きすぎます ({peak:.1f} dBFS)。"
                        "Volt 2 の入力ゲインを下げてください"
                    )
                return level - step_db, snr - step_db
            if peak >= c.mic_peak_min_dbfs and snr >= c.min_snr_db:
                return level, snr
            if level + step_db > c.max_level_dbfs:
                raise LevelError(
                    f"最大レベル {c.max_level_dbfs:.0f} dBFS でもマイク入力が足りません"
                    f" (ピーク {peak:.1f} dBFS, S/N {snr:.1f} dB)。"
                    "配線、ミュート、Volt 2 の入力ゲインを確認してください"
                )
            level += step_db
