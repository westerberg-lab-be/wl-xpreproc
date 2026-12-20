"""wl-xeyes' pieces, each timed alone (design spec `2026-12-19-xeyes-reader-design.md` sections 7.1 and 9).

A session's recordings, and a recording's restarts, are separate pieces: each is extracted from its own first
row, so nothing before it shifts its barcodes, and a hole the pulses count (`absent`) shifts none after it. Each
test reads wl-xeyes' version-1 goldens as written, and waits on them (`waits_on_v1`).

`what.json` is read as version 0's states it (`tests/fixtures/xeyes/v0/files/what.json`): the barcodes as
`{"starts_ms", "value"}` on the session's time, at the top or under the case's own name, and a case's recordings
as `{"starts_ms", "first_pulse", "seconds"}` under its name, as `killed`'s are, in the order of their numbers.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from wl_sync.barcode import decode_edges

from tests.xeyes_goldens import V1_CASES, waits_on_v1
from wl_xpreproc.contracts.paths import XEYES_SYSTEM
from wl_xpreproc.eye.xeyes import read_xeyes
from wl_xpreproc.timebase.extract import extract_xeyes, find_recordings


def _what(xeyes_dir: Path) -> dict:
    """The `what.json` nearest above a golden's `xeyes/` folder."""
    return json.loads(next(folder / "what.json" for folder in xeyes_dir.parents
                           if (folder / "what.json").is_file()).read_text())


def _stated(what: dict, xeyes_dir: Path, field: str):
    """`field` as `what.json` states it for this case: under the case's own name, else at the top."""
    case = what.get(xeyes_dir.parent.name)
    return case[field] if isinstance(case, dict) and field in case else what[field]


def _stated_us(what: dict, xeyes_dir: Path) -> dict[int, float]:
    """Each stated barcode's start, by value, in microseconds of session time."""
    return {barcode["value"]: barcode["starts_ms"] * 1000.0 for barcode in _stated(what, xeyes_dir, "barcodes")}


def _decoded(path: Path):
    stream = extract_xeyes(path)
    return stream, decode_edges(list(stream.edges))


def _spaced_as_stated(barcodes, stated_us: dict[int, float], period_us: float) -> bool:
    """Each decoded barcode lies where `what.json` says, measured from the first: nothing between shifted it."""
    first = barcodes[0]
    return all(abs((b.start_us - first.start_us) - (stated_us[b.value] - stated_us[first.value])) <= period_us
               for b in barcodes)


@waits_on_v1("two_long_pieces")
def test_two_xeyes_recordings_are_two_pieces_with_a_named_gap_and_nothing_shifted():
    xeyes_dir = V1_CASES["two_long_pieces"]
    what = _what(xeyes_dir)
    recordings = read_xeyes(xeyes_dir)
    assert len(recordings) == 2
    assert [[piece.segment_id for piece in r.pieces()] for r in recordings] == [
        [f"{r.number}/0"] for r in recordings]
    paths = find_recordings(XEYES_SYSTEM, xeyes_dir)
    assert [path.relative_to(xeyes_dir).as_posix() for path in paths] == [f"{r.number}/0" for r in recordings]

    stated = _stated(what, xeyes_dir, "recordings")
    starts_us = [recording["starts_ms"] * 1000.0 for recording in stated]
    # The gap between them is named: the second starts after the first has ended.
    assert starts_us[1] > starts_us[0] + stated[0]["seconds"] * 1e6
    barcodes_us = _stated_us(what, xeyes_dir)
    for path, start_us in zip(paths, starts_us, strict=True):
        stream, barcodes = _decoded(path)
        period_us = 1e6 / stream.fs_hz
        assert barcodes, f"{path}: no barcode in a long piece"
        # Its first barcode, on its own clock from its own first row, where what.json puts it in its recording.
        assert abs(barcodes[0].start_us - (barcodes_us[barcodes[0].value] - start_us)) <= period_us
        assert _spaced_as_stated(barcodes, barcodes_us, period_us)


@waits_on_v1("restarts")
def test_a_restart_is_placed_as_its_own_piece():
    xeyes_dir = V1_CASES["restarts"]
    what = _what(xeyes_dir)
    recordings = read_xeyes(xeyes_dir)
    ((index, recording),) = [(i, r) for i, r in enumerate(recordings) if len(r.pieces()) > 1]
    told = _stated(what, xeyes_dir, "recordings")[index]
    paths = {path.relative_to(xeyes_dir).as_posix(): path for path in find_recordings(XEYES_SYSTEM, xeyes_dir)}
    barcodes_us = _stated_us(what, xeyes_dir)
    seen = 0
    for piece in recording.pieces():
        stream, barcodes = _decoded(paths[piece.segment_id])
        period_us = 1e6 / stream.fs_hz
        # Counted from its own first pulse, never from the recording's first row.
        assert stream.n_samples == int(piece.offsets()[-1]) + 1
        assert all(0 <= start <= stream.n_samples * period_us + 1e6 for start, _level in stream.edges)
        if barcodes:
            # Its first barcode, on its own clock from its own first pulse, where what.json puts it: the
            # recording's start, plus the pulses from the recording's first to the piece's. A piece shifted whole
            # moves this, which the spacing below cannot see.
            first_pulse = int(recording.rows["pulse"][piece.rows][0])
            start_us = told["starts_ms"] * 1000.0 + (first_pulse - told["first_pulse"]) * period_us
            assert abs(barcodes[0].start_us - (barcodes_us[barcodes[0].value] - start_us)) <= period_us
            assert _spaced_as_stated(barcodes, barcodes_us, period_us)
            seen += 1
    assert seen


@waits_on_v1("absent")
def test_an_absent_hole_shifts_no_later_barcode():
    xeyes_dir = V1_CASES["absent"]
    what = _what(xeyes_dir)
    barcodes_us = _stated_us(what, xeyes_dir)
    paths = {path.relative_to(xeyes_dir).as_posix(): path for path in find_recordings(XEYES_SYSTEM, xeyes_dir)}
    straddled = 0
    for recording in read_xeyes(xeyes_dir):
        told = [event for event in recording.events if event.get("event") == "absent"]
        for piece in recording.pieces():
            pulse = recording.rows["pulse"][piece.rows].astype(np.int64)
            offsets = piece.offsets()
            # Each absent hole's first sample after it, in the piece's own samples.
            after = [int(offsets[np.flatnonzero(pulse == event["first"] - 1)[0] + 1]) for event in told
                     if (pulse == event["first"] - 1).any()]
            if not after:
                continue
            stream, barcodes = _decoded(paths[piece.segment_id])
            period_us = 1e6 / stream.fs_hz
            if barcodes:
                assert _spaced_as_stated(barcodes, barcodes_us, period_us)
                straddled += sum(barcodes[0].start_us < sample * period_us < barcodes[-1].start_us
                                 for sample in after)
    assert straddled, "no absent hole lies between two decoded barcodes"
