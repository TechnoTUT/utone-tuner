"""One tuning run: prepare the mixer, measure, correct, check, and clean up."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
from soundcraft_api.client import Client

from .audio import AudioIO
from .config import OutputConfig, Profile
from .geq_model import BANDS, REFERENCE_GAIN_DB, GeqModel
from .measure import Measurer
from .mixer import MixerSetup
from .optimize import deviation_rms, optimize
from .signals import Response, log_grid

log = logging.getLogger(__name__)

# called before measuring at mic position ``index`` (0-based) of ``total``
PositionPrompt = Callable[[int, int], None]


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
    ) -> None:
        self.api = api
        self.audio = audio
        self.profile = profile
        self.prompt = prompt

    def _measure(self, measurer: Measurer, level: float, positions: int, monitor: Callable[[], None]) -> Response:
        responses = []
        for i in range(positions):
            if self.prompt is not None and positions > 1:
                self.prompt(i, positions)
            responses.append(measurer.measure(level, monitor).response)
        return average(responses)

    def tune(self, output_name: str, positions: int = 1) -> TuneResult:
        p = self.profile
        output = p.output(output_name)
        target = output.target_curve()
        model = GeqModel.load_or_default(p.geq_model, log_grid())
        setup = MixerSetup(self.api, output, p.signal.inputs)
        measurer = Measurer(self.audio, p.measure, p.audio.mic_input)
        monitor = setup.clip_monitor(p.measure.clip_margin_db)
        result: TuneResult | None = None
        try:
            log.info("%s: ミキサーを準備しています", output.name)
            setup.prepare()
            assert setup.snapshot is not None
            noise_rec, noise = measurer.noise()
            level, snr = measurer.find_level(noise_rec, monitor)
            log.info("テストレベル %.0f dBFS (S/N %.0f dB)", level, snr)
            measured = self._measure(measurer, level, positions, monitor)
            rms, _ = deviation_rms(measured, target)
            result = TuneResult(output, level, snr, noise, measured, rms, setup.snapshot.geq_gains, model.source)
            log.info("補正前: 目標からのずれ %.1f dB RMS", rms)

            current = [0.0] * BANDS
            for i in range(p.optimize.max_iterations):
                sol = optimize(measured, target, model, p.optimize.limits(), current, noise)
                if sol.gains_db == current and i > 0:
                    break
                setup.apply(sol.gains_db)
                current = sol.gains_db
                measured = self._measure(measurer, level, positions, monitor)
                rms, _ = deviation_rms(measured, target)
                result.iterations.append(Iteration(sol.gains_db, sol.predicted, measured, rms))
                log.info("補正 %d 回目: 目標からのずれ %.1f dB RMS", i + 1, rms)
                if rms <= p.optimize.good_enough_db:
                    break

            best = result.best
            if best is None or best.rms_db >= result.before_rms_db:
                log.warning("補正しても良くならなかったので、元の GEQ に戻します")
            else:
                if best.gains_db != current:
                    setup.apply(best.gains_db)
                result.kept = True
            return result
        finally:
            errors = setup.restore(keep_geq=result is not None and result.kept)
            if result is not None:
                result.restore_errors = errors

    def calibrate_geq(self, output_name: str) -> GeqModel:
        """Measure each GEQ band's shape through a loopback cable from the output to the loopback input."""
        p = self.profile
        output = p.output(output_name)
        setup = MixerSetup(self.api, output, p.signal.inputs)
        measurer = Measurer(self.audio, p.measure, p.audio.loopback_input)
        monitor = setup.clip_monitor(p.measure.clip_margin_db)
        try:
            setup.prepare()
            noise_rec, _ = measurer.noise()
            level, _ = measurer.find_level(noise_rec, monitor)
            reference = measurer.measure(level, monitor).response
            shapes = np.zeros((len(reference.freqs), BANDS))
            for band in range(BANDS):
                self.api.set_geq_band(output.geq, band + 1, REFERENCE_GAIN_DB)
                self.api.wait_fades(timeout=60)
                boosted = measurer.measure(level, monitor).response
                shapes[:, band] = (boosted.db - reference.db) / REFERENCE_GAIN_DB
                self.api.set_geq_band(output.geq, band + 1, 0.0)
                log.info("GEQ バンド %d/%d を測定しました", band + 1, BANDS)
            return GeqModel(reference.freqs, shapes, f"measured via {output.geq}")
        finally:
            setup.restore(keep_geq=False)
