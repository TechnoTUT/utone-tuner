"""Audio playback and recording.

Everything else talks to ``AudioIO``, so the backend can be replaced (and faked in tests).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

import numpy as np


class AudioIO(Protocol):
    samplerate: int

    def playrec(self, signal: np.ndarray, inputs: Sequence[int]) -> np.ndarray:
        """Play ``signal`` (mono, played on every output) and record ``inputs`` (1-based).

        Returns an array of shape ``(len(signal), len(inputs))``.
        """
        ...


class AudioDeviceError(RuntimeError):
    pass


def _sounddevice():  # noqa: ANN202 - the sounddevice module
    try:
        import sounddevice
    except OSError as exc:  # PortAudio is bundled on Windows and macOS, but not on Linux
        raise AudioDeviceError(
            f"PortAudio を読み込めません ({exc})。Linux では portaudio を入れてください"
            " (例: dnf install portaudio / apt install libportaudio2)"
        ) from exc
    return sounddevice


class SoundDeviceIO:
    """PortAudio through the sounddevice library. The device is found by a name substring such as "Volt 2"."""

    def __init__(self, device: str, samplerate: int = 48000, outputs: int = 2) -> None:
        sd = _sounddevice()
        self._sd = sd
        self.samplerate = samplerate
        self.outputs = outputs
        self.device = self.find(device)
        info = sd.query_devices(self.device)
        self.name = info["name"]
        self.max_inputs = int(info["max_input_channels"])

    def find(self, name: str) -> int:
        matches = [
            d
            for d in self._sd.query_devices()
            if name.lower() in d["name"].lower() and d["max_input_channels"] > 0 and d["max_output_channels"] > 0
        ]
        if not matches:
            names = ", ".join(d["name"] for d in self._sd.query_devices())
            raise AudioDeviceError(f"オーディオデバイス {name!r} が見つかりません。見つかったデバイス: {names}")
        return int(matches[0]["index"])

    def playrec(self, signal: np.ndarray, inputs: Sequence[int]) -> np.ndarray:
        out = np.repeat(np.asarray(signal, dtype=np.float32)[:, None], self.outputs, axis=1)
        rec = self._sd.playrec(
            out,
            samplerate=self.samplerate,
            device=self.device,
            input_mapping=list(inputs),
            dtype="float32",
            blocking=True,
        )
        return np.asarray(rec, dtype=float)

    def stop(self) -> None:
        self._sd.stop()


def list_devices() -> list[str]:
    sd = _sounddevice()

    return [
        f"{d['index']}: {d['name']} ({d['max_input_channels']} in, {d['max_output_channels']} out)"
        for d in sd.query_devices()
    ]
