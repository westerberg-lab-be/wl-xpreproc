"""wl-xeyes' files, read by column name and cut into pieces.

wl-xeyes, the lab's dual-Purkinje tracker, writes a session's eye data as
`<session>/xeyes/<n>/`, one numbered folder per recording. Its format
document (`docs/contracts/xeyes-files.md` in wl-xeyes, cited `X:<line>`) and
its own reader (`wl_xeyes/files.py`, cited `P:<line>`) are the authority on
what every column means. Design spec 2026-12-19-xeyes-reader-design.md,
sections 7.1, 8 and 15.1-15.2.

- **By name, never by offset.** `live.bin`'s row is built from `live.json`'s
  columns, so a later row size reads the same.
- **Mapped, never decoded whole.** A 12-hour session at 1000/s is 43 million
  rows; `live.bin` is opened with `np.memmap`, and each method copies only
  the columns it names.
- **A piece** is one recording's rows with one value of `restarts`. Its
  samples are counted by pulse, with a hole wherever the pulse count jumps or
  the cameras' own clocks show a pulse no camera saw.
- **What wl-xeyes' `check()` finds is treated by its kind.** A recording that
  was killed, cut or lost rows gets a `Note`. A file that contradicts itself
  (pulses that go back, a mark and its number that disagree, an unexplained
  jump) refuses the piece with `PieceRefused`, in wl-xeyes' own words.

This module reads files and knows nothing of session time or the database.
"""

from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass
from enum import IntEnum
from functools import cached_property
from pathlib import Path
from typing import ClassVar

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from wl_xpreproc.contracts.paths import XEYES_SYSTEM
from wl_xpreproc.eye.ohdpi import FrameGap, TrackerLoss

FORMAT = "xeyes-files"
RECORDINGS_FORMAT = "xeyes-recordings"
# Version 0 while the reader is built; version 1 once agreed with wl-xeyes (spec section 6).
READ_VERSIONS = frozenset({0})

# Bits of the row header's `sample_flags` (X:181, X:269-274): the rig's clock is
# trusted; `mid_ns` and `lab_ns` are the image's arrival, not the exposure's middle.
CLOCK_TRUSTED = 2
LAB_IS_ARRIVAL = 4

# How long before the trust in the rig's clock ended no sample is promised (X:251-252, P:39).
DOUBTED_NS = 1_000_000_000

# The header `barcode` (X:182): 0 low, 1 high, 2 unknown or the two cameras differ.
BARCODE_UNKNOWN = 2

# A lasting shift of the camera's clock against the pulse count must hold for
# this many images, each within this many periods of the first (spec section 15.1).
SETTLE_IMAGES = 5
LEVEL_TOLERANCE = 0.25


class Mark(IntEnum):
    """A signal's mark (X:71)."""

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
    "lost_while_recording", "exposure_after_arrival", "rate_off", "piece_refused",
})

