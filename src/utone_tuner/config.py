"""Venue profile (TOML)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .optimize import Limits
from .target import Target

GEQ_TARGET = re.compile(r"^(master|aux[1-9][0-9]*)$")


class AudioConfig(BaseModel):
    device: str = "Volt 2"
    samplerate: int = 48000
    mic_input: int = Field(1, ge=1, description="Volt 2 input with the measurement mic")
    loopback_input: int = Field(2, ge=1, description="Volt 2 input for the GEQ calibration cable")


class SignalConfig(BaseModel):
    """Mixer channels that carry the test signal from the audio interface."""

    inputs: list[tuple[str, int]] = [("input", 7), ("input", 8)]


class MeasureConfig(BaseModel):
    sweep_sec: float = Field(3.0, gt=0.5)
    start_level_dbfs: float = Field(-40.0, le=-20)
    max_level_dbfs: float = Field(-6.0, le=0)
    min_snr_db: float = 30.0
    # mic peak range the level search aims for
    mic_peak_min_dbfs: float = -30.0
    mic_peak_max_dbfs: float = -12.0
    # stop if a mixer bus meter gets this close to full scale
    clip_margin_db: float = 3.0
    smoothing_fraction: float = 6.0


class OptimizeConfig(BaseModel):
    max_boost_db: float = Field(3.0, ge=0, le=6)
    max_cut_db: float = Field(-15.0, ge=-15, le=0)
    smoothness: float = 0.03
    dip_tolerance_db: float = 3.0
    max_iterations: int = Field(3, ge=1)
    # stop iterating once the RMS deviation in the passband is below this
    good_enough_db: float = 1.0

    def limits(self) -> Limits:
        return Limits(
            max_boost_db=self.max_boost_db,
            max_cut_db=self.max_cut_db,
            smoothness=self.smoothness,
            dip_tolerance_db=self.dip_tolerance_db,
        )


class OutputConfig(BaseModel):
    name: str
    geq: str
    target: Literal["full_range", "subwoofer"] = "full_range"
    lf_cutoff_hz: float | None = None
    lf_slope_db_oct: float | None = None
    hf_cutoff_hz: float | None = None
    hf_slope_db_oct: float | None = None
    hf_limit_hz: float | None = None

    @field_validator("geq")
    @classmethod
    def _geq(cls, v: str) -> str:
        if not GEQ_TARGET.match(v):
            raise ValueError("geq は master か aux1〜aux4 で指定してください")
        return v

    def target_curve(self) -> Target:
        fields = ("lf_cutoff_hz", "lf_slope_db_oct", "hf_cutoff_hz", "hf_slope_db_oct", "hf_limit_hz")
        overrides = {k: getattr(self, k) for k in fields if getattr(self, k) is not None}
        return Target.for_kind(self.target, **overrides)


class Profile(BaseModel):
    audio: AudioConfig = AudioConfig()
    signal: SignalConfig = SignalConfig()
    measure: MeasureConfig = MeasureConfig()
    optimize: OptimizeConfig = OptimizeConfig()
    outputs: list[OutputConfig] = Field(min_length=1)
    geq_model: Path | None = Path("geq_model.json")

    @classmethod
    def load(cls, path: Path) -> Profile:
        profile = cls.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
        if profile.geq_model is not None and not profile.geq_model.is_absolute():
            profile = profile.model_copy(update={"geq_model": path.parent / profile.geq_model})
        return profile

    def output(self, name: str) -> OutputConfig:
        for o in self.outputs:
            if o.name == name:
                return o
        names = ", ".join(o.name for o in self.outputs)
        raise KeyError(f"出力 {name!r} はプロファイルにありません。あるのは: {names}")
