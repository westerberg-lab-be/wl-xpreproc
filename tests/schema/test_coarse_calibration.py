"""`coarse` (pupil - P1) gets its own calibration map and validity mask beside `fine`'s, for wl-xeyes sessions only
(design spec 2026-12-19-xeyes-reader-design.md section 8, the requester's decision of 2026-12-19).

Its map is fitted from the same dots, by the same model and fallback chain as `fine`'s, from the rows where both
of its marks, live and judged, are 0. It never takes wl-xcon's online map, and carries forward only a coarse map of
the same tracker. Its mask follows the judged coarse mark by `fine`'s table. Detection, the consensus and the main
sequence stay on `fine`. Every session here is generated with its fixation codes and dots in its recording, its
edits written by the writer before `DONE`, landed, and taken through the daemon.
"""

from __future__ import annotations

import numpy as np
import pytest

from tests.schema.test_xeyes_calibration import HOLDS_PX, N_TRIALS, _true, _with_dots
from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM

EYES = ("left", "right")
# The left eye's rows edited in the `coarse_marked` session, at 500 a second, far apart.
JUDGED_BAD_ROW = 1100
LATE_ROW = 2600
# Rows either side of `JUDGED_BAD_ROW` its withholding can reach (`test_xeyes_validity.REACH`).
REACH = 50
# The left eye's rows whose coarse x the `coarse_moved` session moves, and by how much.
MOVED_ROWS = (1000, 2000)
MOVED_PX = 50.0
# The one dot of `carry_dest`, whose own fit is refused.
CARRY_HOLD = (10.0, -5.0)


def _coarse_marked_edits(x: float, y: float) -> tuple:
    """`xeyes_edits` for `JUDGED_BAD_ROW`'s coarse judged a lost P1 (mark 2, `Mark.P1_LOST`) though sent as good,
    and `LATE_ROW`'s coarse sent late (live mark 5, its number refused) and judged good: the row's own coarse,
    `(x, y)`, moved into `refused_coarse`. The fine marks are left as written."""
    k, m = JUDGED_BAD_ROW, LATE_ROW
    return (
        ("left_judged_coarse_mark", k, k + 1, 2),
        ("left_coarse_mark", m, m + 1, 5),
        ("left_coarse_x", m, m + 1, np.nan), ("left_coarse_y", m, m + 1, np.nan),
        ("left_refused_coarse_x", m, m + 1, x), ("left_refused_coarse_y", m, m + 1, y),
    )


def _moved_edits(coarse_x: np.ndarray) -> tuple:
    """`xeyes_edits` moving the left eye's coarse x by `MOVED_PX` over `MOVED_ROWS`, row by row from the unedited
    session's `coarse_x` (the writer sets a value; it does not add one)."""
    start, stop = MOVED_ROWS
    return tuple(("left_coarse_x", row, row + 1, float(coarse_x[row]) + MOVED_PX) for row in range(start, stop))


class _Sessions(dict):
    report: dict
    second_report: dict


