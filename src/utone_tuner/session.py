"""One tuning run: prepare the mixer, measure, correct, check, and clean up."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from soundcraft_api.client import Client

from .audio import AudioIO
from .config import OutputConfig, Profile
from .geq_model import BANDS, GeqModel
from .measure import Measurer
from .mixer import MixerSetup
from .optimize import deviation_rms, optimize
from .signals import Response, log_grid

log = logging.getLogger(__name__)

# called before measuring at mic position ``index`` (0-based) of ``total``
PositionPrompt = Callable[[int, int], None]
# called with an event name and its data as the run goes on (see ``Tuner.tune``)
Notify = Callable[[str, dict[str, Any]], None]


class Cancelled(RuntimeError):
    def __init__(self) -> None:
        super().__init__("中止しました")


@dataclass
class Iteration:
    gains_db: list[float]
    predicted: Response
    measured: Response
    rms_db: float


@dataclass
class TuneResult:
    output: OutputConfig
    level_dbfs: float
    snr_db: float
    noise: Response
    before: Response
    before_rms_db: float
    old_geq_db: list[float]
    model_source: str
    iterations: list[Iteration] = field(default_factory=list)
    kept: bool = False
    restore_errors: list[str] = field(default_factory=list)

    @property
    def best(self) -> Iteration | None:
        return min(self.iterations, key=lambda it: it.rms_db) if self.iterations else None


def average(responses: list[Response]) -> Response:
    power = np.mean([10 ** (r.db / 10) for r in responses], axis=0)
    return Response(responses[0].freqs, 10 * np.log10(power))


class Tuner:
    def __init__(
        self,
        api: Client,
        audio: AudioIO,
        profile: Profile,
        prompt: PositionPrompt | None = None,
        notify: Notify | None = None,
        cancel: threading.Event | None = None,
    ) -> None:
        self.api = api
        self.audio = audio
        self.profile = profile
        self.prompt = prompt
        self.notify = notify
        self.cancel = cancel

    def _emit(self, event: str, **data: Any) -> None:
        if self.notify is not None:
            try:
                self.notify(event, data)
            except Exception:  # noqa: BLE001 - a broken listener must not break the run
                log.exception("通知に失敗しました (%s)", event)

    def _check(self) -> None:
        if self.cancel is not None and self.cancel.is_set():
            raise Cancelled()

    def _measure(self, measurer: Measurer, level: float, positions: int, monitor: Callable[[], None]) -> Response:
        responses = []
        for i in range(positions):
            self._emit("step", step="measure", position=i, positions=positions)
            if self.prompt is not None and positions > 1:
                self.prompt(i, positions)
                self._check()
            responses.append(measurer.measure(level, monitor).response)
        return average(responses)

    def tune(self, output_name: str, positions: int = 1) -> TuneResult:
        """Tune one output.

        Events passed to ``notify``: ``step`` (``step``: prepare, noise, level, measure, optimize, apply, restore),
        ``noise`` (``response``), ``level`` (``level_dbfs``, ``snr_db``), ``before`` (``response``, ``rms_db``),
        ``apply`` (``iteration``, ``gains_db``, ``predicted``), ``iteration`` (``iteration``, ``measured``,
        ``rms_db``). Setting ``cancel`` stops the run at the next check (between steps,
        and every 0.1 s while playing) and restores the mixer, raising ``Cancelled``.
        """
        p = self.profile
        output = p.output(output_name)
        target = output.target_curve()
        model = GeqModel.default(log_grid())
        setup = MixerSetup(self.api, output, p.signal.inputs)
        measurer = Measurer(self.audio, p.measure, p.audio.mic_input)
        clip_check = setup.clip_monitor(p.measure.clip_margin_db)

        def monitor() -> None:
            self._check()
            clip_check()

        result: TuneResult | None = None
        try:
            log.info("%s: ミキサーを準備しています", output.name)
            self._emit("step", step="prepare")
            setup.prepare()
            assert setup.snapshot is not None
            self._check()
            self._emit("step", step="noise")
            noise_rec, noise = measurer.noise()
            self._emit("noise", response=noise)
            self._check()
            self._emit("step", step="level")
            level, snr = measurer.find_level(noise_rec, monitor)
            log.info("テストレベル %.0f dBFS (S/N %.0f dB)", level, snr)
            self._emit("level", level_dbfs=level, snr_db=snr)
            measured = self._measure(measurer, level, positions, monitor)
            rms, _ = deviation_rms(measured, target)
            result = TuneResult(output, level, snr, noise, measured, rms, setup.snapshot.geq_gains, model.source)
            log.info("補正前: 目標からのずれ %.1f dB RMS", rms)
            self._emit("before", response=measured, rms_db=rms)

            current = [0.0] * BANDS
            for i in range(p.optimize.max_iterations):
                self._check()
                self._emit("step", step="optimize", iteration=i + 1)
                sol = optimize(measured, target, model, p.optimize.limits(), current, noise)
                if sol.gains_db == current and i > 0:
                    break
                self._emit("apply", iteration=i + 1, gains_db=sol.gains_db, predicted=sol.predicted)
                self._emit("step", step="apply", iteration=i + 1)
                setup.apply(sol.gains_db)
                current = sol.gains_db
                self._check()
                measured = self._measure(measurer, level, positions, monitor)
                rms, _ = deviation_rms(measured, target)
                result.iterations.append(Iteration(sol.gains_db, sol.predicted, measured, rms))
                log.info("補正 %d 回目: 目標からのずれ %.1f dB RMS", i + 1, rms)
                self._emit("iteration", iteration=i + 1, measured=measured, rms_db=rms)
                if rms <= p.optimize.good_enough_db:
                    break

            best = result.best
            if best is None or best.rms_db >= result.before_rms_db:
                log.warning("補正しても良くならなかったので、元の GEQ に戻します")
            else:
                if best.gains_db != current:
                    self._emit(
                        "apply",
                        iteration=result.iterations.index(best) + 1,
                        gains_db=best.gains_db,
                        predicted=best.predicted,
                    )
                    setup.apply(best.gains_db)
                result.kept = True
            return result
        finally:
            self._emit("step", step="restore")
            errors = setup.restore(keep_geq=result is not None and result.kept)
            if result is not None:
                result.restore_errors = errors
