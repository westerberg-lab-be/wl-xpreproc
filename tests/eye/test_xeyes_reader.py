"""wl-xeyes' files, read by column name and cut into pieces (design spec
2026-12-19-xeyes-reader-design.md sections 7.1, 8 and 15.1-15.2).

Every claim about what a recording holds is tested on wl-xeyes' own goldens,
as wl-xeyes wrote them. A fault no golden holds is made in a copy under
`tmp_path`, from a golden, one column at a time: those are inputs to a rule,
never a stand-in for a golden.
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

from tests.xeyes_goldens import GOLDEN, V1_CASES, WHAT
from wl_xsavefile.contracts.paths import XEYES_SYSTEM
from wl_xsavefile.eye import xeyes
from wl_xsavefile.eye.ohdpi import FrameGap
from wl_xsavefile.eye.xeyes import (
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
    """The rows' table numbers `sample_flags`' bits, "How to read a row" the marks, "The rig's time" the doubted second."""
    assert (FORMAT, RECORDINGS_FORMAT, READ_VERSIONS) == ("xeyes-files", "xeyes-recordings", frozenset({1}))
    assert (CLOCK_TRUSTED, LAB_IS_ARRIVAL, DOUBTED_NS, BARCODE_UNKNOWN) == (2, 4, 1_000_000_000, 2)
    assert [(m.name, int(m)) for m in Mark] == [
        ("GOOD", 0), ("BLINK", 1), ("P1_LOST", 2), ("P4_LOST", 3),
        ("PUPIL_LOST", 4), ("LATE", 5), ("NOT_BELIEVABLE", 6), ("NO_IMAGE", 7),
    ]
    assert NOTE_CODES == frozenset({
        "session_null", "recording_missing", "recording_empty", "not_closed", "cut_row", "rows_lost",
        "lost_while_recording", "exposure_after_arrival", "rate_off", "piece_refused", "events_damaged",
        "camera_clock_set", "trigger_unsure",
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


def test_version_0_is_now_unreadable(tmp_path):
    """Version 0 was read by nobody but wl-xeyes and this reader's tests while it was built."""
    folder = _copy(tmp_path, GOLDEN["500"] / "1")
    _set_about(folder, {**_about(folder), "version": 0})
    with pytest.raises(XeyesUnreadable, match="version 0, not xeyes-files version 1$"):
        open_recording(folder)


def test_a_missing_column_is_unreadable(tmp_path):
    folder = _copy(tmp_path, GOLDEN["500"] / "1")
    about = _about(folder)
    about["rows"]["columns"] = [c for c in about["rows"]["columns"] if c["name"] != "right_judged_fine_mark"]
    _set_about(folder, about)

    with pytest.raises(XeyesUnreadable, match="right_judged_fine_mark"):
        open_recording(folder)


def test_every_required_column_is_named_in_every_golden():
    assert len(REQUIRED_COLUMNS) == 11 + 2 * 17
    for name in GOLDEN:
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

    assert (len(recording.rows), recording.cut_bytes) == (162, 37)
    assert [p.n_rows for p in recording.pieces()] == [162]
    assert [(n.code, n.where) for n in recording.notes()] == [("not_closed", "recording 1"), ("cut_row", "recording 1")]
    assert recording.notes()[1].text == "live.bin: cut 37 bytes into row 162"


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
    assert [p.n_rows for p in first.pieces()] == [162] and [p.n_rows for p in second.pieces()] == [400]
    assert [n.code for n in first.notes()] == ["not_closed"] and second.notes() == []
    assert (first.number, second.number, first.closed, second.closed) == (1, 2, False, True)
    assert [p.segment_id for p in (*first.pieces(), *second.pieces())] == ["1/0", "2/0"]
    assert first.notes()[0] == Note(
        "not_closed", "recording 1",
        "not closed: the recording stopped without its end, after pulse 5161 of run 1015568748",
    )


def test_a_recording_says_what_live_json_says():
    recording = open_recording(GOLDEN["1000"] / "1")
    assert (recording.number, recording.rate_hz, recording.session, recording.closed) == (1, 1000.0, "example-1000", True)
    assert recording.cut_bytes == 0
    assert [e["event"] for e in recording.events][:1] == ["opened"]
    assert open_recording(GOLDEN["deeper"] / "1").session is None


def test_the_whole_goldens_have_no_notes():
    for name in ("1000", "500", "pieces", "deeper"):
        assert not any(r.notes() for r in read_xeyes(GOLDEN[name]))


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


def test_an_exposure_half_a_period_late_is_no_hole():
    """Steps of 1.5 and then 0.5 periods, as version 0's late images had them. A rule judged step by step sits on
    its edge here; the level rule does not. In version 1 a late image's exposure begins on time."""
    pulse, came, camera_ns = shifted(20, at=8, by=0.5, until=9)
    assert (np.diff(camera_ns) / PERIOD)[6:10].tolist() == [1.0, 1.5, 0.5, 1.0]
    assert not camera_holes(pulse, came, camera_ns).any()
    rows = open_recording(GOLDEN["1000"] / "1").rows
    late = WHAT["eyes"]["left"]["late_ms"]
    assert (np.diff(rows["left_camera_ns"][late - 2:late + 3]) == 1_000_000).all()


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
    for name in ("1000", "500", "killed", "pieces", "deeper"):
        for recording in read_xeyes(GOLDEN[name]):
            for piece in recording.pieces():
                rows = recording.rows[piece.rows]
                for eye in EYES:
                    assert not camera_holes(rows["pulse"], rows[f"{eye}_came"], rows[f"{eye}_camera_ns"]).any()
                assert not piece_holes(rows).any()
                assert piece.frame_gaps() == ()


