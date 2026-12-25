"""The mask and the detectors over a session with more than one eye map
(design spec `2026-12-13-eye-maps-per-rerun-design.md`, "What happens" 5)."""

from __future__ import annotations

import numpy as np
import pytest

from tests.schema.eye_maps_session import (
    AFTER, BEFORE, CENTER, GRID, LINE, TRIAL_DURATION_S, True_, land, map_row, rerun, shown)

CUT_S = 18 * TRIAL_DURATION_S


@pytest.fixture(scope="module")
def sessions(dj_conn, prefix, tmp_path_factory):
    from wl_xsavefile import daemon

    daemon.activate_all(prefix=prefix)
    far = True_(40.0, 40.0)
    lost = [*shown(GRID), *shown(LINE, truth=far, dot=True), *shown([CENTER] * 2, truth=far, version=2)]
    landed = {"rerun": land(tmp_path_factory, *rerun()),
              "lost after": land(tmp_path_factory, lost, [map_row(1, 0, BEFORE), map_row(2, 1, BEFORE)])}
    daemon.run_once(prefix=prefix)
    return landed


def _rows(session, side="left"):
    """The recording's row times, and an eye's parts, as every stage cuts it."""
    from wl_xsavefile.eye.span import eye_span
    from wl_xsavefile.schema import detect, eye

    key, session_dir, _segment = session
    pieces = detect.eye_pieces(key, session_dir)
    spanned = detect.covered(pieces, eye_span(key, session_dir))
    return (np.concatenate([eye.row_session_times(one.segment, one.piece.offsets()) for one in pieces]),
            detect.mapped(pieces, spanned, eye.session_maps(key, side)))


def _gaze(session, side="left"):
    """An eye's gaze as the mask and every detector read it."""
    from wl_xsavefile.eye.detect.validity import DEFAULT_VALIDITY_PARAMS
    from wl_xsavefile.schema import detect

    key, session_dir, _segment = session
    pieces = detect.eye_pieces(key, session_dir)
    return detect.session_gaze(pieces, _rows(session, side)[1], side, 500.0, DEFAULT_VALIDITY_PARAMS)[0]


def _mask(key, eye="left"):
    from wl_xsavefile.schema import detect

    where = {**key, "eye": eye}
    return ((detect.EyeValidity & where).fetch1(),
            (detect.EyeValidity.Run & where).to_dicts(order_by="run_index"))


def test_the_gaze_either_side_is_under_its_own_map(sessions):
    times, pieces = _rows(sessions["rerun"])
    gaze = _gaze(sessions["rerun"])
    assert len(pieces) == 2 and times[pieces[1].rows.start] == pytest.approx(CUT_S, abs=0.02)
    for start_s, truth in ((4 * TRIAL_DURATION_S, BEFORE), (CUT_S, AFTER)):  # both hold the gaze at the center
        held = (times > start_s + 1.3) & (times < start_s + 1.7)
        assert np.abs(np.median(gaze[held], axis=0) - truth.of(CENTER)).max() < 0.3


def test_the_first_row_under_a_new_map_is_withheld_and_no_run_spans_it(sessions):
    from wl_xsavefile.schema import detect

    key, _dir, _segment = sessions["rerun"]
    _times, pieces = _rows(sessions["rerun"])
    cut = pieces[1].rows.start
    master, mask = _mask(key)
    assert master["status"] == "computed" and master["reason"] == ""
    assert [row["label"] for row in mask if row["run_start"] <= cut < row["run_stop"]] == ["invalid"]
    runs = (detect.EyeDetection.Run & key).to_dicts()
    assert runs
    crossing = [row for row in runs if row["run_start"] < cut < row["run_stop"] and row["label"] != "invalid"]
    assert crossing == []


def test_no_event_is_measured_across_the_jump_between_two_maps(sessions):
    """The maps differ by 5.8 degrees, so an event reaching over the change
    would be that large whatever the eye did. The recording's own noise makes
    events anywhere, so one near the change is no fault: each starts and ends
    at gaze of its own side, as the detectors were handed it, short losses
    filled, and its peak is a speed measured on that side alone."""
    from wl_xsavefile.eye.detect.labels import Label, Run, labels_from_runs
    from wl_xsavefile.eye.detect.validity import fill_lost, frame_numbers, rows_across_gaps
    from wl_xsavefile.eye.detect.velocity import local_velocity
    from wl_xsavefile.eye.ohdpi import read_ohdpi
    from wl_xsavefile.schema import detect

    key, session_dir, segment = sessions["rerun"]
    path = session_dir / "ohdpi" / segment["segment_id"]
    gaps = read_ohdpi(path).frame_gaps
    checked = 0
    for eye in ("left", "right"):
        _times, pieces = _rows(sessions["rerun"], eye)
        gaze = _gaze(sessions["rerun"], eye)
        mask = labels_from_runs([Run(row["run_start"], row["run_stop"], Label(row["label"]))
                                 for row in _mask(key, eye)[1]], len(gaze))
        gaze = fill_lost(gaze, mask, frame_numbers(len(gaze), gaps), rows_across_gaps(len(gaze), gaps))
        cut = pieces[1].rows.start
        own_speeds = [np.hypot(*local_velocity(gaze[piece.inside], 500.0).T) for piece in pieces]
        before, after = [{tuple(row) for row in gaze[piece.inside].tolist()} for piece in pieces]
        for row in (detect.EyeDetection.Run & {**key, "trace": eye} & "start_x_deg IS NOT NULL").to_dicts():
            own = before if row["run_start"] < cut else after
            assert (row["start_x_deg"], row["start_y_deg"]) in own, row
            assert (row["end_x_deg"], row["end_y_deg"]) in own, row
            if row["peak_velocity_deg_s"] is not None:
                speeds = own_speeds[row["run_start"] >= cut]
                assert np.abs(speeds - row["peak_velocity_deg_s"]).min() < 1e-9, row
            checked += abs(row["run_start"] - cut) < 60
    assert checked
    # Nor is the jump masked as too fast: only the first row is withheld, with
    # what the mask withholds at any recording's two ends.
    _master, mask = _mask(key)
    (withheld,) = [row for row in mask if row["run_start"] <= cut < row["run_stop"]]
    assert withheld["run_stop"] - withheld["run_start"] < 10


