"""wl-xeyes' files, read by column name and cut into pieces (design spec
2026-12-19-xeyes-reader-design.md sections 7.1, 8 and 15.1-15.2).

Every claim about what a recording holds is tested on wl-xeyes' own goldens,
as wl-xeyes wrote them. A fault no golden holds is made in a copy under
`tmp_path`, from a golden, one column at a time: those are inputs to a rule,
never a stand-in for a golden that does not exist yet. What waits on
version 1's goldens is gated by `waits_on_v1`.
"""

from __future__ import annotations

import json
import shutil
import time
import tracemalloc
from collections import deque
from pathlib import Path

import numpy as np
import pytest

from tests.xeyes_goldens import GOLDEN, V1_CASES, WHAT, waits_on_v1
from wl_xpreproc.contracts.paths import XEYES_SYSTEM
from wl_xpreproc.eye import xeyes
from wl_xpreproc.eye.ohdpi import FrameGap
from wl_xpreproc.eye.xeyes import (
    BARCODE_UNKNOWN,
    CLOCK_TRUSTED,
    DOUBTED_NS,
    FORMAT,
    LAB_IS_ARRIVAL,
    LEVEL_TOLERANCE,
    NOTE_CODES,
    READ_VERSIONS,
    RECORDINGS_FORMAT,
    REQUIRED_COLUMNS,
    SETTLE_IMAGES,
    Mark,
    Note,
    PieceRefused,
    XeyesPiece,
    XeyesUnreadable,
    camera_holes,
    open_recording,
    piece_holes,
    read_xeyes,
    session_over,
    whole_rows,
)

EYES = ("left", "right")


def _piece(rate: str) -> XeyesPiece:
    (piece,) = open_recording(GOLDEN[rate] / "1").pieces()
    return piece


def _copy(tmp_path: Path, source: Path, number: int = 1) -> Path:
    """A golden recording's folder copied to `tmp_path/xeyes/<number>`."""
    folder = tmp_path / "xeyes" / str(number)
    shutil.copytree(source, folder)
    return folder


def _rows(folder: Path) -> np.ndarray:
    """The copy's rows, decoded, to be changed and written back with `_write`."""
    return np.fromfile(folder / "live.bin", dtype=open_recording(folder).rows.dtype)


def _write(folder: Path, rows: np.ndarray) -> None:
    rows.tofile(folder / "live.bin")


def _about(folder: Path) -> dict:
    return json.loads((folder / "live.json").read_text())


def _set_about(folder: Path, about: dict) -> None:
    (folder / "live.json").write_text(json.dumps(about))


def _add_events(folder: Path, *events: dict) -> None:
    with (folder / "events.jsonl").open("a") as file:
        for event in events:
            file.write(json.dumps(event) + "\n")


# --- The constants other tasks build on --------------------------------------------------------------


def test_the_constants_are_wl_xeyes():
    """X:181 numbers `sample_flags`' bits, X:71 the marks, P:39 the doubted second."""
    assert (FORMAT, RECORDINGS_FORMAT, READ_VERSIONS) == ("xeyes-files", "xeyes-recordings", frozenset({0}))
    assert (CLOCK_TRUSTED, LAB_IS_ARRIVAL, DOUBTED_NS, BARCODE_UNKNOWN) == (2, 4, 1_000_000_000, 2)
    assert [(m.name, int(m)) for m in Mark] == [
        ("GOOD", 0), ("BLINK", 1), ("P1_LOST", 2), ("P4_LOST", 3),
        ("PUPIL_LOST", 4), ("LATE", 5), ("NOT_BELIEVABLE", 6), ("NO_IMAGE", 7),
    ]
    assert NOTE_CODES == frozenset({
        "session_null", "recording_missing", "recording_empty", "not_closed", "cut_row", "rows_lost",
        "lost_while_recording", "exposure_after_arrival", "rate_off", "piece_refused", "events_damaged",
    })
    assert (SETTLE_IMAGES, LEVEL_TOLERANCE) == (5, 0.25)
    assert XeyesPiece.system == XEYES_SYSTEM


# --- Columns by name ---------------------------------------------------------------------------------


def test_columns_are_taken_by_name():
    recording = open_recording(GOLDEN["1000"] / "1")
    columns = recording.about["rows"]["columns"]

    assert isinstance(recording.rows, np.memmap)
    assert list(recording.rows.dtype.names) == [c["name"] for c in columns]
    assert recording.rows.dtype.itemsize == 440
    assert all(recording.rows.dtype.fields[c["name"]][1] == c["offset"] for c in columns)
    assert recording.rows.dtype["reserved"].shape == (5,)


def test_a_wider_row_reads_the_same_columns(tmp_path):
    """A later row size, `improved/`'s 448 bytes say, reads the same (spec section 3's anti-goal)."""
    folder = _copy(tmp_path, GOLDEN["500"] / "1")
    rows = _rows(folder)
    about = _about(folder)
    wide = np.zeros(len(rows), dtype=np.dtype({"names": ["row", "more"], "formats": [("V440"), "<u8"],
                                               "offsets": [0, 440], "itemsize": 448}))
    wide["row"] = rows.view("V440")
    wide["more"] = 7
    wide.tofile(folder / "live.bin")
    about["rows"]["bytes"] = 448
    about["rows"]["columns"].append({"name": "more", "type": "u64", "offset": 440})
    _set_about(folder, about)

    recording = open_recording(folder)
    piece = recording.pieces()[0]

    assert recording.rows.dtype.itemsize == 448 and recording.cut_bytes == 0
    assert (recording.rows["more"] == 7).all()
    golden = _piece("500")
    for eye in EYES:
        np.testing.assert_array_equal(piece.fine(eye), golden.fine(eye))
    np.testing.assert_array_equal(piece.offsets(), golden.offsets())


def test_another_format_or_version_is_unreadable(tmp_path):
    folder = _copy(tmp_path, GOLDEN["500"] / "1")
    about = _about(folder)

    _set_about(folder, {**about, "version": 99})
    with pytest.raises(XeyesUnreadable, match="version 99"):
        open_recording(folder)

    _set_about(folder, {**about, "format": "xeyes-improved"})
    with pytest.raises(XeyesUnreadable, match="xeyes-improved"):
        open_recording(folder)


def test_a_missing_column_is_unreadable(tmp_path):
    folder = _copy(tmp_path, GOLDEN["500"] / "1")
    about = _about(folder)
    about["rows"]["columns"] = [c for c in about["rows"]["columns"] if c["name"] != "right_judged_fine_mark"]
    _set_about(folder, about)

    with pytest.raises(XeyesUnreadable, match="right_judged_fine_mark"):
        open_recording(folder)


def test_every_required_column_is_named_in_every_golden():
    assert len(REQUIRED_COLUMNS) == 11 + 2 * 16
    for name in ("1000", "500", "killed", "deeper"):
        for recording in read_xeyes(GOLDEN[name]):
            assert set(REQUIRED_COLUMNS) <= set(recording.rows.dtype.names)


