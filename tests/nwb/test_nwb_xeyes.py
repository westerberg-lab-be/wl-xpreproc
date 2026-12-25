"""A wl-xeyes session, published (design spec `2026-12-19-xeyes-reader-design.md` section 9): its file is the
newest layout. Each eye's pupil is wl-xeyes' `pupil_mm`, and each eye's marks, live and judged, are a table
beside its validity table, one row per gaze sample. `coarse` (pupil - P1) is published raw, in pixels, and
calibrated, in degrees, with its own validity and calibration tables. The pieces and the gaps between them are
an interval table. The notes carry the barcode cross-check, the recording's notes and "session over".

An OpenIris file changes only in its layout number: `tests/schema/test_nwb_frozen_rebuild.py` holds every frozen
file of an earlier layout to that, dataset by dataset."""

from __future__ import annotations

import datetime
import shutil
from pathlib import Path

import h5py
import numpy as np
import pytest

from tests.identities import new_animal
from tests.nwb.test_nwb_kiosk import _every_string
from tests.xeyes_goldens import GOLDEN
from wl_xsavefile.contracts.paths import XEYES_SYSTEM
from wl_xsavefile.nwb.layout import LAYOUT

EYES = ("left", "right")
MARK_COLUMNS = ("timestamp", "live_fine", "judged_fine", "live_coarse", "judged_coarse")
MARK_TABLE = "0 good, 1 blink, 2 P1 lost, 3 P4 lost, 4 pupil lost, 5 late, 6 not believable, 7 no image"


@pytest.fixture(scope="module")
def daemon_module(dj_conn, prefix):
    from wl_xsavefile import daemon

    daemon.activate_all(prefix=prefix)
    return daemon


@pytest.fixture(scope="module")
def xeyes_file(daemon_module, prefix, tmp_path_factory):
    """A synthetic wl-xeyes session's file (`frozen_cases.xeyes_session`): its build result, the session's key
    and the activation."""
    from tests.schema.frozen_cases import xeyes_session
    from wl_xsavefile.nwb.build import build

    session = new_animal().session()
    key, activation = xeyes_session(daemon_module, prefix, tmp_path_factory, f"{session.subject}-xeyes",
                                    session.subject, session.session_id, session.session_datetime)
    result = build(activation, tmp_path_factory.mktemp("xeyes-nwb"))
    assert result.status == "written", (result.reason, result.findings)
    return result, key, activation


def test_a_session_whose_only_eye_piece_is_refused_is_held_at_tier_d(daemon_module, prefix, tmp_path_factory):
    """The owner's ruling of 2026-12-20: a refused wl-xeyes piece holds the session at tier D, and no file is
    built, until a person can waive the eye recording (a later branch). The piece is refused by the reader
    itself: a good mark with no number beside it."""
    from tests.schema.frozen_cases import xeyes_session
    from wl_xsavefile.nwb.build import build
    from wl_xsavefile.schema import core, pipeline, timebase
    from wl_xsavefile.timebase import segments

    session = new_animal().session()
    key, activation = xeyes_session(daemon_module, prefix, tmp_path_factory, f"{session.subject}-xeyes-refused",
                                    session.subject, session.session_id, session.session_datetime,
                                    xeyes_edits=(("left_fine_x", 10, 11, float("nan")),))
    try:
        assert not len(core.Segment & key & {"system": XEYES_SYSTEM})
        assert [(row["file_path"], row["reason"]) for row in
                (core.RejectedSegment & key & {"system": XEYES_SYSTEM}).to_dicts()] == [("1/0", segments.XEYES_REFUSED)]
        assert (timebase.TimingProvenance & key).fetch1("tier") == "D"
        result = build(activation, tmp_path_factory.mktemp("xeyes-refused-nwb"))
        assert (result.status, result.path, result.reason) == (
            "refused", None, "timing tier D: no trustworthy session time")
    finally:
        (pipeline.Session & key).delete(prompt=False)


def _session_dir(key) -> Path:
    from wl_xsavefile.schema import ingest

    return Path((ingest.Ingestion & key).fetch1("session_dir"))


def _kept(key, stamps: np.ndarray):
    """The session's pieces, and which of their rows (end to end) the file keeps: those whose session time is
    one of its gaze timestamps."""
    from wl_xsavefile.schema import eye

    pieces = eye.session_pieces(key, _session_dir(key))
    times = eye.session_row_times(pieces)
    kept = np.isin(times, stamps)
    assert kept.sum() == len(stamps)
    return pieces, kept


def _colnames(group: h5py.Group) -> list[str]:
    return [name.decode() if isinstance(name, bytes) else str(name) for name in group.attrs["colnames"]]


