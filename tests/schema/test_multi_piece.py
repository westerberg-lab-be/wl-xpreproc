"""A session's eye data in several pieces (design spec `2026-12-19-xeyes-reader-design.md` section 9).

Each piece is timed, masked and detected alone. No run of the mask, no detected event and no stretch of the
both-eyes trace crosses from one piece into the next, and every row number indexes the pieces' rows end to end
(`schema.eye.session_pieces`). One NWB file holds them on one timestamps array, the gap between them empty.

The OpenIris session here is written as two files (`SessionRecipe.eye_split_at_s`), the second starting a second
after the first ends; its twin, of the same recipe and seed, is written as one. OpenIris is not under the goldens
rule, so it is the synthetic case. wl-xeyes' two pieces wait on its version-1 goldens (`waits_on_v1`).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from tests.xeyes_goldens import V1_CASES, waits_on_v1
from wl_xpreproc.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM

EYES = ("left", "right")
SPLIT_S = 6.0
# The OpenIris file `eye_split_at_s` writes after the split (`synth/ohdpi.py`).
SECOND_FILE = "OpenIris-synthetic-2.txt"

# What the twin's eye tables held at 7a1c12bf, before a session could have several pieces: `_digest(..., 6)` of its
# `EyeValidity` and Engbert-Kliegl's `EyeDetection` with their runs and sources. One piece is read as it was read.
# Six significant digits, so a last-digit difference in floating point between platforms does not move it.
ONE_PIECE_DIGEST = "9401092536e5bb1df0ae517c9eba418264676f105cdbe35405184b3e82550426"


def _recipe(**update):
    """The OpenIris recipe, its dots held and named (`test_xeyes_calibration._with_dots`), its trials in one run,
    without the NI, so wl.works can ask for a file of it; `update` on top."""
    from tests.schema.test_xeyes_calibration import HOLDS_PX, _true, _with_dots
    from wl_xpreproc.synth.recipe import RECIPES, SessionRecipe

    base = RECIPES["eye"].model_copy(update={"systems": ("syncbox", OPENIRIS_SYSTEM), "runs": True})
    recipe, code_words = _with_dots(base, [_true(hold) for hold in HOLDS_PX], HOLDS_PX)
    return SessionRecipe.model_validate({**recipe.model_dump(), **update}), code_words


def _land_generated(tmp_path_factory, name, recipe, code_words, session):
    from tests.schema.test_eye_populate import _land
    from wl_xpreproc.synth.session import generate_session

    recipe = recipe.model_copy(update={"subject": session.subject, "session_id": session.session_id})
    root = tmp_path_factory.mktemp(name)
    generate_session(root, recipe, code_words=code_words)
    return _land(root, recipe, session.session_datetime, acquisition_systems=recipe.systems)


@pytest.fixture(scope="module")
def sessions(dj_conn, prefix, tmp_path_factory):
    """`split`, written as two OpenIris files, and `whole`, its twin in one, through one daemon pass, the pass's
    report under `"report"`; then wl.works' request for `split`'s file, and the pass that follows it."""
    from tests.identities import new_animal
    from tests.schema.test_nwb_build import _montage, _request
    from wl_xpreproc import daemon
    from wl_xpreproc.responder.jobs import accept
    from wl_xpreproc.schema import core, pipeline

    daemon.activate_all(prefix=prefix)
    animal = new_animal()
    landed = {}
    for name, update in (("split", {"eye_split_at_s": SPLIT_S}), ("whole", {})):
        recipe, code_words = _recipe(**update)
        landed[name] = _land_generated(tmp_path_factory, name, recipe, code_words, animal.session())
    landed["report"] = daemon.run_once(prefix=prefix)
    key = landed["split"]
    runs = [{"run_number": row["run_number"], "start_s": row["run_start_time"], "end_s": row["run_stop_time"],
             "works_run_id": f"wr-{row['run_number']}"} for row in (core.Run & key).to_dicts(order_by="run_number")]
    landed["activation"] = accept(_request(key, animal.key("canonical"), _montage(runs), runs), prefix=prefix)
    daemon.run_once(prefix=prefix)
    yield landed
    for name in ("split", "whole"):
        (pipeline.Session & landed[name]).delete(prompt=False)


@pytest.fixture(scope="module")
def built(sessions, tmp_path_factory):
    from wl_xpreproc.nwb.build import build

    return build(sessions["activation"], tmp_path_factory.mktemp("nwb-two-pieces"))


def _session_dir(key) -> Path:
    from wl_xpreproc.schema import ingest

    return Path((ingest.Ingestion & key).fetch1("session_dir"))


def _pieces(key):
    from wl_xpreproc.schema import eye

    return eye.session_pieces(key, _session_dir(key))


def _eye_errors(report: dict) -> list[str]:
    stages = ("EyeValidity", "EyeDetection", "SaccadeMainSequence", "EyeCalibration", "EyeQuality", "Agreement")
    return [error for error in report["errors"] if any(stage in error for stage in stages)]


def _crossing(rows, start: str, stop: str, bounds) -> list[dict]:
    return [row for row in rows if any(row[start] < bound < row[stop] for bound in bounds)]


def test_an_openiris_session_in_two_files_is_masked_detected_and_published(sessions, built):
    from wl_xpreproc.schema import detect, main_sequence

    key = sessions["split"]
    assert not _eye_errors(sessions["report"]), _eye_errors(sessions["report"])
    pieces = _pieces(key)
    assert len(pieces) == 2
    assert [piece.segment["segment_id"] for piece in pieces] == ["OpenIris-synthetic.txt", SECOND_FILE]
    assert pieces[0].rows.start == 0 and pieces[0].rows.stop == pieces[1].rows.start
    n_rows = pieces[1].rows.stop
    for eye_value in EYES:
        validity = (detect.EyeValidity & key & {"eye": eye_value}).fetch1()
        assert (validity["status"], validity["n_samples"]) == ("computed", n_rows), validity["reason"]
    assert set((detect.EyeDetection & key).to_arrays("status").tolist()) == {"computed"}
    assert set((detect.EyeDetection & key).to_arrays("n_samples").tolist()) == {n_rows}
    rows = (main_sequence.SaccadeMainSequence & key).to_dicts()
    assert rows and not [row for row in rows if row["reason"].startswith("detection refused")]
    assert built.status == "written", (built.reason, built.findings)
    assert not [finding for finding in built.findings if finding["importance"] == "CRITICAL"]


def test_no_run_or_event_crosses_a_piece_boundary(sessions):
    from wl_xpreproc.schema import detect

    key = sessions["split"]
    pieces = _pieces(key)
    bounds = [piece.rows.stop for piece in pieces[:-1]]
    validity_runs = (detect.EyeValidity.Run & key).to_dicts()
    detection_runs = (detect.EyeDetection.Run & key).to_dicts()
    sources = (detect.EyeDetection.Source & key).to_dicts()
    assert validity_runs and detection_runs and sources
    assert not _crossing(validity_runs + detection_runs, "run_start", "run_stop", bounds)
    assert not _crossing(sources, "source_start", "source_stop", bounds)
    # The mask's runs are cut at the boundary: each eye has a run ending on it.
    for eye_value in EYES:
        stops = {row["run_stop"] for row in validity_runs if row["eye"] == eye_value}
        assert set(bounds) <= stops


def test_a_piece_keeps_its_own_times(sessions, built):
    """The second piece's session times are its own `core.Segment`'s, never shifted by the first's rows; the
    file's timestamps are both pieces' end to end, and nothing lies in the second between them."""
    import h5py

    from wl_xpreproc.schema import eye

    key = sessions["split"]
    first, second = _pieces(key)
    own = [eye.row_session_times(piece.segment, piece.piece.offsets()) for piece in (first, second)]
    assert second.segment["start_s"] == pytest.approx(SPLIT_S + 1.0, abs=2 / second.piece.fs_hz)
    assert first.segment["end_s"] == pytest.approx(SPLIT_S, abs=2 / first.piece.fs_hz)
    times = eye.session_row_times([first, second])
    assert np.array_equal(times[second.rows], own[1]) and np.array_equal(times[first.rows], own[0])
    with h5py.File(built.path, "r") as handle:
        stamps = handle["processing/behavior/EyeTracking/gaze_left/timestamps"][:]
    assert np.all(np.diff(stamps) > 0)
    assert not ((stamps > own[0][-1]) & (stamps < own[1][0])).any()
    assert np.isin(own[1][(own[1] >= stamps[0]) & (own[1] <= stamps[-1])], stamps).all()


def _digest(key, precision: int, detectors=("engbert_kliegl",)) -> str:
    """One hash of the session's eye tables, each float to `precision` significant digits: `EyeValidity` with its
    runs, and `EyeDetection` with its runs and sources for each of `detectors`, keyed by name. Read from the
    tables alone, so it reads a session computed by any version of the stages."""
    from wl_xpreproc.schema import detect, paramset

    def text(value):
        if isinstance(value, float):
            return "nan" if value != value else f"{value:.{precision}g}"
        return str(value)

    def rows(table, order):
        return [{name: text(value) for name, value in row.items() if name not in ("subject", "session_datetime")}
                for row in (table & key).to_dicts(order_by=order)]

    names = {int(row["paramset_idx"]): row["params"]["detector"]
             for row in (paramset.ParamSet & {"paramset_type": "eye_detection"}).to_dicts()}
    wanted = [idx for idx, name in names.items() if name in detectors]
    detection = detect.EyeDetection & [{"paramset_idx": idx} for idx in wanted]
    content = {
        "validity": rows(detect.EyeValidity, ("eye", "validity_paramset_idx")),
        "validity_runs": rows(detect.EyeValidity.Run, ("eye", "validity_paramset_idx", "run_index")),
        "detection": [{**row, "paramset_idx": names[int(row["paramset_idx"])]}
                      for row in rows(detection, ("paramset_idx", "trace"))],
        "detection_runs": [{**row, "paramset_idx": names[int(row["paramset_idx"])]}
                           for row in rows(detect.EyeDetection.Run & detection.proj(),
                                           ("paramset_idx", "trace", "run_index"))],
        "sources": [{**row, "paramset_idx": names[int(row["paramset_idx"])]}
                    for row in rows(detect.EyeDetection.Source & detection.proj(),
                                    ("paramset_idx", "trace", "source_index"))],
    }
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def test_one_piece_is_what_it_was(sessions):
    """The twin in one file: its rows as they were before a session could have several pieces."""
    key = sessions["whole"]
    assert len(_pieces(key)) == 1
    assert _digest(key, 6) == ONE_PIECE_DIGEST


def test_pieces_at_two_rates_are_refused_in_words(sessions, tmp_path_factory, monkeypatch):
    """Each stage reads one rate. Pieces at two refuse the mask, the detection, the calibration and the file, each
    in the same words. Last in this file: it deletes the `split` session's eye tables."""
    from wl_xpreproc.eye.ohdpi import read_ohdpi
    from wl_xpreproc.eye.piece import OhdpiPiece
    from wl_xpreproc.nwb.build import build
    from wl_xpreproc.schema import detect, eye

    key = sessions["split"]
    monkeypatch.setattr(OhdpiPiece, "fs_hz", property(
        lambda self: 250.0 if self.path.name == SECOND_FILE else read_ohdpi(self.path).fs_hz))
    words = f"eye pieces at different rates: OpenIris-synthetic.txt at 500 Hz, {SECOND_FILE} at 250 Hz"
    with pytest.raises(ValueError, match="^eye pieces at different rates: "):
        _pieces(key)

    result = build(sessions["activation"], tmp_path_factory.mktemp("nwb-two-rates"))
    assert (result.status, result.reason) == ("refused", words)

    # `EyeDetection` names its validity paramset but holds no key to `EyeValidity`'s rows, so each is deleted;
    # `DetectionQuality.Detection` is a part keyed to it, so its master goes too.
    (detect.EyeDetection & key).delete(prompt=False, part_integrity="cascade")
    (detect.EyeValidity & key).delete(prompt=False)
    detect.EyeValidity.populate(key)
    detect.EyeDetection.populate(key)
    assert {(row["status"], row["reason"]) for row in (detect.EyeValidity & key).to_dicts()} == {("refused", words)}
    assert {(row["status"], row["reason"]) for row in (detect.EyeDetection & key).to_dicts()} == {("refused", words)}
    assert len(detect.EyeDetection & key) == 3 * len(set((detect.EyeDetection & key).to_arrays("paramset_idx")))

    (eye.EyeCalibration & key).delete(prompt=False)
    eye.EyeCalibration.populate(key)
    assert {(row["calibration_source"], row["reason"]) for row in (eye.EyeCalibration & key).to_dicts()} == {
        ("refused", words)}


