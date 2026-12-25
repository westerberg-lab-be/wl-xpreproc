"""Validity, detection and the main sequence read a wl-xeyes session through the one eye interface (design spec
2026-12-19-xeyes-reader-design.md sections 5 and 8).

An xeyes piece's usable samples are wl-xeyes' judged marks: a row the image itself judged bad is withheld, and a
late image (live mark 5, judged mark 0) is used, its number the refused one. Every session here is generated with
its fixation codes and dots in its recording, its marks written by the writer before `DONE`, landed, and taken
through the daemon. The 1000 a second recipe is Task 12's: its sample counts are checked there.
"""

from __future__ import annotations

import numpy as np
import pytest

from tests.schema.test_xeyes_calibration import HOLDS_PX, _true, _with_dots
from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM

EYES = ("left", "right")
# The left eye's rows edited in the `marked` session, at 500 a second, far apart.
JUDGED_BAD_ROW = 1100
LATE_ROW = 2600
# Rows either side of `JUDGED_BAD_ROW` its withholding can reach: the mask's dilation, a carried loss's margin and
# a short epoch are each a few rows.
REACH = 50


def _marked_edits(x: float, y: float) -> tuple:
    """`xeyes_edits` for `JUDGED_BAD_ROW` judged a lost P4 (mark 3) though sent as good, and `LATE_ROW` sent late
    (live mark 5, its number refused) and judged good: the row's own `fine`, `(x, y)`, moved into
    `refused_fine`."""
    k, m = JUDGED_BAD_ROW, LATE_ROW
    return (
        ("left_judged_fine_mark", k, k + 1, 3),
        ("left_fine_mark", m, m + 1, 5),
        ("left_fine_x", m, m + 1, np.nan), ("left_fine_y", m, m + 1, np.nan),
        ("left_refused_fine_x", m, m + 1, x), ("left_refused_fine_y", m, m + 1, y),
    )


@pytest.fixture(scope="module")
def sessions(dj_conn, prefix, tmp_path_factory):
    """Each session's key by name, all through one daemon pass, with the pass's report under `"report"`:

    - `xeyes`: the 500 a second recipe with its dots;
    - `marked`: the same, with `_marked_edits`, written by the writer before `DONE`;
    - `openiris`: OpenIris's recipe with the same seed, gaze and dots, the twin `xeyes` is read against.

    **The wl-xeyes sessions are drawn at OpenIris's pixel** (`synth/xeyes.py::PIXEL_SCALE` 1.0 here), so the
    twins' pixels are the same numbers and any difference between them is the readers'. At wl-xeyes' own pixel
    its noise and motion are a fiftieth of OpenIris's, and no mask or detector would read the two alike."""
    from tests.identities import new_animal
    from tests.schema.test_eye_populate import _land
    from wl_xsavefile import daemon
    from wl_xsavefile.eye.piece import eye_piece
    from wl_xsavefile.schema import pipeline
    from wl_xsavefile.synth.recipe import RECIPES
    from wl_xsavefile.synth.session import generate_session

    daemon.activate_all(prefix=prefix)
    targets = [_true(hold) for hold in HOLDS_PX]
    landed = {}
    late_px = None
    for name, profile in (("xeyes", "xeyes"), ("marked", "xeyes"), ("openiris", "eye")):
        session = new_animal().session()
        recipe, code_words = _with_dots(RECIPES[profile], targets, HOLDS_PX)
        recipe = recipe.model_copy(update={"subject": session.subject, "session_id": session.session_id})
        if name == "marked":
            # The late row's own number, as the writer wrote it in the unedited session of the same seed.
            recipe = recipe.model_copy(update={"xeyes_edits": _marked_edits(*late_px)})
        root = tmp_path_factory.mktemp(name)
        with pytest.MonkeyPatch.context() as at_openiris_pixel:
            at_openiris_pixel.setattr("wl_xsavefile.synth.xeyes.PIXEL_SCALE", 1.0)
            generate_session(root, recipe, code_words=code_words)
        if name == "xeyes":
            late_px = tuple(float(v) for v in eye_piece(root / recipe.session_id, XEYES_SYSTEM, "1/0")
                            .fine("left")[LATE_ROW])
            assert np.isfinite(late_px).all()
        landed[name] = _land(root, recipe, session.session_datetime, acquisition_systems=recipe.systems)
    landed["report"] = daemon.run_once(prefix=prefix)
    yield landed
    for name in ("xeyes", "marked", "openiris"):
        (pipeline.Session & landed[name]).delete(prompt=False)


def _eye_errors(report: dict) -> list[str]:
    stages = ("EyeValidity", "EyeDetection", "SaccadeMainSequence", "EyeCalibration", "EyeQuality")
    return [error for error in report["errors"] if any(stage in error for stage in stages)]


def _validity(key, eye: str) -> dict:
    from wl_xsavefile.schema import detect

    return (detect.EyeValidity & key & {"eye": eye}).fetch1()


def _labels(key, eye: str) -> np.ndarray:
    """The stored mask of `eye`, one label per row (`fixation` is usable)."""
    from wl_xsavefile.schema import detect

    out = np.empty(_validity(key, eye)["n_samples"], dtype=object)
    for run in (detect.EyeValidity.Run & key & {"eye": eye}).to_dicts(order_by="run_index"):
        out[run["run_start"]:run["run_stop"]] = run["label"]
    return out


