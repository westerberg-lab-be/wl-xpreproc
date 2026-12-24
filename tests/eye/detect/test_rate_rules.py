"""Every rule that counts samples, checked at 1000 a second (design spec `2026-12-19-xeyes-reader-design.md`
section 8, amendment 15.3).

A rule whose meaning is a duration is stated in ms in wl-xeyes' own paramsets, and counted in samples at the
recording's rate (`durations.at_rate`). OpenIris keeps today's paramsets in samples: their dicts, and so their
hashes, do not change, so nothing OpenIris produced is recomputed. The rules that stay in samples, and why, are
in `durations.py`'s docstring. Imports nothing from `wl_xsavefile.schema` but the pure functions that build the
default dicts.
"""

from __future__ import annotations

import os
from dataclasses import asdict

import numpy as np
import pytest

from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM
from wl_xsavefile.eye.detect.durations import (
    DURATION_FIELDS,
    EVENT_F1_TOLERANCE_MS,
    XEYES_DURATIONS_MS,
    at_rate,
    event_f1_tolerance_samples,
    for_xeyes,
    paramset_eye_system,
    samples_from_ms,
)
from wl_xsavefile.eye.detect.validity import DEFAULT_VALIDITY_PARAMS, ValidityParams

#: The rig's OpenIris rate, at which every ms rule counts what today's rule in samples counts.
OPENIRIS_HZ = 498.55


@pytest.mark.parametrize(("ms", "fs", "n"), [(10, 500, 5), (10, 498.55, 5), (20, 498.55, 10), (12, 498.55, 6),
                                              (10, 1000, 10), (20, 1000, 20)])
def test_a_duration_counts_the_samples_it_did(ms, fs, n):
    assert samples_from_ms(ms, fs) == n


def test_the_table_of_durations():
    """The brief's table: each rule in samples, its name in ms, and wl-xeyes' value."""
    assert DURATION_FIELDS == {"dilate_samples": "dilate_ms", "min_epoch_samples": "min_epoch_ms",
                               "min_duration_samples": "min_duration_ms", "min_isi_samples": "min_isi_ms",
                               "gate_min_duration_samples": "gate_min_duration_ms"}
    assert XEYES_DURATIONS_MS == {"dilate_ms": 10, "min_epoch_ms": 20, "min_duration_ms": 12, "min_isi_ms": 20,
                                  "gate_min_duration_ms": 12}
    assert EVENT_F1_TOLERANCE_MS == 20.0


def _detector_defaults() -> dict[str, dict]:
    from wl_xsavefile.eye.detect.registry import DETECTORS
    from wl_xsavefile.schema.detect import default_detection_params

    return {name: default_detection_params(detector) for name, detector in DETECTORS.items()}


def test_wl_xeyes_states_each_duration_in_ms_and_names_its_system():
    """`for_xeyes`: the same dict, each duration counted in samples replaced by its ms field at wl-xeyes' value,
    and `eye_system` added. Nothing else changes."""
    validity = for_xeyes(asdict(DEFAULT_VALIDITY_PARAMS))
    assert validity["eye_system"] == XEYES_SYSTEM
    assert (validity["dilate_ms"], validity["min_epoch_ms"]) == (10, 20)
    assert not {"dilate_samples", "min_epoch_samples"} & set(validity)
    rest = {k: v for k, v in validity.items() if k not in ("eye_system", "dilate_ms", "min_epoch_ms")}
    assert rest == {k: v for k, v in asdict(DEFAULT_VALIDITY_PARAMS).items()
                    if k not in ("dilate_samples", "min_epoch_samples")}
    defaults = _detector_defaults()
    assert for_xeyes(defaults["engbert_kliegl"])["min_duration_ms"] == 12
    assert for_xeyes(defaults["otero_millan"])["min_isi_ms"] == 20
    assert for_xeyes(defaults["bmd"])["gate_min_duration_ms"] == 12
    for name, params in defaults.items():
        xeyes = for_xeyes(params)
        assert not set(DURATION_FIELDS) & set(xeyes), name
        assert paramset_eye_system(xeyes) == XEYES_SYSTEM, name