def test_a_pulse_no_camera_saw_is_a_hole_in_the_offsets(tmp_path):
    """wl-xeyes gives such a pulse a row of its own, but not in a count's first 32 images, where a camera's miss
    takes its back end's count: one row taken out and every later pulse one lower is what that looks like."""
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
    """Pitfall P46 (wl-xeyes' `check()`): a clock placed wrong, noted and not refused."""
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
        ("events_damaged", "recording 1", "events.jsonl: cut 14 bytes into its last line"),  # wl-xeyes' order
        ("events_damaged", "recording 1", "events.jsonl: line 3 is damaged"),
    ]
    assert len(recording.events) == len(lines) - 2


def test_notes_of_one_kind_in_one_place_are_one_note_with_every_text():
    """The final review's M1: `core.EyeRecordingNote` is keyed by code and place, so the recorder's three kinds
    of loss, or two damaged lines, in one recording would keep only the first. They are joined into one."""
    from wl_xsavefile.eye.xeyes import joined_notes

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
    from wl_xsavefile.eye.xeyes import joined_notes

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
    assert not any(session_over(GOLDEN[name]) for name in ("1000", "500", "killed", "absent", "missed"))


def test_session_over_is_read_from_the_last_of_several_recordings(tmp_path):
    """wl-xcon said it as it closed recording 2: the session is over with it, and not without it."""
    golden = V1_CASES["session_over"]
    assert [any(e["event"] == "session_over" for e in r.events) for r in read_xeyes(golden)] == [False, True]
    assert session_over(golden)
    _copy(tmp_path, golden / "1", number=1)
    assert not session_over(tmp_path / "xeyes")


def test_session_over_is_only_the_highest_recordings(tmp_path):
    _copy(tmp_path, GOLDEN["deeper"] / "1", number=1)
    _copy(tmp_path, GOLDEN["killed"] / "2", number=2)
    assert not session_over(tmp_path / "xeyes")


# --- A hole of its own, and a count that starts over ---------------------------------------------------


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


# --- Which pulse an image is, in version 1 (spec section 15.14 to 15.19) -------------------------------

RAN_BACK = "the camera's clock ran backward"
STOOD_STILL = "the camera's clock ran backward or stood still while its count rose"
SET_FORWARD = ("the clock said triggers the count did not see, and the image came half a period or more sooner after its "
               "exposure than this camera's recent quickest: the camera's clock was set forward")
NO_TIME = "the camera gave no time of its own with these images: each took its back end's count"
COUNT_TAKEN = "the camera's clock could not say which trigger these images are: each took its back end's count"
ARRIVALS_TAKEN = ("after more than 250 periods without an image the count disagreed with the camera's clock: the whole "
                  "periods between this PC's two arrivals were taken, which the clock agreed with")
PLACE_TAKEN = ("after more than 250 periods without an image the count disagreed with the camera's clock, and the arrivals "
               "could not say: the clock's place was taken, within 500 periods")
MAY_BE_LATE = ("the first image after more than 250 periods without one came half a period or more later than this "
               "camera's quickest since: it, and this count's images after it, may stand a trigger late")


def _set(eye: str, pulse: int, why: str, count: int | None = 1, run: int = 1) -> dict:
    line = {"lab_ns": 0, "run": run, "pulse": pulse, "event": "camera_clock_set", "eye": eye, "why": why}
    return line if count is None else {**line, "count": count}


def _unsure(eye: str, pulse: int, why: str = COUNT_TAKEN, count: int = 1, run: int = 1, value: float = 1.5) -> dict:
    return {"lab_ns": 0, "run": run, "pulse": pulse, "event": "trigger_unsure", "eye": eye, "why": why, "value": value,
            "count": count}


def _clocked(tmp_path: Path, n: int, *events: dict, left=(), right=(), gone: dict | None = None,
             apart: float = 0.0, since: int = 0, name: str = "xeyes") -> Path:
    """A recording of `n` rows at 500/s, pulses from 0, run 1. Each eye's camera clock is moved by `by` periods from
    row `at` (to `until`) for every `(at, by, until)` given; `gone[eye]` are the rows whose image did not come; and
    the right eye's images come `apart` periods after the left's from row `since` on."""
    folder = tmp_path / name / "1"
    folder.mkdir(parents=True)
    shutil.copy(GOLDEN["500"] / "1" / "live.json", folder / "live.json")
    rows = _rows_of_eyes(n)
    rows["pulse"], rows["run"] = np.arange(n), 1
    for eye, moves, late in (("left", left, 0.0), ("right", right, apart)):
        moved = np.arange(n, dtype=np.float64)
        for at, by, until in moves:
            moved[at:until] += by
        came = np.ones(n, dtype=np.uint8)
        came[list((gone or {}).get(eye, ()))] = 0
        rows[f"{eye}_came"] = came
        rows[f"{eye}_camera_ns"] = np.where(came == 1, np.round(moved * PERIOD).astype(np.int64) + 40_000, 0)
        rows[f"{eye}_arrived_ns"] = np.where(came == 1, ((np.arange(n) + late * (np.arange(n) >= since)) * PERIOD).astype(np.int64) + 10**9, 0)
        for signal in ("fine", "coarse"):
            rows[f"{eye}_refused_{signal}_x"] = rows[f"{eye}_refused_{signal}_y"] = np.nan
    _write(folder, rows)
    _add_events(folder, *events)
    return folder


def _holes(folder: Path) -> list[tuple[int, int]]:
    """`(row, holes before it)` of a recording's one piece."""
    (piece,) = open_recording(folder).pieces()
    return [(gap.row + 1, gap.n_missing) for gap in piece.frame_gaps()]