def test_a_folder_without_live_json_is_unreadable(tmp_path):
    (tmp_path / "1").mkdir()
    with pytest.raises(XeyesUnreadable, match="live.json"):
        open_recording(tmp_path / "1")


def test_an_unknown_column_type_is_unreadable(tmp_path):
    folder = _copy(tmp_path, GOLDEN["500"] / "1")
    about = _about(folder)
    about["rows"]["columns"][0]["type"] = "q64"
    _set_about(folder, about)

    with pytest.raises(XeyesUnreadable, match="q64"):
        open_recording(folder)


def test_whole_rows_and_the_cut_bytes(tmp_path):
    assert whole_rows(881, 440) == (2, 1)
    assert whole_rows(880, 440) == (2, 0)
    assert whole_rows(0, 440) == (0, 0)

    folder = _copy(tmp_path, GOLDEN["killed"] / "1")
    with (folder / "live.bin").open("ab") as file:
        file.write(bytes(37))
    recording = open_recording(folder)

    assert (len(recording.rows), recording.cut_bytes) == (168, 37)
    assert [p.n_rows for p in recording.pieces()] == [168]
    assert [(n.code, n.where) for n in recording.notes()] == [("not_closed", "recording 1"), ("cut_row", "recording 1")]
    assert recording.notes()[1].text == "live.bin: cut 37 bytes into row 168"


# --- Recordings and pieces ---------------------------------------------------------------------------


def test_the_1000_golden_is_one_piece_of_2000_rows():
    (piece,) = open_recording(GOLDEN["1000"] / "1").pieces()
    assert (piece.segment_id, piece.n_rows, piece.fs_hz) == ("1/0", 2000, 1000.0)
    assert (piece.offsets() == np.arange(2000)).all() and piece.frame_gaps() == ()
    assert piece.offsets().dtype == np.int64


def test_the_500_golden_is_one_piece_of_1000_rows():
    (piece,) = open_recording(GOLDEN["500"] / "1").pieces()
    assert (piece.segment_id, piece.n_rows, piece.fs_hz) == ("1/0", 1000, 500.0)
    assert (piece.offsets() == np.arange(1000)).all() and piece.frame_gaps() == ()


def test_killed_is_two_recordings_and_the_first_is_noted_not_closed():
    first, second = read_xeyes(GOLDEN["killed"])
    assert [p.n_rows for p in first.pieces()] == [168] and [p.n_rows for p in second.pieces()] == [400]
    assert [n.code for n in first.notes()] == ["not_closed"] and second.notes() == []
    assert (first.number, second.number, first.closed, second.closed) == (1, 2, False, True)
    assert [p.segment_id for p in (*first.pieces(), *second.pieces())] == ["1/0", "2/0"]
    assert first.notes()[0] == Note(
        "not_closed", "recording 1",
        "not closed: the recording stopped without its end, after pulse 5167 of run 1015568748",
    )


def test_a_recording_says_what_live_json_says():
    recording = open_recording(GOLDEN["1000"] / "1")
    assert (recording.number, recording.rate_hz, recording.session, recording.closed) == (1, 1000.0, "example-1000", True)
    assert recording.cut_bytes == 0
    assert [e["event"] for e in recording.events][:1] == ["opened"]
    assert open_recording(GOLDEN["deeper"] / "1").session is None


def test_the_whole_goldens_have_no_notes():
    for name in ("1000", "500", "deeper"):
        assert [r.notes() for r in read_xeyes(GOLDEN[name])] == [[]]


def test_read_xeyes_takes_numbered_folders_with_a_live_json_in_number_order(tmp_path):
    _copy(tmp_path, GOLDEN["killed"] / "2", number=10)
    _copy(tmp_path, GOLDEN["killed"] / "1", number=2)
    (tmp_path / "xeyes" / "3").mkdir()           # its program stopped before it began
    (tmp_path / "xeyes" / "07").mkdir()          # not a recording's name
    shutil.copy(GOLDEN["killed"] / "1" / "live.json", tmp_path / "xeyes" / "07" / "live.json")

    assert [r.folder.name for r in read_xeyes(tmp_path / "xeyes")] == ["2", "10"]


def test_a_piece_is_a_frozen_slice_of_its_recording():
    recording = open_recording(GOLDEN["500"] / "1")
    (piece,) = recording.pieces()
    assert (piece.recording, piece.restarts, piece.rows) == (recording, 0, slice(0, 1000))
    with pytest.raises(AttributeError):
        piece.restarts = 1  # type: ignore[misc]


def test_a_piece_hashes_alike_on_every_interpreter():
    """A frozen dataclass hashes its fields, and a `slice` is unhashable before 3.12."""
    recording = open_recording(GOLDEN["500"] / "1")
    (piece,) = recording.pieces()
    again = XeyesPiece(recording, 0, slice(0, 1000))
    assert hash(piece) == hash(again) and piece == again
    assert {piece: "1/0"}[again] == "1/0"
    assert hash(piece) != hash(XeyesPiece(recording, 0, slice(0, 999)))


# --- What a row says: marks, numbers, losses ---------------------------------------------------------


@pytest.mark.parametrize("rate", ["1000", "500"])
def test_the_marks_are_where_what_json_says(rate):
    piece, r = _piece(rate), int(rate) / 1000
    for eye, what in WHAT["eyes"].items():
        loss = piece.loss(eye)
        # Losses, the dropped image and the late image match what.json EXACTLY (spec section 15.5): no other row.
        a, b = what["p4_lost_ms"]
        assert np.flatnonzero(loss.feature_lost & ~loss.blink).tolist() == list(range(round(a * r), round(b * r)))
        assert np.flatnonzero(loss.unreadable).tolist() == [round(what["dropped_ms"] * r)]
        # Blinks only CONTAIN the shut interval: the marks start at the lid's closing (spec section 15.5).
        lo, hi = what["shut_ms"]
        assert loss.blink[round(lo * r):round(hi * r)].all()
        late = round(what["late_ms"] * r)
        assert not loss.lost[late] and np.isfinite(piece.fine(eye)[late]).all()
        assert np.flatnonzero(piece.marks(eye)[:, 0] == Mark.LATE).tolist() == [late]
        assert piece.marks(eye)[late, 1] == Mark.GOOD
        assert piece.fine(eye)[late, 0] == piece.recording.rows[f"{eye}_refused_fine_x"][late]