def test_a_stretch_with_no_map_is_withheld_and_the_rest_detected(sessions):
    from wl_xsavefile.schema import detect

    key, _dir, _segment = sessions["lost after"]
    _times, pieces = _rows(sessions["lost after"])
    lost = pieces[1].rows
    assert pieces[1].map_ is None
    master, mask = _mask(key)
    assert master["status"] == "computed"
    assert f"rows {lost.start} to {lost.stop}" in master["reason"]
    assert {row["label"] for row in mask if row["run_stop"] > lost.start} == {"invalid"}
    assert any(row["label"] == "fixation" for row in mask)
    per_eye = detect.EyeDetection & key & "trace != 'conjunction'"
    assert {row["status"] for row in per_eye.to_dicts()} == {"computed"}
    events = [row for row in (detect.EyeDetection.Run & key).to_dicts() if row["label"] != "invalid"]
    assert events and max(row["run_stop"] for row in events) <= lost.start


def test_every_stored_trace_still_tiles_the_recording(sessions):
    from wl_xsavefile.schema import detect

    for key, _dir, _segment in sessions.values():
        for master in (detect.EyeDetection & key & {"status": "computed"}).to_dicts():
            where = {field: master[field] for field in detect.EyeDetection.primary_key}
            runs = (detect.EyeDetection.Run & where).to_dicts(order_by="run_index")
            assert runs[0]["run_start"] == 0 and runs[-1]["run_stop"] == master["n_samples"]
            assert all(a["run_stop"] == b["run_start"] for a, b in zip(runs, runs[1:]))


def test_every_velocity_is_taken_over_one_maps_rows(sessions, tmp_path_factory, prefix, monkeypatch):
    """What the mask and every detector read is computed over one piece at a
    time: never over the whole recording, across the change of map. The
    stored events cannot show it on a quiet session, where none happens to
    peak beside the change."""
    from wl_xsavefile import daemon
    from wl_xsavefile.eye.detect import velocity as module

    lengths = []
    for name in ("velocity", "local_velocity"):
        real = getattr(module, name)
        monkeypatch.setattr(module, name, lambda values, fs_hz, _real=real: (lengths.append(len(values)),
                                                                            _real(values, fs_hz))[1])
    session = land(tmp_path_factory, *rerun())
    daemon.run_once(prefix=prefix)
    _times, pieces = _rows(session)
    assert len(pieces) == 2 and lengths
    assert max(lengths) == max(piece.inside.stop - piece.inside.start for piece in pieces)


def test_an_eye_with_no_map_after_the_change_leaves_the_other_eyes_events(dj_conn, tmp_path_factory, prefix, monkeypatch):
    """One eye mapless in one stretch: it is withheld there, the other eye and
    the other stretch keep theirs, and the conjunction there is the other
    eye's. Both eyes hold the same targets, so neither fit can fail alone:
    the detection stage is handed the right eye's second map as missing."""
    import dataclasses

    from wl_xsavefile import daemon
    from wl_xsavefile.schema import detect, eye

    daemon.activate_all(prefix=prefix)
    session = land(tmp_path_factory, *rerun())
    key = session[0]
    real = eye.session_maps

    def right_lost_after(session_key, eye_value, signal="fine"):
        maps = real(session_key, eye_value, signal)
        if eye_value == "right" and session_key == key:
            maps = [maps[0], *(dataclasses.replace(entry, map_=None) for entry in maps[1:])]
        return maps

    monkeypatch.setattr(eye, "session_maps", right_lost_after)
    daemon.run_once(prefix=prefix)
    _times, pieces = _rows(session)
    cut = pieces[1].rows.start

    def events(trace):
        return [row for row in (detect.EyeDetection.Run & key & {"trace": trace}).to_dicts()
                if row["label"] not in ("invalid", "lost")]

    assert any(row["run_start"] > cut for row in events("left"))
    assert any(row["run_stop"] <= cut for row in events("right"))
    assert not any(row["run_stop"] > cut for row in events("right"))
    # Where one eye is withheld the conjunction is the other eye's (design
    # spec `2026-09-28-both-eyes-fallback-design.md`).
    def after(trace):
        return {(*[value for column, value in row.items() if "paramset" in column], row["run_start"], row["run_stop"],
                 row["label"]) for row in events(trace) if row["run_start"] > cut}

    assert after("conjunction") and after("conjunction") <= after("left")
    right, mask = _mask(key, "right")
    assert right["status"] == "computed" and f"rows {cut} to " in right["reason"]
    assert {row["label"] for row in mask if row["run_stop"] > cut} == {"invalid"}
    assert _mask(key, "left")[0]["reason"] == ""
    per_eye = (detect.EyeDetection & key & "trace != 'conjunction'").to_dicts()
    assert {row["status"] for row in per_eye} == {"computed"}
