"""Which line of the recording NI card each digital signal is on, and where a line is in a `.nidq.bin`.

**The lines are the breakout board's.** They come from wl-sync's committed netlist (`hardware/breakout/
netlist-contract.json` at 195654d, connector J45) read with NI's connector 1 pinout. The board does not invert them:
a signal that is high reads as 1 (`hardware/gen/gen_breakout_opto_ni.py`, "NON-INVERTING").

    P0.7            the probes' 1 Hz wave (revision B)
    P0.8 to P0.23   event bits 0 to 15      P0.28   stimulation trigger
    P0.24           event strobe            P0.29   stimulation status, from the Intan
    P0.25           barcode                 P0.30   photodiode 1 comparator
    P0.26           reward commanded        P0.31   photodiode 2 comparator
    P0.27           reward delivered

**A line's number is its bit.** SpikeGLX counts the bytes it saves from line 0 up to the highest line asked for
(`Src-params/CniCfg.cpp::deriveChanCounts`, `xdBytes1 = 1 + vc[nc-1]/8`) and copies the port's 32-bit sample as it is
(`Src-run/CniAcqDmx.cpp::demuxMerge`), so P0.k is bit k % 16 of digital word k // 16, whichever other lines were
recorded. That the driver hands it line k at bit k when only some lines were asked for is what SpikeGLX itself relies
on. Read in its source on 2026-12-25, never yet seen in a recording of ours (`docs/hardware-checks.md`, row 42).

A line that was not recorded is 0 in the file, which looks like a signal that never came. So a line is looked up in the
sidecar's own list (`niXDChans1`), and one that is missing is refused by name. Without the barcode's line the recording
is not read at all, as a truncated one is not.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from wl_xsavefile.timebase._nidq_meta import NidqMeta
    from wl_xsavefile.timebase.sync_wave import Edges

#: Event bits 0 to 15, in order.
EVENT_LINES = tuple(range(8, 24))
STROBE_LINE = 24
BARCODE_LINE = 25

#: The 1 Hz square wave that the probes record too, from their base station (design spec
#: `2026-12-25-neural-signals-design.md` section 1). Only a board of revision B or later brings it: wl-sync's netlist
#: contract at db4cab4 (branch `breakout-rev-b`), net PROBE_SYNC_NI, connector J36 pin 48. That board isn't built yet.
WAVE_LINE = 7

#: The same wave's bit in a probe's SY word, the last saved channel of its files.
PROBE_WAVE_BIT = 6

#: More edges a second than this, over a whole file, are not the wave's, which has two: ten times that is a line that
#: chatters or another signal. Far more than the pairing accepts (`timebase/sync_wave.py::MIN_PAIRED_SHARE`), so this
#: decides nothing that it would not, and is only there to stop before the edges fill the memory.
MOST_EDGES_A_SECOND = 20

#: Lines per digital word of the file.
WORD_BITS = 16


def place(meta: NidqMeta, line: int, path: Path) -> tuple[int, int]:
    """`(column, bit)` of line P0.`line` in `path`'s samples. Raises ValueError where the sidecar does not say which
    lines were recorded, where this one was not, and where the file has too few digital words to hold it."""
    if meta.digital_lines is None:
        raise ValueError(
            f"{path}: its sidecar has no niXDChans1 that lists the digital lines recorded, so P0.{line} can't be found"
        )
    if line not in meta.digital_lines:
        raise ValueError(
            f"{path}: line P0.{line} was not recorded (niXDChans1 lists {_listed(meta.digital_lines)}), and an "
            "unrecorded line reads as 0 throughout"
        )
    word, bit = divmod(line, WORD_BITS)
    if word >= meta.n_digital_words:
        raise ValueError(
            f"{path}: line P0.{line} is in digital word {word}, and the sidecar declares {meta.n_digital_words} "
            "digital word(s)"
        )
    return meta.n_analog_channels + word, bit


def event_word_chunks(nidq_bin: Path, meta: NidqMeta) -> Iterator[np.ndarray]:
    """The 16 event lines as one uint16 per sample, bit k of it event bit k, in the chunks of
    `timebase/channels.py::column_chunks`."""
    from wl_xsavefile.timebase.channels import column_chunks

    places = [place(meta, line, nidq_bin) for line in EVENT_LINES]
    # Sixteen lines in a row from bit `offset` of one digital word: its upper
    # bits, then the next word's lower ones. The shifts drop every other line.
    offset = places[0][1]
    low, high = (column_chunks(nidq_bin, meta.n_channels, places[k][0], np.int16) for k in (0, -1))
    for low_word, high_word in zip(low, high, strict=True):
        yield (low_word >> np.uint16(offset)) | (high_word << np.uint16(WORD_BITS - offset))


def wave_edges(nidq_bin: Path) -> tuple[Edges, float]:
    """The edges of the probes' wave in one NI file, and how long the file is, in its own seconds. Raises ValueError
    where the wave's line was not recorded (`place`)."""
    from wl_xsavefile.timebase._nidq_meta import read_nidq_meta
    from wl_xsavefile.timebase.channels import column_chunks, n_rows

    meta = read_nidq_meta(nidq_bin.with_suffix(".meta"))
    column, bit = place(meta, WAVE_LINE, nidq_bin)
    words = column_chunks(nidq_bin, meta.n_channels, column, np.int16)
    duration_s = n_rows(nidq_bin, meta.n_channels, np.int16) / meta.sample_rate_hz
    return wave_on(words, bit, meta.sample_rate_hz, duration_s, f"the NI card's line P0.{WAVE_LINE}"), duration_s


def wave_on(words: Iterator[np.ndarray], bit: int, rate_hz: float, duration_s: float, line: str) -> Edges:
    """The edges on `bit` of a file's `words`. Raises ValueError, naming `line`, where there are more than
    `MOST_EDGES_A_SECOND` over the file's `duration_s`, and then reads no further."""
    from wl_xsavefile.timebase.channels import TooManyEdges, bit_edges
    from wl_xsavefile.timebase.sync_wave import edges_of

    # One entry is the level at the start, and no file is too short for a few.
    most = 10 + int(MOST_EDGES_A_SECOND * duration_s)
    try:
        return edges_of(bit_edges(words, bit, rate_hz, most=most))
    except TooManyEdges as exc:
        raise ValueError(f"{line} changes more often than {MOST_EDGES_A_SECOND} a second over the whole file, and a 1 "
                         "Hz wave changes twice, so it holds something else") from exc


def parse_lines(text: str | None) -> tuple[int, ...] | None:
    """SpikeGLX's printer-like list of lines ("8:31", "2,25"), or None where it is missing or is not one. Lines run
    from 0 to 31."""
    lines: set[int] = set()
    for part in (text or "").split(","):
        ends = part.strip().split(":")
        if len(ends) > 2 or not all(end.isascii() and end.isdigit() for end in ends):
            return None
        first, last = int(ends[0]), int(ends[-1])
        if not first <= last <= 31:
            return None
        lines.update(range(first, last + 1))
    return tuple(sorted(lines))


def _listed(lines: tuple[int, ...]) -> str:
    return ", ".join(f"P0.{line}" for line in lines)