def _drop_events(folder: Path, name: str) -> None:
    path = folder / "events.jsonl"
    path.write_text("".join(line for line in path.read_text().splitlines(True) if json.loads(line)["event"] != name))


def test_missed_triggers_have_rows_and_our_check_adds_no_hole():
    """`missed/1`: pulse 5200 no camera saw, 5400 the left did not; the right camera's clock is 7 s ahead."""
    recording = open_recording(GOLDEN["missed"] / "1")
    (piece,) = recording.pieces()
    rows = recording.rows
    assert np.flatnonzero(rows["left_came"] == 0).tolist() == [200, 400]
    assert np.flatnonzero(rows["right_came"] == 0).tolist() == [200]
    assert rows["right_camera_ns"][0] - rows["left_camera_ns"][0] == pytest.approx(7_000_000_000, abs=1000)
    assert piece.offsets().tolist() == list(range(750)) and piece.frame_gaps() == ()
    assert recording.notes() == []


def test_a_clock_set_back_is_no_hole_and_no_refusal(tmp_path):
    """`missed/2`: the right camera's clock goes back 50 ms at pulse 5250, 25 periods, and the file says so."""
    recording = open_recording(GOLDEN["missed"] / "2")
    (piece,) = recording.pieces()
    assert piece.offsets().tolist() == list(range(500)) and piece.frame_gaps() == ()
    assert recording.notes() == [Note(
        "camera_clock_set", "recording 2",
        "wl-xeyes reports the right eye's camera clock set at pulse 5250 (count 1): the camera's clock ran backward; "
        "that eye is compared anew from there, unless its next images are back on the old level")]

    silent = _copy(tmp_path, GOLDEN["missed"] / "2", number=2)
    _drop_events(silent, "camera_clock_set")
    with pytest.raises(PieceRefused, match=r"moves -25\.00 periods against the pulses at row 250, and stays"):
        open_recording(silent).pieces()[0].offsets()


def test_the_absent_golden_is_one_gap_of_5500_pulses():
    recording = open_recording(GOLDEN["absent"] / "1")
    (piece,) = recording.pieces()
    assert piece.frame_gaps() == (FrameGap(row=499, n_missing=5500),)
    why = "no image for more than 2 s by the camera's clock: its rate to this PC's is learned again"
    assert [(n.code, n.text) for n in recording.notes()] == [
        ("camera_clock_set", f"wl-xeyes reports the {eye} eye's camera clock set at pulse 11000: {why}; that eye is "
         "compared anew from there, unless its next images are back on the old level") for eye in EYES]


@pytest.mark.parametrize("name", list(GOLDEN))
def test_every_goldens_images_lie_on_whole_periods(name):
    """What the quarter period and the 5 images are held against: no golden's step strays from a whole number."""
    for recording in read_xeyes(GOLDEN[name]):
        for piece in recording.pieces():
            rows = recording.rows[piece.rows]
            for eye in EYES:
                camera_ns = rows[f"{eye}_camera_ns"][rows[f"{eye}_came"] == 1].astype(np.int64)
                steps = np.diff(camera_ns) * recording.rate_hz / 1e9
                assert np.abs(steps - np.round(steps)).max() < 0.01


def test_a_row_with_no_image_never_reads_as_promised(tmp_path):
    """Its sample was never made: `sent`, `mid_ns` and `sample_flags` are all 0, so nothing trusts it. The rows
    beside it are promised in the 1000 golden, where neither eye's image of one is taken away here."""
    recording = open_recording(GOLDEN["missed"] / "1")
    row = recording.rows[200]
    assert (row["pulse"], row["left_came"], row["right_came"]) == (5200, 0, 0)
    assert (row["sent"], row["mid_ns"], row["sample_flags"], row["lab_ns"], row["barcode"]) == (0, 0, 0, 0, 2)
    (piece,) = recording.pieces()
    assert not piece.promised()[200]

    folder = _copy(tmp_path, GOLDEN["1000"] / "1")
    rows = _rows(folder)
    assert open_recording(folder).promised[600]
    for name in ("sent", "mid_ns", "sample_flags", "sent_pc_ns", "left_came", "right_came"):
        rows[name][600] = 0
    _write(folder, rows)
    promised = open_recording(folder).promised
    assert not promised[600] and promised[599] and promised[601]


@pytest.mark.parametrize("by", [-25, -2.5, 3, 3.5])
def test_the_comparison_starts_again_where_the_clock_was_set(tmp_path, by):
    folder = _clocked(tmp_path, 300, _set("right", 100, RAN_BACK if by < 0 else SET_FORWARD), right=[(100, by, None)])
    assert _holes(folder) == []


def test_a_pulse_missed_after_a_clock_set_is_still_a_hole(tmp_path):
    folder = _clocked(tmp_path, 300, _set("right", 100, RAN_BACK), right=[(100, -7.5, None), (103, 1, None)],
                      left=[(103, 1, None)])
    assert _holes(folder) == [(103, 1)]


def test_a_run_of_images_on_no_footing_resumes_from_its_last(tmp_path):
    """The clock stands still for 40 images and goes on: each took its count, and one line says so."""
    still = [(100 + k, -1, None) for k in range(40)]
    folder = _clocked(tmp_path, 400, _set("left", 100, STOOD_STILL, count=40), left=[*still, (200, 1, None)],
                      right=[(200, 1, None)])
    assert _holes(folder) == [(200, 1)]


