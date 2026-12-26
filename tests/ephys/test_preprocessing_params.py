"""`ephys/params.py`: what a person may write in a preprocessing parameter set (design spec
`2026-08-26-phase-2b2-reader-and-chain-design.md` section 8.3)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from wl_xsavefile.ephys.params import PreprocessingApParams, PreprocessingLfParams, checked

AP, LF = "preprocessing_ap", "preprocessing_lf"


def test_the_defaults_are_the_designs():
    common = {"n_stretches": 10, "stretch_s": 1.0, "dead": -0.5, "noisy": 1.0, "outside": -0.75, "labels": {}}
    assert PreprocessingApParams().model_dump() == {
        "highpass_hz": 300.0, "reference_mode": "global_cmr", "psd_hf_threshold": 0.02, **common}
    assert PreprocessingLfParams().model_dump() == {"reference_mode": "none", "psd_hf_threshold": 1.4, **common}


@pytest.mark.parametrize(("paramset_type", "params", "names"), [
    (AP, {"refrence_mode": "none"}, "refrence_mode"), (LF, {"refrence_mode": "none"}, "refrence_mode"),
    (AP, {"reference_mode": "median"}, "reference_mode"), (LF, {"reference_mode": None}, "reference_mode"),
    (LF, {"highpass_hz": 300.0}, "highpass_hz"),
    # SpikeInterface refuses a high-pass below 100 Hz, and it would say so only when the session is processed.
    (AP, {"highpass_hz": 99.0}, "highpass_hz"), (AP, {"highpass_hz": float("inf")}, "highpass_hz"),
    (AP, {"n_stretches": 0}, "n_stretches"), (AP, {"n_stretches": 2.5}, "n_stretches"),
    (AP, {"stretch_s": 0.0}, "stretch_s"), (AP, {"dead": float("nan")}, "dead"),
    (AP, {"labels": {12: "bad"}}, "labels"), (AP, {"labels": {-1: "dead"}}, "labels"),
    (AP, {"labels": {"AP12": "dead"}}, "labels")])
def test_what_could_not_be_meant_is_refused_by_name(paramset_type, params, names):
    with pytest.raises(ValidationError, match=names):
        checked(paramset_type, params)


@pytest.mark.parametrize("mode", ["global_cmr", "demux_cmr", "destripe", "local_cmr", "none"])
def test_every_mode_of_the_design_is_accepted(mode):
    assert checked(AP, {"reference_mode": mode})["reference_mode"] == mode


def test_what_is_returned_says_everything_and_checks_to_itself():
    """The row states each value the chain will use, defaults too: a default that changes later is another set."""
    said = checked(AP, {"highpass_hz": 300, "labels": {"12": "dead", 3: "good"}})
    assert said == {**PreprocessingApParams().model_dump(), "labels": {12: "dead", 3: "good"}}
    assert checked(AP, said) == said


def test_another_type_is_left_as_it_is():
    params = {"nblocks": 4}
    assert checked("clustering", params) is params