@pytest.fixture(scope="module")
def sessions(dj_conn, prefix, tmp_path_factory):
    """Each session by name, `(key, session_dir)`:

    - `xeyes`: the 500 a second recipe with its dots;
    - `openiris`: OpenIris's recipe with the same seed, gaze and dots;
    - `coarse_marked`: `xeyes` with `_coarse_marked_edits`;
    - `coarse_moved`: `xeyes` with `_moved_edits`;
    - `carry_dest`: an xeyes session of `xeyes`' animal, later that day, with one dot (its own fit refused), landed
      and populated after the first pass.

    Deleted afterwards."""
    from tests.identities import new_animal
    from tests.schema.test_eye_populate import _land
    from wl_xsavefile import daemon
    from wl_xsavefile.eye.piece import eye_piece
    from wl_xsavefile.schema import pipeline
    from wl_xsavefile.synth.recipe import RECIPES
    from wl_xsavefile.synth.session import generate_session

    daemon.activate_all(prefix=prefix)
    targets = [_true(hold) for hold in HOLDS_PX]
    landed = _Sessions()

    def land(name, recipe, code_words, session, edits=()):
        recipe = recipe.model_copy(update={"subject": session.subject, "session_id": session.session_id,
                                           "xeyes_edits": edits})
        root = tmp_path_factory.mktemp(name)
        generate_session(root, recipe, code_words=code_words)
        session_dir = root / recipe.session_id
        landed[name] = (_land(root, recipe, session.session_datetime, acquisition_systems=recipe.systems),
                        session_dir)
        return session_dir

    animal = new_animal()
    first = animal.session()
    xeyes_dir = land("xeyes", *_with_dots(RECIPES["xeyes"], targets, HOLDS_PX), first)
    # The unedited coarse, as the writer wrote it: the sessions below share its seed.
    coarse = eye_piece(xeyes_dir, XEYES_SYSTEM, "1/0").coarse("left")
    assert np.isfinite(coarse[LATE_ROW]).all() and np.isfinite(coarse[slice(*MOVED_ROWS)]).all()
    land("openiris", *_with_dots(RECIPES["eye"], targets, HOLDS_PX), new_animal().session())
    land("coarse_marked", *_with_dots(RECIPES["xeyes"], targets, HOLDS_PX), new_animal().session(),
         _coarse_marked_edits(*(float(v) for v in coarse[LATE_ROW])))
    land("coarse_moved", *_with_dots(RECIPES["xeyes"], targets, HOLDS_PX), new_animal().session(),
         _moved_edits(coarse[:, 0]))
    landed.report = daemon.run_once(prefix=prefix)

    land("carry_dest", *_with_dots(RECIPES["xeyes"], [_true(CARRY_HOLD)], [CARRY_HOLD]),
         animal.session(on=first.date))
    landed.second_report = daemon.run_once(prefix=prefix)
    yield landed
    for key, _session_dir in landed.values():
        (pipeline.Session & key).delete(prompt=False)


def _eye_errors(report: dict) -> list[str]:
    stages = ("Calibration", "Validity", "EyeDetection", "EyeQuality", "SaccadeMainSequence")
    return [error for error in report["errors"] if any(stage in error for stage in stages)]


def _rows(table, key) -> dict[str, dict]:
    return {row["eye"]: row for row in (table & key).to_dicts()}


def _labels(table, key, eye: str) -> np.ndarray:
    """The stored mask of `eye` in `table` (`EyeValidity` or `CoarseValidity`), one label per row."""
    row = (table & key & {"eye": eye}).fetch1()
    out = np.empty(row["n_samples"], dtype=object)
    for run in (table.Run & key & {"eye": eye}).to_dicts(order_by="run_index"):
        out[run["run_start"]:run["run_stop"]] = run["label"]
    return out


def _piece(sessions, name):
    from wl_xsavefile.eye.piece import eye_piece

    return eye_piece(sessions[name][1], XEYES_SYSTEM, "1/0")


def test_coarse_calibrates_to_the_same_degrees_as_fine(sessions):
    """Section 8: coarse is fitted from the same dots by the same model. The writer writes coarse as a fixed linear
    map of the same gaze, so the two calibrated traces agree."""
    from wl_xsavefile.eye.calibration import apply_map
    from wl_xsavefile.schema import eye

    key = sessions["xeyes"][0]
    assert not _eye_errors(sessions.report), _eye_errors(sessions.report)
    fine, coarse = _rows(eye.EyeCalibration, key), _rows(eye.CoarseCalibration, key)
    assert set(coarse) == set(EYES)
    piece = _piece(sessions, "xeyes")
    for eye_value in EYES:
        row = coarse[eye_value]
        assert row["calibration_source"] == "fitted", row["reason"]
        assert row["reason"] == ""
        assert (row["n_points"], row["calibration_model"]) == (N_TRIALS, fine[eye_value]["calibration_model"])
        # Its own map, not fine's: coarse is half fine's size, so its slopes are twice fine's.
        assert row["gx_dx"] == pytest.approx(2 * fine[eye_value]["gx_dx"], rel=1e-6)
        gaze_fine = apply_map(eye._map_from_row(fine[eye_value]), piece.fine(eye_value))
        gaze_coarse = apply_map(eye._map_from_row(row), piece.coarse(eye_value))
        assert np.isfinite(gaze_coarse).any()
        assert np.nanmax(np.abs(gaze_coarse - gaze_fine)) < 0.05
    assert len(eye.CoarseCalibration.BlockResidual & key) == len(eye.EyeCalibration.BlockResidual & key) > 0