def test_a_run_counts_the_eyes_images_and_not_the_rows(tmp_path):
    still = [(100 + k, -1, None) for k in range(12)]
    folder = _clocked(tmp_path, 300, _set("left", 100, STOOD_STILL, count=10), left=still,
                      gone={"left": [103, 107]})
    assert _holes(folder) == []


@pytest.mark.parametrize("no_time", [2**61, -(2**61), 2**62])
def test_images_with_no_time_of_their_own_enter_neither_the_period_nor_a_level(tmp_path, no_time):
    """Most of the left eye's images, so its median step would be theirs."""
    folder = _clocked(tmp_path, 500, _set("left", 100, NO_TIME, count=300), left=[(400, 0.5, None), (450, 1, None)],
                      right=[(450, 1, None)])
    rows = _rows(folder)
    rows["left_camera_ns"][100:400] = no_time
    _write(folder, rows)
    assert _holes(folder) == [(450, 1)]


def test_an_eye_whose_camera_gives_no_time_at_all_is_left_out(tmp_path):
    folder = _clocked(tmp_path, 200, _set("left", 0, NO_TIME, count=200), right=[(100, 1, None)])
    rows = _rows(folder)
    rows["left_camera_ns"] = 2**61
    _write(folder, rows)
    assert _holes(folder) == [(100, 1)]


@pytest.mark.parametrize(("moved", "events"), [
    (-1.2, [_set("left", 100, RAN_BACK), _unsure("left", 101)]),
    (0.8, [_set("left", 100, SET_FORWARD), _unsure("left", 101)]),
    (1.2, [_set("left", 100, SET_FORWARD), _set("left", 101, RAN_BACK)]),
])
def test_one_timestamp_off_moves_nothing_after_it(tmp_path, moved, events):
    """wl-xeyes' promise. A comparison anchored on the one image that was off would find the images after it a whole
    number of periods away, and `trigger_unsure` beside them: a hole that is not there."""
    assert _holes(_clocked(tmp_path, 200, *events, left=[(100, moved, 101)])) == []


def test_a_why_nobody_wrote_down_anchors_nothing(tmp_path):
    folder = _clocked(tmp_path, 200, _set("right", 100, "the camera's clock felt different"), right=[(100, -2.5, None)])
    recording = open_recording(folder)
    with pytest.raises(PieceRefused, match=r"moves -2\.50 periods against the pulses at row 100, and stays"):
        recording.pieces()[0].offsets()
    assert [n.code for n in recording.notes()] == ["camera_clock_set"]
    assert "the camera's clock felt different" in recording.notes()[0].text

    folder = _clocked(tmp_path, 200, _unsure("right", 100, "it could not say"), right=[(100, 1.5, None)], name="other")
    recording = open_recording(folder)
    with pytest.raises(PieceRefused, match=r"moves \+1\.50 periods"):
        recording.pieces()[0].offsets()
    assert [n.code for n in recording.notes()] == ["trigger_unsure"]


def test_an_unsure_miss_of_both_cameras_is_a_hole(tmp_path):
    """In a count's first 32 images a pulse neither camera saw takes the back end's count: it has no row."""
    folder = _clocked(tmp_path, 200, _unsure("left", 12), _unsure("right", 12), left=[(12, 1, None)],
                      right=[(12, 1, None)])
    assert _holes(folder) == [(12, 1)]


def test_an_unsure_miss_of_one_camera_alone_refuses_the_piece(tmp_path):
    """Its count stands one behind the other's from there on, so every later row pairs two triggers."""
    folder = _clocked(tmp_path, 200, _unsure("left", 12), left=[(12, 1, None)])
    with pytest.raises(PieceRefused, match="the two eyes' cameras disagree"):
        _holes(folder)


@pytest.mark.parametrize("by", [0.4, 1.5, -0.6, -1])
def test_an_unsure_shift_that_is_no_missed_pulse_starts_again_there(tmp_path, by):
    """The count was taken, and said. A shift down is no missed pulse either, whole or not."""
    assert _holes(_clocked(tmp_path, 200, _unsure("left", 100), left=[(100, by, None)])) == []
    with pytest.raises(PieceRefused, match="at row 100, and stays"):  # a line that names another image
        _holes(_clocked(tmp_path, 200, _unsure("left", 60), left=[(100, by, None)], name="other"))


@pytest.mark.parametrize("why", [ARRIVALS_TAKEN, PLACE_TAKEN])
def test_after_a_silence_the_comparison_starts_again(tmp_path, why):
    """300 pulses with no image: the tracker had better evidence than the clock, whole number up or not."""
    gone = {"left": range(100, 400), "right": range(100, 400)}
    folder = _clocked(tmp_path, 600, _unsure("left", 400, why), gone=gone, left=[(400, 1, None)])
    assert _holes(folder) == []


@pytest.mark.parametrize("why", [ARRIVALS_TAKEN, PLACE_TAKEN, MAY_BE_LATE])
def test_eyes_on_different_triggers_after_a_silence_refuse_the_piece(tmp_path, why):
    gone = {"left": range(100, 400), "right": range(100, 400)}
    folder = _clocked(tmp_path, 600, _unsure("left", 400, why), gone=gone, apart=1.0, since=400)
    with pytest.raises(PieceRefused, match=(
            r"^after the silence before pulse 400 the two eyes' images come 1\.00 periods apart at the least: the eyes "
            r"stand on different triggers$")):
        _holes(folder)
    assert _holes(_clocked(tmp_path, 600, _unsure("left", 400, why), gone=gone, apart=0.4, since=400, name="near")) == []


