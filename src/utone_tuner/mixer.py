"""Prepare the mixer for a measurement, and put it back afterwards. Everything goes through soundcraft-api."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from soundcraft_api.client import Client

from .config import OutputConfig

log = logging.getLogger(__name__)

SOURCE_TYPES = ("input", "line", "player", "fx")
Channel = tuple[str, int]


class SetupError(RuntimeError):
    pass


class ClipError(RuntimeError):
    pass


def is_silent(db: Any) -> bool:
    return db == "-inf" or db is None or (isinstance(db, (int, float)) and db <= -100)


@dataclass
class Snapshot:
    geq_gains: list[float] = field(default_factory=list)
    muted: list[Channel] = field(default_factory=list)  # channels the tuner muted
    unmuted: list[Channel] = field(default_factory=list)  # signal inputs the tuner unmuted
    master_fader_db: float | None = None  # set when the tuner pulled the master down
    eq_bypass: dict[Channel, bool] = field(default_factory=dict)
    dyn_bypass: dict[tuple[Channel, str], bool] = field(default_factory=dict)


class MixerSetup:
    """Routes the test signal to one output only, with flat processing, and restores everything afterwards."""

    def __init__(self, api: Client, output: OutputConfig, signal_inputs: list[Channel]) -> None:
        self.api = api
        self.output = output
        self.target = output.geq
        self.signal_inputs = [(t, int(n)) for t, n in signal_inputs]
        self.aux = int(self.target[3:]) if self.target.startswith("aux") else None
        self.snapshot: Snapshot | None = None

    # --- reading -------------------------------------------------------------------

    def geq_gains(self) -> list[float]:
        return [float(b["gain_db"]) for b in self.api.get_geq(self.target)["bands"]]

    def bus_peak_db(self) -> float | None:
        """Latest meter level of the target bus and the signal inputs (the highest), or None without meters."""
        m = self.api.get_meters()
        if not m.get("available"):
            return None
        levels: list[float] = []
        if self.aux is None:
            levels += [m["master"]["l_db"], m["master"]["r_db"]]
        else:
            levels.append(m["aux"][self.aux - 1]["post_fader_db"])
        for t, n in self.signal_inputs:
            entry = m[t][n - 1]
            levels.append(entry.get("pre_db", entry.get("post_db", -80.0)))
        return max(levels)

    def clip_monitor(self, margin_db: float) -> Callable[[], None]:
        def check() -> None:
            peak = self.bus_peak_db()
            if peak is not None and peak > -margin_db:
                raise ClipError(f"ミキサーのメーターが {peak:.1f} dB に達したので中止しました (クリップの恐れ)")

        return check

    # --- prepare / restore -----------------------------------------------------------

    def prepare(self) -> None:
        api = self.api
        snap = Snapshot(geq_gains=self.geq_gains())
        self.snapshot = snap
        ov = api.overview()

        # silence every other source
        for t in SOURCE_TYPES:
            for ch in ov.get(t, []):
                ref = (t, int(ch["number"]))
                if ref not in self.signal_inputs and not ch["mute"]:
                    api.set_mute(ref, True)
                    snap.muted.append(ref)

        # silence every other output
        for ch in ov.get("aux", []):
            ref = ("aux", int(ch["number"]))
            if ref[1] != self.aux and not ch["mute"]:
                api.set_mute(ref, True)
                snap.muted.append(ref)
        if self.aux is not None and not is_silent(ov["master"]["fader_db"]):
            snap.master_fader_db = float(ov["master"]["fader_db"])
            api.set_fader("master", -100)

        # the test signal must reach the target
        self._check_signal_path(ov)
        for ref in self.signal_inputs:
            ch = ov[ref[0]][ref[1] - 1]
            if ch["mute"]:
                api.set_mute(ref, False)
                snap.unmuted.append(ref)

        # flat processing on the signal path
        for ref in self.signal_inputs:
            eq = api.get_eq(ref)
            snap.eq_bypass[ref] = bool(eq["bypass"])
            if not eq["bypass"]:
                api.set_eq_bypass(ref, True)
        dyn_channels = list(self.signal_inputs) + ([("aux", self.aux)] if self.aux is not None else [])
        for ref in dyn_channels:
            dyn = api.get_dynamics(ref)
            for section in ("compressor", "gate"):
                bypass = bool(dyn[section]["bypass"])
                snap.dyn_bypass[(ref, section)] = bypass
                if not bypass:
                    api.set_dynamics_bypass(ref, section, True)

        # flat GEQ: boosts drop at once, cuts come back slowly
        api.reset_geq(self.target, confirm=True)
        api.wait_fades(timeout=60)

    def _check_signal_path(self, ov: dict[str, Any]) -> None:
        problems = []
        if self.aux is None:
            if is_silent(ov["master"]["fader_db"]):
                problems.append("マスターフェーダーが -inf です")
            for t, n in self.signal_inputs:
                if is_silent(ov[t][n - 1]["fader_db"]):
                    problems.append(f"{t} {n} のフェーダーが -inf です")
        else:
            if is_silent(ov["aux"][self.aux - 1]["fader_db"]):
                problems.append(f"AUX {self.aux} のマスターフェーダーが -inf です")
            sends = {s["source"]: s for s in self.api.get_aux_mix(self.aux)["sends"]}
            for t, n in self.signal_inputs:
                s = sends.get(f"{t} {n}")
                if s is None or is_silent(s["send_db"]) or s["mute"]:
                    problems.append(f"{t} {n} から AUX {self.aux} への送りが出ていません")
                elif s.get("post") and is_silent(ov[t][n - 1]["fader_db"]):
                    problems.append(f"{t} {n} は POST 送りですがフェーダーが -inf です")
        if problems:
            raise SetupError("テスト信号が対象の出力に届きません: " + "、".join(problems))

    def apply(self, gains_db: list[float], timeout: float = 120) -> dict[str, Any]:
        result = self.api.set_geq(self.target, gains_db, confirm=True)
        self.api.wait_fades(timeout=timeout)
        return result

    def restore(self, keep_geq: bool) -> list[str]:
        """Undo ``prepare``. Keeps the new GEQ when ``keep_geq``. Returns errors instead of raising."""
        snap = self.snapshot
        if snap is None:
            return []
        api = self.api
        errors: list[str] = []

        def attempt(what: str, fn: Callable[[], Any]) -> None:
            try:
                fn()
            except Exception as exc:  # noqa: BLE001 - keep restoring the rest
                log.error("元に戻せませんでした (%s): %s", what, exc)
                errors.append(f"{what}: {exc}")

        if not keep_geq:
            attempt("GEQ", lambda: api.set_geq(self.target, snap.geq_gains, confirm=True))
        for (ref, section), bypass in snap.dyn_bypass.items():
            if not bypass:
                attempt(f"{ref} {section}", lambda r=ref, s=section: api.set_dynamics_bypass(r, s, False))
        for ref, bypass in snap.eq_bypass.items():
            if not bypass:
                attempt(f"{ref} EQ", lambda r=ref: api.set_eq_bypass(r, False))
        for ref in snap.unmuted:
            attempt(f"{ref} mute", lambda r=ref: api.set_mute(r, True))
        if snap.master_fader_db is not None:
            attempt("master fader", lambda: api.set_fader("master", snap.master_fader_db, confirm=True))
        for ref in snap.muted:
            attempt(f"{ref} unmute", lambda r=ref: api.set_mute(r, False))
        self.snapshot = None
        return errors
