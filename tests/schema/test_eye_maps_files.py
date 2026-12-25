"""Eye maps that change in a session of several files, or of wl-xeyes'
(design spec `2026-12-13-eye-maps-per-rerun-design.md`, amendment 3)."""

from __future__ import annotations

import h5py
import numpy as np
import pytest

from tests.identities import new_animal
from tests.schema.eye_maps_session import (
    AFTER, BEFORE, CENTER, GRID, LINE, TRIAL_DURATION_S, land, map_row, rerun, shown)

CUT_S = 18 * TRIAL_DURATION_S
XEYES = {"systems": ("syncbox", "xeyes")}


def _parts(session, side="left", signal="fine"):
    from wl_xsavefile.eye.span import eye_span
    from wl_xsavefile.schema import detect, eye

    key, session_dir, _segment = session
    pieces = detect.eye_pieces(key, session_dir)
    spanned = detect.covered(pieces, eye_span(key, session_dir))
    return pieces, detect.mapped(pieces, spanned, eye.session_maps(key, side, signal))


def _times(pieces):
    from wl_xsavefile.schema import eye

    return np.concatenate([eye.row_session_times(one.segment, one.piece.offsets()) for one in pieces])


@pytest.fixture(scope="module")
def daemon_module(dj_conn, prefix):
    from wl_xsavefile import daemon

    daemon.activate_all(prefix=prefix)
    return daemon


@pytest.fixture(scope="module")
def split(daemon_module, prefix, tmp_path_factory):
    """The rerun session in two files a second apart: the map changes inside
    the second, or in the gap between them."""
    landed = {"inside": land(tmp_path_factory, *rerun(), recipe_update={"eye_split_at_s": 30.0}),
              "gap": land(tmp_path_factory, *rerun(), recipe_update={"eye_split_at_s": CUT_S - 0.5})}
    daemon_module.run_once(prefix=prefix)
    return landed


@pytest.fixture(scope="module")
def xeyes(daemon_module, prefix, tmp_path_factory):
    """wl-xeyes sessions: one rerun on all nine dots, and one whose rerun's
    dots lie on a line, so no map can be fitted, though the rig has one."""
    line = [*shown(GRID), *shown([*LINE, CENTER], truth=AFTER, dot=True), *shown([CENTER] * 2, truth=AFTER, version=2)]
    landed = {"rerun": land(tmp_path_factory, *rerun(), recipe_update=XEYES),
              "line": land(tmp_path_factory, line, [map_row(1, 0, BEFORE), map_row(2, 1, AFTER, trial=12)],
                           recipe_update=XEYES),
              "line, openiris": land(tmp_path_factory, line,
                                     [map_row(1, 0, BEFORE), map_row(2, 1, AFTER, trial=12)])}
    daemon_module.run_once(prefix=prefix)
    return landed


def _gaze_is_each_maps_own(session, side):
    from wl_xsavefile.eye.detect.validity import DEFAULT_VALIDITY_PARAMS
    from wl_xsavefile.schema import detect

    pieces, parts = _parts(session, side)
    gaze, _repaired = detect.session_gaze(pieces, parts, side, 500.0, DEFAULT_VALIDITY_PARAMS)
    times = _times(pieces)
    for start_s, truth in ((4 * TRIAL_DURATION_S, BEFORE), (CUT_S, AFTER)):
        held = (times > start_s + 1.3) & (times < start_s + 1.7)
        assert held.any()
        assert np.abs(np.median(gaze[held], axis=0) - truth.of(CENTER)).max() < 0.3