def test_the_arrivals_are_compared_after_the_image_that_was_named(tmp_path):
    """That image came late: against the other eye's one trigger on, it looks near while the eyes are apart. And one
    late image among the 32 rows moves nothing, since the least difference is judged."""
    gone = {"left": range(100, 400), "right": range(100, 400)}
    folder = _clocked(tmp_path, 600, _unsure("left", 400, MAY_BE_LATE), gone=gone, apart=1.0, since=400)
    rows = _rows(folder)
    rows["left_arrived_ns"][400] = rows["right_arrived_ns"][400]
    _write(folder, rows)
    with pytest.raises(PieceRefused, match="after the silence before pulse 400"):
        _holes(folder)

    rows["left_arrived_ns"][433] = rows["right_arrived_ns"][433]  # past the 32 rows
    _write(folder, rows)
    with pytest.raises(PieceRefused, match="after the silence before pulse 400"):
        _holes(folder)
    rows["left_arrived_ns"][432] = rows["right_arrived_ns"][432]  # the last of them
    _write(folder, rows)
    assert _holes(folder) == []


def test_with_no_later_pair_the_note_says_the_arrivals_were_not_compared(tmp_path):
    gone = {"left": range(100, 400), "right": range(100, 600)}
    recording = open_recording(_clocked(tmp_path, 600, _unsure("left", 400, ARRIVALS_TAKEN), gone=gone, apart=1.0, since=400))
    assert recording.pieces()[0].frame_gaps() == ()
    (note,) = recording.notes()
    assert note.code == "trigger_unsure"
    assert note.text.endswith(TOO_FEW)


def _two_counts(tmp_path: Path, *events: dict, right=()) -> Path:
    """Two counts of 200 rows, pulses from 0 in each: run 1 then 2 in the first, 3 in the second."""
    folder = _clocked(tmp_path, 400, *events, right=right)
    rows = _rows(folder)
    rows["pulse"][200:] -= 200
    rows["restarts"][200:] = 1
    rows["run"][50:200], rows["run"][200:] = 2, 3
    _write(folder, rows)
    return folder


def test_an_event_is_found_by_its_runs_piece_and_its_pulse(tmp_path):
    """Pulse 30 is in both counts, and one count holds two runs: a line written after the run changed carries the
    later one, though its pulse's row holds the earlier."""
    first, second = open_recording(_two_counts(tmp_path, _set("right", 30, RAN_BACK, run=2),
                                               right=[(30, -2.5, None)])).pieces()
    assert first.frame_gaps() == () == second.frame_gaps()

    folder = tmp_path / "later"
    first, second = open_recording(_two_counts(folder, _set("right", 30, RAN_BACK, run=3), right=[(230, -2.5, None)])).pieces()
    assert first.frame_gaps() == () == second.frame_gaps()

    folder = tmp_path / "wrong"
    first, second = open_recording(_two_counts(folder, _set("right", 30, RAN_BACK, run=1), right=[(230, -2.5, None)])).pieces()
    assert first.frame_gaps() == ()
    with pytest.raises(PieceRefused, match="at row 30, and stays"):
        second.frame_gaps()


def test_an_event_with_no_row_is_noted_and_never_fatal(tmp_path):
    lost = [_set("right", 5000, RAN_BACK), _set("right", 20, RAN_BACK, run=9),
            {"lab_ns": 0, "event": "trigger_unsure", "why": COUNT_TAKEN},
            {"lab_ns": 0, "run": 1, "pulse": "x", "event": "camera_clock_set", "eye": "left", "count": -3}]
    recording = open_recording(_clocked(tmp_path, 100, *lost))
    assert recording.pieces()[0].frame_gaps() == ()
    notes = recording.notes()
    assert [n.code for n in notes] == ["camera_clock_set", "camera_clock_set", "trigger_unsure", "camera_clock_set"]
    assert all(n.where == "recording 1" and "no row of it was found" in n.text for n in notes)


def test_an_unsure_note_says_eye_pulse_count_and_why(tmp_path):
    recording = open_recording(_clocked(tmp_path, 100, _unsure("left", 40, count=3)))
    assert [(n.code, n.text) for n in recording.notes()] == [(
        "trigger_unsure", f"the left eye's images from pulse 40 on (count 3) may stand on another trigger: {COUNT_TAKEN}")]


def test_notes_are_told_of_a_recording_whose_pieces_cannot_be_cut(tmp_path):
    folder = _clocked(tmp_path, 100, _set("right", 30, RAN_BACK))
    rows = _rows(folder)
    rows["restarts"][:50] = 1
    _write(folder, rows)
    assert [n.code for n in open_recording(folder).notes()] == ["camera_clock_set"]


# --- From footing to footing (spec section 15.20) --------------------------------------------------------


def test_a_hole_inside_one_eyes_silence_that_ends_in_its_own_clock_set(tmp_path):
    """The right eye is silent over the hole and starts again after it: it shows no hole of its own."""
    folder = _clocked(tmp_path, 120, _set("right", 50, RAN_BACK), left=[(40, 1, None)], right=[(50, -9.5, None)],
                      gone={"right": range(30, 50)})
    assert _holes(folder) == [(40, 1)]


def _jumped(n: int, hole: int, jump: int, right_gone) -> np.ndarray:
    """Both eyes' rows with one hole before row `hole`, five pulses with no row before row `jump`."""
    pulse, came, camera_ns = shifted(n, at=hole, by=1)
    pulse[jump:] += 5
    camera_ns[jump:] += 5 * PERIOD
    right_came = came.copy()
    right_came[list(right_gone)] = 0
    return _two_eyes((pulse, came, camera_ns), (pulse, came, camera_ns), right_came=right_came)


