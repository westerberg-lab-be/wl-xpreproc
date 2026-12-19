"""`xeyes` as an acquisition system: its pieces are its recordings and its header barcode is the line."""

from __future__ import annotations

import json
import shutil

import numpy as np
import pytest
from wl_sync.barcode import FRAME_US, decode_edges

from tests.xeyes_goldens import GOLDEN, WHAT, waits_on_v1
from wl_xpreproc.contracts.paths import SYSTEMS, XEYES_SYSTEM
from wl_xpreproc.eye.xeyes import open_recording
from wl_xpreproc.timebase.extract import (
    EXTRACTORS,
    BitStream,
    barcode_clear_of_gaps,
    extract_xeyes,
    find_recordings,
    hold_unknown,
    read_at_us,
)
from wl_xpreproc.timebase.segments import scan_recording


@pytest.mark.parametrize(("rate", "period_us"), [("1000", 1000), ("500", 2000)])
def test_the_goldens_decode_both_barcodes_where_what_json_says(rate, period_us):
    stream = extract_xeyes(GOLDEN[rate] / "1" / "0")
    decoded = decode_edges(list(stream.edges))
    assert [b.value for b in decoded] == [b["value"] for b in WHAT["barcodes"]]
    assert [abs(b.start_us - b_["starts_ms"] * 1000) <= period_us
            for b, b_ in zip(decoded, WHAT["barcodes"])] == [True, True]
    assert stream.fs_hz == float(rate) and stream.n_samples > 0


def test_xeyes_is_a_system_with_an_extractor():
    assert SYSTEMS[-1] == XEYES_SYSTEM == "xeyes"
    assert EXTRACTORS[XEYES_SYSTEM] is extract_xeyes


def test_find_recordings_lists_pieces():
    found = find_recordings(XEYES_SYSTEM, GOLDEN["killed"])
    assert [p.relative_to(GOLDEN["killed"]).as_posix() for p in found] == ["1/0", "2/0"]


def test_find_recordings_of_an_absent_folder_is_empty(tmp_path):
    assert find_recordings(XEYES_SYSTEM, tmp_path / "xeyes") == []


def test_killed_has_no_barcode():
    for path in find_recordings(XEYES_SYSTEM, GOLDEN["killed"]):
        assert scan_recording(XEYES_SYSTEM, path).barcodes == ()


def test_inverted_inverts_and_two_stays_unknown(tmp_path):
    folder = tmp_path / "1"
    shutil.copytree(GOLDEN["1000"] / "1", folder)
    plain = open_recording(folder).pieces()[0].barcode_bits()
    about = json.loads((folder / "live.json").read_text())
    about["barcode"]["inverted"] = True
    (folder / "live.json").write_text(json.dumps(about))
    inverted = open_recording(folder).pieces()[0].barcode_bits()
    assert np.array_equal(inverted, 1 - plain)
    # and the extractor reads what the piece gives it
    assert extract_xeyes(folder / "0").edges[0][1] != extract_xeyes(GOLDEN["1000"] / "1" / "0").edges[0][1]


def test_unknown_rows_hold_the_previous_level_and_bracket_a_span():
    levels, spans = hold_unknown(np.array([0, 1, 2, 2, 1], dtype=np.uint8), np.array([0, 1, 2, 3, 4]))
    assert levels.tolist() == [0, 1, 1, 1, 1]
    assert spans == [(1, 4)]
    levels, spans = hold_unknown(np.array([0, 1, 2, 0], dtype=np.uint8), np.array([0, 1, 2, 5]))
    assert levels.tolist() == [0, 1, 1, 0]
    assert spans == [(1, 5)]


def test_read_at_null_is_no_shift_and_a_value_shifts_the_edges():
    assert read_at_us({"read_at": None}) == 0
    assert read_at_us({}) == 0
    assert read_at_us({"read_at": {"ns": 1_500_000, "error_ns": 1000}}) == 1500


def test_the_read_at_shifts_every_edge(tmp_path, monkeypatch):
    from wl_xpreproc.timebase import extract
    base = extract_xeyes(GOLDEN["1000"] / "1" / "0")
    monkeypatch.setattr(extract, "read_at_us", lambda barcode: 1500)
    shifted = extract_xeyes(GOLDEN["1000"] / "1" / "0")
    assert [(t + 1500, v) for t, v in base.edges] == list(shifted.edges)


def test_an_unknown_bit_drops_a_barcode_that_overlaps_it():
    from wl_sync.barcode import Barcode
    word = Barcode(value=1, start_us=10_000)
    inside = ((10_000 + FRAME_US // 2, 10_000 + FRAME_US // 2 + 500),)
    outside = ((10_000 + FRAME_US, 10_000 + FRAME_US + 500),)
    assert not barcode_clear_of_gaps(word, inside)
    assert barcode_clear_of_gaps(word, outside)


def test_a_stream_keeps_unknown_spans_apart_from_gaps():
    stream = BitStream(edges=(), fs_hz=1000.0, n_samples=0)
    assert stream.unknown_spans == () and stream.gaps == ()


@waits_on_v1("barcode_unknown")
def test_a_golden_header_barcode_of_two_is_an_unknown_span():
    raise AssertionError("un-gated by Task 17")


def test_the_pieces_open_and_count_what_extract_reads():
    piece = open_recording(GOLDEN["1000"] / "1").pieces()[0]
    assert extract_xeyes(GOLDEN["1000"] / "1" / "0").n_samples == int(piece.offsets()[-1]) + 1
    assert np.all(np.isin(piece.barcode_bits(), (0, 1, 2)))