def _events_stay_inside(session, bounds):
    """Every stored trace tiles the session's rows, and no event crosses the
    end of a part."""
    from wl_xsavefile.schema import detect

    key = session[0]
    masters = (detect.EyeDetection & key).to_dicts()
    assert masters and {row["status"] for row in masters} == {"computed"}
    events = 0
    for master in masters:
        where = {field: master[field] for field in detect.EyeDetection.primary_key}
        runs = (detect.EyeDetection.Run & where).to_dicts(order_by="run_index")
        assert runs[0]["run_start"] == 0 and runs[-1]["run_stop"] == master["n_samples"] == bounds[-1].stop
        assert all(a["run_stop"] == b["run_start"] for a, b in zip(runs, runs[1:]))
        for bound in bounds[1:]:
            assert not [row for row in runs if row["run_start"] < bound.start < row["run_stop"]]
        events += sum(row["label"] not in ("invalid", "lost") for row in runs)
    assert events


def _labels(key, eye="left"):
    from wl_xsavefile.schema import detect

    runs = (detect.EyeValidity.Run & {**key, "eye": eye}).to_dicts(order_by="run_index")
    return [(row["run_start"], row["run_stop"], row["label"]) for row in runs]


def test_a_map_that_changes_inside_the_second_of_two_files(split):
    session = split["inside"]
    for side in ("left", "right"):
        pieces, parts = _parts(session, side)
        assert len(pieces) == 2 and [part.piece for part in parts] == [0, 1, 1]
        assert parts[0].map_ == parts[1].map_ != parts[2].map_
        cut = parts[2].rows.start
        assert _times(pieces)[cut] == pytest.approx(CUT_S, abs=0.02)
        # The first row under the new map is withheld; a file's first is not.
        assert parts[2].inside.start == cut + 1
        assert parts[1].inside.start == parts[1].rows.start == pieces[1].rows.start
        assert [label for start, stop, label in _labels(session[0], side) if start <= cut < stop] == ["invalid"]
        _gaze_is_each_maps_own(session, side)
    _events_stay_inside(session, [part.rows for part in parts])


def test_a_map_that_changes_in_the_gap_between_two_files_cuts_neither(split):
    session = split["gap"]
    for side in ("left", "right"):
        pieces, parts = _parts(session, side)
        assert [part.rows for part in parts] == [one.rows for one in pieces] and len(parts) == 2
        assert parts[0].map_ != parts[1].map_
        assert [part.placed for part in parts] == [None, None]  # nothing withheld
        _gaze_is_each_maps_own(session, side)
    _events_stay_inside(session, [part.rows for part in parts])


def test_the_detectors_agreement_is_scored_over_a_changed_map(split):
    from wl_xsavefile.schema import consensus

    for key, _dir, _segment in split.values():
        assert consensus.DetectorAgreement & key


def test_fine_and_coarse_both_change_with_the_sessions_stretches(xeyes):
    """Coarse has its own later map, fitted from the same dots by the same
    steps, starting when fine's does."""
    from wl_xsavefile.schema import detect, eye

    key, _dir, _segment = xeyes["rerun"]
    for side in ("left", "right"):
        fine, coarse = (eye.session_maps(key, side, signal) for signal in ("fine", "coarse"))
        assert [entry.start_s for entry in fine] == [entry.start_s for entry in coarse]
        assert fine[0].start_s is None and fine[1].start_s == pytest.approx(CUT_S, abs=0.01)
        assert {entry.row["calibration_source"] for entry in (*fine, *coarse)} == {"fitted"}
        assert len({entry.map_.x for entry in (*fine, *coarse)}) == 4  # four fits, none another's
        _gaze_is_each_maps_own(xeyes["rerun"], side)
        _pieces, parts = _parts(xeyes["rerun"], side, "coarse")
        cut = parts[1].rows.start
        master = (detect.CoarseValidity & {**key, "eye": side}).fetch1()
        assert (master["status"], master["reason"]) == ("computed", "")
        runs = (detect.CoarseValidity.Run & {**key, "eye": side}).to_dicts(order_by="run_index")
        assert [row["label"] for row in runs if row["run_start"] <= cut < row["run_stop"]] == ["invalid"]