@pytest.mark.parametrize(("hole", "gone"), [(21, [20]), (15, [17]), (12, range(10, 30))])
def test_a_hole_one_eye_did_not_show_beside_an_explained_jump(hole, gone):
    """Before the jump, or after it, the other eye kept its footing across the hole and shows it."""
    rows = _jumped(60, hole, 20, gone)
    assert np.flatnonzero(piece_holes(rows)).tolist() == [hole] and piece_holes(rows)[hole] == 1
    swapped = rows.copy()
    for name in ("came", "camera_ns"):
        swapped[f"left_{name}"], swapped[f"right_{name}"] = rows[f"right_{name}"], rows[f"left_{name}"]
    assert piece_holes(swapped).tolist() == piece_holes(rows).tolist()


@pytest.mark.parametrize("start", ["jump", "clock set"])
def test_a_lasting_disagreement_after_both_eyes_start_again_refuses(tmp_path, start):
    """Once both took a row, each eye's holes count against the other's again."""
    if start == "jump":
        rows = _jumped(60, 15, 20, [17])
        rows["left_camera_ns"][40:] += PERIOD
        with pytest.raises(PieceRefused, match="the two eyes' cameras disagree"):
            piece_holes(rows)
        return
    folder = _clocked(tmp_path, 120, _set("right", 50, RAN_BACK), left=[(40, 1, None), (80, 1, None)],
                      right=[(50, -9.5, None)], gone={"right": range(30, 50)})
    with pytest.raises(PieceRefused, match="the two eyes' cameras disagree"):
        _holes(folder)


def test_two_eyes_that_both_start_again_over_a_hole_show_none(tmp_path):
    """What a new footing hides: no eye kept its own across the hole, so nothing in the file's clocks tells of it."""
    folder = _clocked(tmp_path, 200, _set("left", 100, RAN_BACK), _set("right", 104, RAN_BACK),
                      left=[(100, -7, None)], right=[(104, -7, None)], gone={"left": range(90, 100), "right": range(90, 104)})
    assert _holes(folder) == []


def _restarted(seed: int, n: int = 600):
    """Two eyes' rows with holes both cameras show, explained jumps, single images missed by one eye, a silence of one
    eye, and clocks set (named): `(rows, said, holes)`. Holes, jumps and sets are 14 rows or more apart."""
    rng = np.random.default_rng(30_000 + seed)
    places = rng.permutation(np.arange(14, n - 14, 14))
    holes = sorted((int(at), int(rng.choice([1, 2]))) for at in places[:4])
    pulse = np.arange(n, dtype=np.int64)
    for at in places[4:6]:
        pulse[at:] += int(rng.integers(2, 9))
    true = pulse.astype(np.float64)
    for at, k in holes:
        true[at:] += k
    missed_by = np.where(rng.random(n) < 0.05, rng.integers(0, 2, n), -1)
    silent, start = int(rng.integers(0, 2)), int(rng.integers(0, n - 60))
    missed_by[start:start + 60] = silent
    eyes, said = [], {}
    for k, eye in enumerate(EYES):
        came = (missed_by != k).astype(np.uint8)
        clock = true + rng.normal(0, 0.02, n)
        named = []
        for at in places[6 + 2 * k:8 + 2 * k]:
            clock[at:] += rng.uniform(-30, 30)
            named.append((int(at) + int(np.argmax(came[at:])), 1))
        eyes.append((pulse, came, np.round(clock * PERIOD).astype(np.int64) + 40_000))
        said[eye] = named
    return _two_eyes(*eyes), said, holes


@pytest.mark.parametrize("seed", range(60))
def test_holes_among_jumps_misses_and_clocks_set_are_found_where_an_eye_shows_them(seed):
    """Every hole is found with its size. It moves past its row only over rows neither eye tells of; and a hole is
    lost only where no eye kept its footing across it."""
    from wl_xsavefile.eye.xeyes import ClockSaid

    rows, said, holes = _restarted(seed)
    found = piece_holes(rows, {eye: ClockSaid(again=tuple(sorted(named))) for eye, named in said.items()})
    assert [(int(at), int(found[at])) for at in np.flatnonzero(found)] == holes


@pytest.mark.parametrize("by", [-1.29, 1.2])
def test_a_pulse_missed_just_after_a_timestamp_that_was_off_is_still_a_hole(tmp_path, by):
    """The image after it is back on the level, and that is enough to know the clock was not set."""
    events = [_set("left", 100, RAN_BACK), _unsure("left", 101), _unsure("left", 104), _unsure("right", 104)]
    assert _holes(_clocked(tmp_path, 200, *events, left=[(100, by, 101), (104, 1, None)], right=[(104, 1, None)])) == [
        (104, 1)]


def test_a_count_taken_after_a_silence_is_a_silences_too(tmp_path):
    """The clock agreed with neither the count nor the arrivals there, so a whole number of periods up is no missed
    pulse; and the eyes' arrivals are compared, for one eye may have taken its count and the other the arrivals, the
    whole silence apart. `value`, the step in periods, says that it was a silence."""
    gone = {"left": range(100, 400), "right": range(100, 400)}
    left = _unsure("left", 400, value=303.0)
    other = _unsure("right", 400, ARRIVALS_TAKEN)
    assert _holes(_clocked(tmp_path, 600, left, other, gone=gone, left=[(400, 2, None)])) == []
    with pytest.raises(PieceRefused, match="after the silence before pulse 400 .* 300.00 periods apart"):
        _holes(_clocked(tmp_path, 600, left, other, gone=gone, left=[(400, 2, None)], apart=300.0, since=400, name="apart"))


# --- The eyes' arrivals wherever a footing begins (spec section 15.17) -----------------------------------