def test_an_xeyes_session_is_masked_and_detected(sessions):
    """Section 5: the mask and every detector read an xeyes piece, both eyes, through `eye_piece`; and they read
    it as they read OpenIris's recording of the same gaze."""
    from wl_xsavefile.schema import detect, eye

    key = sessions["xeyes"]
    assert not _eye_errors(sessions["report"]), _eye_errors(sessions["report"])
    assert eye.eye_system(key) == XEYES_SYSTEM and eye.eye_system(sessions["openiris"]) == OPENIRIS_SYSTEM
    assert sorted((detect.EyeValidity & key).to_arrays("eye").tolist()) == list(EYES)
    assert set((detect.EyeValidity & key).to_arrays("status").tolist()) == {"computed"}
    assert set((detect.EyeDetection & key).to_arrays("status").tolist()) == {"computed"}
    assert len(detect.EyeDetection & key) == len(detect.EyeDetection & sessions["openiris"])
    for eye_value in EYES:
        xeyes, openiris = _validity(key, eye_value), _validity(sessions["openiris"], eye_value)
        assert xeyes["n_samples"] == openiris["n_samples"]
        for column in (name for name in xeyes if name.startswith("frac_")):
            assert xeyes[column] == pytest.approx(openiris[column], abs=1e-3), column
        agree = _labels(key, eye_value) == _labels(sessions["openiris"], eye_value)
        assert agree.mean() > 0.999


def test_a_marked_row_is_not_usable_and_a_late_number_is(sessions):
    """Section 8: the judged marks decide. A row sent as good and judged a lost P4 is withheld, and counted as
    feature lost; a row sent late and judged good is used, with its refused number, and counted under no
    criterion. Everywhere else the mask is the unedited session's."""
    xeyes, marked = _validity(sessions["xeyes"], "left"), _validity(sessions["marked"], "left")
    n = marked["n_samples"]
    assert (xeyes["frac_feature_lost"], marked["frac_feature_lost"]) == (0.0, pytest.approx(1 / n))
    assert marked["frac_non_finite"] == xeyes["frac_non_finite"] == 0.0
    labels, unedited = _labels(sessions["marked"], "left"), _labels(sessions["xeyes"], "left")
    assert labels[JUDGED_BAD_ROW] != "fixation"
    far = np.ones(n, dtype=bool)
    far[JUDGED_BAD_ROW - REACH:JUDGED_BAD_ROW + REACH] = False
    assert far[LATE_ROW]
    assert (labels[far] == unedited[far]).all()
    assert (_labels(sessions["marked"], "right") == _labels(sessions["xeyes"], "right")).all()


def test_main_sequence_runs_on_an_xeyes_session(sessions):
    """The main sequence reads the piece's rate and its rows' session times: one row per trace and paramset,
    none refused for want of a recording."""
    from wl_xsavefile.schema import detect, main_sequence, paramset

    key = sessions["xeyes"]
    assert not _eye_errors(sessions["report"]), _eye_errors(sessions["report"])
    traces = len(detect.EyeDetection & key)
    fits = len(paramset.ParamSet & {"paramset_type": "main_sequence"})
    rows = (main_sequence.SaccadeMainSequence & key).to_dicts()
    assert traces and fits and len(rows) == traces * fits
    for row in rows:
        assert row["fit_status"] in ("computed", "refused")
        assert not row["reason"].startswith("detection refused"), row["reason"]
        assert row["fs_hz"] == pytest.approx(500.0)


def test_session_pieces_open_each_piece_and_raise_for_one_not_on_disk(sessions):
    """A session's pieces are read, several or one (section 9): here its one piece, its rows from the first. A
    piece `core.Segment` names that the folder does not hold is raised, never refused, so nothing false is kept."""
    from pathlib import Path

    from wl_xsavefile.schema import core, eye, ingest

    key = sessions["xeyes"]
    session_dir = Path((ingest.Ingestion & key).fetch1("session_dir"))
    segment = (core.Segment & key & {"system": XEYES_SYSTEM}).fetch1()
    (placed,) = eye.session_pieces(key, session_dir)
    assert (placed.segment, placed.piece.segment_id) == (segment, "1/0")
    assert placed.rows == slice(0, placed.piece.n_rows)
    extra = {**segment, "segment_id": "1/1", "start_s": segment["end_s"] + 1.0, "end_s": segment["end_s"] + 2.0}
    core.Segment.insert1(extra, allow_direct_insert=True)
    try:
        with pytest.raises(ValueError, match="recording 1 has no piece 1/1"):
            eye.session_pieces(key, session_dir)
    finally:
        (core.Segment & {name: extra[name] for name in core.Segment.primary_key}).delete(prompt=False)


def test_a_gone_folder_with_pieces_raises_and_writes_no_mask(sessions):
    """A session whose eye folder is gone though `core.Segment` has its pieces (an unmounted share, a moved
    scratch root) is raised, never refused: a refusal would be kept for good, and false. Last in this file: it
    deletes the `marked` session's masks."""
    from pathlib import Path

    from wl_xsavefile.schema import detect, eye, ingest

    key = sessions["marked"]
    session_dir = Path((ingest.Ingestion & key).fetch1("session_dir"))
    (detect.EyeValidity & key).delete(prompt=False)
    gone = session_dir.with_name(session_dir.name + ".gone")
    session_dir.rename(gone)
    try:
        assert eye.eye_system(key) is None
        with pytest.raises(ValueError, match="core.Segment has its pieces"):
            detect.EyeValidity.populate(key)
        assert not (detect.EyeValidity & key)
    finally:
        gone.rename(session_dir)