@pytest.mark.parametrize("signal", ["fine", "coarse"])
def test_a_later_stretch_of_wl_xeyes_borrows_no_rig_map(xeyes, signal):
    """The rig's map is of another raw signal than wl-xeyes', and never
    coarse's. The other stretch's misses the new dots by 5.8 degrees, so the
    stretch has none; OpenIris's fine takes the rig's."""
    from wl_xsavefile.schema import eye

    for side in ("left", "right"):
        first, second = eye.session_maps(xeyes["line"][0], side, signal)
        assert first.row["calibration_source"] == "fitted"
        assert second.map_ is None and second.row["calibration_source"] == "refused", second.row
        _first, borrowed = eye.session_maps(xeyes["line, openiris"][0], side)
        assert borrowed.row["calibration_source"] == "online", borrowed.row


def test_a_wl_xeyes_file_carries_both_signals_maps(daemon_module, prefix, tmp_path_factory):
    from tests.schema.frozen_cases import eye_maps_file
    from wl_xsavefile.nwb.build import build
    from wl_xsavefile.nwb.read_layouts.declared import findings, load

    session = new_animal().session()
    _key, activation, _dir = eye_maps_file(daemon_module, prefix, tmp_path_factory, f"{session.subject}-canonical",
                                           session, XEYES)
    built = build(activation, tmp_path_factory.mktemp("eye-maps-xeyes-nwb"))
    assert built.status == "written", (built.reason, built.findings)
    assert findings(built.path, load(6)) == []
    with h5py.File(built.path, "r") as handle:
        behavior = handle["/processing/behavior"]
        for name in ("eye_calibration", "calibration_coarse"):
            table = behavior[name]
            assert [eye.decode() for eye in table["eye"][()]] == ["left", "left", "right", "right"]
            assert table["map_number"][()].tolist() == [1, 2, 1, 2]
            assert table["start_time"][()][[1, 3]] == pytest.approx([CUT_S] * 2, abs=0.01)
        coarse = [path for path in _series(behavior) if "coarse" in path and "gaze" in path and "left" in path]
        assert len(coarse) == 1, coarse
        times, gaze = behavior[coarse[0]]["timestamps"][()], behavior[coarse[0]]["data"][()]
    for start_s, truth in ((4 * TRIAL_DURATION_S, BEFORE), (CUT_S, AFTER)):
        held = (times > start_s + 1.3) & (times < start_s + 1.7)
        assert np.abs(np.nanmedian(gaze[held], axis=0) - truth.of(CENTER)).max() < 0.3


def _series(group):
    found = []
    group.visititems(lambda name, item: found.append(name) if isinstance(item, h5py.Group) and "data" in item
                     and "timestamps" in item else None)
    return found


@pytest.mark.parametrize("blink, withheld", [((180, 198), range(200, 238)), ((203, 220), range(178, 200))],
                         ids=["before the change", "after it"])
def test_a_blinks_pad_reaches_across_a_change_of_map(blink, withheld):
    """At 500 Hz a pad is 25 rows before a blink and 40 after. The map changes
    at row 200; the eye's signal does not."""
    from types import SimpleNamespace

    from wl_xsavefile.eye.detect.validity import DEFAULT_VALIDITY_PARAMS
    from wl_xsavefile.eye.ohdpi import TrackerLoss
    from wl_xsavefile.schema import detect

    n, cut = 400, 200
    loss = TrackerLoss(**{name: np.zeros(n, dtype=bool) for name in ("blink", "feature_lost", "unreadable")})
    loss.blink[slice(*blink)] = True
    piece = SimpleNamespace(n_rows=n, frame_gaps=lambda: ())
    gaze, repaired = np.zeros((n, 2)), np.zeros(n, dtype=bool)
    labels = np.concatenate([detect._part_mask(
        SimpleNamespace(within=rows, placed=None), piece, loss, gaze[rows], repaired[rows], DEFAULT_VALIDITY_PARAMS,
        500.0, None).labels for rows in (slice(0, cut), slice(cut, n))])
    assert {labels[row] for row in withheld} == {"invalid"}
    assert labels[100] is None and labels[300] is None