def test_the_ms_paramsets_count_todays_samples_at_openiris_rate_and_twice_them_at_1000():
    """At the rig's OpenIris rate every ms rule counts exactly today's samples, so wl-xeyes at 500 a second masks
    and detects as OpenIris does; at 1000 a second each counts twice as many."""
    for name, params in {"eye_validity": asdict(DEFAULT_VALIDITY_PARAMS), **_detector_defaults()}.items():
        xeyes = for_xeyes(params)
        assert at_rate(xeyes, OPENIRIS_HZ) == params, name
        assert at_rate(xeyes, 500.0) == params, name
        doubled = {k: 2 * v if k in DURATION_FIELDS else v for k, v in params.items()}
        assert at_rate(xeyes, 1000.0) == doubled, name


def test_a_dict_in_samples_passes_through_unchanged():
    params = asdict(DEFAULT_VALIDITY_PARAMS)
    assert at_rate(params, 1000.0) == params
    assert ValidityParams(**at_rate(params, 1000.0)) == DEFAULT_VALIDITY_PARAMS


def test_a_dict_naming_one_rule_twice_is_refused():
    """A rule in samples and in ms at once has two values, and no answer which one counts."""
    with pytest.raises(ValueError, match="dilate"):
        at_rate({**asdict(DEFAULT_VALIDITY_PARAMS), "dilate_ms": 10}, 500.0)


def test_a_paramset_without_a_system_is_openiris():
    """Every paramset registered before wl-xeyes is OpenIris's, and names no system."""
    assert paramset_eye_system(asdict(DEFAULT_VALIDITY_PARAMS)) == OPENIRIS_SYSTEM
    assert paramset_eye_system({"eye_system": XEYES_SYSTEM}) == XEYES_SYSTEM


def test_the_event_tolerance_is_todays_for_openiris_and_20_ms_for_wl_xeyes():
    from wl_xsavefile.eye.detect.consensus import DEFAULT_EVENT_F1_TOLERANCE_SAMPLES

    assert event_f1_tolerance_samples(OPENIRIS_SYSTEM, OPENIRIS_HZ) == DEFAULT_EVENT_F1_TOLERANCE_SAMPLES == 10
    assert event_f1_tolerance_samples(OPENIRIS_SYSTEM, 1000.0) == 10
    assert event_f1_tolerance_samples(XEYES_SYSTEM, 500.0) == 10
    assert event_f1_tolerance_samples(XEYES_SYSTEM, 1000.0) == 20
    with pytest.raises(ValueError, match="no eye system"):
        event_f1_tolerance_samples("neither", 500.0)


def test_the_ms_paramset_masks_the_reference_trace_as_today():
    """The OpenIris reference recording masked by wl-xeyes' validity defaults, counted at its own rate, is masked
    exactly as today's defaults mask it: label for label, and criterion for criterion."""
    sample = os.environ.get("WLXSF_OHDPI_REFERENCE")
    if not sample:
        pytest.skip("WLXSF_OHDPI_REFERENCE is not set -- see test_nystrom_holmqvist_validation.py")
    from wl_xsavefile.eye.calibration import CalibrationMap, CalibrationModel
    from wl_xsavefile.eye.detect.glitch import repair_glitches
    from wl_xsavefile.eye.detect.validity import validity_labels
    from wl_xsavefile.eye.detect.velocity import velocity
    from wl_xsavefile.eye.gaze import gaze_trace
    from wl_xsavefile.eye.ohdpi import read_ohdpi, read_tracker_loss
    from wl_xsavefile.eye.piece import OhdpiPiece

    rec = read_ohdpi(sample)
    # Uncalibrated: a fixed scale stands in for a map, as the other validation tests do.
    scale = CalibrationMap(model=CalibrationModel.AFFINE, x=(0.0, 0.05, 0.0), y=(0.0, 0.0, 0.05))
    gaze, repaired = repair_glitches(gaze_trace(OhdpiPiece(sample), "left", scale), rec.fs_hz,
                                     DEFAULT_VALIDITY_PARAMS.max_speed_deg_s, DEFAULT_VALIDITY_PARAMS.max_glitch_ms)
    loss = read_tracker_loss(sample, "Left")
    xeyes = ValidityParams(**at_rate(for_xeyes(asdict(DEFAULT_VALIDITY_PARAMS)), rec.fs_hz))
    masks = [validity_labels(gaze, velocity(gaze, rec.fs_hz), loss, rec.frame_gaps, params, fs_hz=rec.fs_hz,
                             repaired=repaired) for params in (DEFAULT_VALIDITY_PARAMS, xeyes)]
    assert xeyes == DEFAULT_VALIDITY_PARAMS
    assert np.array_equal(masks[0].labels, masks[1].labels)
    assert masks[0].fractions == masks[1].fractions