def _placed(tmp_path: Path, eye: str, *events: dict, off=(), late: dict | None = None, n: int = 1500) -> Path:
    """What wl-xeyes writes where one eye's images stand on other triggers than their own: no pulse is missing and
    neither camera's clock leaves the pulses but by `moves` (named). `off` are `(row, by)`: from `row` on, `eye`'s
    images come `by` periods later than the pulse they stand on. `late[eye]` are `(row, by)` for one image alone."""
    moves = [(e["pulse"], e.pop("moved"), None) for e in events if "moved" in e]
    folder = _clocked(tmp_path, n, *events, **{eye: moves})
    rows = _rows(folder)
    for row, by in off:
        rows[f"{eye}_arrived_ns"][row:] += int(by * PERIOD)
    for which, images in (late or {}).items():
        for row, by in images:
            rows[f"{which}_arrived_ns"][row] += int(by * PERIOD)
    _write(folder, rows)
    return folder


APART = r"the two eyes' images come 1\.00 periods apart at the least: the eyes stand on different triggers$"


def _simulated(tmp_path: Path, eye: str, missed=(), first: int = 0, set_at: int | None = None,
               by: float = 0.0) -> Path:
    """The rows wl-xeyes makes of 1500 triggers of which one eye missed some where its clock could not say so: at a
    set, or in the count's first images. Each of its images stands at its count, a trigger or more too early."""
    n = 1500
    folder = _clocked(tmp_path, n)
    rows = _rows(folder)
    seen = np.setdiff1d(np.arange(first, n), missed)
    camera = seen.astype(float)
    if set_at is not None:
        camera[seen >= set_at] += by
    came = rows[f"{eye}_came"]
    came[:] = 0
    came[:len(seen)] = 1
    rows[f"{eye}_camera_ns"] = 0
    rows[f"{eye}_camera_ns"][:len(seen)] = np.round(camera * PERIOD).astype(np.int64) + 40_000
    rows[f"{eye}_arrived_ns"] = 0
    rows[f"{eye}_arrived_ns"][:len(seen)] = (seen * PERIOD).astype(np.int64) + 10**9
    _write(folder, rows)
    return folder


@pytest.mark.parametrize("eye", EYES)
@pytest.mark.parametrize(("missed", "first", "set_at", "by", "pulse", "words"), [
    ((500,), 0, 500, -7.5, 500, "after the {eye} eye's comparison starts again at pulse 500 the .* 1.00 periods"),
    ((500,), 0, 500, 40.3, 500, "after the {eye} eye's comparison starts again at pulse 500 the .* 1.00 periods"),
    ((12,), 0, 14, -7.5, 13, "after the {eye} eye's comparison starts again at pulse 13 the .* 1.00 periods"),
    ((), 3, None, 0.0, None, "from the piece's first pulse 0 the .* 3.00 periods")])
def test_an_eye_on_other_triggers_where_its_comparison_begins_refuses_the_piece(
        tmp_path, eye, missed, first, set_at, by, pulse, words):
    """Neither camera's clock can say it there. The eyes' arrivals do."""
    folder = _simulated(tmp_path, eye, missed, first, set_at, by)
    if pulse is not None:  # wl-xeyes takes the count at the jump forward, and says that it is unsure
        _add_events(folder, _set(eye, pulse, RAN_BACK) if by < 0 else _unsure(eye, pulse, value=by + 1))
    with pytest.raises(PieceRefused, match=(
            f"^{words.format(eye=eye)} apart at the least: the eyes stand on different triggers$")):
        _holes(folder)


@pytest.mark.parametrize("eye", EYES)
def test_late_images_where_a_footing_begins_refuse_nothing(tmp_path, eye):
    """Images come late, never early, and a few at a time: the least difference among 32 rows is judged."""
    other = EYES[1 - EYES.index(eye)]
    late = {eye: [(k, 0.9) for k in (0, 1, 2, 500, 501, 503)], other: [(k, 1.4) for k in (3, 4, 502, 504)]}
    assert _holes(_placed(tmp_path, eye, {**_set(eye, 500, RAN_BACK), "moved": -7.5}, late=late)) == []


@pytest.mark.parametrize("eye", EYES)
def test_the_eyes_arrivals_are_compared_after_an_explained_jump(tmp_path, eye):
    folder = _placed(tmp_path, eye, {"lab_ns": 0, "run": 1, "event": "absent", "first": 300, "last": 5799,
                                     "pulse": 300, "count": 5500}, off=[(300, 1.0)], n=600)
    rows = _rows(folder)
    rows["pulse"][300:] += 5500
    for each in EYES:
        rows[f"{each}_camera_ns"][300:] += int(5500 * PERIOD)
    _write(folder, rows)
    with pytest.raises(PieceRefused, match="^from pulse 5800, after a jump, " + APART):
        _holes(folder)


def test_a_window_ends_where_the_next_footing_begins(tmp_path):
    """The left eye stands a trigger off from row 100 to the right eye's restart at 110, and on its own after: rows
    from 111 on belong to the second footing, and do not speak for the first."""
    events = [_set("left", 100, RAN_BACK), _set("right", 110, RAN_BACK)]
    folder = _clocked(tmp_path, 300, *events, left=[(100, -7.5, None)], right=[(110, -7.5, None)])
    assert _holes(folder) == []
    rows = _rows(folder)
    rows["left_arrived_ns"][100:110] += int(PERIOD)
    _write(folder, rows)
    with pytest.raises(PieceRefused, match="^after the left eye's comparison starts again at pulse 100 " + APART):
        _holes(folder)