def _text(value) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def test_an_xeyes_file_has_its_marks_coarse_and_pieces(xeyes_file):
    """`eye_marks_{eye}` beside `eye_validity_{eye}`, its four named uint8 columns and the gaze's own timestamps,
    one row per gaze sample; the pupil in mm; coarse raw and calibrated with its validity and calibration; and the
    pieces. The file matches its layout's declaration."""
    from wl_xsavefile.eye.calibration import apply_map
    from wl_xsavefile.nwb.eye import CALIBRATION_FIELDS
    from wl_xsavefile.nwb.read import layout_of
    from wl_xsavefile.nwb.read_layouts.declared import findings, load
    from wl_xsavefile.schema import core
    from wl_xsavefile.schema import eye as eye_schema

    result, key, _activation = xeyes_file
    assert layout_of(result.path) == LAYOUT == 4
    assert findings(result.path, load(LAYOUT)) == []
    with h5py.File(result.path, "r") as handle:
        behavior = handle["processing/behavior"]
        stamps = behavior["EyeTracking/gaze_left/timestamps"][:]
        pieces, kept = _kept(key, stamps)
        for eye in EYES:
            assert f"eye_validity_{eye}" in behavior
            marks = behavior[f"eye_marks_{eye}"]
            assert _colnames(marks) == list(MARK_COLUMNS)
            np.testing.assert_array_equal(marks["timestamp"][:], stamps)
            expected = np.concatenate([one.piece.marks(eye) for one in pieces])[kept]
            for k, name in enumerate(MARK_COLUMNS[1:]):
                assert marks[name].dtype == np.uint8, name
                np.testing.assert_array_equal(marks[name][:], expected[:, k])
                assert MARK_TABLE in _text(marks[name].attrs["description"]), name

            pupil = behavior[f"PupilTracking/pupil_{eye}"]
            assert pupil["data"].shape == (len(stamps), 1)
            assert _text(pupil["data"].attrs["unit"]) == "mm"
            said = _text(pupil.attrs["description"])
            assert "long axis" in said and "uncalibrated" not in said

            raw = behavior[f"EyeTracking/coarse_raw_{eye}"]
            assert _text(raw["data"].attrs["unit"]) == "pixels"
            coarse = np.concatenate([one.piece.coarse(eye) for one in pieces])[kept]
            np.testing.assert_array_equal(raw["data"][:], coarse.astype(np.float32))
            np.testing.assert_array_equal(raw["timestamps"][:], stamps)

            gaze = behavior[f"EyeTracking/gaze_coarse_{eye}"]
            assert _text(gaze["data"].attrs["unit"]) == "degrees"
            row = (eye_schema.CoarseCalibration & {**key, "eye": eye}).fetch1()
            mapped = apply_map(eye_schema._map_from_row(row), coarse)
            assert np.allclose(gaze["data"][:], mapped, rtol=1e-5, atol=1e-4, equal_nan=True)

            validity = behavior[f"validity_coarse_{eye}"]
            assert _colnames(validity) == ["start_time", "stop_time", "label"]
            assert {_text(label) for label in validity["label"][:]} <= {"blink", "invalid", "lost"}

        calibration = behavior["calibration_coarse"]
        assert _colnames(calibration) == ["eye", *CALIBRATION_FIELDS]
        assert [_text(eye) for eye in calibration["eye"][:]] == list(EYES)
        stored = {row["eye"]: row for row in (eye_schema.CoarseCalibration & key).to_dicts()}
        assert [_text(source) for source in calibration["calibration_source"][:]] == [
            stored[eye]["calibration_source"] for eye in EYES]

        table = behavior["eye_pieces"]
        assert _colnames(table) == ["start_time", "stop_time", "kind", "segment_id"]
        (segment,) = (core.Segment & key & {"system": XEYES_SYSTEM}).to_dicts()
        assert table["start_time"][:].tolist() == [segment["start_s"]]
        assert table["stop_time"][:].tolist() == [segment["end_s"]]
        assert [_text(kind) for kind in table["kind"][:]] == ["piece"]
        assert [_text(name) for name in table["segment_id"][:]] == [segment["segment_id"]]


def test_the_declared_pupil_calls_neither_form_uncalibrated():
    """The review of task 14 (I4): wl-xeyes' pupil is in millimetres, so the published contract's pupil, which
    covers both forms, says nothing of calibration; only OpenIris's form says its pixels are uncalibrated."""
    from wl_xsavefile.nwb.read_layouts.declared import load

    (pupil,) = [entry for path, entry in load(LAYOUT)["objects"].items()
                if path.endswith("/PupilTracking/pupil_{eye}")]
    openiris, xeyes = pupil["forms"]

    assert "uncalibrated" not in pupil["means"]
    assert "uncalibrated" not in xeyes["means"] and xeyes["unit"] == "mm"
    assert "uncalibrated" in openiris["means"] and openiris["unit"] == "pixels"