@pytest.mark.parametrize("rate", ["1000", "500"])
def test_a_number_is_there_exactly_where_the_judged_mark_is_good(rate):
    """`fine` is the live number where the live mark is good, else the late one where the judged mark is."""
    piece = _piece(rate)
    rows = piece.recording.rows
    for eye in EYES:
        for signal, loss in (("fine", piece.loss(eye)), ("coarse", piece.coarse_loss(eye))):
            values = getattr(piece, signal)(eye)
            usable = ~(loss.lost | loss.unreadable)
            assert values.shape == (piece.n_rows, 2) and values.dtype == np.float64
            assert (np.isfinite(values).all(axis=1) == usable).all()
            live = rows[f"{eye}_{signal}_mark"] == Mark.GOOD
            np.testing.assert_array_equal(values[live, 0], rows[f"{eye}_{signal}_x"][live])
            np.testing.assert_array_equal(values[live, 1], rows[f"{eye}_{signal}_y"][live])
            late = ~live & (rows[f"{eye}_judged_{signal}_mark"] == Mark.GOOD)
            np.testing.assert_array_equal(values[late, 1], rows[f"{eye}_refused_{signal}_y"][late])


@pytest.mark.parametrize("rate", ["1000", "500"])
def test_coarse_losses_follow_the_judged_coarse_mark(rate):
    piece, r = _piece(rate), int(rate) / 1000
    for eye, what in WHAT["eyes"].items():
        loss = piece.coarse_loss(eye)
        assert np.flatnonzero(loss.unreadable).tolist() == [round(what["dropped_ms"] * r)]
        lo, hi = what["shut_ms"]
        assert loss.blink[round(lo * r):round(hi * r)].all()
        judged = piece.marks(eye)[:, 3]
        assert (loss.blink == (judged == Mark.BLINK)).all()


def test_a_row_whose_image_did_not_come_is_a_counted_unreadable_row():
    """Spec section 15.2: it is a row, unusable as mark 7, never a FrameGap."""
    piece = _piece("1000")
    for eye, what in WHAT["eyes"].items():
        dropped = what["dropped_ms"]
        assert piece.recording.rows[f"{eye}_came"][dropped] == 0
        assert piece.marks(eye)[dropped].tolist() == [Mark.NO_IMAGE] * 4
        assert piece.loss(eye).unreadable[dropped] and piece.coarse_loss(eye).unreadable[dropped]
    assert piece.frame_gaps() == () and piece.offsets()[-1] == piece.n_rows - 1


_TABLE = {Mark.BLINK: "blink", Mark.P1_LOST: "feature_lost", Mark.P4_LOST: "feature_lost",
          Mark.PUPIL_LOST: "feature_lost", Mark.LATE: "unreadable", Mark.NOT_BELIEVABLE: "feature_lost",
          Mark.NO_IMAGE: "unreadable"}


@pytest.mark.parametrize("mark", list(_TABLE), ids=[m.name for m in _TABLE])
def test_each_judged_mark_is_one_kind_of_loss(tmp_path, mark):
    """Spec section 8's table, mark by mark: the goldens hold no 2, 4, 6, or judged 5."""
    folder = _copy(tmp_path, GOLDEN["500"] / "1")
    rows = _rows(folder)
    for name in ("fine_mark", "judged_fine_mark"):
        rows[f"left_{name}"][700] = mark
    rows["left_fine_x"][700] = rows["left_fine_y"][700] = np.nan
    _write(folder, rows)
    (piece,) = open_recording(folder).pieces()

    loss = piece.loss("left")
    kinds = {kind for kind in ("blink", "feature_lost", "unreadable") if getattr(loss, kind)[700]}
    assert kinds == {_TABLE[mark]}
    assert not np.isfinite(piece.fine("left")[700]).any()
    assert not piece.coarse_loss("left").lost[700] and not piece.coarse_loss("left").unreadable[700]


def test_a_row_whose_image_did_not_come_is_unreadable_whatever_its_marks_say(tmp_path):
    folder = _copy(tmp_path, GOLDEN["500"] / "1")
    rows = _rows(folder)
    rows["left_came"][700] = 0
    _write(folder, rows)
    (piece,) = open_recording(folder).pieces()

    assert piece.marks("left")[700].tolist() == [Mark.GOOD] * 4
    assert np.isfinite(piece.recording.rows["left_fine_x"][700])
    assert piece.loss("left").unreadable[700] and piece.coarse_loss("left").unreadable[700]
    # Spec section 15.12: where no image came there are no numbers, whatever the row holds.
    assert np.isnan(piece.fine("left")[700]).all() and np.isnan(piece.coarse("left")[700]).all()
    assert not piece.loss("right").unreadable[700] and np.isfinite(piece.fine("right")[700]).all()
    # No image measured the pupil either (Task 14's ruling, as section 15.12 for fine and coarse).
    assert np.isfinite(piece.recording.rows["left_pupil_mm"][700])
    assert np.isnan(piece.pupil("left")["pupil_mm"][700]) and np.isfinite(piece.pupil("right")["pupil_mm"][700])


def test_marks_are_live_and_judged_fine_then_coarse():
    piece = _piece("500")
    rows = piece.recording.rows
    for eye in EYES:
        marks = piece.marks(eye)
        assert marks.shape == (1000, 4) and marks.dtype == np.uint8
        for k, name in enumerate(("fine_mark", "judged_fine_mark", "coarse_mark", "judged_coarse_mark")):
            np.testing.assert_array_equal(marks[:, k], rows[f"{eye}_{name}"])


def test_pupil_is_pupil_mm_under_an_unprefixed_key():
    piece = _piece("500")
    for eye in EYES:
        assert piece.pupil_columns(eye) == ("pupil_mm",)
        pupil = piece.pupil(eye)
        assert set(pupil) == set(piece.pupil_columns(eye))
        assert pupil["pupil_mm"].dtype == np.float64
        np.testing.assert_array_equal(pupil["pupil_mm"], piece.recording.rows[f"{eye}_pupil_mm"])


def test_the_times_are_int64_copies_of_their_columns():
    piece = _piece("1000")
    rows = piece.recording.rows
    for method, column in (("mid_ns", "mid_ns"), ("mid_error_ns", "mid_error_ns"),
                           ("lab_ns", "lab_ns"), ("lab_error_ns", "lab_error_ns")):
        values = getattr(piece, method)()
        assert values.dtype == np.int64 and not isinstance(values, np.memmap)
        np.testing.assert_array_equal(values, rows[column].astype(np.int64))


# --- The barcode -------------------------------------------------------------------------------------


def test_the_barcode_bits_are_the_header_barcode():
    piece = _piece("1000")
    bits = piece.barcode_bits()
    assert bits.dtype == np.uint8
    np.testing.assert_array_equal(bits, piece.recording.rows["barcode"])
    assert set(np.unique(bits)) == {0, 1}


def test_an_inverted_line_inverts_the_bits(tmp_path):
    folder = _copy(tmp_path, GOLDEN["1000"] / "1")
    about = _about(folder)
    about["barcode"]["inverted"] = True
    _set_about(folder, about)

    (piece,) = open_recording(folder).pieces()
    np.testing.assert_array_equal(piece.barcode_bits(), 1 - _piece("1000").barcode_bits())