def test_an_openiris_session_has_no_coarse_rows(sessions):
    """Coarse is wl-xeyes' alone: an OpenIris session is calibrated and masked on its P1 - P4, and has no coarse
    row of either kind, refused or otherwise."""
    from wl_xsavefile.schema import detect, eye

    key = sessions["openiris"][0]
    assert not _eye_errors(sessions.report), _eye_errors(sessions.report)
    assert eye.eye_system(key) == OPENIRIS_SYSTEM
    assert set(_rows(eye.EyeCalibration, key)) == set(EYES)
    assert set((detect.EyeValidity & key).to_arrays("status").tolist()) == {"computed"}
    assert not eye.CoarseCalibration & key
    assert not detect.CoarseValidity & key


def test_coarse_validity_follows_the_judged_coarse_mark(sessions):
    """Section 8: coarse's usable samples follow its judged mark by fine's table. A coarse sent as good and judged
    a lost P1 is withheld, and counted as feature lost; a late coarse judged good is used. Fine's own mask is the
    unedited session's: its marks were not touched."""
    from wl_xsavefile.schema import detect

    xeyes, marked = sessions["xeyes"][0], sessions["coarse_marked"][0]
    assert not _eye_errors(sessions.report), _eye_errors(sessions.report)
    for key in (xeyes, marked):
        assert set((detect.CoarseValidity & key).to_arrays("status").tolist()) == {"computed"}
    unedited_row, row = _rows(detect.CoarseValidity, xeyes)["left"], _rows(detect.CoarseValidity, marked)["left"]
    n = row["n_samples"]
    assert (unedited_row["frac_feature_lost"], row["frac_feature_lost"]) == (0.0, pytest.approx(1 / n))
    assert row["frac_non_finite"] == unedited_row["frac_non_finite"] == 0.0
    labels, unedited = _labels(detect.CoarseValidity, marked, "left"), _labels(detect.CoarseValidity, xeyes, "left")
    assert labels[JUDGED_BAD_ROW] != "fixation"
    far = np.ones(n, dtype=bool)
    far[JUDGED_BAD_ROW - REACH:JUDGED_BAD_ROW + REACH] = False
    assert far[LATE_ROW]
    assert (labels[far] == unedited[far]).all()
    for eye_value in EYES:
        assert (_labels(detect.EyeValidity, marked, eye_value) == _labels(detect.EyeValidity, xeyes, eye_value)).all()
    assert (_labels(detect.CoarseValidity, marked, "right") == _labels(detect.CoarseValidity, xeyes, "right")).all()


def test_a_coarse_dot_takes_only_rows_whose_two_coarse_marks_are_0(sessions):
    """Section 8: coarse's map is fitted from the rows where both of its marks, live and judged, are 0: the late
    row is used by the mask and not by a dot. Fine's dots read fine's marks, untouched here."""
    from wl_xsavefile.eye.gaze import hold_inputs

    piece = _piece(sessions, "coarse_marked")
    trace, measured = hold_inputs(piece, "left", 0, 0, signal="coarse")
    assert np.isfinite(trace[LATE_ROW]).all()
    assert not measured[JUDGED_BAD_ROW] and not measured[LATE_ROW]
    assert measured[JUDGED_BAD_ROW - REACH] and measured[LATE_ROW + REACH]
    fine_trace, fine_measured = hold_inputs(piece, "left", 0, 0)
    assert fine_measured[JUDGED_BAD_ROW] and fine_measured[LATE_ROW]
    assert np.array_equal(fine_trace, piece.fine("left"), equal_nan=True)


