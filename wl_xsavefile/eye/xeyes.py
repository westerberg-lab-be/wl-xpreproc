"""wl-xeyes' files, read by column name and cut into pieces.

wl-xeyes, the lab's dual-Purkinje tracker, writes a session's eye data as
`<session>/xeyes/<n>/`, one numbered folder per recording. Its format
document (`docs/contracts/xeyes-files.md` in wl-xeyes, version 1, cited here
by its headings) and its own reader (`wl_xeyes/files.py`) are the authority on
what every column means. Design spec 2026-12-19-xeyes-reader-design.md,
sections 7.1, 8 and 15.

- **By name, never by offset.** `live.bin`'s row is built from `live.json`'s
  columns, so a later row size reads the same.
- **Mapped, never decoded whole.** A 12-hour session at 1000/s is 43 million
  rows; `live.bin` is opened with `np.memmap`, and each method copies only
  the columns it names.
- **A piece** is one recording's rows with one value of `restarts`. Its
  samples are counted by pulse. In version 1 `pulse` is the trigger the image
  belongs to, as wl-xeyes placed it by each camera's clock, so a trigger no
  camera saw is a row whose image came in neither eye. A hole is where the
  pulse count jumps, or where the cameras' own clocks show a pulse the tracker
  could not place.
- **What wl-xeyes' `check()` finds is treated by its kind.** A recording that
  was killed, cut or lost rows gets a `Note`. A file that contradicts itself
  (pulses that go back, a mark and its number that disagree, an unexplained
  jump) refuses the piece with `PieceRefused`, in wl-xeyes' own words.

This module reads files and knows nothing of session time or the database.
"""

from __future__ import annotations

import json
import re
from bisect import bisect_left, bisect_right
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from enum import IntEnum
from functools import cached_property
from pathlib import Path
from typing import ClassVar

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from wl_xsavefile.contracts.paths import XEYES_SYSTEM
from wl_xsavefile.eye.ohdpi import FrameGap, TrackerLoss

FORMAT = "xeyes-files"
RECORDINGS_FORMAT = "xeyes-recordings"
# wl-xeyes froze version 1 on 2026-12-21. Version 0 was its own while the format was built, and is not read.
READ_VERSIONS = frozenset({1})

# Bits of the row header's `sample_flags` ("`live.bin`, 440 bytes a row"): the rig's clock is
# trusted; `mid_ns` and `lab_ns` are the image's arrival, not the exposure's middle.
CLOCK_TRUSTED = 2
LAB_IS_ARRIVAL = 4

# How long before the trust in the rig's clock ended no sample is promised
# ("The rig's time, and what it promises").
DOUBTED_NS = 1_000_000_000

# The header `barcode`: 0 low, 1 high, 2 unknown or the two cameras differ.
BARCODE_UNKNOWN = 2

# A lasting shift of the camera's clock against the pulse count must hold for
# this many images, each within this many periods of the first (spec section 15.1).
SETTLE_IMAGES = 5
LEVEL_TOLERANCE = 0.25

# A `camera_ns` this large either way is no time ("Which pulse an image is").
NO_TIME_NS = 1 << 61

# What `camera_clock_set` and `trigger_unsure` say (`why`), word for word as the format's events table lists them.
# A `why` that is none of these is noted and nothing more is made of it.
CLOCK_SET_WHYS = frozenset({
    "the camera's clock ran backward",
    "the camera's clock ran backward or stood still while its count rose",
    "the clock said triggers the count did not see, and the image came half a period or more sooner after its exposure "
    "than this camera's recent quickest: the camera's clock was set forward",
    "the camera gave no time of its own with these images: each took its back end's count",
    "an image came sooner than any image can: the camera's clock was set",
    "its images came later than its clock allows, for half a second together: it was set, or ran off",
    "no image for more than 2 s by the camera's clock: its rate to this PC's is learned again",
})
COUNT_TAKEN = "the camera's clock could not say which trigger these images are: each took its back end's count"
MAY_STAND_LATE = (
    "the first image after more than 250 periods without one came half a period or more later than this camera's "
    "quickest since: it, and this count's images after it, may stand a trigger late")
SILENCE_WHYS = frozenset({
    "after more than 250 periods without an image the count disagreed with the camera's clock: the whole periods between "
    "this PC's two arrivals were taken, which the clock agreed with",
    "after more than 250 periods without an image the count disagreed with the camera's clock, and the arrivals could not "
    "say: the clock's place was taken, within 500 periods",
    MAY_STAND_LATE,
})

# A step of more than this many periods between two images of an eye is a silence, by its camera's clock.
SILENCE_PERIODS = 250
# After a silence the tracker could not place by the clock, the two eyes' arrivals are compared over this many rows.
ARRIVAL_ROWS = 32
# Fewer rows than this are not judged. The least difference stands for the eyes only while one of the rows is on
# time: an image comes late now and then, and among one or two rows, as between two restarts close together or at a
# piece's end, that one image alone would refuse a sound recording.
ARRIVAL_PAIRS = 5


class Mark(IntEnum):
    """A signal's mark ("How to read a row: good, refused, and not there")."""

    GOOD = 0
    BLINK = 1
    P1_LOST = 2
    P4_LOST = 3
    PUPIL_LOST = 4
    LATE = 5
    NOT_BELIEVABLE = 6
    NO_IMAGE = 7


NOTE_CODES = frozenset({
    "session_null", "recording_missing", "recording_empty", "not_closed", "cut_row", "rows_lost",
    "lost_while_recording", "exposure_after_arrival", "rate_off", "piece_refused", "events_damaged",
    "camera_clock_set", "trigger_unsure",
})

EYES: tuple[str, ...] = ("left", "right")
_SIGNALS = ("fine", "coarse")
_EYE_COLUMNS = (
    "frame", "camera_ns", "arrived_ns", "came", "fine_x", "fine_y", "coarse_x", "coarse_y",
    "refused_fine_x", "refused_fine_y", "refused_coarse_x", "refused_coarse_y",
    "fine_mark", "coarse_mark", "judged_fine_mark", "judged_coarse_mark", "pupil_mm",
)
REQUIRED_COLUMNS: tuple[str, ...] = (
    "pulse", "restarts", "run", "barcode", "mid_ns", "mid_error_ns", "sent", "sent_pc_ns",
    "sample_flags", "lab_ns", "lab_error_ns",
    *(f"{eye}_{name}" for eye in EYES for name in _EYE_COLUMNS),
)

# The judged mark's table (spec section 8): a blink, a lost feature, and the
# marks no number comes from. A mark outside 0-7 is unreadable too.
_BLINK = (Mark.BLINK,)
_FEATURE_LOST = (Mark.P1_LOST, Mark.P4_LOST, Mark.PUPIL_LOST, Mark.NOT_BELIEVABLE)
_READABLE = (Mark.GOOD, *_BLINK, *_FEATURE_LOST)

# What the recorder said it could not write (`events.jsonl`), in wl-xeyes' words (its `check()`).
# Patches and video are not read here, so their losses are not this reader's to note.
_LOST_WHILE_RECORDING = {
    "notes_lost": "events or settings' changes",
    "exchanges_lost": "exchanges of times with the rig",
    "not_noted": "words on images or samples",
}

RECORDING_NAME = re.compile(r"[1-9]\d{0,8}")
_TYPE = re.compile(r"([uif])(8|16|32|64)")
# Rows read at a time where a rule runs over a whole piece, so its working
# memory stays small however long the piece is.
_BLOCK = 1 << 20
_LEVEL_BLOCK = 1 << 15


class XeyesUnreadable(ValueError):
    """The file cannot be read: another format or version, a column not named, no `live.json`."""


