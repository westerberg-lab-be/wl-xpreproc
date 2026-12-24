"""wl-xeyes' pieces, each timed alone (design spec `2026-12-19-xeyes-reader-design.md` sections 7.1 and 9).

A session's recordings, and a recording's restarts, are separate pieces: each is extracted from its own first
row, so nothing before it shifts its barcodes, and a hole the pulses count (`absent`) shifts none after it. Each
test reads wl-xeyes' version-1 goldens as written, and what their `what.json` says of them under `version_1`: a
barcode each second of the session's time, and each recording's start and pieces.
"""

from __future__ import annotations

from pathlib import Path

from wl_sync.barcode import decode_edges

from tests.xeyes_goldens import V1_CASES, WHAT
from wl_xsavefile.contracts.paths import XEYES_SYSTEM
from wl_xsavefile.eye.xeyes import read_xeyes
from wl_xsavefile.timebase.extract import extract_xeyes, find_recordings


# The first barcode's start and value, and the time from one to the next (`what.json`'s `version_1.barcode`).
FIRST_US, FIRST_VALUE, EACH_US = 100_000.0, 0x5EED0000, 1_000_000.0


def _stated_us(value: int) -> float:
    """Where `what.json` puts the barcode of this value, in microseconds of the session's time."""
    assert value >= FIRST_VALUE
    return FIRST_US + (value - FIRST_VALUE) * EACH_US


def _stated_pieces() -> dict[str, tuple[float, float]]:
    """Each piece's start and length in the `pieces` golden, in microseconds, by its segment id."""
    found = {}
    for number, recording in enumerate(WHAT["version_1"]["pieces"]["recordings"], start=1):
        at = recording["starts_ms"] * 1000.0
        for restarts, piece in enumerate(recording["pieces"]):
            at += piece.get("after_ms", 0) * 1000.0
            found[f"{number}/{restarts}"] = (at, piece["seconds"] * 1e6)
            at += piece["seconds"] * 1e6
    return found


def _decoded(path: Path):
    stream = extract_xeyes(path)
    return stream, decode_edges(list(stream.edges))


def _where_stated(barcodes, start_us: float, period_us: float) -> bool:
    """Each decoded barcode lies where `what.json` says, on the clock of a piece that began at `start_us`. A piece
    shifted whole moves the first, and a hole miscounted inside it moves those after the hole."""
    return all(abs(b.start_us - (_stated_us(b.value) - start_us)) <= period_us for b in barcodes)


def test_what_json_says_the_barcodes_these_tests_expect():
    assert WHAT["version_1"]["barcode"] == (
        "a code each second of the session's time from 0.1 s on, 0x5EED0000 and one more each time")


def test_two_xeyes_recordings_are_two_pieces_with_a_named_gap_and_nothing_shifted():
    xeyes_dir = V1_CASES["two_long_pieces"]
    recordings = read_xeyes(xeyes_dir)
    stated = _stated_pieces()
    assert [piece.segment_id for r in recordings for piece in r.pieces()] == list(stated) == ["1/0", "1/1", "2/0"]
    paths = find_recordings(XEYES_SYSTEM, xeyes_dir)
    assert [path.relative_to(xeyes_dir).as_posix() for path in paths] == list(stated)

    # The gap between the recordings is named: the second starts after the first has ended.
    (last_us, last_long_us), (second_us, _) = stated["1/1"], stated["2/0"]
    assert second_us > last_us + last_long_us
    for path, (start_us, long_us) in zip(paths, stated.values(), strict=True):
        stream, barcodes = _decoded(path)
        period_us = 1e6 / stream.fs_hz
        assert stream.n_samples * period_us == long_us
        assert barcodes, f"{path}: no barcode in a long piece"
        assert _where_stated(barcodes, start_us, period_us)


def test_a_restart_is_placed_as_its_own_piece():
    """Its pulses count from 0 again, and it is extracted from its own first row, never from the recording's."""
    xeyes_dir = V1_CASES["restarts"]
    (recording,) = [r for r in read_xeyes(xeyes_dir) if len(r.pieces()) > 1]
    before, after = recording.pieces()
    pulse = recording.rows["pulse"]
    assert (int(pulse[before.rows][0]), int(pulse[after.rows][0])) == (5000, 0)
    paths = {path.relative_to(xeyes_dir).as_posix(): path for path in find_recordings(XEYES_SYSTEM, xeyes_dir)}
    for piece in (before, after):
        stream, barcodes = _decoded(paths[piece.segment_id])
        period_us = 1e6 / stream.fs_hz
        assert stream.n_samples == int(piece.offsets()[-1]) + 1
        assert all(0 <= start <= stream.n_samples * period_us for start, _level in stream.edges)
        assert barcodes and _where_stated(barcodes, _stated_pieces()[piece.segment_id][0], period_us)


def test_an_absent_hole_shifts_no_later_barcode():
    """Eleven seconds with no row, of which the pulses count every period: the barcode after them is where it is said
    to be, though its rows follow straight on from those before."""
    said = WHAT["version_1"]["absent"]
    xeyes_dir = V1_CASES["absent"]
    (path,) = find_recordings(XEYES_SYSTEM, xeyes_dir)
    stream, barcodes = _decoded(path)
    period_us = 1e6 / stream.fs_hz
    assert stream.n_samples * period_us == sum(said.values()) * 1e6
    # The first barcode begins before the silence, too soon after the piece's start to decode, so its first edge
    # says that the piece's clock is the session's; the one that decodes is after the silence.
    assert next(tick for tick, level in stream.edges if level == 1) == FIRST_US
    assert barcodes and barcodes[0].start_us > (said["before_s"] + said["silent_s"]) * 1e6
    assert _where_stated(barcodes, 0.0, period_us)
