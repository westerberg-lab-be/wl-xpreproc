"""A session's eye data in several pieces (design spec `2026-12-19-xeyes-reader-design.md` section 9).

Each piece is timed, masked and detected alone. No run of the mask, no detected event and no stretch of the
both-eyes trace crosses from one piece into the next, and every row number indexes the pieces' rows end to end
(`schema.eye.session_pieces`). One NWB file holds them on one timestamps array, the gap between them empty.

The OpenIris session here is written as two files (`SessionRecipe.eye_split_at_s`), the second starting a second
after the first ends; its twin, of the same recipe and seed, is written as one. OpenIris is not under the goldens
rule, so it is the synthetic case. wl-xeyes' pieces are its version-1 `pieces` golden's: a restart and a second
recording.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pytest

from tests.xeyes_goldens import V1_CASES
from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM

EYES = ("left", "right")
SPLIT_S = 6.0
# The OpenIris file `eye_split_at_s` writes after the split (`synth/ohdpi.py`).
SECOND_FILE = "OpenIris-synthetic-2.txt"
# Three OpenIris frames dropped at 3.5 s and three at 9.5 s of session time, one hole in each piece of a split and
# clear of the barcodes (each second, 0.2 s long): a frame is `(t + OHDPI_PRE_ROLL_S) * OHDPI_FPS`.
DROPPED = (2050, 2051, 2052, 5050, 5051, 5052)

# What the twin's eye tables held at 7a1c12bf, before a session could have several pieces (`_one_piece`), the
# whole of them shown byte-identical to it when this was taken. One piece is read as it was read.
ONE_PIECE = {
    "exact": "e393a5d09ff952910cc878e5381646d11a7c057c55b2ae1411e22e5f1b699205",
    "floats": {
        "detection_runs.direction_deg": [2181, 386977.36718976963, 386977.36718976963],
        "detection_runs.end_eccentricity_deg": [5192, 49878.35318225159, 49878.35318225159],
        "detection_runs.end_polar_deg": [5192, 786916.3383765073, 786916.3383765073],
        "detection_runs.end_x_deg": [5192, 9251.211045803684, 36673.89474985758],
        "detection_runs.end_y_deg": [5192, -226.9945885929238, 30367.28245941451],
        "detection_runs.start_eccentricity_deg": [5192, 49893.402097437174, 49893.402097437174],
        "detection_runs.start_polar_deg": [5192, 790905.9502550125, 790905.9502550125],
        "detection_runs.start_x_deg": [5192, 9320.119703304936, 36778.468673897325],
        "detection_runs.start_y_deg": [5192, -345.4084683304359, 30241.50249707484],
        "validity.frac_blink": [2, 0.0, 0.0],
        "validity.frac_feature_lost": [2, 0.0, 0.0],
        "validity.frac_frame_gap": [2, 0.0, 0.0],
        "validity.frac_glitch_repaired": [2, 0.9546031746031747, 0.9546031746031747],
        "validity.frac_non_finite": [2, 0.0, 0.0],
        "validity.frac_out_of_region": [2, 0.0, 0.0],
        "validity.frac_short_epoch": [2, 0.0007936507936507937, 0.0007936507936507937],
        "validity.frac_too_fast": [2, 0.006984126984126985, 0.006984126984126985],
        "validity.region_half_height_deg": [2, 40.828295877931104, 40.828295877931104],
        "validity.region_half_width_deg": [2, 65.07865959780746, 65.07865959780746],
    },
}


def _recipe(**update):
    """The OpenIris recipe, its dots held and named (`test_xeyes_calibration._with_dots`), its trials in one run,
    without the NI, so wl.works can ask for a file of it; `update` on top."""
    from tests.schema.test_xeyes_calibration import HOLDS_PX, _true, _with_dots
    from wl_xsavefile.synth.recipe import RECIPES, SessionRecipe

    base = RECIPES["eye"].model_copy(update={"systems": ("syncbox", OPENIRIS_SYSTEM), "runs": True})
    recipe, code_words = _with_dots(base, [_true(hold) for hold in HOLDS_PX], HOLDS_PX)
    return SessionRecipe.model_validate({**recipe.model_dump(), **update}), code_words


def _land_generated(tmp_path_factory, name, recipe, code_words, session):
    from tests.schema.test_eye_populate import _land
    from wl_xsavefile.synth.session import generate_session

    recipe = recipe.model_copy(update={"subject": session.subject, "session_id": session.session_id})
    root = tmp_path_factory.mktemp(name)
    generate_session(root, recipe, code_words=code_words)
    return _land(root, recipe, session.session_datetime, acquisition_systems=recipe.systems)


@pytest.fixture(scope="module")
def sessions(dj_conn, prefix, tmp_path_factory):
    """`split`, written as two OpenIris files, and `whole`, its twin in one, with `dropped_whole` and
    `dropped_split` the same with frames dropped (`DROPPED`), through one daemon pass, the pass's report under
    `"report"`; then wl.works' request for `split`'s file, and the pass that follows it."""
    from tests.identities import new_animal
    from tests.schema.test_nwb_build import _montage, _request
    from wl_xsavefile import daemon
    from wl_xsavefile.responder.jobs import accept
    from wl_xsavefile.schema import core, pipeline

    daemon.activate_all(prefix=prefix)
    animal = new_animal()
    landed = {}
    for name, update in (("split", {"eye_split_at_s": SPLIT_S}), ("whole", {}),
                         ("dropped_whole", {"ohdpi_dropped_frames": DROPPED}),
                         ("dropped_split", {"eye_split_at_s": SPLIT_S, "ohdpi_dropped_frames": DROPPED})):
        recipe, code_words = _recipe(**update)
        landed[name] = _land_generated(tmp_path_factory, name, recipe, code_words, animal.session())
    landed["report"] = daemon.run_once(prefix=prefix)
    key = landed["split"]
    runs = [{"run_number": row["run_number"], "start_s": row["run_start_time"], "end_s": row["run_stop_time"],
             "works_run_id": f"wr-{row['run_number']}"} for row in (core.Run & key).to_dicts(order_by="run_number")]
    landed["activation"] = accept(_request(key, animal.key("canonical"), _montage(runs), runs), prefix=prefix)
    daemon.run_once(prefix=prefix)
    yield landed
    for name in ("split", "whole", "dropped_whole", "dropped_split"):
        (pipeline.Session & landed[name]).delete(prompt=False)


@pytest.fixture(scope="module")
def built(sessions, tmp_path_factory):
    from wl_xsavefile.nwb.build import build

    return build(sessions["activation"], tmp_path_factory.mktemp("nwb-two-pieces"))


def _session_dir(key) -> Path:
    from wl_xsavefile.schema import ingest

    return Path((ingest.Ingestion & key).fetch1("session_dir"))


def _pieces(key):
    from wl_xsavefile.schema import eye

    return eye.session_pieces(key, _session_dir(key))


def _eye_errors(report: dict) -> list[str]:
    stages = ("EyeValidity", "EyeDetection", "SaccadeMainSequence", "EyeCalibration", "EyeQuality", "Agreement")
    return [error for error in report["errors"] if any(stage in error for stage in stages)]


def _crossing(rows, start: str, stop: str, bounds) -> list[dict]:
    return [row for row in rows if any(row[start] < bound < row[stop] for bound in bounds)]


def test_an_openiris_session_in_two_files_is_masked_detected_and_published(sessions, built):
    from wl_xsavefile.schema import detect, main_sequence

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
    from wl_xsavefile.schema import detect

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

    from wl_xsavefile.schema import eye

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


#: Not compared: the session's own key, and the paramsets' indices, which follow the order paramsets were
#: registered in the shared database (`_one_piece` reads the default paramsets by their params instead).
_NOT_COMPARED = ("subject", "session_datetime", "validity_paramset_idx", "paramset_idx")


def _one_piece(key) -> dict:
    """What `key`'s eye tables hold under the OpenIris default paramsets: `EyeValidity` with its runs, and
    Engbert-Kliegl's `EyeDetection` with its runs and sources. `exact` hashes every value but a finite float, in
    order, as text (a float's place marked `f`); `floats` holds each float column's count, sum and sum of
    magnitudes, for a comparison to a tolerance (Linux rounds floats otherwise in their last digits)."""
    from wl_xsavefile.schema import detect, paramset

    validity = {**key, "validity_paramset_idx": paramset.register("eye_validity", detect.default_validity_params())}
    detection = {**validity, "paramset_idx": detect.register_default_paramsets()["engbert_kliegl"]}
    tables = (("validity", detect.EyeValidity & validity, ("eye",)),
              ("validity_runs", detect.EyeValidity.Run & validity, ("eye", "run_index")),
              ("detection", detect.EyeDetection & detection, ("trace",)),
              ("detection_runs", detect.EyeDetection.Run & detection, ("trace", "run_index")),
              ("sources", detect.EyeDetection.Source & detection, ("trace", "source_index")))
    exact, floats = [], {}
    for name, table, order in tables:
        for row in table.to_dicts(order_by=order):
            kept = {column: value for column, value in sorted(row.items()) if column not in _NOT_COMPARED}
            for column, value in kept.items():
                if isinstance(value, float) and math.isfinite(value):
                    count, total, magnitude = floats.get(f"{name}.{column}", (0, 0.0, 0.0))
                    floats[f"{name}.{column}"] = (count + 1, total + value, magnitude + abs(value))
            exact.append([name, {column: "f" if isinstance(value, float) and math.isfinite(value) else str(value)
                                 for column, value in kept.items()}])
    return {"exact": hashlib.sha256(json.dumps(exact).encode()).hexdigest(),
            "floats": {name: list(value) for name, value in sorted(floats.items())}}


def test_one_piece_is_what_it_was(sessions):
    """The twin in one file: its rows as they were before a session could have several pieces (`ONE_PIECE`)."""
    key = sessions["whole"]
    assert len(_pieces(key)) == 1
    now = _one_piece(key)
    assert now["exact"] == ONE_PIECE["exact"], now
    assert set(now["floats"]) == set(ONE_PIECE["floats"]), now
    for column, (count, total, magnitude) in ONE_PIECE["floats"].items():
        assert now["floats"][column][0] == count, (column, now)
        assert now["floats"][column][1:] == pytest.approx([total, magnitude], rel=1e-9, abs=1e-9), (column, now)


def test_detector_agreement_matches_events_piece_by_piece(sessions, monkeypatch):
    """`DetectorAgreement` scores each piece's events alone (`event_f1`'s `pieces`), the pieces' rows those
    `eye.session_pieces` concatenates, as the detections were."""
    from wl_xsavefile.eye.detect import consensus as metrics
    from wl_xsavefile.schema import consensus

    key = sessions["split"]
    rows = [placed.rows for placed in _pieces(key)]
    assert len(rows) == 2

    seen = []
    scored = metrics.event_f1
    monkeypatch.setattr(metrics, "event_f1", lambda *args: seen.append(args[4]) or scored(*args))
    (consensus.DetectorAgreement & key).delete(prompt=False, part_integrity="cascade")
    consensus.DetectorAgreement.populate(key)
    assert consensus.DetectorAgreement & key
    assert seen and all(pieces == rows for pieces in seen)


def test_detector_agreement_is_written_where_frames_were_dropped(sessions, monkeypatch):
    """A dropped frame is a hole in the frame counter: `core.Segment.n_samples` counts it, the piece's rows do
    not. `DetectorAgreement` reads the pieces' rows from `session_pieces`, as the detections were concatenated,
    so a session with dropped frames, in one piece or two, is scored, and in one piece as it always was."""
    from wl_xsavefile.eye.detect import consensus as metrics
    from wl_xsavefile.schema import consensus, core, detect

    for name, n_pieces in (("dropped_whole", 1), ("dropped_split", 2)):
        key = sessions[name]
        pieces = _pieces(key)
        assert len(pieces) == n_pieces
        segments = (core.Segment & key & {"system": OPENIRIS_SYSTEM}).to_dicts(order_by="start_s")
        assert all(segment["n_samples"] > placed.rows.stop - placed.rows.start
                   for segment, placed in zip(segments, pieces, strict=True)), "each piece has a hole"
        assert set((detect.EyeDetection & key).to_arrays("status")) == {"computed"}
        assert len(consensus.DetectorAgreement & key) == len(consensus.DetectorAgreement & sessions["whole"]), name

    # One piece: what the code before pieces stored, `event_f1` over the whole trace.
    key = sessions["dropped_whole"]
    order = list(consensus.DetectorAgreement.primary_key)
    now = (consensus.DetectorAgreement & key).to_dicts(order_by=order)
    scored = metrics.event_f1
    monkeypatch.setattr(metrics, "event_f1", lambda a, b, mask, tolerance, pieces=None: scored(a, b, mask, tolerance))
    (consensus.DetectorAgreement & key).delete(prompt=False, part_integrity="cascade")
    consensus.DetectorAgreement.populate(key)
    assert (consensus.DetectorAgreement & key).to_dicts(order_by=order) == now


def test_pieces_at_two_rates_are_refused_in_words(sessions, tmp_path_factory, monkeypatch):
    """Each stage reads one rate. Pieces at two refuse the mask, the detection, the calibration and the file, each
    in the same words. Last in this file: it deletes the `split` session's eye tables."""
    from wl_xsavefile.eye.ohdpi import read_ohdpi
    from wl_xsavefile.eye.piece import OhdpiPiece
    from wl_xsavefile.nwb.build import build
    from wl_xsavefile.schema import detect, eye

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