@waits_on_v1("barcode_unknown")
def test_a_header_barcode_of_two_stays_two_inverted_or_not():
    for recording in read_xeyes(V1_CASES["barcode_unknown"]):
        for piece in recording.pieces():
            header = piece.recording.rows["barcode"][piece.rows]
            unknown = header == BARCODE_UNKNOWN
            assert (piece.barcode_bits()[unknown] == BARCODE_UNKNOWN).all()
    assert any((r.rows["barcode"] == BARCODE_UNKNOWN).any() for r in read_xeyes(V1_CASES["barcode_unknown"]))


# --- What wl-xeyes promises --------------------------------------------------------------------------


def test_promised_is_wl_xeyes_rows():
    piece_1000, piece_500 = _piece("1000"), _piece("500")
    assert np.flatnonzero(piece_1000.promised()).tolist() == list(range(500, 800))
    assert np.flatnonzero(piece_500.promised()).tolist() == list(range(250, 400))
    first, second = read_xeyes(GOLDEN["killed"])
    assert not first.pieces()[0].promised().any()
    assert second.pieces()[0].promised().sum() == 150
    assert piece_1000.promised().dtype == np.bool_


# --- Holes: the camera's clock against the pulse count (spec section 15.1) ---------------------------

PERIOD = 2_000_000


def shifted(n, at, by, until=None, step=1.0):
    """(pulse, came, camera_ns): n rows one pulse apart, each image `step` periods after the one before,
    and camera_ns moved by `by` periods from row `at` (to `until`)."""
    pulse = np.arange(n, dtype=np.uint64) + 5000
    came = np.ones(n, dtype=np.uint8)
    moved = np.zeros(n)
    moved[at:until] = by
    camera_ns = np.round((np.arange(n) * step + moved) * PERIOD).astype(np.int64) + 40_000
    return pulse, came, camera_ns


def _reference_camera_holes(pulse, came, camera_ns):
    """The design's body, verbatim (plan, Task 3), with C14's bounded `recent`. `camera_holes` must
    give exactly this; it is only faster."""
    holes = np.zeros(len(pulse), dtype=np.int64)
    seen = np.flatnonzero(came == 1)
    if len(seen) < 2:
        return holes
    p, c = pulse[seen].astype(np.int64), camera_ns[seen].astype(np.int64)
    single = np.diff(p) == 1
    if not single.any():
        raise PieceRefused("no two images one pulse apart, to measure the camera's period")
    period = float(np.median(np.diff(c)[single]))
    r = (c - c[0]) / period - (p - p[0])
    recent = deque([r[0]], maxlen=SETTLE_IMAGES)
    for i in range(1, len(r)):
        level = float(np.median(recent))
        if abs(r[i] - level) <= LEVEL_TOLERANCE:
            recent.append(r[i])
            continue
        window = r[i:i + SETTLE_IMAGES]
        if len(window) < SETTLE_IMAGES or np.abs(window - r[i]).max() > LEVEL_TOLERANCE:
            continue
        shift = float(np.median(window)) - level
        k = round(shift)
        if k < 1 or abs(shift - k) > LEVEL_TOLERANCE:
            raise PieceRefused(
                f"the camera's clock moves {shift:+.2f} periods against the pulses at row {int(seen[i])}, and stays")
        holes[seen[i]] = k
        recent = deque(window, maxlen=SETTLE_IMAGES)
    return holes


def test_the_goldens_late_image_is_no_hole():
    """The 1000 golden's left eye: the late image's exposure is 1.5 periods after the row before it and 0.5
    before the row after it. A rule judged step by step sits on its edge here; the level rule does not."""
    rows = open_recording(GOLDEN["1000"] / "1").rows
    steps = np.diff(rows["left_camera_ns"].astype(np.int64)) / 1_000_000
    assert steps[437:443].tolist() == [1.0, 1.0, 1.5, 0.5, 1.0, 1.0]
    assert not camera_holes(rows["pulse"], rows["left_came"], rows["left_camera_ns"]).any()


def test_a_lasting_shift_of_one_period_is_one_hole():
    assert camera_holes(*shifted(20, at=8, by=1)).tolist() == [0] * 8 + [1] + [0] * 11


def test_a_lasting_shift_of_two_periods_is_two_holes():
    assert camera_holes(*shifted(20, at=8, by=2)).tolist() == [0] * 8 + [2] + [0] * 11


def test_a_shift_that_returns_after_three_images_is_no_hole():
    assert camera_holes(*shifted(20, at=8, by=1, until=11)).tolist() == [0] * 20


def test_a_return_after_exactly_four_images_is_jitter():
    assert camera_holes(*shifted(20, at=8, by=1, until=12)).tolist() == [0] * 20


def test_a_return_after_exactly_five_images_is_a_hole_then_refused_on_the_way_down():
    """Five images hold the new level, so it is a hole; the way back down is a lasting shift down."""
    with pytest.raises(PieceRefused, match=r"moves -1\.00 periods against the pulses at row 13, and stays"):
        camera_holes(*shifted(30, at=8, by=1, until=13))


def test_a_lasting_shift_in_the_last_four_images_is_no_hole():
    assert camera_holes(*shifted(20, at=16, by=1)).tolist() == [0] * 20


def test_a_lasting_shift_down_refuses_the_piece():
    with pytest.raises(PieceRefused, match=r"moves -1\.00 periods against the pulses at row 8, and stays"):
        camera_holes(*shifted(20, at=8, by=-1))


def test_a_lasting_shift_of_one_and_a_half_refuses_the_piece():
    with pytest.raises(PieceRefused, match=r"moves \+1\.50 periods against the pulses at row 8, and stays"):
        camera_holes(*shifted(20, at=8, by=1.5))


def test_a_lasting_shift_of_a_third_of_a_period_refuses_the_piece():
    """Off the level by more than the tolerance, and nearest no whole number of periods above 0."""
    with pytest.raises(PieceRefused, match=r"moves \+0\.30 periods against the pulses at row 30, and stays"):
        camera_holes(*shifted(60, at=30, by=0.3))


def test_a_period_off_nominal_is_no_hole():
    assert not camera_holes(*shifted(2000, at=0, by=0, step=1.003)).any()


def test_a_came_zero_row_between_is_no_hole():
    pulse, came, camera_ns = shifted(20, at=0, by=0)
    came[5], camera_ns[5] = 0, 0
    assert camera_holes(pulse, came, camera_ns).tolist() == [0] * 20


def test_no_two_images_one_pulse_apart_refuses_the_piece():
    pulse, came, camera_ns = shifted(10, at=0, by=0)
    with pytest.raises(PieceRefused, match="to measure the camera's period"):
        camera_holes(pulse * 2, came, camera_ns)


def test_fewer_than_two_images_is_no_hole():
    pulse, came, camera_ns = shifted(10, at=0, by=0)
    came[:] = 0
    came[3] = 1
    assert not camera_holes(pulse, came, camera_ns).any()