def test_after_a_run_the_arrivals_are_compared_after_the_silence_in_it(tmp_path):
    """One line speaks of images 100 to 102 of the left eye, and the silence came before the last of them. That one
    came late, by a period: beside the right eye's it looks near, while the eyes stand a trigger apart."""
    line = _unsure("left", 100, COUNT_TAKEN, count=3, value=303.0)
    folder = _clocked(tmp_path, 400, line, left=[(100, 0.4, 101), (102, 303, None)], apart=1.0)
    rows = _rows(folder)
    rows["right_arrived_ns"][:102] -= int(PERIOD)
    rows["left_arrived_ns"][102] = rows["right_arrived_ns"][102]
    _write(folder, rows)
    with pytest.raises(PieceRefused, match=r"^after the silence in the images from pulse 100 on \(count 3\) " + APART):
        _holes(folder)


def test_a_window_is_found_past_rows_no_pair_holds(tmp_path):
    """The right eye saw nothing for 1000 rows after the left's restart: the next pairs are compared."""
    folder = _clocked(tmp_path, 1500, _set("left", 200, RAN_BACK), left=[(200, -7.5, None)],
                      gone={"right": range(195, 1200)})
    assert _holes(folder) == []
    rows = _rows(folder)
    rows["left_arrived_ns"][200:] += int(PERIOD)
    _write(folder, rows)
    with pytest.raises(PieceRefused, match="^after the left eye's comparison starts again at pulse 200 " + APART):
        _holes(folder)


@pytest.mark.parametrize("name", list(GOLDEN))
def test_every_golden_reads_with_its_eyes_arrivals_compared(name):
    for recording in read_xeyes(GOLDEN[name]):
        for piece in recording.pieces():
            assert len(piece.offsets()) == piece.n_rows


# --- Too few pairs to judge by (spec section 15.17) -------------------------------------------------------


def _delayed(folder: Path, eye: str, row: int, by: float = 0.6) -> Path:
    rows = _rows(folder)
    rows[f"{eye}_arrived_ns"][row] += int(by * PERIOD)
    _write(folder, rows)
    return folder


def test_one_late_image_between_two_restarts_refuses_nothing(tmp_path):
    events = [_set("left", 100, RAN_BACK), _set("right", 102, RAN_BACK)]
    folder = _clocked(tmp_path, 300, *events, left=[(100, -7.5, None)], right=[(102, -7.5, None)])
    assert _holes(_delayed(folder, "left", 101)) == []


def test_one_late_image_after_a_restart_at_the_pieces_end_refuses_nothing(tmp_path):
    folder = _clocked(tmp_path, 300, _set("left", 298, RAN_BACK), left=[(298, -7.5, None)])
    assert _holes(_delayed(folder, "right", 299)) == []


def test_one_late_row_between_two_jumps_refuses_nothing(tmp_path):
    """Rows the recorder lost on both sides of row 100, which is alone in its stretch."""
    folder = _clocked(tmp_path, 300, {"lab_ns": 0, "run": 1, "pulse": 0, "event": "rows_lost", "count": 20})
    rows = _rows(folder)
    for at in (100, 101):
        rows["pulse"][at:] += 10
        for eye in EYES:
            rows[f"{eye}_camera_ns"][at:] += int(10 * PERIOD)
            rows[f"{eye}_arrived_ns"][at:] += int(10 * PERIOD)
    _write(folder, rows)
    assert _holes(_delayed(folder, "right", 100)) == [(100, 10), (101, 10)]


def test_a_piece_of_one_late_row_refuses_nothing(tmp_path):
    assert _holes(_delayed(_clocked(tmp_path, 1), "right", 0)) == []


@pytest.mark.parametrize("eye", EYES)
def test_five_pairs_apart_refuse_and_four_do_not(tmp_path, eye):
    """The restart's own row is left out, so the piece ends 5 rows after it, then 4."""
    for n, refused in ((106, True), (105, False)):
        folder = _clocked(tmp_path, n, _set(eye, 100, RAN_BACK), **{eye: [(100, -7.5, None)]}, name=str(n))
        rows = _rows(folder)
        rows[f"{eye}_arrived_ns"][100:] += int(PERIOD)
        _write(folder, rows)
        if refused:
            with pytest.raises(PieceRefused, match=f"^after the {eye} eye's comparison starts again at pulse 100 " + APART):
                _holes(folder)
        else:
            assert _holes(folder) == []


TOO_FEW = ("; fewer than 5 rows from there to where a comparison next begins have both eyes' images, so their arrivals "
           "were not compared")


@pytest.mark.parametrize(("restart", "told"), [(405, True), (406, False)])
def test_a_silences_note_is_judged_by_the_rows_that_were_compared(tmp_path, restart, told):
    """The right eye's restart ends the silence's rows, 401 to `restart`; that pairs follow later says nothing."""
    gone = {"left": range(100, 400), "right": range(100, 400)}
    recording = open_recording(_clocked(tmp_path, 600, _unsure("left", 400, ARRIVALS_TAKEN),
                                        _set("right", restart, RAN_BACK), gone=gone, right=[(restart, -7.5, None)]))
    assert recording.pieces()[0].frame_gaps() == ()
    assert recording.notes()[0].text.endswith(TOO_FEW) == told


def test_a_silences_note_in_a_refused_piece_says_the_arrivals_were_not_compared(tmp_path):
    gone = {"left": range(100, 400), "right": range(100, 400)}
    recording = open_recording(_clocked(tmp_path, 600, _unsure("left", 400, ARRIVALS_TAKEN), gone=gone,
                                        right=[(500, -7.5, None)]))
    with pytest.raises(PieceRefused, match="and stays"):
        recording.pieces()[0].offsets()
    assert recording.notes()[0].text.endswith("; the piece is refused, so their arrivals were not compared")