class PieceRefused(ValueError):
    """The file contradicts itself. Its `str` is the reason in words."""


@dataclass(frozen=True)
class Note:
    """A fault of a kind that is noted, never refused. `code` is one of `NOTE_CODES`."""

    code: str
    where: str
    text: str


@dataclass(frozen=True)
class ClockLine:
    """One `camera_clock_set` or `trigger_unsure` line: what it says, and the row it names, `row` of the piece with
    index `piece`, both None where no row was found. `pulse` and `count` are None where the line has none."""

    event: str
    eye: str | None
    pulse: int | None
    count: int | None
    why: str
    value: float | None = None
    piece: int | None = None
    row: int | None = None

    @property
    def starts_again(self) -> bool:
        """Whether that eye's comparison starts again at its image, whatever the clock shows there."""
        if self.event == "camera_clock_set":
            return self.why in CLOCK_SET_WHYS
        return self.of_silence and self.why != MAY_STAND_LATE

    @property
    def count_taken(self) -> bool:
        return self.event == "trigger_unsure" and self.why == COUNT_TAKEN and not self.of_silence

    @property
    def of_silence(self) -> bool:
        """Whether it speaks of an image after a silence. The count's own `why` does where its step was that long: the
        tracker takes the count there only where the clock agreed with neither the count nor the arrivals."""
        if self.event != "trigger_unsure":
            return False
        return self.why in SILENCE_WHYS or (self.why == COUNT_TAKEN and (self.value or 0) > SILENCE_PERIODS)

    @property
    def run(self) -> tuple[int, int]:
        """`(row, count)`: its first image's row, and how many of the eye's images in a row it speaks of."""
        return self.row, max(self.count or 1, 1)


@dataclass(frozen=True)
class ClockSaid:
    """What the file says of one eye's camera clock in a piece, as runs `(row, count)`: the eye's image at `row` and
    the `count - 1` that came after it.

    `again`: the comparison starts again at the run's last image (`camera_clock_set`, and a `trigger_unsure` of a
    silence). `unsure`: the clock could not say which trigger, and the back end's count was taken."""

    again: tuple[tuple[int, int], ...] = ()
    unsure: tuple[tuple[int, int], ...] = ()


NOTHING_SAID = ClockSaid()


def _whole(value) -> int | None:
    """A whole number of an event's, or None for anything else."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def joined_notes(notes, limit: int) -> list[tuple[str, str, str]]:
    """`notes`, each `(code, where, text)`, as one note per code and place, in the order each first comes: the
    texts of one code in one place joined by "; ", as many as fit `limit` characters whole, then "; and N more"
    for the rest. One text alone is cut to fit, as a note's words always were.

    `core.EyeRecordingNote` is keyed by code and place, and a recording can have several notes of a kind: one
    per kind of loss the recorder counted, one per damaged line of `events.jsonl`. Stored one by one, all but
    the first were skipped as duplicates, which spec section 15.13 forbids ("never silently passed over")."""
    by_place: dict[tuple[str, str], list[str]] = {}
    for code, where, text in notes:
        by_place.setdefault((code, where), []).append(text)
    return [(code, where, _joined(texts, limit)) for (code, where), texts in by_place.items()]


def _joined(texts: list[str], limit: int) -> str:
    if len(texts) == 1:
        return texts[0][:limit]
    kept: list[str] = []
    for i, text in enumerate(texts):
        rest = len(texts) - i - 1
        if len("; ".join([*kept, text]) + (f"; and {rest} more" if rest else "")) > limit:
            break
        kept.append(text)
    if not kept:  # not even the first fits whole beside the count: it is cut, and the rest counted
        tail = f"; and {len(texts) - 1} more"
        return texts[0][:limit - len(tail)] + tail
    more = len(texts) - len(kept)
    return "; ".join(kept) + (f"; and {more} more" if more else "")


def whole_rows(size: int, row_bytes: int) -> tuple[int, int]:
    """How many whole rows `size` bytes hold, and how many bytes of a cut row follow them."""
    return size // row_bytes, size % row_bytes


def _format_of(column: dict) -> tuple[str, tuple[int, ...]]:
    kind = _TYPE.fullmatch(str(column["type"]))
    if kind is None:
        raise XeyesUnreadable(f"live.json: column {column['name']!r} has a type not read here, {column['type']!r}")
    return f"<{kind[1]}{int(kind[2]) // 8}", tuple(column.get("shape") or ())


def dtype_of(described: dict) -> np.dtype:
    """A row's layout from what `live.json` says of its columns: each by `name`, `type`, `offset`, `shape`."""
    try:
        columns = described["columns"]
        return np.dtype({
            "names": [column["name"] for column in columns],
            "formats": [_format_of(column) for column in columns],
            "offsets": [int(column["offset"]) for column in columns],
            "itemsize": int(described["bytes"]),
        })
    except XeyesUnreadable:
        raise
    except (KeyError, TypeError, ValueError) as e:
        raise XeyesUnreadable(f"live.json: its rows' columns cannot be read: {e}") from e


def _lines(path: Path) -> tuple[list[dict], list[str]]:
    """Every whole line of a `.jsonl` file, and what is wrong with the others, in wl-xeyes' words."""
    if not path.is_file():
        return [], []
    *whole, rest = path.read_bytes().split(b"\n")
    lines, wrong = [], [f"{path.name}: cut {len(rest)} bytes into its last line"] if rest else []
    for number, line in enumerate(whole, 1):
        try:
            event = json.loads(line)
        except ValueError:
            event = None
        if isinstance(event, dict):
            lines.append(event)
        else:
            wrong.append(f"{path.name}: line {number} is damaged")
    return lines, wrong


def _blocks(start: int, stop: int):
    """Slices of rows `start` to `stop`, `_BLOCK` at a time, each with the next block's first row too, so
    that every step from one row to the next falls inside exactly one of them."""
    for at in range(start, max(stop - 1, start), _BLOCK):
        yield slice(at, min(stop, at + _BLOCK + 1))