def _random_case(seed: int, n: int):
    """Drift, jitter, came-0 rows, shifts that come back, and lasting ones: every branch of the rule."""
    rng = np.random.default_rng(seed)
    pulse, came, camera_ns = shifted(n, at=0, by=0, step=1 + rng.uniform(-3e-6, 3e-6))
    moved = rng.normal(0, 0.03, n)
    for _ in range(rng.integers(1, 6)):
        at = int(rng.integers(1, n - 1))
        moved[at:at + int(rng.integers(1, 5))] += rng.choice([0.5, 1.0, -0.5])     # comes back: jitter
    for at in sorted(rng.choice(np.arange(20, n - 20), size=int(rng.integers(0, 4)), replace=False)):
        moved[at:] += rng.choice([1, 1, 1, 2, 2, -1, 1.5])                            # lasts: a hole, or refused
    camera_ns = camera_ns + np.round(moved * PERIOD).astype(np.int64)
    gone = rng.choice(n, size=int(rng.integers(0, n // 50 + 1)), replace=False)
    came[gone], camera_ns[gone] = 0, 0
    return pulse, came, camera_ns


def _near_case(seed: int, n: int = 400):
    """Shifts close to the tolerance's edge (0.18 to 0.32 of a period, up or down, lasting or not) over
    noise of 0.03: where the level's window decides, so a window one image off gives another answer."""
    rng = np.random.default_rng(10_000 + seed)
    pulse, came, camera_ns = shifted(n, at=0, by=0)
    moved = rng.normal(0, 0.03, n)
    for _ in range(int(rng.integers(1, 5))):
        at = int(rng.integers(5, n - 5))
        size = rng.uniform(0.18, 0.32) * rng.choice([-1, 1])
        until = None if rng.random() < 0.5 else at + int(rng.integers(1, 8))
        moved[at:until] += size
    return pulse, came, camera_ns + np.round(moved * PERIOD).astype(np.int64)


def _same_as_the_design(case) -> None:
    """`camera_holes` against the design's body: the same holes, or the same refusal in the same words.
    The cases have no jump in the pulse count, so the body's one anchor is section 15.10's anchors."""
    assert (np.diff(case[0].astype(np.int64)) == 1).all()
    try:
        expected = _reference_camera_holes(*case)
    except PieceRefused as refused:
        with pytest.raises(PieceRefused) as caught:
            camera_holes(*case)
        assert str(caught.value) == str(refused)
        return
    np.testing.assert_array_equal(camera_holes(*case), expected)


@pytest.mark.parametrize("seed", range(40))
def test_camera_holes_is_the_designs_rule_exactly(seed):
    _same_as_the_design(_random_case(seed, 3000))


@pytest.mark.parametrize("seed", range(100))
def test_camera_holes_is_the_designs_rule_exactly_near_the_tolerance(seed):
    _same_as_the_design(_near_case(seed))


@pytest.mark.parametrize("block", [1, 5, 7])
def test_camera_holes_is_the_designs_rule_across_its_blocks(monkeypatch, block):
    """The fast path's blocks are 32k images; small ones put block edges among the shifts."""
    monkeypatch.setattr(xeyes, "_LEVEL_BLOCK", block)
    for seed in range(0, 100, 5):
        _same_as_the_design(_near_case(seed))
    for seed in range(0, 40, 4):
        _same_as_the_design(_random_case(seed, 600))


def test_the_random_cases_reach_holes_and_refusals():
    """So the agreement above covers both: the cases are not all clean."""
    outcomes = []
    for seed in range(40):
        try:
            outcomes.append("holes" if _reference_camera_holes(*_random_case(seed, 3000)).any() else "none")
        except PieceRefused:
            outcomes.append("refused")
    assert set(outcomes) == {"holes", "none", "refused"}


def _jump(n_before, n_after, jump, period_ns):
    """Two stretches of one pulse apart, `jump` pulses between them, camera_ns stepping `period_ns`."""
    pulse = np.r_[np.arange(n_before), n_before + jump - 1 + np.arange(n_after)].astype(np.uint64)
    came = np.ones(len(pulse), dtype=np.uint8)
    return pulse, came, pulse.astype(np.int64) * period_ns


def test_the_camera_clock_starts_again_after_an_explained_jump():
    """Spec section 15.10. The period is a median of whole nanoseconds: here the camera's true period is
    1_000_000.5 ns and the steps read 1_000_000 or 1_000_001, so the median is half a nanosecond off. Across
    a jump of a million pulses that is half a period, which would read as a refusal without the anchor."""
    pulse = np.r_[np.arange(3000), 1_003_000 + np.arange(3000)].astype(np.uint64)
    came = np.ones(len(pulse), dtype=np.uint8)
    camera_ns = np.floor(pulse.astype(np.float64) * 1_000_000.5).astype(np.int64)
    assert float(np.median(np.diff(camera_ns[:3000]))) in (1_000_000.0, 1_000_001.0)
    assert not camera_holes(pulse, came, camera_ns).any()


def test_a_pulse_missed_after_an_explained_jump_is_still_a_hole():
    pulse, came, camera_ns = _jump(100, 100, 1_000_000, PERIOD)
    camera_ns[150:] += PERIOD
    holes = camera_holes(pulse, came, camera_ns)
    assert np.flatnonzero(holes).tolist() == [150] and holes[150] == 1


def test_a_refusal_after_an_explained_jump_names_its_own_row():
    pulse, came, camera_ns = _jump(100, 100, 1_000_000, PERIOD)
    camera_ns[160:] -= PERIOD
    with pytest.raises(PieceRefused, match="at row 160, and stays"):
        camera_holes(pulse, came, camera_ns)


def test_a_stretch_with_one_image_is_no_hole():
    pulse, came, camera_ns = _jump(100, 1, 50, PERIOD)
    assert not camera_holes(pulse, came, camera_ns).any()


def _rows_of_eyes(n: int) -> np.ndarray:
    return np.zeros(n, dtype=open_recording(GOLDEN["500"] / "1").rows.dtype)


def test_the_two_eyes_disagreeing_refuses_the_piece():
    rows = _rows_of_eyes(20)
    pulse, came, left = shifted(20, at=8, by=1)
    _, _, right = shifted(20, at=0, by=0)
    rows["pulse"], rows["left_came"], rows["right_came"] = pulse, came, came
    rows["left_camera_ns"], rows["right_camera_ns"] = left, right

    with pytest.raises(PieceRefused, match="^the two eyes' cameras disagree on how many pulses no camera saw$"):
        piece_holes(rows)


def test_the_two_eyes_agreeing_is_their_holes():
    rows = _rows_of_eyes(20)
    pulse, came, both = shifted(20, at=8, by=1)
    rows["pulse"], rows["left_came"], rows["right_came"] = pulse, came, came
    rows["left_camera_ns"], rows["right_camera_ns"] = both, both
    assert piece_holes(rows).tolist() == [0] * 8 + [1] + [0] * 11


def test_an_eye_with_fewer_than_two_images_is_left_out():
    rows = _rows_of_eyes(20)
    pulse, came, left = shifted(20, at=8, by=1)
    rows["pulse"], rows["left_came"], rows["left_camera_ns"] = pulse, came, left
    rows["right_came"][4] = 1
    assert piece_holes(rows).tolist() == [0] * 8 + [1] + [0] * 11


def _two_eyes(left, right, left_came=None, right_came=None) -> np.ndarray:
    """A piece's rows from two eyes' (pulse, came, camera_ns), the pulse taken from the left; an eye's
    came-0 rows get camera_ns 0, as wl-xeyes writes them."""
    rows = _rows_of_eyes(len(left[0]))
    rows["pulse"] = left[0]
    for eye, (_, came, camera_ns), override in (("left", left, left_came), ("right", right, right_came)):
        came = came.copy() if override is None else override
        rows[f"{eye}_came"] = came
        rows[f"{eye}_camera_ns"] = np.where(came == 1, camera_ns, 0)
    return rows


def test_a_one_eye_miss_beside_a_hole_is_one_hole():
    """The left eye sees row 8, the first after the hole; the right eye's image of row 8 did not come, so
    its first image of the new level is row 9. One hole, before row 8: the left eye saw where it falls."""
    case = shifted(20, at=8, by=1)
    right_came = case[1].copy()
    right_came[8] = 0
    rows = _two_eyes(case, case, right_came=right_came)
    assert piece_holes(rows).tolist() == [0] * 8 + [1] + [0] * 11
    rows = _two_eyes(case, case, left_came=right_came)  # the same, the other way round
    assert piece_holes(rows).tolist() == [0] * 8 + [1] + [0] * 11


def test_a_one_eye_miss_before_a_hole_keeps_the_hole_after_the_row_one_eye_saw():
    """The hole is after row 8, which only the left eye saw, on the old level: it stays before row 9."""
    case = shifted(20, at=9, by=1)
    right_came = case[1].copy()
    right_came[8] = 0
    assert piece_holes(_two_eyes(case, case, right_came=right_came)).tolist() == [0] * 9 + [1] + [0] * 10


def test_a_late_first_image_after_a_hole_is_one_hole():
    """The right eye's first image after the hole is half a period late: alone it is jitter, so that eye
    puts the hole before row 9, the left before row 8. One hole, before row 8."""
    left = shifted(20, at=8, by=1)
    right = shifted(20, at=8, by=1)
    right[2][8] += PERIOD // 2
    assert camera_holes(*right).tolist() == [0] * 9 + [1] + [0] * 10
    assert piece_holes(_two_eyes(left, right)).tolist() == [0] * 8 + [1] + [0] * 11
    assert piece_holes(_two_eyes(right, left)).tolist() == [0] * 8 + [1] + [0] * 11


def test_a_hole_only_one_eye_saw_is_a_hole():
    """The right eye's images stop coming before the hole: the left eye alone saw it."""
    case = shifted(20, at=12, by=1)
    right_came = case[1].copy()
    right_came[10:] = 0
    assert piece_holes(_two_eyes(case, case, right_came=right_came)).tolist() == [0] * 12 + [1] + [0] * 7


def test_two_eyes_placing_a_hole_out_of_order_refuse_the_piece():
    """The left eye sees row 8 on the new level; the right eye sees row 9 on the old one. Each eye's images
    say one hole, but no single place for it fits both."""
    left = shifted(20, at=8, by=1)
    right = shifted(20, at=10, by=1)
    left_came, right_came = left[1].copy(), right[1].copy()
    left_came[9], right_came[8] = 0, 0
    rows = _two_eyes(left, right, left_came=left_came, right_came=right_came)
    with pytest.raises(PieceRefused, match="^the two eyes' cameras disagree on how many pulses no camera saw$"):
        piece_holes(rows)


def _one_eye_missing(seed: int, n: int = 600):
    """(left, right): the left eye sees every row, with lasting shifts of 1 or 2 periods and noise, and no
    jitter; the right eye sees the same pulses with its own noise, came-0 rows (some beside each hole) and
    images half a period late (some the first after a hole)."""
    rng = np.random.default_rng(20_000 + seed)
    pulse, came, camera_ns = shifted(n, at=0, by=0)
    holes_at = sorted(rng.choice(np.arange(20, n - 20, 10), size=int(rng.integers(1, 5)), replace=False))
    moved = np.zeros(n)
    for at in holes_at:
        moved[at:] += rng.choice([1, 1, 2])
    left = camera_ns + np.round((moved + rng.normal(0, 0.03, n)) * PERIOD).astype(np.int64)
    right = camera_ns + np.round((moved + rng.normal(0, 0.03, n)) * PERIOD).astype(np.int64)
    right_came = came.copy()
    for at in holes_at:
        choice = rng.integers(0, 3)
        if choice == 0:
            right_came[at] = 0                                    # the first image after the hole did not come
        elif choice == 1:
            right[at] += PERIOD // 2                              # it came late
    gone = rng.choice(n, size=n // 20, replace=False)
    right_came[gone] = 0
    late = rng.choice(np.setdiff1d(np.arange(n), gone), size=n // 50, replace=False)
    right[late] += PERIOD // 2
    return (pulse, came, left), (pulse, right_came, right)


@pytest.mark.parametrize("seed", range(30))
def test_one_eye_missing_or_late_images_leaves_the_other_eyes_holes(seed):
    """Against the design's body run on the eye that saw every row: the piece's holes are that eye's, with
    the other eye's missing and late images beside them, either way round."""
    left, right = _one_eye_missing(seed)
    expected = _reference_camera_holes(*left)
    assert expected.any()
    assert piece_holes(_two_eyes(left, right)).tolist() == expected.tolist()
    assert piece_holes(_two_eyes(right, left)).tolist() == expected.tolist()


def test_the_goldens_have_no_camera_holes():
    for name in ("1000", "500", "killed", "deeper"):
        for recording in read_xeyes(GOLDEN[name]):
            for piece in recording.pieces():
                rows = recording.rows[piece.rows]
                for eye in EYES:
                    assert not camera_holes(rows["pulse"], rows[f"{eye}_came"], rows[f"{eye}_camera_ns"]).any()
                assert not piece_holes(rows).any()
                assert piece.frame_gaps() == ()


def test_a_pulse_no_camera_saw_is_a_hole_in_the_offsets(tmp_path):
    """Until the eye box exists, such a pulse has no row and is not counted (X:141-143): one row taken out
    and every later pulse one lower is what a missed pulse looks like in the file."""
    folder = _copy(tmp_path, GOLDEN["1000"] / "1")
    rows = _rows(folder)
    rows = np.delete(rows, 1200)
    rows["pulse"][1200:] -= 1
    _write(folder, rows)

    (piece,) = open_recording(folder).pieces()
    offsets = piece.offsets()

    assert piece.n_rows == 1999
    assert offsets[:1200].tolist() == list(range(1200)) and offsets[1200:].tolist() == list(range(1201, 2000))
    assert piece.frame_gaps() == (FrameGap(row=1199, n_missing=1),)


# --- What wl-xeyes' own check() finds, by its kind (spec section 7.1) --------------------------------


def _without_rows(tmp_path: Path, first: int, count: int) -> Path:
    """The 1000 golden with `count` rows from `first` not written: pulses and cameras jump together."""
    folder = _copy(tmp_path, GOLDEN["1000"] / "1")
    _write(folder, np.delete(_rows(folder), np.arange(first, first + count)))
    return folder


def test_a_jump_nobody_explained_refuses_the_piece_in_wl_xeyes_words(tmp_path):
    folder = _without_rows(tmp_path, 1000, 3)
    (piece,) = open_recording(folder).pieces()

    with pytest.raises(PieceRefused, match="^live.bin: no rows for pulses 6000 to 6002 of run 1015568748$"):
        piece.offsets()
    with pytest.raises(PieceRefused):
        piece.fine("left")


def test_a_jump_the_recorder_counted_as_rows_lost_is_a_hole_and_a_note(tmp_path):
    folder = _without_rows(tmp_path, 1000, 3)
    _add_events(folder, {"lab_ns": 0, "run": 1015568748, "pulse": 6003, "event": "rows_lost", "count": 3})
    recording = open_recording(folder)
    (piece,) = recording.pieces()

    assert piece.offsets()[999:1001].tolist() == [999, 1003]
    assert piece.frame_gaps() == (FrameGap(row=999, n_missing=3),)
    assert [(n.code, n.text) for n in recording.notes()] == [("rows_lost", "lost while recording: 3 rows")]


def test_rows_lost_that_do_not_cover_the_jumps_refuse(tmp_path):
    folder = _without_rows(tmp_path, 1000, 3)
    _add_events(folder, {"lab_ns": 0, "run": 1015568748, "pulse": 6003, "event": "rows_lost", "count": 2})
    (piece,) = open_recording(folder).pieces()

    with pytest.raises(PieceRefused, match="no rows for pulses 6000 to 6002"):
        piece.offsets()


def test_a_pulse_that_goes_back_refuses_the_piece_in_wl_xeyes_words(tmp_path):
    folder = _copy(tmp_path, GOLDEN["1000"] / "1")
    rows = _rows(folder)
    rows["pulse"][1000] = rows["pulse"][999]
    _write(folder, rows)
    (piece,) = open_recording(folder).pieces()

    with pytest.raises(PieceRefused, match="^live.bin: row 1000 goes back from pulse 5999 to 5999$"):
        piece.offsets()


@pytest.mark.parametrize("signal", ["fine", "coarse"])
def test_a_mark_and_its_number_that_disagree_refuse_the_piece(tmp_path, signal):
    folder = _copy(tmp_path, GOLDEN["500"] / "1")
    rows = _rows(folder)
    rows[f"right_{signal}_y"][700] = np.nan
    _write(folder, rows)
    (piece,) = open_recording(folder).pieces()

    with pytest.raises(PieceRefused, match=f"^live.bin: right {signal}: a mark and its number disagree, first in row 700$"):
        piece.fine("left")


def test_a_refused_number_beside_a_good_mark_refuses_the_piece(tmp_path):
    folder = _copy(tmp_path, GOLDEN["500"] / "1")
    rows = _rows(folder)
    rows["left_refused_fine_x"][600] = 1.0
    _write(folder, rows)
    (piece,) = open_recording(folder).pieces()

    with pytest.raises(PieceRefused, match="^live.bin: left fine: a refused number beside a good mark, first in row 600$"):
        piece.loss("right")


def test_what_the_recorder_lost_otherwise_is_a_note_never_a_refusal(tmp_path):
    folder = _copy(tmp_path, GOLDEN["500"] / "1")
    _add_events(
        folder,
        {"lab_ns": 0, "run": 1, "pulse": 5100, "event": "notes_lost", "count": 2},
        {"lab_ns": 0, "run": 1, "pulse": 5200, "event": "exchanges_lost", "count": 4},
        {"lab_ns": 0, "run": 1, "pulse": 5300, "event": "notes_lost", "count": 1},
        {"lab_ns": 0, "run": 1, "pulse": 5400, "event": "not_noted", "count": 5},
    )
    recording = open_recording(folder)

    assert [(n.code, n.text) for n in recording.notes()] == [
        ("lost_while_recording", "lost while recording: 3 events or settings' changes"),
        ("lost_while_recording", "lost while recording: 4 exchanges of times with the rig"),
        ("lost_while_recording", "lost while recording: 5 words on images or samples"),
    ]
    assert recording.pieces()[0].offsets().tolist() == list(range(1000))


def test_a_middle_after_its_images_came_is_a_note(tmp_path):
    """Pitfall P46 (P:519-525): a clock placed wrong, noted and not refused."""
    folder = _copy(tmp_path, GOLDEN["500"] / "1")
    rows = _rows(folder)
    late = np.maximum(rows["left_arrived_ns"], rows["right_arrived_ns"]).astype(np.int64) + 1
    rows["mid_pc_ns"][[300, 301]] = late[[300, 301]]
    _write(folder, rows)
    recording = open_recording(folder)

    assert recording.notes() == [Note(
        "exposure_after_arrival", "recording 1",
        "live.bin: the middle of the exposure after its images came, in 2 rows, first in row 300",
    )]
    assert recording.pieces()[0].fine("left").shape == (1000, 2)


def test_notes_read_the_file_once(monkeypatch):
    recording = open_recording(GOLDEN["killed"] / "1")
    calls = []
    real = xeyes.Recording._exposures_after_arrival
    monkeypatch.setattr(xeyes.Recording, "_exposures_after_arrival", lambda self: calls.append(1) or real(self))
    first = recording.notes()
    first.append("not a note")
    assert recording.notes() == first[:1] and len(calls) == 1


def test_a_damaged_line_in_events_jsonl_is_a_note_in_wl_xeyes_words(tmp_path):
    """Spec section 15.13: never passed over in silence."""
    folder = _copy(tmp_path, GOLDEN["500"] / "1")
    lines = (folder / "events.jsonl").read_bytes().split(b"\n")
    lines[2] = b'{"lab_ns": 1, "event": "lab_cl'
    (folder / "events.jsonl").write_bytes(b"\n".join(lines) + b'{"event": "cut')
    recording = open_recording(folder)

    assert [(n.code, n.where, n.text) for n in recording.notes()] == [
        ("events_damaged", "recording 1", "events.jsonl: cut 14 bytes into its last line"),  # P:182's order
        ("events_damaged", "recording 1", "events.jsonl: line 3 is damaged"),
    ]
    assert len(recording.events) == len(lines) - 2


def test_notes_of_one_kind_in_one_place_are_one_note_with_every_text():
    """The final review's M1: `core.EyeRecordingNote` is keyed by code and place, so the recorder's three kinds
    of loss, or two damaged lines, in one recording would keep only the first. They are joined into one."""
    from wl_xpreproc.eye.xeyes import joined_notes

    notes = [("lost_while_recording", "recording 1", "lost while recording: 3 events or settings' changes"),
             ("events_damaged", "recording 1", "events.jsonl: line 3 is damaged"),
             ("lost_while_recording", "recording 1", "lost while recording: 4 exchanges of times with the rig"),
             ("lost_while_recording", "recording 2", "lost while recording: 5 words on images or samples"),
             ("events_damaged", "recording 1", "events.jsonl: line 7 is damaged")]
    assert joined_notes(notes, 1024) == [
        ("lost_while_recording", "recording 1",
         "lost while recording: 3 events or settings' changes; lost while recording: 4 exchanges of times with "
         "the rig"),
        ("events_damaged", "recording 1", "events.jsonl: line 3 is damaged; events.jsonl: line 7 is damaged"),
        ("lost_while_recording", "recording 2", "lost while recording: 5 words on images or samples"),
    ]


def test_notes_that_do_not_fit_say_how_many_more_there_were():
    from wl_xpreproc.eye.xeyes import joined_notes

    texts = [f"events.jsonl: line {n} is damaged" for n in range(1, 101)]  # 30 to 32 characters each
    ((code, where, text),) = joined_notes([("events_damaged", "recording 1", t) for t in texts], 200)
    assert (code, where) == ("events_damaged", "recording 1")
    assert len(text) <= 200
    kept = text.split("; ")[:-1]
    assert kept == texts[:len(kept)] and text.endswith(f"; and {100 - len(kept)} more")
    assert len("; ".join(texts[:len(kept) + 1]) + f"; and {100 - len(kept) - 1} more") > 200
    one = joined_notes([("cut_row", "recording 1", "x" * 300)], 200)
    assert one == [("cut_row", "recording 1", "x" * 200)]  # one note alone is cut to fit, as it always was
    two = joined_notes([("cut_row", "recording 1", "x" * 300), ("cut_row", "recording 1", "y")], 200)
    assert len(two[0][2]) <= 200 and two[0][2].endswith("; and 1 more")


def test_every_note_code_written_here_is_a_note_code():
    codes = {"not_closed", "cut_row", "events_damaged", "rows_lost", "lost_while_recording", "exposure_after_arrival"}
    assert codes <= NOTE_CODES


# --- Memory: the file is mapped, and only the named columns are taken --------------------------------


def _long(tmp_path: Path, n: int, pulse: np.ndarray) -> Path:
    """`n` rows in the 500 golden's columns that the reader accepts but for `pulse`."""
    folder = tmp_path / "xeyes" / "1"
    folder.mkdir(parents=True)
    shutil.copy(GOLDEN["500"] / "1" / "live.json", folder / "live.json")
    rows = _rows_of_eyes(n)
    rows["pulse"] = pulse
    rows["run"] = 1
    for eye in EYES:
        rows[f"{eye}_came"] = 1
        rows[f"{eye}_camera_ns"] = np.arange(n, dtype=np.int64) * PERIOD
        for signal in ("fine", "coarse"):
            rows[f"{eye}_{signal}_x"] = 1.5
            rows[f"{eye}_{signal}_y"] = -2.5
            rows[f"{eye}_refused_{signal}_x"] = np.nan
            rows[f"{eye}_refused_{signal}_y"] = np.nan
    _write(folder, rows)
    return folder


def test_reading_a_column_never_decodes_the_file(tmp_path):
    n = 200_000
    folder = _long(tmp_path, n, np.arange(n, dtype=np.uint64))
    assert (folder / "live.bin").stat().st_size == 88_000_000

    (piece,) = open_recording(folder).pieces()
    tracemalloc.start()
    try:
        fine = piece.fine("left")
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert fine.shape == (n, 2) and (fine == [1.5, -2.5]).all()
    assert peak < 16_000_000


def test_a_pulse_that_runs_backward_throughout_refuses_at_once(tmp_path):
    """A broken file is refused at its first fault, with no object built per row: 200 000 breaks."""
    n = 200_000
    folder = _long(tmp_path, n, np.arange(n, 0, -1, dtype=np.uint64))
    (piece,) = open_recording(folder).pieces()

    tracemalloc.start()
    started = time.perf_counter()
    try:
        with pytest.raises(PieceRefused, match="^live.bin: row 1 goes back from pulse 200000 to 199999$"):
            piece.offsets()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert time.perf_counter() - started < 5
    assert peak < 16_000_000


# --- session_over ------------------------------------------------------------------------------------


def test_session_over_is_read():
    """Spec section 15.11: deeper's one recording has wl-xcon's `session_over` line (it let its DONE be written)."""
    assert session_over(GOLDEN["deeper"])
    assert not any(session_over(GOLDEN[name]) for name in ("1000", "500", "killed"))


def test_session_over_is_only_the_highest_recordings(tmp_path):
    _copy(tmp_path, GOLDEN["deeper"] / "1", number=1)
    _copy(tmp_path, GOLDEN["killed"] / "2", number=2)
    assert not session_over(tmp_path / "xeyes")


# --- What waits on version 1's goldens ---------------------------------------------------------------


@waits_on_v1("absent")
def test_absent_is_a_hole_of_its_pulses():
    found = 0
    for recording in read_xeyes(V1_CASES["absent"]):
        told = [e for e in recording.events if e.get("event") == "absent"]
        for piece in recording.pieces():
            pulse = recording.rows["pulse"][piece.rows].astype(np.int64)
            offsets = piece.offsets()
            gaps = {gap.row: gap.n_missing for gap in piece.frame_gaps()}
            for event in told:
                (before,) = np.flatnonzero(pulse == event["first"] - 1)
                assert pulse[before + 1] == event["last"] + 1
                assert offsets[before + 1] - offsets[before] == event["last"] - event["first"] + 2
                assert gaps[int(before)] == event["last"] - event["first"] + 1
                found += 1
    assert found


@waits_on_v1("restarts")
def test_a_restart_is_a_second_piece_of_the_same_recording():
    recordings = read_xeyes(V1_CASES["restarts"])
    (recording,) = [r for r in recordings if len(r.pieces()) > 1]
    pieces = recording.pieces()
    n = recording.number
    assert [p.segment_id for p in pieces][:2] == [f"{n}/0", f"{n}/1"]
    assert sum(p.n_rows for p in pieces) == len(recording.rows)
    for piece in pieces:
        assert piece.offsets()[0] == 0
        assert (recording.rows["restarts"][piece.rows] == piece.restarts).all()
