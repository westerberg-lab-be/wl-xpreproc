"""A session with more than one eye map, through the daemon (design spec
`2026-12-13-eye-maps-per-rerun-design.md`)."""

from __future__ import annotations

import numpy as np
import pytest

from tests.identities import new_animal
from tests.schema.eye_maps_session import (
    AFTER, BEFORE, CENTER, GRID, LINE, TRIAL_DURATION_S, True_, land, map_row, rerun, shift_row, shown)

PROBE = np.array([[-30.0, -20.0], [0.0, 0.0], [30.0, 20.0], [30.0, -20.0]])


@pytest.fixture(scope="module")
def daemon_module(dj_conn, prefix):
    from wl_xsavefile import daemon

    daemon.activate_all(prefix=prefix)
    return daemon


def _calibrate(daemon_module):
    """The daemon's stages up to the maps, for every landed session: the rest
    of a pass, every detector included, says nothing here."""
    from wl_xsavefile.schema import eye

    daemon_module._populate_event_stage()
    eye.EyeCalibration.populate()


def _maps(key, eye="left"):
    from wl_xsavefile.schema.eye import session_maps

    return session_maps(key, eye)


def _error(session_map, truth) -> float:
    """The map's worst error against the true one over the calibrated field.
    The recording's own noise moves each fixation's mean a little."""
    from wl_xsavefile.eye.calibration import apply_map

    return float(np.abs(apply_map(session_map.map_, PROBE) - np.array([truth.of(raw) for raw in PROBE])).max())


@pytest.fixture(scope="module")
def rerun_session(daemon_module, tmp_path_factory):
    key, session_dir, segment = land(tmp_path_factory, *rerun())
    _calibrate(daemon_module)
    return key, session_dir, segment


@pytest.mark.parametrize("eye", ["left", "right"])
def test_a_rerun_put_in_use_has_its_own_map_from_its_dots(rerun_session, eye):
    key, _dir, _segment = rerun_session
    first, second = _maps(key, eye)
    assert (first.number, first.start_s, second.number) == (1, None, 2)
    assert second.start_s == pytest.approx(18 * TRIAL_DURATION_S, abs=0.01)
    assert first.row["calibration_source"] == second.row["calibration_source"] == "fitted"
    if eye == "left":  # the targets are the left eye's own truth
        assert _error(first, BEFORE) < 0.3 and _error(second, AFTER) < 0.3
    assert (first.row["n_points"], second.row["n_points"]) == (9, 9)
    assert (second.row["n_from_calibration_block"], second.row["n_from_task_fixation"]) == (9, 0)
    assert (second.row["first_trial_id"], second.row["rig_version"]) == (19, 2)


def test_one_map_for_that_session_would_be_wrong_by_degrees(rerun_session):
    """What this repository did until this: every point pooled."""
    from wl_xsavefile.eye.calibration import CalibrationModel, apply_map, fit_map

    raw = np.array([*GRID, *GRID, *[CENTER] * 3])
    target = np.array([*(BEFORE.of(p) for p in GRID), *(AFTER.of(p) for p in GRID), *[AFTER.of(CENTER)] * 3])
    pooled = fit_map(raw, target, CalibrationModel.AFFINE)
    for truth in (BEFORE, AFTER):
        assert np.abs(apply_map(pooled, PROBE) - np.array([truth.of(p) for p in PROBE])).max() > 1.0


def test_each_points_residual_is_under_its_own_map(rerun_session):
    from wl_xsavefile.schema import eye

    key, _dir, _segment = rerun_session
    (row,) = (eye.EyeCalibration.BlockResidual & {**key, "eye": "left"}).to_dicts()
    assert row["n_points"] == 21 and row["residual_deg_rms"] < 0.3


def test_the_part_has_the_masters_columns():
    from wl_xsavefile.schema import eye

    own = {"start_s", "first_trial_id", "rig_version"}
    assert set(eye.EyeCalibration.LaterMap.heading.secondary_attributes) - own == set(
        eye.EyeCalibration.heading.secondary_attributes)


