from pathlib import Path

import pytest
from pydantic import ValidationError

from utone_tuner.config import OutputConfig, Profile

EXAMPLE = Path(__file__).parent.parent / "venue.example.toml"


def test_example_profile_loads():
    profile = Profile.load(EXAMPLE)
    assert [o.name for o in profile.outputs] == ["speaker1", "speaker2", "subwoofer"]
    assert profile.output("subwoofer").target_curve().kind == "subwoofer"


def test_output_names_are_ascii():
    with pytest.raises(ValidationError):
        OutputConfig(name="スピーカー", geq="master")
    with pytest.raises(ValidationError):
        OutputConfig(name="speaker 1", geq="master")


def test_geq_target_is_checked():
    with pytest.raises(ValidationError):
        OutputConfig(name="x", geq="aux9x")