EYES: tuple[str, ...] = ("left", "right")
_SIGNALS = ("fine", "coarse")
_EYE_COLUMNS = (
    "frame", "camera_ns", "came", "fine_x", "fine_y", "coarse_x", "coarse_y",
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

# What the recorder said it could not write (`events.jsonl`, X:436), in wl-xeyes' words (P:539-541).
# Patches and video are not read here, so their losses are not this reader's to note.
_LOST_WHILE_RECORDING = {
    "notes_lost": "events or settings' changes",
    "exchanges_lost": "exchanges of times with the rig",
    "not_noted": "words on images or samples",
}

_RECORDING_NAME = re.compile(r"[1-9]\d{0,8}")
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


def _events(path: Path) -> list[dict]:
    """Every whole line of `events.jsonl`. A killed program's cut last line, or a damaged one, is passed over."""
    if not path.is_file():
        return []
    out = []
    for line in path.read_bytes().split(b"\n"):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            out.append(event)
    return out


@dataclass(frozen=True)
class _Break:
    """A place within one value of `restarts` where the pulse count does not rise by 1."""

    row: int  # the recording's row before it
    before: int
    after: int
    run: int

    @property
    def missing(self) -> int:
        return self.after - self.before - 1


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
        """False for a recording whose program was killed (`closed` null, X:475)."""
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
        """The bytes of a row cut short after the last whole one: a killed program's (X:475-477)."""
        return self._shape[1]

    @cached_property
    def events(self) -> list[dict]:
        return _events(self.folder / "events.jsonl")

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

    @cached_property
    def _breaks(self) -> tuple[_Break, ...]:
        """Every place the pulse count does not rise by 1 within one `restarts` (P:510-518)."""
        out: list[_Break] = []
        n = len(self.rows)
        for at in range(0, max(n - 1, 0), _BLOCK):
            block = slice(at, min(n, at + _BLOCK + 1))
            pulse = np.array(self._column("pulse", block), dtype=np.int64)
            restarts = self._column("restarts", block)
            odd = np.flatnonzero((restarts[1:] == restarts[:-1]) & (pulse[1:] != pulse[:-1] + 1))
            if odd.size:
                run = self._column("run", block)
                out += [_Break(at + int(k), int(pulse[k]), int(pulse[k + 1]), int(run[k])) for k in odd]
        return tuple(out)

    @cached_property
    def _absent(self) -> frozenset[tuple[int, int, int]]:
        """What the `absent` events name: `(run, first, last)`, pulses that have no row (X:430)."""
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
        unexplained = sum(b.missing for b in self._breaks
                          if b.after > b.before and (b.run, b.before + 1, b.after - 1) not in self._absent)
        return unexplained <= self.rows_lost

    @cached_property
    def promised(self) -> np.ndarray:
        """Which rows' `mid_ns` is right within `mid_error_ns`, over the whole recording (X:246-254, P:335-345).

        1. Of the rows with a sample (`sent` not 0), in order, find each one that follows a trusted one and
           is itself not trusted or has another `run`.
        2. From each, take back the trust of every row whose `sent_pc_ns` is 1 s or less before that row's.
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

    def notes(self) -> list[Note]:
        """What wl-xeyes' `check()` finds of the kinds that are noted, never refused (spec section 7.1)."""
        where, out = f"recording {self.number}", []
        rows = self.rows
        if not self.closed:
            last = f"after pulse {rows['pulse'][-1]} of run {rows['run'][-1]}" if len(rows) else "before the first row"
            out.append(Note("not_closed", where, f"not closed: the recording stopped without its end, {last}"))
        if self.cut_bytes:
            out.append(Note("cut_row", where, f"live.bin: cut {self.cut_bytes} bytes into row {len(rows)}"))
        if self.rows_lost:
            out.append(Note("rows_lost", where, f"lost while recording: {self.rows_lost} rows"))
        for event, what in _LOST_WHILE_RECORDING.items():
            if count := self._counted(event):
                out.append(Note("lost_while_recording", where, f"lost while recording: {count} {what}"))
        if late := self._exposures_after_arrival():
            count, first = late
            out.append(Note("exposure_after_arrival", where,
                            f"live.bin: the middle of the exposure after its images came, in {count} rows, "
                            f"first in row {first}"))
        return out

    def _exposures_after_arrival(self) -> tuple[int, int] | None:
        """Pitfall P46 (P:519-525): a middle after every image of its row came is a clock placed wrong.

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
    folders = [p for p in xeyes_dir.iterdir() if p.is_dir() and _RECORDING_NAME.fullmatch(p.name)]
    return [p for p in sorted(folders, key=lambda p: int(p.name)) if (p / "live.json").is_file()]


def read_xeyes(xeyes_dir: Path) -> list[Recording]:
    """Every recording of a session's `xeyes/` folder that began (has a `live.json`), in number order."""
    return [open_recording(folder) for folder in _numbered(Path(xeyes_dir))]


def session_over(xeyes_dir: Path) -> bool:
    """Whether wl-xcon said the session is over (X:496-497): a `session_over` line in the highest recording's
    `events.jsonl`, or a `session_over.json` that covers it (its `after` at least that number, X:503).
    Who said it is never read."""
    xeyes_dir = Path(xeyes_dir)
    numbered = _numbered(xeyes_dir)
    if numbered and any(e.get("event") == "session_over" for e in _events(numbered[-1] / "events.jsonl")):
        return True
    path = xeyes_dir / "session_over.json"
    if not path.is_file():
        return False
    try:
        after = json.loads(path.read_text(encoding="utf-8")).get("after")
        return after is None or not numbered or int(after) >= int(numbered[-1].name)
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def _first_off_level(r: np.ndarray, start: int) -> int:
    """The first index from `start` whose value is more than `LEVEL_TOLERANCE` from the median of the
    `SETTLE_IMAGES` values before it, or `len(r)`. Needs `start >= SETTLE_IMAGES`."""
    n, middle = len(r), SETTLE_IMAGES // 2
    while start < n:
        stop = min(n, start + _LEVEL_BLOCK)
        before = sliding_window_view(r[start - SETTLE_IMAGES:stop - 1], SETTLE_IMAGES)
        # The median of an odd count is its middle value, the very number `np.median` gives.
        level = np.partition(before, middle, axis=1)[:, middle]
        off = np.flatnonzero(np.abs(r[start:stop] - level) > LEVEL_TOLERANCE)
        if off.size:
            return start + int(off[0])
        start = stop
    return n


def camera_holes(pulse: np.ndarray, came: np.ndarray, camera_ns: np.ndarray) -> np.ndarray:
    """One eye's holes before each row: pulses no camera saw, from the camera's own clock (spec section 15.1).

    Until wl-xeyes' eye box exists, a pulse no camera saw has no row and is not counted (X:141-143). Each
    image's `camera_ns` (the start of its exposure, on its camera's clock) is compared with the pulse count,
    against the piece's own period: the median single step. Where the two step apart by a whole number of
    periods and stay apart for `SETTLE_IMAGES` images, that many pulses are missing before the first image
    of the new level. A shift that comes back sooner is jitter: the goldens' late images step 1.5 and then
    0.5 periods. A lasting shift down, or one more than `LEVEL_TOLERANCE` from a whole number, refuses the
    piece. Rows whose image did not come have no `camera_ns` and are skipped.

    The level follows its own recent values, so a period a few parts per million off adds up to no hole over
    43 million rows. `recent` holds only the last `SETTLE_IMAGES` values, since only those are read. Where
    the last `SETTLE_IMAGES` images were each taken onto the level in turn, the level is their median, and
    the stretch up to the next image off it is found a block at a time instead of image by image: the same
    rule, give or take nothing, without a Python step per row.
    """
    holes = np.zeros(len(pulse), dtype=np.int64)
    seen = np.flatnonzero(np.asarray(came) == 1)  # came-0 rows have no camera_ns
    if len(seen) < 2:
        return holes
    p = np.asarray(pulse)[seen].astype(np.int64)
    c = np.asarray(camera_ns)[seen].astype(np.int64)
    single = np.diff(p) == 1
    if not single.any():
        raise PieceRefused("no two images one pulse apart, to measure the camera's period")
    period = float(np.median(np.diff(c)[single]))
    if not period > 0:
        raise PieceRefused("the camera's clock does not move forward from one pulse to the next")
    c -= c[0]
    p -= p[0]
    r = c / period  # images ahead of the pulse count
    r -= p
    del c, p, single

    recent = deque([r[0]], maxlen=SETTLE_IMAGES)
    taken = 1  # images in a row, up to the one before i, taken onto the level
    i, n = 1, len(r)
    while i < n:
        if taken >= SETTLE_IMAGES:
            i = _first_off_level(r, i)
            if i >= n:
                break
            recent = deque(r[i - SETTLE_IMAGES:i], maxlen=SETTLE_IMAGES)
        level = float(np.median(recent))
        if abs(r[i] - level) <= LEVEL_TOLERANCE:
            recent.append(r[i])
            taken += 1
            i += 1
            continue
        taken = 0
        window = r[i:i + SETTLE_IMAGES]
        if len(window) < SETTLE_IMAGES or np.abs(window - r[i]).max() > LEVEL_TOLERANCE:
            i += 1  # comes back within SETTLE_IMAGES images: jitter
            continue
        shift = float(np.median(window)) - level
        k = round(shift)
        if k < 1 or abs(shift - k) > LEVEL_TOLERANCE:
            raise PieceRefused(
                f"the camera's clock moves {shift:+.2f} periods against the pulses at row {int(seen[i])}, and stays")
        holes[seen[i]] = k  # before the first row of the new level
        recent = deque(window, maxlen=SETTLE_IMAGES)
        i += 1
    return holes


def piece_holes(rows: np.ndarray) -> np.ndarray:
    """The holes before each row of a piece, by both eyes' cameras, which must agree. An eye that saw fewer
    than 2 images in the piece is left out."""
    found = []
    for eye in EYES:
        came = rows[f"{eye}_came"]
        if np.count_nonzero(came == 1) < 2:
            continue
        found.append(camera_holes(rows["pulse"], came, rows[f"{eye}_camera_ns"]))
    if not found:
        return np.zeros(len(rows), dtype=np.int64)
    if len(found) == 2 and not np.array_equal(*found):
        raise PieceRefused("the two eyes' cameras disagree on how many pulses no camera saw")
    return found[0]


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
        return piece_holes(self.recording.rows[self.rows])

    def _check_pulses(self) -> None:
        """Pulses that go back, or jump where no `absent` and no lost rows explain it (P:510-518)."""
        recording = self.recording
        for b in recording._breaks:
            if not self.rows.start <= b.row < self.rows.stop - 1:
                continue
            if b.after <= b.before:
                raise PieceRefused(f"live.bin: row {b.row + 1} goes back from pulse {b.before} to {b.after}")
            if (b.run, b.before + 1, b.after - 1) not in recording._absent and not recording._rows_lost_cover:
                raise PieceRefused(f"live.bin: no rows for pulses {b.before + 1} to {b.after - 1} of run {b.run}")

    def _check_marks(self) -> None:
        """A number is there exactly where its live mark is good, and a refused one only where it is not
        (X:61-67, P:526-534)."""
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
        cameras' clocks show no camera saw."""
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
        """The header `barcode`, inverted where `live.json` says the line is; 2 (unknown) stays 2 (X:182)."""
        self._holes  # noqa: B018 -- refuses a piece that contradicts itself
        bits = self._column("barcode").astype(np.uint8)
        if (self.recording.about.get("barcode") or {}).get("inverted"):
            known = bits < BARCODE_UNKNOWN
            bits[known] = 1 - bits[known]
        return bits

    def _usable(self, eye: str, signal: str) -> np.ndarray:
        """The live number where the live mark is good, else the late one where the judged mark is, else NaN
        (spec section 8)."""
        self._holes  # noqa: B018
        out = np.full((self.n_rows, 2), np.nan)
        live = self._column(f"{eye}_{signal}_mark") == Mark.GOOD
        late = ~live & (self._column(f"{eye}_judged_{signal}_mark") == Mark.GOOD)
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
        """The pupil's long axis, in mm, under the unprefixed key `pupil_columns` names."""
        self._holes  # noqa: B018
        return {"pupil_mm": self._column(f"{eye}_pupil_mm").astype(np.float64)}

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