class Recording:
    """One numbered folder of `xeyes/`: `live.json`, and `live.bin`'s whole rows mapped by name."""

    def __init__(self, folder: Path, about: dict):
        self.folder = folder
        self.about = about
        self._dtype = dtype_of(about["rows"]) if isinstance(about.get("rows"), dict) else None
        if self._dtype is None:
            raise XeyesUnreadable(f"{folder.name}/live.json: no rows")
        missing = [name for name in REQUIRED_COLUMNS if name not in (self._dtype.names or ())]
        if missing:
            raise XeyesUnreadable(f"{folder.name}/live.json: no column {', '.join(missing)}")
        if not (folder / "live.bin").is_file():
            raise XeyesUnreadable(f"{folder.name}: live.bin: not there")

    def __repr__(self) -> str:
        return f"Recording({str(self.folder)!r})"

    @property
    def number(self) -> int:
        return int(self.about["number"])

    @property
    def rate_hz(self) -> float:
        return float(self.about["rate_hz"])

    @property
    def session(self) -> str | None:
        return self.about.get("session")

    @property
    def closed(self) -> bool:
        """False for a recording whose program was killed (`closed` null)."""
        return self.about.get("closed") is not None

    @cached_property
    def _shape(self) -> tuple[int, int]:
        return whole_rows((self.folder / "live.bin").stat().st_size, self._dtype.itemsize)

    @cached_property
    def rows(self) -> np.ndarray:
        """Every whole row, mapped and never read whole: `rows["left_fine_x"]` is a view."""
        count = self._shape[0]
        if not count:
            return np.empty(0, dtype=self._dtype)
        return np.memmap(self.folder / "live.bin", dtype=self._dtype, mode="r", shape=(count,))

    @property
    def cut_bytes(self) -> int:
        """The bytes of a row cut short after the last whole one: a killed program's."""
        return self._shape[1]

    @cached_property
    def _events(self) -> tuple[list[dict], list[str]]:
        return _lines(self.folder / "events.jsonl")

    @property
    def events(self) -> list[dict]:
        """Every whole line of `events.jsonl`. A damaged one is a note (spec section 15.13)."""
        return self._events[0]

    def _counted(self, event: str) -> int:
        return sum(int(e.get("count") or 0) for e in self.events if e.get("event") == event)

    @cached_property
    def rows_lost(self) -> int:
        """Rows the recorder said it could not write: its events' counts, or `closed`'s total if that is more."""
        closed = self.about.get("closed") or {}
        return max(self._counted("rows_lost"), int(closed.get("rows_lost") or 0))

    def _column(self, name: str, rows: slice | None = None) -> np.ndarray:
        """A view of one column in the mapped file, as a plain array: index it or copy it."""
        column = np.asarray(self.rows[name])
        return column if rows is None else column[rows]

    @cached_property
    def _pieces(self) -> tuple[XeyesPiece, ...]:
        restarts = self._column("restarts")
        if not len(restarts):
            return ()
        starts = [0]
        for at in range(0, len(restarts) - 1, _BLOCK):
            block = np.array(restarts[at:at + _BLOCK + 1], dtype=np.int64)
            step = np.diff(block)
            if (back := np.flatnonzero(step < 0)).size:
                k = int(back[0])
                raise PieceRefused(f"live.bin: row {at + k + 1} goes back from restarts {block[k]} to {block[k + 1]}")
            starts += (at + 1 + np.flatnonzero(step)).tolist()
        ends = [*starts[1:], len(restarts)]
        return tuple(XeyesPiece(self, int(restarts[a]), slice(a, b)) for a, b in zip(starts, ends))

    def pieces(self) -> list[XeyesPiece]:
        """One piece per value of `restarts`, in order (spec section 7.1)."""
        return list(self._pieces)

    def _breaks(self, block: slice) -> tuple[np.ndarray, ...]:
        """One block's places where the pulse count does not rise by 1 within one `restarts`, as
        arrays: the row before each, the pulses either side, its run, and whether an `absent` names it."""
        pulse = self._column("pulse", block).astype(np.int64)
        restarts = self._column("restarts", block)
        at = np.flatnonzero((restarts[1:] == restarts[:-1]) & (pulse[1:] != pulse[:-1] + 1))
        before, after = pulse[at], pulse[at + 1]
        run = self._column("run", block)[at].astype(np.int64)
        absent = np.zeros(len(at), dtype=bool)
        for told_run, first, last in self._absent:
            absent |= (run == told_run) & (before + 1 == first) & (after - 1 == last)
        return block.start + at, before, after, run, absent

    @cached_property
    def _absent(self) -> frozenset[tuple[int, int, int]]:
        """What the `absent` events name: `(run, first, last)`, pulses that have no row."""
        told = set()
        for event in self.events:
            if event.get("event") == "absent":
                try:
                    told.add((int(event["run"]), int(event["first"]), int(event["last"])))
                except (KeyError, TypeError, ValueError):
                    continue
        return frozenset(told)

    @cached_property
    def _rows_lost_cover(self) -> bool:
        """Whether the rows the recorder said it lost cover every jump that no `absent` names."""
        unexplained = 0
        for block in _blocks(0, len(self.rows)):
            _, before, after, _, absent = self._breaks(block)
            forward = (after > before) & ~absent
            unexplained += int((after - before - 1)[forward].sum())
        return unexplained <= self.rows_lost

    @cached_property
    def promised(self) -> np.ndarray:
        """Which rows' `mid_ns` is right within `mid_error_ns`, over the whole recording
        ("The rig's time, and what it promises").

        1. Of the rows with a sample (`sent` not 0), in order, find each one that follows a trusted one and
           is itself not trusted or has another `run`.
        2. From each, take back the trust of every row whose `sent_pc_ns` is 1 s or less before that row's.

        A row with no image has no sample, and there `sample_flags` is 0, so it is never promised.
        """
        out = (np.array(self._column("sample_flags")) & CLOCK_TRUSTED) != 0
        sampled = np.flatnonzero(np.asarray(self._column("sent")) != 0)
        if len(sampled) < 2:
            return out
        trusted = out[sampled]
        run = self._column("run")[sampled]
        sent = self._column("sent_pc_ns")[sampled].astype(np.int64)
        ends = np.flatnonzero(trusted[:-1] & (~trusted[1:] | (run[1:] != run[:-1]))) + 1
        for end in ends:
            out[sampled[np.searchsorted(sent, sent[end] - DOUBTED_NS):end]] = False
        return out

    @cached_property
    def _pieces_of_run(self) -> dict[int, tuple[int, ...]]:
        """Which pieces, by index, hold rows of each `run`. A count that starts over has a new run, and a count can
        hold several: the rig's clock turning out to be another changes it."""
        run, out = self._column("run"), {}
        for k, piece in enumerate(self._pieces):
            seen = {int(run[piece.rows.start])}
            for block in _blocks(piece.rows.start, piece.rows.stop):
                values = np.array(run[block])
                seen.update(values[1:][values[1:] != values[:-1]].tolist())
            for number in seen:
                out.setdefault(number, []).append(k)
        return {number: tuple(pieces) for number, pieces in out.items()}

    @cached_property
    def _clock_lines(self) -> tuple[ClockLine, ...]:
        """Every `camera_clock_set` and `trigger_unsure` of `events.jsonl`, in order, each with the row it names.

        A line is written after its images, so it can carry a later `run` of its count than its row does: the row is
        found by the `run`'s piece, then by `pulse` in that piece (spec section 15.18). A line written across a
        count's start over carries the run of the wrong count. Where that count's piece has no such pulse no row is
        found; where it has, the wrong image is named, and a piece whose clock did move goes unexplained and is
        refused: never read wrong."""
        lines = [e for e in self.events if e.get("event") in ("camera_clock_set", "trigger_unsure")]
        out = []
        for event in lines:
            eye, why = event.get("eye"), str(event.get("why"))
            pulse, count, run = (_whole(event.get(name)) for name in ("pulse", "count", "run"))
            at = None
            if eye in EYES and pulse is not None and run is not None:
                try:
                    at = self._row_of(run, pulse)
                except PieceRefused:  # the recording cannot be cut into pieces: the refusal is told by whoever cuts it
                    at = None
            value = event.get("value")
            value = float(value) if isinstance(value, (int, float)) else None
            out.append(ClockLine(event["event"], eye, pulse, count, why, value, *(at or (None, None))))
        return tuple(out)

    def _row_of(self, run: int, pulse: int) -> tuple[int, int] | None:
        """The piece, by index, and the row in it, of a `run`'s `pulse`; None where there is none."""
        for k in self._pieces_of_run.get(run, ()):
            column = self._pieces[k]._column("pulse")
            row = bisect_left(column, pulse)  # pulses rise within a piece; a few pages are read, never the column
            if row < len(column) and int(column[row]) == pulse:
                return k, row
        return None

    def notes(self) -> list[Note]:
        """What wl-xeyes' `check()` finds of the kinds that are noted, never refused (spec section 7.1), and what its
        events say of a camera's clock (section 15.18). The file is read for them once."""
        return list(self._notes)

    @cached_property
    def _notes(self) -> tuple[Note, ...]:
        where, out = f"recording {self.number}", []
        rows = self.rows
        if not self.closed:
            last = f"after pulse {rows['pulse'][-1]} of run {rows['run'][-1]}" if len(rows) else "before the first row"
            out.append(Note("not_closed", where, f"not closed: the recording stopped without its end, {last}"))
        if self.cut_bytes:
            out.append(Note("cut_row", where, f"live.bin: cut {self.cut_bytes} bytes into row {len(rows)}"))
        out += [Note("events_damaged", where, wrong) for wrong in self._events[1]]
        if self.rows_lost:
            out.append(Note("rows_lost", where, f"lost while recording: {self.rows_lost} rows"))
        for event, what in _LOST_WHILE_RECORDING.items():
            if count := self._counted(event):
                out.append(Note("lost_while_recording", where, f"lost while recording: {count} {what}"))
        out += [Note(line.event, where, self._clock_words(line)) for line in self._clock_lines]
        if late := self._exposures_after_arrival():
            count, first = late
            out.append(Note("exposure_after_arrival", where,
                            f"live.bin: the middle of the exposure after its images came, in {count} rows, "
                            f"first in row {first}"))
        return tuple(out)

    def _clock_words(self, line: ClockLine) -> str:
        pulse = "an unnamed pulse" if line.pulse is None else f"pulse {line.pulse}"
        eye = f"the {line.eye} eye's" if line.eye in EYES else "an unnamed eye's"
        count = "" if line.count is None else f" (count {line.count})"
        if line.event == "camera_clock_set":
            text = f"wl-xeyes reports {eye} camera clock set at {pulse}{count}: {line.why}"
        else:
            text = f"{eye} images from {pulse} on{count} may stand on another trigger: {line.why}"
        if line.row is None:
            return f"{text}; no row of it was found"
        if line.event == "camera_clock_set" and line.starts_again:
            return (f"{text}; that eye is compared anew from there, unless its next images are back on the old "
                    "level")
        if line.of_silence and (why := self._pieces[line.piece].not_compared(line)):
            return f"{text}; {why}"
        return text

    def _exposures_after_arrival(self) -> tuple[int, int] | None:
        """wl-xeyes' pitfall P46: a middle after every image of its row came is a clock placed wrong.

        Its columns are not among `REQUIRED_COLUMNS`; a row that does not name them is not judged."""
        names = ("mid_pc_ns", *(f"{eye}_arrived_ns" for eye in EYES))
        if not all(name in (self._dtype.names or ()) for name in names):
            return None
        count, first = 0, None
        for at in range(0, len(self.rows), _BLOCK):
            block = slice(at, at + _BLOCK)
            came = [self._column(f"{eye}_came", block) == 1 for eye in EYES]
            last = np.maximum(*(np.where(here, self._column(f"{eye}_arrived_ns", block).astype(np.int64), -1)
                                for here, eye in zip(came, EYES)))
            middle = self._column("mid_pc_ns", block).astype(np.int64)
            late = (came[0] | came[1]) & (middle != 0) & (middle > last)
            if late.any():
                count += int(late.sum())
                first = at + int(late.argmax()) if first is None else first
        return None if first is None else (count, first)