# --- wl-xeyes' pieces, from its version-1 goldens ----------------------------------------------------------------


def _published_row_for_row(key, session_dir, segments, folder) -> None:
    """The session's eye as its file holds it, gathered and written by the builder's own functions, then read back:
    in a file of several pieces every row of `eye_marks` is the gaze sample beside it, and no two pieces' rows
    change places."""
    import datetime

    from pynwb import NWBHDF5IO, NWBFile

    from wl_xsavefile.nwb.eye import MARK_COLUMNS, add_eye_series, add_xeyes_tables
    from wl_xsavefile.eye.xeyes import read_xeyes
    from wl_xsavefile.nwb.gather import BlockSet, _eye
    from wl_xsavefile.schema import detect

    (validity_idx,) = set((detect.CoarseValidity & key).to_arrays("validity_paramset_idx").tolist())
    whole = BlockSet([(segments[0]["start_s"] - 1.0, segments[-1]["end_s"] + 1.0)])
    found = _eye(key, session_dir, whole, validity_idx, {})
    nwb = NWBFile("two long pieces", "two-long-pieces", datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc))
    added = found["xeyes"]
    add_eye_series(nwb, found["times"], found["gaze"], found["pupil"], found["system"], coarse=added["coarse"])
    add_xeyes_tables(nwb, found["times"], added["marks"], added["calibration_coarse"], added["validity_coarse"],
                     added["pieces"])
    with NWBHDF5IO(str(folder / "pieces.nwb"), "w") as io:
        io.write(nwb)
    pieces = [piece for recording in read_xeyes(session_dir / XEYES_SYSTEM) for piece in recording.pieces()]
    n_rows = sum(piece.n_rows for piece in pieces)
    with NWBHDF5IO(str(folder / "pieces.nwb"), "r") as io:
        behavior = io.read().processing["behavior"]
        for eye in EYES:
            gaze = behavior["EyeTracking"][f"gaze_{eye}"]
            marks = behavior[f"eye_marks_{eye}"].to_dataframe()
            assert len(marks) == len(gaze.data) == n_rows
            assert np.array_equal(marks["timestamp"], gaze.timestamps[:])
            assert np.array_equal(marks[[name for name, _what in MARK_COLUMNS]],
                                  np.concatenate([piece.marks(eye) for piece in pieces]))