@pytest.fixture(scope="module")
def others(daemon_module, tmp_path_factory):
    """Every other session of this module, computed in one pass."""
    near = True_(1.0, 0.5)  # within the borrowing limit of BEFORE at the center
    far = True_(40.0, 40.0)
    plain = shown(GRID)
    sessions = {
        # Tasks ran on last session's map, then the dots were shown.
        "central first": ([*shown([CENTER] * 4), *shown(GRID, truth=near, dot=True),
                           *shown([CENTER] * 3, truth=near, version=2)],
                          [map_row(1, 0, far), map_row(2, 1, near)]),
        # The second stretch's dots are on one line, and no candidate fits them.
        "nothing after": ([*plain, *shown(LINE, truth=far, dot=True),
                           *shown([CENTER] * 2, truth=far, version=2)],
                          [map_row(1, 0, BEFORE), map_row(2, 1, BEFORE)]),
        # The second stretch can fit nothing, and the rig's own map fits it.
        "rig's after": ([*plain, *shown([CENTER], truth=AFTER, dot=True),
                         *shown([CENTER] * 2, truth=AFTER, version=3)],
                        [map_row(1, 0, BEFORE), map_row(2, 1, True_(2.0, -3.0)), shift_row(3, 2, (3.0, 0.0))]),
        "kept": ([*plain, *shown(GRID, truth=BEFORE, dot=True), *shown([CENTER] * 2)], [map_row(1, 0, BEFORE)]),
        "no record": (plain, None),
        "one map": (plain, [map_row(1, 0, BEFORE)]),
        "unfollowable": ([*plain, *shown([CENTER] * 2, version=7)], [map_row(1, 0, BEFORE)]),
    }
    keys = {name: land(tmp_path_factory, trials, rows)[0] for name, (trials, rows) in sessions.items()}
    _calibrate(daemon_module)
    return keys


def test_a_first_stretch_with_only_the_center_borrows_the_next_ones_map(others):
    key = others["central first"]
    first, second = _maps(key)
    assert second.row["calibration_source"] == "fitted"
    assert first.row["calibration_source"] == "carried_forward"
    assert first.row["carried_from_session_datetime"] == key["session_datetime"]
    assert "eye map 2 of this session" in first.row["reason"]
    assert first.map_.x == pytest.approx(second.map_.x)


def test_a_stretch_nothing_fits_is_refused_alone(others):
    first, second = _maps(others["nothing after"])
    assert first.row["calibration_source"] == "fitted"
    assert second.map_ is None and second.row["calibration_source"] == "refused" and second.row["reason"]


def test_a_stretch_with_no_fit_takes_the_rigs_map_as_its_first_trial_ran_on_it(others):
    _first, second = _maps(others["rig's after"])
    assert second.row["calibration_source"] == "online"
    assert _error(second, AFTER) < 1e-9  # (2, -3), shifted by (3, 0)


def test_a_rerun_whose_old_map_was_kept_changes_nothing(others):
    (only,) = _maps(others["kept"])
    assert only.row["n_points"] == 20 and _error(only, BEFORE) < 0.3


def test_a_session_with_one_map_stores_what_it_did_without_the_record(others):
    from wl_xsavefile.schema import eye

    def rows(name):
        return [{field: value for field, value in row.items() if field not in ("subject", "session_datetime")}
                for row in (eye.EyeCalibration & others[name]).to_dicts(order_by="eye")]

    assert rows("no record") == rows("one map")
    assert not (eye.EyeCalibration.LaterMap & [others["no record"], others["one map"]])


def test_a_record_that_cannot_be_followed_leaves_one_map_and_says_why(others):
    (only,) = _maps(others["unfollowable"])
    assert only.map_ is not None and "version 7" in only.row["reason"]


def test_another_session_borrows_the_map_nearest_it_in_time(daemon_module, tmp_path_factory):
    """A session after a rerun borrows the rerun's map, not the first."""
    animal = new_animal()
    day = animal.session()
    land(tmp_path_factory, *rerun(), session=day)
    _calibrate(daemon_module)
    later, _dir, _segment = land(tmp_path_factory, shown([CENTER] * 4, truth=AFTER), None,
                                 session=animal.session(on=day.date))
    _calibrate(daemon_module)
    (only,) = _maps(later)
    assert only.row["calibration_source"] == "carried_forward" and _error(only, AFTER) < 0.3