def test_the_reader_reads_the_pupil_in_mm(xeyes_file):
    """The newest layout's branch reads wl-xeyes' pupil as it is written: one column, `pupil_mm`, in mm."""
    from wl_xsavefile.nwb.read import read_series, read_session

    result, _key, _activation = xeyes_file
    session = read_session(result.path)
    for eye in EYES:
        info = session.series[f"pupil_{eye}"]
        assert (info.columns, info.units) == (("pupil_mm",), ("mm",))
        series = read_series(result.path, f"pupil_{eye}")
        assert series.values.shape == (info.n_samples, 1) and series.layout == LAYOUT


def test_eye_pieces_names_each_piece_and_each_gap():
    """Each piece from its own `core.Segment`, and each gap between two pieces, in session seconds; pieces that
    meet have no gap between them."""
    from wl_xsavefile.nwb.gather import eye_piece_rows

    segments = [{"segment_id": "1/0", "start_s": 0.5, "end_s": 5.0},
                {"segment_id": "2/0", "start_s": 7.25, "end_s": 9.0},
                {"segment_id": "2/1", "start_s": 9.0, "end_s": 10.0}]

    assert eye_piece_rows(segments) == [(0.5, 5.0, "piece", "1/0"), (5.0, 7.25, "gap", ""),
                                        (7.25, 9.0, "piece", "2/0"), (9.0, 10.0, "piece", "2/1")]


def test_the_cross_check_is_in_the_notes(xeyes_file):
    """Each piece's barcode cross-check (`timebase.XeyesCrossCheck`) is a note, in its words."""
    from wl_xsavefile.schema import timebase

    result, key, _activation = xeyes_file
    (row,) = (timebase.XeyesCrossCheck & key).to_dicts()
    assert row["within"]
    note = (f"eye piece {row['segment_id']}: wl-xeyes' promised times ({row['n_rows']} rows) agree with the "
            f"barcode within {row['max_residual_us'] / 1000:.3f} ms")

    assert note in result.description["notes"]


def test_a_cross_check_outside_its_bound_or_with_too_few_rows_says_so():
    from wl_xsavefile.nwb.gather import cross_check_note

    assert cross_check_note({"segment_id": "1/0", "n_rows": 300, "max_residual_us": 2500.0, "bound_us": 2000.0,
                             "within": 0}) == (
        "eye piece 1/0: wl-xeyes' promised times (300 rows) differ by up to 2.500 ms, beyond the bound 2.000 ms: "
        "a warning, not used for timing")
    assert cross_check_note({"segment_id": "2/0", "n_rows": 300, "max_residual_us": 12.0, "bound_us": 2000.0,
                             "within": 1}) == (
        "eye piece 2/0: wl-xeyes' promised times (300 rows) agree with the barcode within 0.012 ms")
    assert cross_check_note({"segment_id": "1/1", "n_rows": 1, "max_residual_us": None, "bound_us": 2000.0,
                             "within": None}) == (
        "eye piece 1/1: wl-xeyes' promised times (1 rows) are too few to check against the barcode")


def test_the_recording_notes_and_session_over_are_in_the_notes():
    """Each `core.EyeRecordingNote`'s text, where it names a place with the place; and, with `session_over`,
    that the session's record says it is over. Nothing says who said so."""
    from wl_xsavefile.nwb.gather import xeyes_notes

    notes = xeyes_notes([], [{"note_code": "not_closed", "note_where": "recording 2",
                              "note_text": "not closed: the recording stopped without its end, before the first row"},
                             {"note_code": "rate_off", "note_where": "", "note_text": "the fitted rate is off"}],
                        over=True)

    assert notes == ["wl-xeyes, recording 2: not closed: the recording stopped without its end, before the first row",
                     "wl-xeyes: the fitted rate is off",
                     "the session's record says it is over"]
    assert xeyes_notes([], [], over=False) == []


def test_session_over_is_read_from_wl_xeyes_folder(xeyes_file, tmp_path):
    """Spec section 15.11: the `deeper` golden's recording has wl-xcon's `session_over` line, so a wl-xeyes
    session whose `xeyes/` folder is it says it is over; who said so (`who` in the line) is never read or
    published."""
    from wl_xsavefile.nwb.gather import SESSION_OVER_NOTE, _xeyes_notes

    _result, key, _activation = xeyes_file
    session_dir = tmp_path / "session"
    shutil.copytree(GOLDEN["deeper"], session_dir / XEYES_SYSTEM)

    notes = _xeyes_notes(key, session_dir)

    assert notes[-1] == SESSION_OVER_NOTE and notes.count(SESSION_OVER_NOTE) == 1
    assert not [note for note in notes if "console" in note or "who" in note]