def test_coarse_validity_and_calibration_run_per_piece(dj_conn, prefix, tmp_path_factory, monkeypatch):
    """wl-xeyes' three pieces in two recordings, as its version-1 golden writes them, landed as one session with a
    coarse map of their own (`CoarseCalibration`, inserted: the golden carries no sync box to decode dots from):
    `CoarseValidity` masks each piece alone, so none of its runs crosses from one into the next, and each
    calibration window resolves to rows of the piece holding it, counted from that piece's own first row."""
    import shutil
    import types

    from tests.identities import new_animal
    from tests.schema.test_eye_populate import _land
    from wl_xsavefile import daemon
    from wl_xsavefile.eye import span as span_module
    from wl_xsavefile.eye.gaze import hold_inputs
    from wl_xsavefile.eye.xeyes import read_xeyes
    from wl_xsavefile.schema import core, detect, eye, pipeline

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
        eye.EyeCalibration.insert([{**key, "eye": eye_value, **fitted} for eye_value in EYES],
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
        _published_row_for_row(key, session_dir, segments, tmp_path_factory.mktemp("nwb-two-long-pieces"))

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


def test_overlapping_pieces_are_refused_in_words(sessions, tmp_path_factory):
    """Pieces are concatenated in `start_s` order, so one starting before the last has ended has no place there:
    `session_pieces` raises in words, and the mask, the detection, the calibration and the file refuse in them.
    Last in this file: it moves the second piece's start, and puts it back."""
    from wl_xsavefile.nwb.build import build
    from wl_xsavefile.schema import core, detect, eye

    key = sessions["split"]
    first, second = (core.Segment & key & {"system": OPENIRIS_SYSTEM}).to_dicts(order_by="start_s")
    moved = first["end_s"] - 0.5
    words = (f"eye pieces overlap: {second['segment_id']} starts at {moved:.6f} s, before {first['segment_id']} "
             f"ends at {first['end_s']:.6f} s")
    second_key = {name: second[name] for name in core.Segment.primary_key}
    core.Segment.update1({**second_key, "start_s": moved})
    try:
        with pytest.raises(ValueError, match="^eye pieces overlap: ") as raised:
            _pieces(key)
        assert str(raised.value) == words

        result = build(sessions["activation"], tmp_path_factory.mktemp("nwb-overlap"))
        assert (result.status, result.reason) == ("refused", words)

        (detect.EyeDetection & key).delete(prompt=False, part_integrity="cascade")
        (detect.EyeValidity & key).delete(prompt=False)
        detect.EyeValidity.populate(key)
        detect.EyeDetection.populate(key)
        assert {(row["status"], row["reason"]) for row in (detect.EyeValidity & key).to_dicts()} == {
            ("refused", words)}
        assert {(row["status"], row["reason"]) for row in (detect.EyeDetection & key).to_dicts()} == {
            ("refused", words)}

        (eye.EyeCalibration & key).delete(prompt=False)
        eye.EyeCalibration.populate(key)
        assert {(row["calibration_source"], row["reason"]) for row in (eye.EyeCalibration & key).to_dicts()} == {
            ("refused", words)}
    finally:
        core.Segment.update1({**second_key, "start_s": second["start_s"]})
