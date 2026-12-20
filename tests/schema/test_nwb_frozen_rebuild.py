"""Guard test 4 (design spec `2026-12-08-nwb-reader-design.md` section 6):
each frozen file, of any layout, rebuilt today from its own inputs, still
means what it meant, but for the layout number it is stamped with. The record's tables and the file's identity must read the
same (the final review's finding 3: wl-xeval keeps demos and superseded files
out of history by the identity), the tables' floats to a microsecond
(`expected.differences`: a rig-clock time moves by a fraction of one under
another BLAS) and everything else exactly; the eye's tables,
which a detector change may move, must still match the declaration. A
failure is a writer change that needs a new layout."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

SETS = Path(__file__).resolve().parents[2] / "docs" / "fixtures" / "nwb"
#: Each frozen case's folder; a case is frozen under one layout only.
FOLDERS = {path.name: path for path in sorted(SETS.glob("v*/*")) if path.is_dir()}
CASES = list(FOLDERS)
RECORD_TABLES = {"runs", "blocks", "trials", "conditions", "task_events", "controls", "parameter_changes", "stimuli",
                 "stimulus_objects"}


@pytest.fixture(scope="module")
def daemon_module(dj_conn, prefix):
    from wl_xpreproc import daemon

    daemon.activate_all(prefix=prefix)
    return daemon


@pytest.fixture(scope="module")
def rebuilt(daemon_module, prefix, tmp_path_factory):
    from tests.schema.frozen_cases import CASES as SPECS
    from tests.schema.frozen_cases import build_cases

    for case in CASES:
        frozen = json.loads((FOLDERS[case] / "inputs.json").read_text())
        assert frozen["spec"] == SPECS[case], f"{case}: frozen_cases.CASES no longer builds it as it was frozen"
    return build_cases(daemon_module, prefix, tmp_path_factory, CASES,
                       lambda case: FOLDERS[case] / "inputs" / "xcon")


def test_there_are_frozen_files():
    assert CASES


@pytest.mark.parametrize("case", CASES)
def test_the_writer_still_means_what_it_meant(rebuilt, case):
    from wl_xpreproc.nwb.layout import LAYOUT
    from wl_xpreproc.nwb.read import read_session
    from wl_xpreproc.nwb.read_layouts.declared import findings, load
    from wl_xpreproc.nwb.read_layouts.expected import compare, differences, summary

    result, _activation = rebuilt[case]
    assert result.status == "written", (result.reason, result.findings)
    expected = json.loads((FOLDERS[case] / "expected.json").read_text())
    (frozen,) = FOLDERS[case].glob("*.nwb")
    now = read_session(result.path)
    assert now.layout == LAYOUT
    expected["identity"]["layout"] = LAYOUT
    moved = compare(expected, summary(now), {"identity"}) + differences(read_session(frozen), now, RECORD_TABLES)

    assert not moved, [f"the writer changed what layout {LAYOUT} means for {line}: a new layout is needed (spec §6)"
                       for line in moved]
    assert findings(result.path, load(LAYOUT)) == []


#: The record's eye tables, as `read_layouts.expected` names them: each detector's events, the both-eyes sources,
#: the mask, and the detectors' agreement.
EYE_TABLES = {"detections", "sources", "validity", "agreement"}
#: Where a file publishes the eye's own data: the gaze and pupil series and their timestamps, the calibration, the
#: glitch repairs and the mask, and every detector's events.
EYE_GROUPS = ("processing/behavior/EyeTracking", "processing/behavior/PupilTracking",
              "processing/behavior/eye_calibration", "processing/behavior/eye_glitch_repairs_left",
              "processing/behavior/eye_glitch_repairs_right", "processing/behavior/eye_validity_left",
              "processing/behavior/eye_validity_right", "processing/eye_events")
#: A float32 gaze or pupil sample keeps about 7 digits; a rig-clock time moves a fraction of a microsecond under
#: another BLAS (`read_layouts.expected.FLOAT_TOLERANCE`).
EYE_RTOL, EYE_ATOL = 1e-6, 1e-6


def _eye_datasets(path: Path) -> dict:
    """Every dataset under `EYE_GROUPS`, by its path in the file; an object reference is left out, since what
    it points to is compared where it lies."""
    import h5py

    out = {}
    with h5py.File(path, "r") as handle:
        def keep(name, item):
            if isinstance(item, h5py.Dataset) and h5py.check_dtype(ref=item.dtype) is None:
                out[f"{group}/{name}"] = item[()]

        for group in EYE_GROUPS:
            if group in handle:
                handle[group].visititems(keep)
    return out


@pytest.mark.parametrize("case", CASES)
def test_the_published_eye_data_is_what_was_frozen(rebuilt, case):
    """Guard test 4 for the eye: each frozen file's eye data, rebuilt today, is what it was. `expected.json`'s
    eye digests are the frozen file's own, read back exactly, and the rebuild holds the same rows as the frozen
    file with its floats to a tolerance (Linux rounds them otherwise in their last digits), so a change that
    moves what a one-piece session publishes fails here. A detector change that moves its rows needs a new
    layout, as any meaning does."""
    import numpy as np

    from wl_xpreproc.nwb.read import read_session
    from wl_xpreproc.nwb.read_layouts.expected import differences, summary

    result, _activation = rebuilt[case]
    assert result.status == "written", (result.reason, result.findings)
    expected = json.loads((FOLDERS[case] / "expected.json").read_text())
    (frozen,) = FOLDERS[case].glob("*.nwb")
    was = read_session(frozen)

    held = summary(was)
    eye = sorted(name for name in expected["digests"] if name.split("/", 1)[0] in EYE_TABLES)
    assert {name: (held["rows"][name], held["digests"][name]) for name in eye} == {
        name: (expected["rows"][name], expected["digests"][name]) for name in eye}
    assert differences(was, read_session(result.path), EYE_TABLES) == []

    old, new = _eye_datasets(frozen), _eye_datasets(result.path)
    assert sorted(old) == sorted(new)
    for name, value in old.items():
        now = new[name]
        if isinstance(value, np.ndarray) and value.dtype.kind == "f":
            assert value.shape == now.shape, name
            assert np.allclose(value, now, rtol=EYE_RTOL, atol=EYE_ATOL, equal_nan=True), name
        else:
            assert np.array_equal(value, now) if isinstance(value, np.ndarray) else value == now, name
    if case == "eye":
        assert "processing/behavior/EyeTracking/gaze_left/data" in old
        assert any(name.startswith("detections/") for name in eye)
