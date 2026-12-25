"""A rerun session's published file, layout 6 (design spec
`2026-12-13-eye-maps-per-rerun-design.md`, "What happens" 7 and 8)."""

from __future__ import annotations

import json

import h5py
import numpy as np
import pytest

from tests.identities import new_animal
from tests.schema.eye_maps_session import AFTER, BEFORE, CENTER, TRIAL_DURATION_S

CUT_S = 18 * TRIAL_DURATION_S


@pytest.fixture(scope="module")
def built(dj_conn, prefix, tmp_path_factory):
    from tests.schema.frozen_cases import eye_maps_file
    from wl_xsavefile import daemon
    from wl_xsavefile.nwb.build import build

    daemon.activate_all(prefix=prefix)
    session = new_animal().session()
    _key, activation, _dir = eye_maps_file(daemon, prefix, tmp_path_factory, f"{session.subject}-canonical", session)
    return build(activation, tmp_path_factory.mktemp("eye-maps-nwb"))


def test_the_file_is_layout_6s(built):
    from wl_xsavefile.nwb.read_layouts.declared import findings, load

    assert built.status == "written", (built.reason, built.findings)
    assert findings(built.path, load(6)) == []


def test_the_gaze_is_under_each_stretchs_own_map(built):
    with h5py.File(built.path, "r") as handle:
        series = handle["/processing/behavior/EyeTracking/gaze_left"]
        times, gaze = series["timestamps"][()], series["data"][()]
    for start_s, truth in ((4 * TRIAL_DURATION_S, BEFORE), (CUT_S, AFTER)):
        held = (times > start_s + 1.3) & (times < start_s + 1.7)
        assert held.any()
        assert np.abs(np.median(gaze[held], axis=0) - truth.of(CENTER)).max() < 0.3


def test_both_maps_of_each_eye_and_the_rigs_own_record_are_in_it(built):
    with h5py.File(built.path, "r") as handle:
        table = handle["/processing/behavior/eye_calibration"]
        rows = list(zip([eye.decode() for eye in table["eye"][()]], table["map_number"][()].tolist()))
        starts = table["start_time"][()]
        log = handle["/processing/rig_record/eye_map_log"]
        assert log["version"][()].tolist() == [1, 2] and log["by_kind"][()].tolist() == [b"box"] * 2
        assert json.loads(log["details"][1])["left"]["x"][0] == AFTER.x
    assert rows == [("left", 1), ("left", 2), ("right", 1), ("right", 2)]
    assert np.isnan(starts[[0, 2]]).all() and starts[[1, 3]] == pytest.approx([CUT_S] * 2, abs=0.01)


def test_the_reader_gives_each_trials_version_and_rerun_mark(built):
    from wl_xsavefile.nwb.read import read_session

    session = read_session(built.path)
    assert session.layout == 6
    assert session.trials["mapping_version"].tolist() == [1] * 18 + [2] * 3
    assert session.trials["interlude"].tolist() == [""] * 9 + ["eye_calibration"] * 9 + [""] * 3
    # The dots are no trial of the task's: in no condition's count.
    assert session.conditions["n_trials"].sum() == 12


def test_the_description_says_so_and_no_one_is_named(built):
    (note,) = [note for note in built.description["notes"] if "2 eye maps" in note]
    assert "map 2 (left fitted, right fitted" in note
    assert not [note for note in built.description["notes"] if "presentation" in note]
    assert b"Typed Name" not in built.path.read_bytes()
    assert "Typed Name" not in json.dumps(built.description, default=str)


def test_a_rig_sessions_file_has_none_of_a_kiosks_columns(built):
    """Layout 6 holds layout 2's kiosk additions; a rig's session with two
    eye maps has none of the kiosk's trial columns, and names no kiosk
    session or lab day ('' in its identity row, None as read)."""
    from wl_xsavefile.nwb.read import read_identity, read_session

    session = read_session(built.path)
    assert not {"trial_in_animal", "identity_source", "lab_day"} & set(session.trials)
    identity = read_identity(built.path)
    assert (identity.kiosk_session, identity.lab_day) == (None, None)
    with h5py.File(built.path, "r") as handle:
        row = handle["/processing/wl_xsavefile/file_identity"]
        named = [row[column][0] for column in ("kiosk_session", "lab_day")]
    assert [value.decode() if isinstance(value, bytes) else value for value in named] == ["", ""]