def test_detection_reads_fine_only(sessions):
    """Detection stays on fine: a session whose coarse moved by 50 px over a thousand rows is detected exactly as
    the unedited one, row for row."""
    from wl_xsavefile.schema import detect, eye

    xeyes, moved = sessions["xeyes"][0], sessions["coarse_moved"][0]
    assert not _eye_errors(sessions.report), _eye_errors(sessions.report)
    shift = _piece(sessions, "coarse_moved").coarse("left") - _piece(sessions, "xeyes").coarse("left")
    assert np.allclose(shift[slice(*MOVED_ROWS), 0], MOVED_PX) and not shift[MOVED_ROWS[1]:].any()
    # The coarse map saw the move, through the first dot's hold; fine's did not.
    def coefficients(table, key):
        row = _rows(table, key)["left"]
        return [row[name] for name in ("gx_const", "gx_dx", "gx_dy", "gy_const", "gy_dx", "gy_dy")]

    assert coefficients(eye.CoarseCalibration, moved) != pytest.approx(coefficients(eye.CoarseCalibration, xeyes))
    assert coefficients(eye.EyeCalibration, moved) == coefficients(eye.EyeCalibration, xeyes)

    def detected(key) -> dict:
        session = set(key)
        rows = {}
        for row in (detect.EyeDetection & key).to_dicts():
            name = tuple((k, row[k]) for k in detect.EyeDetection.primary_key if k not in session)
            runs = [{k: v for k, v in run.items() if k not in session}
                    for run in (detect.EyeDetection.Run & key & dict(name)).to_dicts(order_by="run_index")]
            rows[name] = ({k: v for k, v in row.items() if k not in session}, runs)
        return rows

    unedited, edited = detected(xeyes), detected(moved)
    assert unedited and set(unedited) == set(edited)
    assert {row["status"] for row, _runs in unedited.values()} == {"computed"}
    for name, (row, runs) in unedited.items():
        assert edited[name][0] == row, name
        assert edited[name][1] == runs, name


def test_coarse_carries_forward_only_a_coarse_map(sessions):
    """The fallback chain is fine's, with no online map: a later session of the same animal and tracker that day,
    whose one dot refuses a fit, carries `xeyes`' coarse map, never its fine one."""
    from wl_xsavefile.schema import eye

    source, dest = sessions["xeyes"][0], sessions["carry_dest"][0]
    assert not _eye_errors(sessions.second_report), _eye_errors(sessions.second_report)
    for eye_value in EYES:
        row = _rows(eye.CoarseCalibration, dest)[eye_value]
        assert row["calibration_source"] == "carried_forward", row["reason"]
        assert row["carried_from_session_datetime"] == source["session_datetime"]
        carried = _rows(eye.CoarseCalibration, source)[eye_value]
        assert (row["gx_const"], row["gx_dx"], row["gy_dy"]) == (carried["gx_const"], carried["gx_dx"],
                                                                carried["gy_dy"])
        assert _rows(eye.EyeCalibration, dest)[eye_value]["calibration_source"] == "carried_forward"


@pytest.mark.parametrize(("module", "table"), [("eye", "CoarseCalibration"), ("detect", "CoarseValidity")])
def test_each_coarse_tables_comment_names_coarse(dj_conn, prefix, module, table):
    """A table's first definition line is its MySQL comment, fixed when it is first declared, and what `describe()`
    and `information_schema` show: each coarse table's names coarse, never fine's Purkinje geometry."""
    import importlib

    from wl_xsavefile import daemon

    daemon.activate_all(prefix=prefix)
    comment = getattr(importlib.import_module(f"wl_xsavefile.schema.{module}"), table).heading.table_status["comment"]
    assert "coarse (pupil - P1)" in comment and "Purkinje" not in comment, comment
