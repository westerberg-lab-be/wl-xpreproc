"""A kiosk animal's lab day, read from the shared session log beside its own
record (design spec `2026-12-13-kiosk-intake-design.md` sections 5.6, 5.7,
6.5 and 6.6; wl-xcon's `docs/pending-wl-preproc-amendments.md`, "What a
kiosk's record adds, beside a rig's", at `3cbac978`).

A day copy (`ingest.kiosk.build_day_copy`) holds the animal's own `xcon/` and
the kiosk's shared `kiosk/`, whose `session.jsonl` is the session log. Three
of its row kinds are read here:

- **`numbered`** (`animal`, `level`, `own`, `wire`): each lane counts its runs
  and blocks from 1, while the wire's are one counter for the session, with
  one of each skipped at every restart of `wlx taskd`. The row maps the two.
- **`lane_row`** (`animal`, `file`, `row`): a row an animal's own file
  refused, carried on the log until the file takes it again. wl-xcon's own
  rule for reading such a file back is `record.whole_lines`, ported below
  as written.
- **`closed`**, whose `behind` names, by animal, the files the End left short
  (`{animal: {file: rows}}`): a shortfall declared final (design section 5.7).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from wl_xpreproc.contracts.animals import same_animal
from wl_xpreproc.contracts.events import DecodedEvent, DecodeError, Escape, Marker, PayloadEvent, SimpleEvent
from wl_xpreproc.contracts.kiosk import KIOSK_DIRNAME, read_kiosk_day
from wl_xpreproc.contracts.paths import XCON_DIRNAME

SESSION_LOG = "session.jsonl"

#: `(level, own)` to the wire's number, for one animal; `level` is `"run"` or
#: `"block"`.
Numbered = dict[tuple[str, int], int]


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def session_log_rows(session_dir: Path) -> list:
    """The session log's rows, in order: each line's JSON, a line that is not
    JSON (a torn last line) passed over, as wl-xcon's own readers pass it.
    Empty without the log."""
    path = Path(session_dir) / KIOSK_DIRNAME / SESSION_LOG
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def read_numbered(session_dir: Path, animal: str) -> Numbered:
    """`animal`'s own run and block numbers mapped to the wire's, from the
    session log's `numbered` rows, the animal compared as a subject is
    (`same_animal`). A row without a whole `own` and `wire` and a level of
    `run` or `block` is passed over; a second row for one `(level, own)`
    leaves the first, as everywhere a number repeats here."""
    numbered: Numbered = {}
    for row in session_log_rows(session_dir):
        if not (isinstance(row, dict) and row.get("kind") == "numbered" and isinstance(row.get("animal"), str)
                and same_animal(row["animal"], animal)):
            continue
        level, own, wire = row.get("level"), row.get("own"), row.get("wire")
        if level in ("run", "block") and _whole(own) and _whole(wire):
            numbered.setdefault((level, own), wire)
    return numbered


def behind_files(session_dir: Path, animal: str) -> tuple[str, ...]:
    """The files of `animal`'s own record the session log's `closed` row
    names as left behind, sorted; empty when the record is whole. The animal
    is compared as a subject is (`same_animal`)."""
    names: set[str] = set()
    for row in session_log_rows(session_dir):
        if not (isinstance(row, dict) and row.get("kind") == "closed" and isinstance(row.get("behind"), dict)):
            continue
        for who, files in row["behind"].items():
            if isinstance(who, str) and same_animal(who, animal) and isinstance(files, dict):
                names |= {name for name in files if isinstance(name, str)}
    return tuple(sorted(names))


def day_trial_numbers(session_dir: Path, subject: str) -> frozenset[int] | None:
    """The wire's trial numbers on `subject`'s trial lines of the copy's lab
    day, its carried rows included (`rigtrials.read_rig_trials`), or `None`
    when the session is no kiosk day."""
    if read_kiosk_day(session_dir) is None:
        return None
    from wl_xpreproc.events.rigtrials import read_rig_trials

    record = read_rig_trials(session_dir, subject)
    return frozenset() if record is None else frozenset(trial.number for trial in record.trials)


# --- wl-xcon's reader's rule ----------------------------------------------------------------------
#
# Ported from wl-xcon, `wl_xcon/record.py` at 3cbac9783940c4fe922638e29c4d7f0b2192d178 (its
# `kiosk-design` branch): `whole_lines` and what it calls, `behind`, `line_of` and `unwritten`, with
# the constants they read. Declared in wl.yaml under `tools:` with `forked_from`; a change there is
# carried here, or the decision not to recorded by moving `forked_from.commit`. Only what reads is
# ported: wl-xcon's writers (`catch_up`, `mend`) are not this pipeline's. Kept as wl-xcon wrote it,
# docstrings included, but for the file-name constants, spelled out here.

TRIALS = "trials.jsonl"
TRIAL_STARTS = "trial_starts.jsonl"
RUNS = "runs.jsonl"
WELFARE_NOTES = "welfare_notes.jsonl"
CONTROLS = "controls.jsonl"
CHANGES = "parameter_changes.jsonl"
ACCEPTED_WARNINGS = "warnings.jsonl"
REFUSALS = "refusals.jsonl"
CONFIG = "config.json"
#: **A kiosk lane's own record, every file of it** (the kiosk plan's Task 15b): a row one of them
#: refuses is carried on the kiosk's session log, the animal going on, and written to its file once
#: the file takes it again, or rebuilt from the log (`behind`, `mend`).
LANE_FILES = (TRIALS, TRIAL_STARTS, RUNS, WELFARE_NOTES, CONTROLS, CHANGES, ACCEPTED_WARNINGS,
              REFUSALS, CONFIG)
#: **The lane files written whole, not appended to**: a later one replaces an earlier, so only the
#: last of its rows carried is ever owed.
WHOLE = (CONFIG,)
#: **The kiosk session log's row carrying one row of a lane's record**: `animal`, `file`, one of
#: `LANE_FILES`, and `row`, the row as its file holds it -- a JSON object, the whole `config.json`
#: for that file.
LANE_ROW = "lane_row"


def line_of(name: str, row: dict) -> str:
    """**A row of file `name` as `SessionRecord` writes it** (the kiosk plan's Task 15b): its JSON,
    keys sorted, on one line -- or `config.json`'s whole text, indented as `configure` writes it.
    Every row the record writes is written so, so a row read back from the kiosk's session log is
    written again byte for byte, which is how a rebuild knows a row its file holds already
    (`unwritten`)."""
    if name in WHOLE:
        return json.dumps(row, indent=2, sort_keys=True)
    return json.dumps(row, sort_keys=True)


def behind(log_rows: list, animal: str) -> dict[str, list[str]]:
    """**The rows of `animal`'s lane record its files may not hold** (the kiosk plan's Task 15b), from
    a kiosk session log's rows, by file, in the log's order: each `LANE_ROW` of the animal's after
    the last `fault_cleared` row naming that animal and that file -- the rows before it were in the
    file when it was written. Each as `line_of` writes it; a whole file's, its last alone. A row of
    no file of `LANE_FILES`, or whose `row` is no object, is passed over."""
    owed: dict[str, list[str]] = {}
    for row in log_rows:
        if not isinstance(row, dict) or row.get("animal") != animal:
            continue
        kind = row.get("kind")
        if kind == "fault_cleared" and isinstance(row.get("file"), str):
            owed.pop(Path(row["file"]).name, None)
        elif kind == LANE_ROW and row.get("file") in LANE_FILES and isinstance(row.get("row"),
                                                                                 dict):
            name = row["file"]
            line = line_of(name, row["row"])
            if name in WHOLE:
                owed[name] = [line]
            else:
                owed.setdefault(name, []).append(line)
    return owed


#: **How far back from a file's end `unwritten` reads**, past the rows it looks for: room for a line
#: half written before them. An engineering default, unmeasured.
_TAIL_SLACK = 1 << 16


def unwritten(path: Path, lines: list[str]) -> tuple[list[str], int]:
    """**Which of `lines`, rows owed to the file at `path` in their order, it does not hold yet**, and
    how many bytes to cut from its end first (the kiosk plan's Task 15b). A file is written up to a
    point and then refused, so it ends with the first of the rows owed to it, `lines[:k]`, written
    whole, and perhaps half of the next, `lines[k]`: the rest, `lines[k:]`, is owed, and that half
    line is cut, so the row is written once and whole. A half line that is no beginning of the next
    row -- a process killed mid-write before the fault -- is left, and ended on a line of its own as
    the record ends one (`_appending`). Read from the file's end alone. A file not there holds
    none. Raises the read's `OSError`."""
    encoded = [(line + "\n").encode("utf-8") for line in lines]
    want = sum(map(len, encoded)) + _TAIL_SLACK
    try:
        with path.open("rb") as raw:
            size = raw.seek(0, os.SEEK_END)
            start = max(0, size - want)
            raw.seek(start)
            tail = raw.read()
    except FileNotFoundError:
        return list(lines), 0
    end = tail.rfind(b"\n") + 1
    if end == 0 and start > 0:
        # No line ends in the window: the file's last line is longer than the rows owed and their
        # slack, so no row owed is in it.
        return list(lines), 0
    complete, torn = tail[:end], tail[end:]
    for k in range(len(encoded), 0, -1):
        block = b"".join(encoded[:k])
        if not complete.endswith(block):
            continue
        before = len(complete) - len(block)
        if (before == 0 and start == 0) or (before > 0 and complete[before - 1:before] == b"\n"):
            cut = len(torn) if torn and k < len(encoded) and encoded[k].startswith(torn) else 0
            return list(lines[k:]), cut
    cut = len(torn) if torn and encoded and encoded[0].startswith(torn) else 0
    return list(lines), cut


def whole_lines(directory: Path, name: str, log_rows, animal: str) -> list[str]:
    """**The reader's rule for a kiosk lane's file** (the design §5.7; the Task 15b review, I2): the
    lines of file `name` in `directory` -- the animal's `<sid>/<animal>/xcon/` -- that are rows, then
    the rows its session's log carried for it (`log_rows`, that log's rows in order; `behind`) that
    the file does not already end with (`unwritten`). Each row once whether or not the file was ever
    mended -- by its own session's catch-up or restart, or by the animal's next kiosk lane
    (a `mended` row in that later session's log) -- since a mend writes exactly those rows, in
    order, at the file's end. **Exact for a file whose rows are distinct**, as `trials.jsonl`'s,
    `trial_starts.jsonl`'s and `runs.jsonl`'s are (each names a trial or an instant); in the others
    two byte-identical rows in a row (one boundary's two like refusals) cannot be told from one
    held twice (wl-xcon's `docs/pitfalls.md` P45). A whole file (`config.json`) is its last carried
    text when one is owed. A file that cannot be read is all its carried rows."""
    path = Path(directory) / name
    owed = behind(log_rows, animal).get(name, [])
    if name in WHOLE:
        if owed:
            return owed[-1:]
        try:
            return [path.read_text(encoding="utf-8")]
        except FileNotFoundError:
            return []
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except FileNotFoundError:
        text = ""
    held = []
    for line in text.splitlines():
        try:
            json.loads(line)
        except ValueError:
            continue
        held.append(line)
    return held + (unwritten(path, owed)[0] if owed else [])


# --- a kiosk day's lines --------------------------------------------------------------------------


def day_lines(session_dir: Path, name: str) -> list[tuple[str, str]] | None:
    """File `name` of a kiosk day's `xcon/`, read by wl-xcon's rule
    (`whole_lines`) for the day's animal, each line with where it is from:
    `line N` of the file, or the session log's carried row. A line of the file
    that is not JSON, which the rule passes over, is returned too, in its
    place, so the reader can say so; a blank one is not. `None` when the
    session is no kiosk day."""
    day = read_kiosk_day(session_dir)
    if day is None:
        return None
    directory = Path(session_dir) / XCON_DIRNAME
    path = directory / name
    read: list[tuple[str, str]] = []
    held = 0
    if path.is_file():
        text = path.read_bytes().decode("utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            try:
                json.loads(line)
                held += 1
            except ValueError:
                if not line.strip():
                    continue
            read.append((f"line {number}", line))
    lines = whole_lines(directory, name, session_log_rows(session_dir), day.animal_folder)
    # The rule returns the file's rows first, as counted above, then the
    # carried rows the file does not end with.
    return [*read, *((f"{KIOSK_DIRNAME}/{SESSION_LOG}'s carried row {k}", line)
                     for k, line in enumerate(lines[held:], start=1))]


# --- the stream cut to one animal's day -----------------------------------------------------------


@dataclass(frozen=True)
class CutCounts:
    """What `cut_for_day` did with a stream: the events it `kept`, the trials
    of another animal or day it dropped (`other_trials`, one per trial, its
    words with it), and the events it dropped as no one's (`unattributed`): a
    run or block start not this animal's or not open at any of its day's
    trials, a trial's words whose number was lost, and every other code
    outside a trial (the kiosk's own run codes, `SESSION_RESUMED`, and the
    ends, which the next task attributes; plan `2026-12-13-kiosk-intake.md`,
    Task 7)."""

    kept: int
    other_trials: int
    unattributed: int


def _trial_number(words: tuple[int, ...]) -> int:
    """`TRIAL_NUMBER`'s uint32, high word first (`contracts/events.py`)."""
    return (words[0] << 16) | words[1]


def cut_for_day(decoded: list[DecodedEvent], trials: frozenset[int], wire_runs: frozenset[int],
                wire_blocks: frozenset[int]) -> tuple[list[DecodedEvent], CutCounts]:
    """The shared sync-box stream cut down to one animal's lab day, before
    assembly (design spec section 6.5), in the stream's order:

    - **a trial's words** when its `TRIAL_NUMBER` is in `trials` (the day's,
      from the animal's own trial lines, `day_trial_numbers`). A trial runs
      from its `TRIAL_START` to its `TRIAL_END`, inclusive, as `assemble`
      reads it: a `TRIAL_END` lost ends it at the next `TRIAL_START`, and a
      `TRIAL_START` lost opens it at its `TRIAL_NUMBER`. A second
      `TRIAL_NUMBER` in one trial also opens a new one, where `assemble` and
      `nwb/event_rows._in_trial` rename the open trial instead: deliberate,
      since renaming would keep the first trial's words with the second's
      number, and those may be another animal's. Do not "fix" it to match. Another trial is dropped whole, counted in
      `other_trials`; one whose number was lost is no one's.
    - **a `RUN_START` or `BLOCK_START`** whose wire number is the animal's
      (`wire_runs`, `wire_blocks`: every one its `numbered` rows map,
      `read_numbered`) **and that is the run or block open as one of those
      trials begins** -- the most recent of the animal's seen by then, a
      block no older than its run. Kept once, in its own place (controller
      ruling P2): else a second day would hold every block of the first. A
      start of another animal's, or of no one's, changes nothing for this
      one.
    - **every `DecodeError`**, wherever it falls, so a lost word is still
      seen.

    Everything else is dropped and counted (`CutCounts`), never given to an
    animal by guessing."""
    keep: set[int] = set()
    other_trials = unattributed = 0
    # The animal's most recent run and block start, and whether it is kept.
    latest: dict[Escape, int] = {}
    span: list[int] | None = None  # the open trial's words, by index
    span_number: int | None = None

    def close() -> None:
        nonlocal span, span_number, other_trials, unattributed
        if span is not None:
            if span_number in trials:
                keep.update(span)
            elif span_number is not None:
                other_trials += 1
            else:
                unattributed += len(span)
        span, span_number = None, None

    for index, event in enumerate(decoded):
        if isinstance(event, DecodeError):
            keep.add(index)
            continue
        if isinstance(event, PayloadEvent) and event.escape in (Escape.RUN_START, Escape.BLOCK_START):
            owned = wire_runs if event.escape is Escape.RUN_START else wire_blocks
            if event.words[0] in owned:
                # A block lies inside its run, so the animal's new run closes
                # its block as well, as `assemble` reads it.
                closed = (Escape.RUN_START, Escape.BLOCK_START) if event.escape is Escape.RUN_START else (
                    Escape.BLOCK_START,)
                for level in closed:
                    previous = latest.pop(level, None)
                    if previous is not None and previous not in keep:
                        unattributed += 1  # the animal's, but open at none of its day's trials
                latest[event.escape] = index
            else:
                unattributed += 1
            continue
        if isinstance(event, PayloadEvent) and event.escape is Escape.TRIAL_NUMBER:
            if span is None or span_number is not None:
                close()
                span = []
            span.append(index)
            span_number = _trial_number(event.words)
            if span_number in trials:
                keep.update(latest.values())
            continue
        if isinstance(event, SimpleEvent) and event.code == Marker.TRIAL_START:
            close()
            span = [index]
            continue
        if span is None:
            unattributed += 1
            continue
        span.append(index)
        if isinstance(event, SimpleEvent) and event.code == Marker.TRIAL_END:
            close()
    close()
    unattributed += sum(1 for index in latest.values() if index not in keep)
    kept = [decoded[index] for index in sorted(keep)]
    return kept, CutCounts(kept=len(kept), other_trials=other_trials, unattributed=unattributed)