def test_an_openiris_session_has_no_wl_xeyes_notes(dj_conn, prefix, tmp_path):
    """The review of task 14 (I3): landing records an `xeyes/` folder holding only `recordings.json` beside
    OpenIris's data, and the session is OpenIris's. Its file says nothing of wl-xeyes, even where that folder
    also holds a `session_over.json`: the notes are gated on the session's eye pieces, as
    `eye.CoarseCalibration.key_source` is."""
    from wl_xsavefile.eye.xeyes import session_over
    from wl_xsavefile.nwb.gather import _xeyes_notes
    from wl_xsavefile.schema import core, detect, timebase

    core.activate(prefix=prefix)
    timebase.activate(prefix=prefix)
    detect.activate(prefix=prefix)
    xeyes_dir = tmp_path / "session" / XEYES_SYSTEM
    xeyes_dir.mkdir(parents=True)
    shutil.copyfile(GOLDEN["deeper"] / "recordings.json", xeyes_dir / "recordings.json")
    (xeyes_dir / "session_over.json").write_text('{"after": null}', encoding="utf-8")
    openiris = {"subject": "nobody", "session_datetime": datetime.datetime(2001, 1, 1, 9)}

    assert session_over(xeyes_dir)
    assert _xeyes_notes(openiris, xeyes_dir.parent) == []


def test_no_person_is_named_in_the_file(xeyes_file):
    """Every string in the file, and in its description: no home folder, no session folder (a test's names the
    account it ran as), no account name, and no word of who ended the session."""
    import getpass
    import json

    result, key, _activation = xeyes_file
    strings = _every_string(result.path) + [json.dumps(result.description)]
    forbidden = [str(Path.home()), str(_session_dir(key)), "pytest-of-", getpass.getuser()]

    assert strings
    assert not [(word, text) for text in strings for word in forbidden if word in text]


def test_a_missing_coarse_map_or_mask_is_noted_never_an_error(xeyes_file, tmp_path_factory):
    """Task 11's ruling: an xeyes session's coarse calibration or mask can be absent where fine refused. The file
    waits for them while they are due, and built without them writes what exists and names the absence. **Runs
    last**: it deletes the module's session's coarse rows."""
    from wl_xsavefile.nwb.build import build
    from wl_xsavefile.nwb.gather import readiness
    from wl_xsavefile.nwb.read_layouts.declared import findings, load
    from wl_xsavefile.schema import detect
    from wl_xsavefile.schema import eye as eye_schema

    _result, key, activation = xeyes_file
    (detect.CoarseValidity.Run & key).delete_quick()
    (detect.CoarseValidity & key).delete_quick()
    assert readiness(activation).startswith("waiting on CoarseValidity")
    masked = build(activation, tmp_path_factory.mktemp("xeyes-no-coarse-mask"))
    assert masked.status == "written", (masked.reason, masked.findings)
    assert findings(masked.path, load(LAYOUT)) == []
    with h5py.File(masked.path, "r") as handle:
        behavior = handle["processing/behavior"]
        assert not [name for name in behavior if name.startswith("validity_coarse_")]
        assert "calibration_coarse" in behavior and "EyeTracking/gaze_coarse_left" in behavior
    for eye in EYES:
        assert (f"wl-xeyes' coarse signal (pupil - P1) of the {eye} eye has no mask, so the file has no "
                f"validity_coarse_{eye}: see the fine mask's refusal") in masked.description["notes"]

    (eye_schema.CoarseCalibration.BlockResidual & key).delete_quick()
    (eye_schema.CoarseCalibration & key).delete_quick()
    assert readiness(activation).startswith("waiting on CoarseCalibration")
    bare = build(activation, tmp_path_factory.mktemp("xeyes-no-coarse-map"))
    assert bare.status == "written", (bare.reason, bare.findings)
    assert findings(bare.path, load(LAYOUT)) == []
    with h5py.File(bare.path, "r") as handle:
        behavior = handle["processing/behavior"]
        assert "calibration_coarse" not in behavior and "EyeTracking/gaze_coarse_left" not in behavior
        assert "EyeTracking/coarse_raw_left" in behavior and "eye_marks_left" in behavior
    assert ("wl-xeyes' coarse signal (pupil - P1) has no calibration, so the file has no calibration_coarse, "
            "gaze_coarse or validity_coarse: see the fine calibration's refusal") in bare.description["notes"]