def open_recording(folder: Path) -> Recording:
    """The recording in `folder` (`<session>/xeyes/<n>`). Raises `XeyesUnreadable`."""
    folder = Path(folder)
    try:
        about = json.loads((folder / "live.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise XeyesUnreadable(f"{folder.name}: no live.json that can be read: {e}") from e
    if not isinstance(about, dict):
        raise XeyesUnreadable(f"{folder.name}/live.json: not an object")
    if about.get("format") != FORMAT or about.get("version") not in READ_VERSIONS:
        raise XeyesUnreadable(
            f"{folder.name}/live.json: {about.get('format')!r} version {about.get('version')!r}, "
            f"not {FORMAT} version {', '.join(map(str, sorted(READ_VERSIONS)))}")
    if about.get("byte_order", "little") != "little":
        raise XeyesUnreadable(f"{folder.name}/live.json: byte order {about.get('byte_order')!r}, not little")
    return Recording(folder, about)


def _numbered(xeyes_dir: Path) -> list[Path]:
    """The numbered folders that hold a `live.json`, in number order."""
    if not xeyes_dir.is_dir():
        return []
    folders = [p for p in xeyes_dir.iterdir() if p.is_dir() and RECORDING_NAME.fullmatch(p.name)]
    return [p for p in sorted(folders, key=lambda p: int(p.name)) if (p / "live.json").is_file()]


def read_xeyes(xeyes_dir: Path) -> list[Recording]:
    """Every recording of a session's `xeyes/` folder that began (has a `live.json`), in number order."""
    return [open_recording(folder) for folder in _numbered(Path(xeyes_dir))]


def session_over(xeyes_dir: Path) -> bool:
    """Whether wl-xcon said the session is over ("DONE"): a `session_over` line in the highest recording's
    `events.jsonl`, or a `session_over.json` that covers it (its `after` at least that number).
    Who said it is never read."""
    xeyes_dir = Path(xeyes_dir)
    numbered = _numbered(xeyes_dir)
    if numbered and any(e.get("event") == "session_over" for e in _lines(numbered[-1] / "events.jsonl")[0]):
        return True
    path = xeyes_dir / "session_over.json"
    if not path.is_file():
        return False
    try:
        after = json.loads(path.read_text(encoding="utf-8")).get("after")
        return after is None or not numbered or int(after) >= int(numbered[-1].name)
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def _first_off_level(r: np.ndarray, start: int, end: int) -> int:
    """The first index from `start` to `end` whose value is more than `LEVEL_TOLERANCE` from the median of the
    `SETTLE_IMAGES` values before it, or `end`. Needs `start >= SETTLE_IMAGES`."""
    middle = SETTLE_IMAGES // 2
    while start < end:
        stop = min(end, start + _LEVEL_BLOCK)
        before = sliding_window_view(r[start - SETTLE_IMAGES:stop - 1], SETTLE_IMAGES)
        # The median of an odd count is its middle value, the very number `np.median` gives.
        level = np.partition(before, middle, axis=1)[:, middle]
        off = np.flatnonzero(np.abs(r[start:stop] - level) > LEVEL_TOLERANCE)
        if off.size:
            return start + int(off[0])
        start = stop
    return end


def _stretches(pulse: np.ndarray) -> np.ndarray:
    """The first row of each stretch in which the pulse count rises by 1 from row to row: row 0, and each
    row after a jump."""
    starts = [np.zeros(1, dtype=np.int64)]
    for block in _blocks(0, len(pulse)):
        step = np.diff(np.asarray(pulse[block]).astype(np.int64))
        starts.append(block.start + 1 + np.flatnonzero(step != 1))
    return np.concatenate(starts)


@dataclass(frozen=True)
class _Levels:
    """What one eye's camera clock shows of a piece.

    `holes` are the pulses with no row before each row. `on` is True at the rows whose image was taken onto a level:
    those before which the eye's holes are known, since its footing began. `footings` are the stretches of rows
    `(start, stop)` through which its comparison ran unbroken, each from its first image. Nothing the eye shows says
    what was missed between one footing's last image and the next one's first. `restarts` are the rows of those that
    began by the file's word, not at the piece's start or a jump."""

    holes: np.ndarray
    on: np.ndarray
    footings: list[tuple[int, int]]
    restarts: list[int]


def camera_holes(pulse: np.ndarray, came: np.ndarray, camera_ns: np.ndarray,
                 said: ClockSaid = NOTHING_SAID) -> np.ndarray:
    """One eye's holes before each row: pulses that have no row, from the camera's own clock (spec section 15.1).

    wl-xeyes places each image at its trigger by the same clock, so a pulse no camera saw has a row, its image come
    in neither eye. This is the check on that placement, and finds the misses the tracker could not place: both
    cameras', in a count's first 32 images, or in the 32 after a clock set or a long silence. Each image's
    `camera_ns` (the start of its exposure, on its camera's clock) is compared with the pulse count, against the
    piece's own period: the median single step. Where the two step apart by a whole number of periods and stay
    apart for `SETTLE_IMAGES` images, that many pulses are missing before the first image of the new level. A shift
    that comes back sooner is jitter. A lasting shift down, or one more than `LEVEL_TOLERANCE` from a whole number,
    refuses the piece, unless the file says of an image at which it begins that its count was taken. Rows whose
    image did not come have no `camera_ns` and are skipped, and so are images their camera gave no time of its own.

    **The comparison starts again** where the file says that the camera's clock did (`said.again`, spec section
    15.15), and **after every jump in the pulse count** (section 15.10). The period is a median of whole
    nanoseconds, so it may be half a nanosecond off; across a jump of Δ pulses that error moves the offset by Δ
    times it at once, which over about 500 000 pulses would read as a hole. So each stretch between jumps is
    anchored at its own first seen row, with a level of its own. A caller refuses first any jump that `absent` or
    `rows_lost` does not explain (`XeyesPiece`), so every jump here is one the recorder told of. What was missed
    exactly where the comparison starts again goes unseen by this eye.
    """
    return _camera_levels(pulse, came, camera_ns, said).holes


def _camera_levels(pulse: np.ndarray, came: np.ndarray, camera_ns: np.ndarray, said: ClockSaid) -> _Levels:
    """`camera_holes`, with what `piece_holes` needs to compare the eyes."""
    n = len(pulse)
    levels = _Levels(np.zeros(n, dtype=np.int64), np.zeros(n, dtype=bool), [], [])
    images = np.flatnonzero(np.asarray(came) == 1)  # came-0 rows have no camera_ns
    c = np.asarray(camera_ns)[images].astype(np.int64)
    timed = (c > -NO_TIME_NS) & (c < NO_TIME_NS)
    seen = images
    if not timed.all():
        seen, c = images[timed], c[timed]
    del timed
    if len(seen) < 2:
        return levels
    again, unsure = (_image_runs(runs, images, seen) for runs in (said.again, said.unsure))
    p = np.asarray(pulse)[seen].astype(np.int64)
    single = np.diff(p) == 1
    if not single.any():
        raise PieceRefused("no two images one pulse apart, to measure the camera's period")
    for first, last in again:  # steps onto and between images on no footing measure nothing
        single[max(first - 1, 0):last] = False
    if not single.any():
        return levels  # its clock never ran from one image to the next: it shows nothing
    period = float(np.median(np.diff(c)[single]))
    del single
    if not period > 0:
        raise PieceRefused("the camera's clock does not move forward from one pulse to the next")
    levels.on[seen] = True
    jumps = _stretches(pulse)
    bounds = np.r_[np.searchsorted(seen, jumps), len(seen)].tolist()
    for a, b, stop in zip(bounds[:-1], bounds[1:], [*jumps[1:].tolist(), n]):
        if a == b:
            continue
        r = (c[a:b] - c[a]) / period  # images ahead of the pulse count
        r -= p[a:b]
        r += p[a]
        starts = _level_holes(r, seen[a:b], levels, _within(again, a, b), _within(unsure, a, b))
        levels.footings.extend(zip(starts, [*starts[1:], stop]))
    return levels


def _image_runs(runs: tuple[tuple[int, int], ...], images: np.ndarray, seen: np.ndarray) -> list[tuple[int, int]]:
    """`(row, count)` runs of an eye's images as `(first, last)` indexes into `seen`, its images with a time, in
    order. A run whose images have no time stands at the first image after it that has one."""
    out = []
    for row, count in sorted(runs):
        first = int(np.searchsorted(images, row))
        if first >= len(images):
            continue
        last = min(first + count, len(images)) - 1
        ends = [int(np.searchsorted(seen, images[k])) for k in (first, last)]
        if ends[0] < len(seen):
            out.append((ends[0], min(ends[1], len(seen) - 1)))
    return out


def _within(runs: list[tuple[int, int]], a: int, b: int) -> deque[tuple[int, int]]:
    """The parts of `runs` among the images `a` to `b`, counted from `a`."""
    return deque((max(first, a) - a, min(last, b - 1) - a) for first, last in runs if first < b and last >= a)


def _comes_back(r: np.ndarray, i: int, level: float) -> bool:
    """Whether image `i` stands off `level` and one within `SETTLE_IMAGES` images of it is on it again, nearer to it
    than to image `i`: a timestamp that was off, and no clock set. wl-xeyes promises that one such timestamp moves
    nothing after it, though it reports a `camera_clock_set` there."""
    if abs(r[i] - level) <= LEVEL_TOLERANCE:
        return False
    after = r[i + 1:i + SETTLE_IMAGES]
    off = np.abs(after - level)
    return bool(((off <= LEVEL_TOLERANCE) & (off < np.abs(after - r[i]))).any())


def _level_holes(r: np.ndarray, rows: np.ndarray, levels: _Levels, again: deque[tuple[int, int]],
                 unsure: deque[tuple[int, int]]) -> list[int]:
    """The rule over one stretch: `r[i]` is image i's place ahead of the pulse count, `rows[i]` its row. Returns the
    first row of each footing, and adds those that `again` or `unsure` began to `levels.restarts`. Each row whose
    image is taken onto no level is taken out of `levels.on`.

    The level follows its own recent values, so a period a few parts per million off adds up to no hole over
    43 million rows. `recent` holds only the last `SETTLE_IMAGES` values, since only those are read. Where
    the last `SETTLE_IMAGES` images were each taken onto the level in turn, the level is their median, and
    the stretch up to the next image off it is found a block at a time instead of image by image: the same
    rule, give or take nothing, without a Python step per row.

    `again` and `unsure` are the runs of images the file speaks of, as indexes into `r`. Each is passed over to its
    last image at once, however many it has: each image took its count, so no level holds within it. At the last
    of an `again` run the comparison starts anew, unless the images after it are back on the level it left.
    """
    first, told = 0, False
    while again and again[0][0] <= first:
        first, told = max(first, again.popleft()[1]), True
    levels.on[rows[:first]] = False
    starts = [int(rows[first])]
    if told:
        levels.restarts.append(starts[0])
    recent = deque([r[first]], maxlen=SETTLE_IMAGES)
    taken = 1  # images in a row, up to the one before i, taken onto the level
    named = False  # whether an image since the last one on the level is in an `unsure` run
    i, n = first + 1, len(r)
    while i < n:
        while again and again[0][1] < i:
            again.popleft()
        stop = again[0][0] if again else n
        if stop <= i:
            _, last = again.popleft()
            level = float(np.median(recent))
            levels.on[rows[i:last]] = False
            if _comes_back(r, last, level):
                levels.on[rows[last]] = False
                taken = 0
            else:
                starts.append(int(rows[last]))
                levels.restarts.append(starts[-1])
                recent, taken, named = deque([r[last]], maxlen=SETTLE_IMAGES), 1, False
            i = last + 1
            continue
        if taken >= SETTLE_IMAGES:
            at = _first_off_level(r, i, stop)
            if at > i:
                recent = deque(r[at - SETTLE_IMAGES:at], maxlen=SETTLE_IMAGES)
                i = at
            if i >= stop:
                continue
        level = float(np.median(recent))
        if abs(r[i] - level) <= LEVEL_TOLERANCE:
            recent.append(r[i])
            taken += 1
            named = False
            i += 1
            continue
        taken = 0
        while unsure and unsure[0][1] < i:
            unsure.popleft()
        if unsure and unsure[0][0] <= i:
            named = True
            last = min(unsure[0][1], stop - 1)
            levels.on[rows[i:last]] = False
            i = last
        window = r[i:i + SETTLE_IMAGES]
        if len(window) < SETTLE_IMAGES or np.abs(window - r[i]).max() > LEVEL_TOLERANCE:
            levels.on[rows[i]] = False
            i += 1  # comes back within SETTLE_IMAGES images: jitter
            continue
        shift = float(np.median(window)) - level
        k = round(shift)
        if k >= 1 and abs(shift - k) <= LEVEL_TOLERANCE:
            levels.holes[rows[i]] = k  # before the first row of the new level
        elif named:
            starts.append(int(rows[i]))  # no missed pulse: the back end's count was taken, and said
            levels.restarts.append(starts[-1])
        else:
            raise PieceRefused(
                f"the camera's clock moves {shift:+.2f} periods against the pulses at row {int(rows[i])}, and stays")
        recent, named = deque(window, maxlen=SETTLE_IMAGES), False
        i += 1
    return starts


def piece_holes(rows: np.ndarray, said: dict[str, ClockSaid] | None = None) -> np.ndarray:
    """The holes before each row of a piece, by both eyes' cameras, which must agree. An eye that saw fewer
    than 2 images in the piece, or whose camera gave them no time, is left out. `said` is what the file says of each
    eye's clock.

    Each eye puts a hole before its own first image of the new level, so where one eye's image of that row
    did not come, or came late, the eyes put one hole a row or more apart. The eyes are compared only where
    each knows the holes before a row: the rows whose image it took onto a level. See `_agreed_holes`."""
    return _holes_of(_eyes_levels(rows, said or {}), len(rows))


def _eyes_levels(rows: np.ndarray, said: dict[str, ClockSaid]) -> dict[str, _Levels]:
    return {eye: _camera_levels(rows["pulse"], rows[f"{eye}_came"], rows[f"{eye}_camera_ns"],
                                said.get(eye, NOTHING_SAID)) for eye in EYES}


def _holes_of(eyes: dict[str, _Levels], n_rows: int) -> np.ndarray:
    """`piece_holes`, from what each eye's clock shows."""
    found = [levels for levels in eyes.values() if levels.footings]
    if not found:
        return np.zeros(n_rows, dtype=np.int64)
    if len(found) == 1:
        return found[0].holes
    return _agreed_holes(*found)


def _first(on: np.ndarray, start: int) -> int | None:
    """The first True in `on`, as a row counted from `start`; None where there is none."""
    return start + int(on.argmax()) if on.any() else None


def _last(on: np.ndarray, start: int) -> int | None:
    return start + len(on) - 1 - int(on[::-1].argmax()) if on.any() else None


def _first_both(left: np.ndarray, right: np.ndarray, start: int, stop: int) -> int | None:
    """The first row from `start` to `stop` that both eyes took."""
    for at in range(start, stop, _LEVEL_BLOCK):
        end = min(at + _LEVEL_BLOCK, stop)
        if (row := _first(left[at:end] & right[at:end], at)) is not None:
            return row
    return None


class _Counted:
    """One eye's holes as a count over the piece: what it adds up itself, and what `base` puts under each footing."""

    def __init__(self, levels: _Levels):
        self.on, self.footings = levels.on, levels.footings
        self.at = np.flatnonzero(levels.holes)
        self._own = np.r_[0, np.cumsum(levels.holes[self.at])]
        self._starts = [start for start, _ in self.footings]
        self.base: list[int] = []

    def own(self, row: int) -> int:
        """Its own holes up to `row`, that before `row` included."""
        return int(self._own[np.searchsorted(self.at, row, side="right")])

    def footing(self, row: int) -> int:
        """The last footing that began at `row` or before; -1 for none."""
        return bisect_right(self._starts, row) - 1

    def stood(self, row: int) -> int:
        """The count before `row`, by the last footing that has its base: 0 before any has."""
        if not self.base:
            return 0
        return self.base[-1] + self.own(min(row, self.footings[len(self.base) - 1][1]) - 1)

    def count(self, row: int) -> int:
        """The piece's holes up to `row`, by this eye. Needs the footing's base."""
        k = self.footing(row)
        return 0 if k < 0 else self.base[k] + self.own(row)


def _put_on_one_count(eyes: tuple[_Counted, _Counted]) -> None:
    """Give each footing of each eye its base, so that both eyes count the piece's holes (spec section 15.20).

    In the order the footings begin: a footing's count is set equal to the other eye's at the first row both took
    while the other's comparison ran on through its beginning. So what was missed before it comes from the eye that
    kept its footing. Where there is no such row (both eyes start again at a jump, or the other started again before
    they met), nothing says what was missed, and the count goes on from where it stood."""
    order = sorted((start, stop, k) for k, eye in enumerate(eyes) for start, stop in eye.footings)
    for start, stop, k in order:
        eye, other = eyes[k], eyes[1 - k]
        met = None
        if (j := min(other.footing(start), len(other.base) - 1)) >= 0 and other.footings[j][1] > start:
            met = _first_both(eye.on, other.on, start, min(stop, other.footings[j][1]))
        if met is not None:
            eye.base.append(other.base[j] + other.own(met) - eye.own(met))
        else:
            eye.base.append(max(e.stood(start) for e in eyes) - eye.own(start))


def _agreed_holes(left: _Levels, right: _Levels) -> np.ndarray:
    """One piece's holes from the two eyes' levels, or refused where the eyes disagree.

    An eye's own holes are counted from its footing's first image: what its camera shows before a row it took onto
    a level is known only as far back as that, since at a jump, or where its clock started again, it shows nothing
    of what was missed. `_put_on_one_count` puts the footings of both eyes on one count. Then at a row both eyes
    took, the two counts must be equal; and over the rows either eye took, in order, the count must never fall. The
    agreed holes go where that count rises: before the first row of the new level either eye took, after the last
    row of the old level either eye took. The counts change only at the eyes' own holes and footings, which are few,
    so the rows are read only between them."""
    eyes = (_Counted(left), _Counted(right))
    _put_on_one_count(eyes)
    n = len(left.holes)
    at = np.unique(np.r_[0, n, *(eye.at for eye in eyes), *([start for start, _ in eye.footings] for eye in eyes)])
    bounds = at.astype(np.int64).tolist()
    agreed = np.zeros(n, dtype=np.int64)
    before = 0  # the count at the last row either eye took
    for start, stop in zip(bounds[:-1], bounds[1:]):
        lo_on, hi_on = left.on[start:stop], right.on[start:stop]
        lo, hi = (eye.count(start) for eye in eyes)
        if lo > hi:
            lo, hi, lo_on, hi_on = hi, lo, hi_on, lo_on
        if lo == hi:
            firsts = [row for row in (_first(lo_on, start), _first(hi_on, start)) if row is not None]
            found = [(min(firsts), lo)] if firsts else []
        else:
            # Between the eyes' holes they count differently: no row both took, and every row taken by the
            # eye that counts fewer before every row taken by the eye that counts more.
            if (lo_on & hi_on).any():
                raise PieceRefused("the two eyes' cameras disagree on how many pulses no camera saw")
            last_lo, first_hi = _last(lo_on, start), _first(hi_on, start)
            if last_lo is not None and first_hi is not None and last_lo > first_hi:
                raise PieceRefused("the two eyes' cameras disagree on how many pulses no camera saw")
            found = [(row, count) for row, count in ((_first(lo_on, start), lo), (first_hi, hi))
                     if row is not None]
        for row, count in found:
            if count < before:
                raise PieceRefused("the two eyes' cameras disagree on how many pulses no camera saw")
            agreed[row] += count - before
            before = count
    return agreed


@dataclass(frozen=True)
class XeyesPiece:
    """One recording's rows with one value of `restarts`: the pulse count rises in it without a restart.

    `rows` is the piece's slice of its recording's rows. Every method first proves that the piece does not
    contradict itself, and raises `PieceRefused` in wl-xeyes' words where it does. Each copies only the
    columns it reads.
    """

    system: ClassVar[str] = XEYES_SYSTEM

    recording: Recording
    restarts: int
    rows: slice

    def __hash__(self) -> int:
        # The dataclass's own hash would hash `rows`, and a slice is unhashable before Python 3.12.
        return hash((self.recording, self.restarts, self.rows.start, self.rows.stop))

    @property
    def segment_id(self) -> str:
        return f"{self.recording.number}/{self.restarts}"

    @property
    def fs_hz(self) -> float:
        return self.recording.rate_hz

    @property
    def n_rows(self) -> int:
        return self.rows.stop - self.rows.start

    def _column(self, name: str) -> np.ndarray:
        """A view of one column's rows of this piece in the mapped file, as a plain array: index it or copy it."""
        return self.recording._column(name, self.rows)

    @cached_property
    def _holes(self) -> np.ndarray:
        """The piece's holes before each row, once it is proven not to contradict itself."""
        self._check_pulses()
        self._check_marks()
        eyes = _eyes_levels(self.recording.rows[self.rows], self._clock_said())
        self._check_arrivals(eyes)
        return _holes_of(eyes, self.n_rows)

    @cached_property
    def _clock_lines(self) -> tuple[ClockLine, ...]:
        """The lines of `events.jsonl` that name a row of this piece."""
        recording = self.recording
        return tuple(line for line in recording._clock_lines
                     if line.row is not None and recording._pieces[line.piece].rows == self.rows)

    def _clock_said(self) -> dict[str, ClockSaid]:
        lines = self._clock_lines
        return {eye: ClockSaid(again=tuple(sorted(x.run for x in lines if x.eye == eye and x.starts_again)),
                               unsure=tuple(sorted(x.run for x in lines if x.eye == eye and x.count_taken)))
                for eye in EYES}

    def _run_ends(self, line: ClockLine) -> int:
        """The row of the last image a line speaks of. A silence is before one of them, so every later image is after
        the one that followed it, which is the one that may have come late."""
        row, left = line.run
        came = self._column(f"{line.eye}_came")
        at, size = row, 2 * ARRIVAL_ROWS
        while at < self.n_rows:
            images = at + np.flatnonzero(came[at:at + size] == 1)
            if len(images) >= left:
                return int(images[left - 1])
            left -= len(images)
            row = int(images[-1]) if len(images) else row
            at, size = at + size, min(4 * size, _BLOCK)
        return row

    def _pairs(self, start: int, stop: int) -> np.ndarray:
        """The first `ARRIVAL_ROWS` rows from `start` to `stop` in which both eyes' images came and say when."""
        found, left, size = [], ARRIVAL_ROWS, 2 * ARRIVAL_ROWS
        while start < stop and left:
            block = slice(start, min(start + size, stop))
            both = np.ones(block.stop - block.start, dtype=bool)
            for eye in EYES:
                both &= (self._column(f"{eye}_came")[block] == 1) & (self._column(f"{eye}_arrived_ns")[block] != 0)
            rows = start + np.flatnonzero(both)[:left]
            found.append(rows)
            left -= len(rows)
            start, size = block.stop, min(4 * size, _LEVEL_BLOCK)
        return np.concatenate(found) if found else np.zeros(0, dtype=np.int64)

    @cached_property
    def _last_pair(self) -> int:
        """The last row in which both eyes' images came and say when; -1 for none."""
        for stop in range(self.n_rows, 0, -_LEVEL_BLOCK):
            block = slice(max(stop - _LEVEL_BLOCK, 0), stop)
            both = np.ones(block.stop - block.start, dtype=bool)
            for eye in EYES:
                both &= (self._column(f"{eye}_came")[block] == 1) & (self._column(f"{eye}_arrived_ns")[block] != 0)
            if (row := _last(both, block.start)) is not None:
                return row
        return -1

    def _comparisons(self, eyes: dict[str, _Levels]) -> list[tuple[int, int, int, str]]:
        """Where the eyes' arrivals are compared, `(row it begins from, start, stop, words)` in order: from the piece's first row, after
        each jump in the pulses, after each image where an eye's comparison starts again by the file's word, and
        after each silence. An image that starts a comparison again, or follows a silence, is left out. Each ends
        where the next footing begins, whose own comparison goes on from there."""
        pulse = self._column("pulse")
        found = {}  # by the row it begins from: `(first row compared, words)`
        jumps = _stretches(pulse).tolist()
        for row in jumps:
            found[row] = (row, f"from pulse {int(pulse[row])}, after a jump," if row else
                          f"from the piece's first pulse {int(pulse[0])}")
        for eye, levels in eyes.items():
            for row in levels.restarts:
                found[row] = (row + 1, f"after the {eye} eye's comparison starts again at pulse {int(pulse[row])}")
        begins = sorted(found)
        for line in self._clock_lines:
            if line.of_silence:
                row, (_, count) = self._run_ends(line), line.run
                found[row] = (row + 1, f"after the silence before pulse {line.pulse}" if count == 1 else
                              f"after the silence in the images from pulse {line.pulse} on (count {count})")
        stops = [*begins, self.n_rows]
        return [(row, start, stops[bisect_right(begins, row)], words) for row, (start, words) in sorted(found.items())]

    def _arrivals(self, eyes: dict[str, _Levels]) -> Iterator[tuple[int, str, int]]:
        """Of each of `_comparisons` that has `ARRIVAL_PAIRS` rows or more to judge by: the row it begins from, its
        words, and the least difference between the two eyes' `arrived_ns` over its rows, in ns."""
        arrived = [self._column(f"{eye}_arrived_ns") for eye in EYES]
        pairs, past = np.zeros(0, dtype=np.int64), 0  # the last rows found, and up to where they are all there are
        for begins, start, stop, words in self._comparisons(eyes):
            if not (len(pairs) and pairs[0] >= start >= past):  # else no pair lies between: the same rows
                pairs, past = self._pairs(start, self._last_pair + 1), start
            rows = pairs[:np.searchsorted(pairs, stop)]
            if len(rows) >= ARRIVAL_PAIRS:
                yield begins, words, int(np.abs(arrived[0][rows].astype(np.int64)
                                                - arrived[1][rows].astype(np.int64)).min())

    def _check_arrivals(self, eyes: dict[str, _Levels]) -> None:
        """The two eyes must stand on one trigger wherever a comparison of the cameras' clocks begins, for there no
        clock can say it: their images arrive within half a period of each other (spec section 15.17). Of each
        comparison's rows the least difference is judged, since an image comes late and never early."""
        period_ns = 1e9 / self.recording.rate_hz
        for _, words, apart in self._arrivals(eyes):
            if apart > period_ns / 2:
                raise PieceRefused(f"{words} the two eyes' images come {apart / period_ns:.2f} periods apart at the "
                                   "least: the eyes stand on different triggers")

    @cached_property
    def _compared_from(self) -> frozenset[int] | None:
        """The rows from which the eyes' arrivals were compared; None where the piece is refused before they are."""
        try:
            self._check_pulses()
            eyes = _eyes_levels(self.recording.rows[self.rows], self._clock_said())
        except PieceRefused:
            return None
        return frozenset(begins for begins, _, _ in self._arrivals(eyes))

    def not_compared(self, line: ClockLine) -> str | None:
        """Why the eyes' arrivals were not compared after the silence `line` speaks of; None where they were."""
        if self._compared_from is None:
            return "the piece is refused, so their arrivals were not compared"
        if self._run_ends(line) in self._compared_from:
            return None
        return (f"fewer than {ARRIVAL_PAIRS} rows from there to where a comparison next begins have both eyes' images, "
                "so their arrivals were not compared")

    def _check_pulses(self) -> None:
        """Pulses that go back, or jump where no `absent` and no lost rows explain it."""
        recording = self.recording
        for block in _blocks(self.rows.start, self.rows.stop):
            rows, before, after, run, absent = recording._breaks(block)
            back = after <= before
            unexplained = ~back & ~absent
            if unexplained.any() and recording._rows_lost_cover:
                unexplained[:] = False
            if not (bad := np.flatnonzero(back | unexplained)).size:
                continue
            k = int(bad[0])  # the first fault, whichever kind
            if back[k]:
                raise PieceRefused(f"live.bin: row {rows[k] + 1} goes back from pulse {before[k]} to {after[k]}")
            raise PieceRefused(f"live.bin: no rows for pulses {before[k] + 1} to {after[k] - 1} of run {run[k]}")

    def _check_marks(self) -> None:
        """A number is there exactly where its live mark is good, and a refused one only where it is not
        ("How to read a row")."""
        rows = self.recording.rows
        for eye in EYES:
            for signal in _SIGNALS:
                for at in range(self.rows.start, self.rows.stop, _BLOCK):
                    block = slice(at, min(at + _BLOCK, self.rows.stop))
                    good = rows[f"{eye}_{signal}_mark"][block] == Mark.GOOD
                    x = np.isfinite(rows[f"{eye}_{signal}_x"][block])
                    y = np.isfinite(rows[f"{eye}_{signal}_y"][block])
                    refused = np.isfinite(rows[f"{eye}_refused_{signal}_x"][block])
                    for bad, what in (((good != x) | (good != y), "a mark and its number disagree"),
                                      (good & refused, "a refused number beside a good mark")):
                        if bad.any():
                            raise PieceRefused(f"live.bin: {eye} {signal}: {what}, first in row {at + int(bad.argmax())}")

    def offsets(self) -> np.ndarray:
        """Each row's sample index from the piece's first, with holes: the pulse count, and the pulses the
        cameras' clocks show that have no row."""
        holes = self._holes
        pulse = self._column("pulse")
        offsets = pulse.astype(np.int64)
        offsets -= offsets[0]
        offsets += np.cumsum(holes)
        return offsets

    def frame_gaps(self) -> tuple[FrameGap, ...]:
        """Each hole, after the row before it. A row whose image did not come is a row, never a gap."""
        step = np.diff(self.offsets())
        return tuple(FrameGap(row=int(k), n_missing=int(step[k] - 1)) for k in np.flatnonzero(step > 1))

    def barcode_bits(self) -> np.ndarray:
        """The header `barcode`, inverted where `live.json` says the line is; 2 (unknown) stays 2."""
        self._holes  # noqa: B018 -- refuses a piece that contradicts itself
        bits = self._column("barcode").astype(np.uint8)
        if (self.recording.about.get("barcode") or {}).get("inverted"):
            known = bits < BARCODE_UNKNOWN
            bits[known] = 1 - bits[known]
        return bits

    def _usable(self, eye: str, signal: str) -> np.ndarray:
        """The live number where the live mark is good, else the late one where the judged mark is, else NaN
        (spec section 8); NaN wherever the image did not come (section 15.12)."""
        self._holes  # noqa: B018
        out = np.full((self.n_rows, 2), np.nan)
        came = self._column(f"{eye}_came") == 1  # no image, no numbers, whatever the row holds (section 15.12)
        live = came & (self._column(f"{eye}_{signal}_mark") == Mark.GOOD)
        late = came & ~live & (self._column(f"{eye}_judged_{signal}_mark") == Mark.GOOD)
        for k, axis in enumerate("xy"):
            out[live, k] = self._column(f"{eye}_{signal}_{axis}")[live]
            out[late, k] = self._column(f"{eye}_refused_{signal}_{axis}")[late]
        return out

    def fine(self, eye: str) -> np.ndarray:
        """P1 - P4 in camera pixels, x right and y down, shape (n_rows, 2); NaN where no number is usable."""
        return self._usable(eye, "fine")

    def coarse(self, eye: str) -> np.ndarray:
        """Pupil - P1, by the same rule as `fine`."""
        return self._usable(eye, "coarse")

    def _loss(self, eye: str, signal: str) -> TrackerLoss:
        judged = self._column(f"{eye}_judged_{signal}_mark")
        usable = np.isfinite(self._usable(eye, signal)).all(axis=1)
        came = self._column(f"{eye}_came") == 1
        return TrackerLoss(
            blink=np.isin(judged, _BLINK),
            feature_lost=np.isin(judged, _FEATURE_LOST),
            unreadable=~np.isin(judged, _READABLE) | ((judged == Mark.GOOD) & ~usable) | ~came,
        )

    def loss(self, eye: str) -> TrackerLoss:
        """From the judged fine mark: blink is 1; feature lost is 2, 3, 4 and 6; unreadable is 5 and 7, any
        row whose image did not come, and any row whose judged mark is 0 without a usable number."""
        return self._loss(eye, "fine")

    def coarse_loss(self, eye: str) -> TrackerLoss:
        """The same table, on the judged coarse mark."""
        return self._loss(eye, "coarse")

    def marks(self, eye: str) -> np.ndarray:
        """The marks as wl-xeyes wrote them, shape (n_rows, 4): live fine, judged fine, live coarse, judged coarse."""
        self._holes  # noqa: B018
        out = np.empty((self.n_rows, 4), dtype=np.uint8)
        for k, name in enumerate(("fine_mark", "judged_fine_mark", "coarse_mark", "judged_coarse_mark")):
            out[:, k] = self._column(f"{eye}_{name}")
        return out

    def pupil_columns(self, eye: str) -> tuple[str, ...]:
        return ("pupil_mm",)

    def pupil(self, eye: str) -> dict[str, np.ndarray]:
        """The pupil's long axis, in mm, under the unprefixed key `pupil_columns` names; NaN wherever the image did
        not come, whatever the row holds: no image measured it (as `fine` and `coarse`, section 15.12)."""
        self._holes  # noqa: B018
        pupil = self._column(f"{eye}_pupil_mm").astype(np.float64)
        pupil[self._column(f"{eye}_came") != 1] = np.nan
        return {"pupil_mm": pupil}

    def promised(self) -> np.ndarray:
        """Which rows' `mid_ns` wl-xeyes promises, worked out over the whole recording and sliced to the piece."""
        self._holes  # noqa: B018
        return self.recording.promised[self.rows].copy()

    def _times(self, name: str) -> np.ndarray:
        self._holes  # noqa: B018
        return self._column(name).astype(np.int64)

    def mid_ns(self) -> np.ndarray:
        return self._times("mid_ns")

    def mid_error_ns(self) -> np.ndarray:
        return self._times("mid_error_ns")

    def lab_ns(self) -> np.ndarray:
        return self._times("lab_ns")

    def lab_error_ns(self) -> np.ndarray:
        return self._times("lab_error_ns")