# --- wl-xeyes' two pieces, from its version-1 goldens ------------------------------------------------------------


@waits_on_v1("two_long_pieces")
def test_coarse_validity_and_calibration_run_per_piece(dj_conn, prefix, tmp_path_factory, monkeypatch):
    """wl-xeyes' two recordings, as its version-1 golden writes them, landed as one session's two pieces with a
    coarse map of their own (`CoarseCalibration`, inserted: the golden carries no sync box to decode dots from):
    `CoarseValidity` masks each piece alone, so none of its runs crosses from one into the next, and each
    calibration window resolves to rows of the piece holding it, counted from that piece's own first row."""
    import shutil
    import types

    from tests.identities import new_animal
    from tests.schema.test_eye_populate import _land
    from wl_xpreproc import daemon
    from wl_xpreproc.eye import span as span_module
    from wl_xpreproc.eye.gaze import hold_inputs
    from wl_xpreproc.eye.xeyes import read_xeyes
    from wl_xpreproc.schema import core, detect, eye, pipeline

    daemon.activate_all(prefix=prefix)
    detect.register_default_paramsets(XEYES_SYSTEM)
    session = new_animal().session()
    root = tmp_path_factory.mktemp("two-long-pieces")
    shutil.copytree(V1_CASES["two_long_pieces"], root / session.session_id / XEYES_SYSTEM)
    key = _land(root, types.SimpleNamespace(session_id=session.session_id, subject=session.subject),
                session.session_datetime, acquisition_systems=(XEYES_SYSTEM,))
    session_dir = root / session.session_id
    try:
        # Each piece placed a minute after the one before, at its own rate: what `core.Segment` would hold.
        start_s, segments = 0.0, []
        for recording in read_xeyes(session_dir / XEYES_SYSTEM):
            for piece in recording.pieces():
                n_samples = int(piece.offsets()[-1]) + 1
                end_s = start_s + n_samples / piece.fs_hz
                segments.append({**key, "system": XEYES_SYSTEM, "segment_id": piece.segment_id, "start_s": start_s,
                                 "end_s": end_s, "n_samples": n_samples, "first_sample": 0, "offset_s": start_s,
                                 "residual_us": 0.0, "n_barcodes": 0, "n_frame_gaps": len(piece.frame_gaps()),
                                 "n_frames_missing": sum(gap.n_missing for gap in piece.frame_gaps()),
                                 "n_barcodes_dropped": 0, "box_clock": None})
                start_s = end_s + 60.0
        assert len(segments) >= 2
        core.Segment.insert(segments, allow_direct_insert=True)
        fitted = {"calibration_source": "fitted", "calibration_model": "affine", "gx_const": 0.0, "gx_dx": 0.05,
                  "gx_dy": 0.0, "gy_const": 0.0, "gy_dx": 0.0, "gy_dy": 0.05, "validation_error_deg": 0.1,
                  "n_points": 9, "n_from_calibration_block": 9, "n_from_task_fixation": 0, "conditioning": 1.0,
                  "reason": ""}
        eye.CoarseCalibration.insert([{**key, "eye": eye_value, **fitted} for eye_value in EYES],
                                     allow_direct_insert=True)
        monkeypatch.setattr(span_module, "eye_span", lambda *_args: None)

        detect.CoarseValidity.populate(key)
        pieces = eye.session_pieces(key, session_dir)
        assert len(pieces) == len(segments)
        bounds = [piece.rows.stop for piece in pieces[:-1]]
        masks = (detect.CoarseValidity & key).to_dicts()
        assert {(row["status"], row["n_samples"]) for row in masks} == {("computed", pieces[-1].rows.stop)}
        runs = (detect.CoarseValidity.Run & key).to_dicts()
        assert runs and not _crossing(runs, "run_start", "run_stop", bounds)

        # A calibration window in the middle of each piece resolves to that piece, and to rows counted from its
        # own first: never shifted by the pieces before it.
        for placed in pieces:
            segment = placed.segment
            middle = (segment["start_s"] + segment["end_s"]) / 2
            assert eye._containing_segment([p.segment for p in pieces], middle, middle + 0.01) == segment
            row = eye._session_time_to_row(segment, middle, placed.piece.offsets())
            assert 0 <= row < placed.piece.n_rows
            for eye_value in EYES:
                trace, _measured = hold_inputs(placed.piece, eye_value, 0, 0, signal="coarse")
                assert len(trace) == placed.piece.n_rows
    finally:
        (pipeline.Session & key).delete(prompt=False)
