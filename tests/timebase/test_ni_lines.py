"""Where each NI digital line is in a recording (`wl_xsavefile/timebase/ni_lines.py`): the breakout board says which
line a signal is on, SpikeGLX's packing says which word and bit a line is, and the sidecar says which were recorded."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from wl_xsavefile.events.extract import extract_nidq_strobe_rises, extract_nidq_words
from wl_xsavefile.timebase import ni_lines
from wl_xsavefile.timebase._nidq_meta import read_nidq_meta
from wl_xsavefile.timebase.extract import extract_spikeglx

FS = 25_000.0


def _file(tmp_path: Path, port: np.ndarray, lines: str | None, *, words: int = 2) -> Path:
    """A `.nidq.bin` of `port`, one uint32 per sample whose bit n is line P0.n, packed as SpikeGLX packs it."""
    path = tmp_path / "s_t0.nidq.bin"
    columns = [(port >> (16 * k)) & 0xFFFF for k in range(words)]
    np.column_stack(columns).astype(np.uint16).view(np.int16).tofile(path)
    text = f"niSampRate={FS}\nsnsMnMaXaDw=0,0,0,{words}\n"
    path.with_suffix(".meta").write_text(text if lines is None else text + f"niXDChans1={lines}\n")
    return path


def _port(n: int = 400) -> np.ndarray:
    """One strobe over samples 100-119 with 0xA5C3 on the data lines, the barcode high from 200 to 299."""
    port = np.zeros(n, dtype=np.uint32)
    port[100:120] |= np.uint32((0xA5C3 << 8) | (1 << 24))
    port[200:300] |= np.uint32(1 << 25)
    return port


def test_the_lines_are_the_boards():
    """wl-sync's netlist (195654d): the event bits on P0.8 to P0.23, the strobe on P0.24, the barcode on P0.25."""
    assert ni_lines.EVENT_LINES == tuple(range(8, 24))
    assert (ni_lines.STROBE_LINE, ni_lines.BARCODE_LINE) == (24, 25)


@pytest.mark.parametrize("lines", ["8:31", "0:31", "3,8:31", "8:25", "31,8:30"])
def test_a_lines_bit_is_its_number_whichever_others_are_recorded(tmp_path, lines):
    """SpikeGLX counts its bytes from line 0 up to the highest line asked for, and copies the port's word as it is
    (`CniCfg::deriveChanCounts`, `CniAcqDmx::demuxMerge`): recording P0.0 to P0.7 as well moves nothing."""
    path = _file(tmp_path, _port(), lines)
    assert extract_nidq_words(path).words == ((100, 0xA5C3),)
    assert extract_nidq_strobe_rises(path).edge_samples == (100,)
    edges = extract_spikeglx(path).edges
    assert [tuple(edge) for edge in edges] == [(0, 0), (8_000, 1), (12_000, 0)]


def test_a_signal_on_a_line_beside_them_is_not_read(tmp_path):
    """Every line that is not ours, high throughout: the probes' wave below, the reward and stimulation lines above."""
    others = np.uint32(0xFC0000FF)
    path = _file(tmp_path, _port() | others, "0:31")
    assert extract_nidq_words(path).words == ((100, 0xA5C3),)
    assert len(extract_spikeglx(path).edges) == 3


@pytest.mark.parametrize(
    ("lines", "reader", "named"),
    [
        ("8:24", extract_spikeglx, "P0.25"),
        ("9:31", extract_nidq_words, "P0.8"),
        ("8:22,24:31", extract_nidq_words, "P0.23"),
        ("8:23,25", extract_nidq_words, "P0.24"),
        ("8:23,25", extract_nidq_strobe_rises, "P0.24"),
    ],
)
def test_a_line_that_was_not_recorded_is_named(tmp_path, lines, reader, named):
    """Its bit is zero in the file, which reads as a signal that never came."""
    path = _file(tmp_path, _port(), lines)
    with pytest.raises(ValueError, match=rf"{named}\b"):
        reader(path)


def test_a_file_with_too_few_words_for_its_lines_is_refused(tmp_path):
    path = _file(tmp_path, _port(), "8:31", words=1)
    with pytest.raises(ValueError, match="1 digital word"):
        extract_spikeglx(path)


@pytest.mark.parametrize("lines", [None, "", "8:", "8-31", "31:8", "a", "8,,9", "40"])
def test_a_line_list_that_does_not_say_is_refused(tmp_path, lines):
    path = _file(tmp_path, _port(), lines)
    with pytest.raises(ValueError, match="no niXDChans1 that lists"):
        extract_spikeglx(path)


def test_the_sidecar_is_still_read_without_its_lines(tmp_path):
    """The rate and the census serve readers that need no digital line."""
    path = _file(tmp_path, _port(), None)
    assert read_nidq_meta(path.with_suffix(".meta")).digital_lines is None


def test_the_word_is_read_at_the_far_edge_across_both_digital_words(tmp_path):
    """The event bits are on both sides of the words' border, so both halves come from the strobe's last sample."""
    port = _port()
    port[100:110] = np.uint32((0x1234 << 8) | (1 << 24))
    path = _file(tmp_path, port, "8:31")
    assert extract_nidq_words(path).words == ((100, 0xA5C3),)


@pytest.mark.parametrize("rows", [1, 3, 64, 1_000])
def test_the_event_word_is_the_same_whatever_the_chunks(tmp_path, monkeypatch, rows):
    """Behind three analog channels, and read in chunks that end inside the strobe."""
    from wl_xsavefile.timebase import channels

    port = np.random.default_rng(1).integers(0, 1 << 32, 1_000, dtype=np.uint32)
    path = _file(tmp_path, port, "0:31")
    words = np.fromfile(path, dtype=np.int16).reshape(-1, 2)
    np.column_stack([np.full((1_000, 3), 0x5555, dtype=np.int16), words]).tofile(path)
    path.with_suffix(".meta").write_text(f"niSampRate={FS}\nsnsMnMaXaDw=0,0,3,2\nniXDChans1=0:31\n")

    whole = channels.column_chunks
    monkeypatch.setattr(channels, "column_chunks", lambda *args: whole(*args, chunk_rows=rows))
    chunks = list(ni_lines.event_word_chunks(path, read_nidq_meta(path.with_suffix(".meta"))))
    assert len(chunks) == -(-1_000 // rows)
    np.testing.assert_array_equal(np.concatenate(chunks), (port >> 8) & 0xFFFF)
