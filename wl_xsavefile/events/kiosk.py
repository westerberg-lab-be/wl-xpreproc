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
- **`ended`** (`animal`, `level`, `own`, `wire`, `word`, `process`, `n`): one
  per `BLOCK_END` (3) or `RUN_END` (4) a lane sent, naming its animal and the
  word's place in `kiosk/words.jsonl` (design section 5.5). An end carries no
  number, and lanes' ends interleave on the one card, so this row is the only
  thing that gives an end to an animal (`end_words`, `join_places`).

A restart's killed block (design section 5.6) needs nothing of its own here:
the restart writes it an ordinary `numbered` row, with `by` and the `trial` it
framed, which `read_numbered` reads as any other.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from wl_xsavefile.contracts.animals import same_animal
from wl_xsavefile.contracts.events import (
    PAYLOAD_WORD_COUNTS,
    DecodedEvent,
    DecodeError,
    Escape,
    Marker,
    PayloadEvent,
    SimpleEvent,
)
from wl_xsavefile.contracts.kiosk import KIOSK_DIRNAME, read_kiosk_day
from wl_xsavefile.contracts.paths import XCON_DIRNAME

SESSION_LOG = "session.jsonl"
WORD_LOG = "words.jsonl"
ENDED = "ended"

#: A word's place in `kiosk/words.jsonl`: its `(process, n)`.
Place = tuple[int, int]
#: Each end word and the level of the run or block it ends, as an `ended`
#: row pairs them.
_END_LEVELS = {Marker.BLOCK_END.value: "block", Marker.RUN_END.value: "run"}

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


def _ended_rows(session_dir: Path, animal: str) -> list[tuple[Place, int]]:
    """`animal`'s `ended` rows, each as its word's place and the word: a row
    with a whole `process` and `n`, a `word` of 3 or 4, and the `level` that
    word ends. Another row cannot be joined (`n` is `null` on a kiosk with no
    word log yet, which strobes nothing), so it gives no end to anyone."""
    rows = []
    for row in session_log_rows(session_dir):
        if not (isinstance(row, dict) and row.get("kind") == ENDED and isinstance(row.get("animal"), str)
                and same_animal(row["animal"], animal)):
            continue
        word = row.get("word")
        if _whole(row.get("process")) and _whole(row.get("n")) and _whole(word) \
                and _END_LEVELS.get(word) == row.get("level"):
            rows.append(((row["process"], row["n"]), word))
    return rows


def end_words(session_dir: Path, animal: str) -> frozenset[Place]:
    """The place in `kiosk/words.jsonl` of every end word the session log's
    `ended` rows give `animal` (design section 5.5), the animal compared as a
    subject is (`same_animal`)."""
    return frozenset(place for place, _word in _ended_rows(session_dir, animal))


def animal_trial_numbers(session_dir: Path, animal: str) -> frozenset[int]:
    """Every wire trial number `animal`'s own record holds, on any lab day:
    its trial lines and its trial starts (a trial a kill cut short has a start
    and may have no line), each read by wl-xcon's rule (`whole_lines`). An end
    is a day's only when the animal's last trial before it is (`cut_for_day`),
    so the cut must know the animal's trials of other days too."""
    directory = Path(session_dir) / XCON_DIRNAME
    log = session_log_rows(session_dir)
    numbers: set[int] = set()
    for name in (TRIALS, TRIAL_STARTS):
        for line in whole_lines(directory, name, log, animal):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and _whole(row.get("trial_number")):
                numbers.add(row["trial_number"])
    return frozenset(numbers)


def day_unlined_numbers(session_dir: Path, animal: str, lab_day) -> frozenset[int]:
    """The wire trial numbers of `animal`'s trial starts on `lab_day` that no
    trial line of its, on any day, holds: its own trials of the day a kill
    cut short (the final review's I3). Each file read by wl-xcon's rule
    (`whole_lines`); a start's `lab_day` names its day (design section 2)."""
    directory = Path(session_dir) / XCON_DIRNAME
    log = session_log_rows(session_dir)

    def rows(name: str) -> list[dict]:
        out = []
        for line in whole_lines(directory, name, log, animal):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and _whole(row.get("trial_number")):
                out.append(row)
        return out

    lined = {row["trial_number"] for row in rows(TRIALS)}
    return frozenset(row["trial_number"] for row in rows(TRIAL_STARTS)
                     if row.get("lab_day") == lab_day.isoformat() and row["trial_number"] not in lined)


def day_trial_numbers(session_dir: Path, subject: str) -> frozenset[int] | None:
    """The wire's trial numbers on `subject`'s trial lines of the copy's lab
    day, its carried rows included (`rigtrials.read_rig_trials`), or `None`
    when the session is no kiosk day."""
    if read_kiosk_day(session_dir) is None:
        return None
    from wl_xsavefile.events.rigtrials import read_rig_trials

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


def day_window(session_dir: Path) -> tuple[float, float] | None:
    """A kiosk day's lab day as POSIX seconds, `[start, end)`: from the day's
    start (`contracts.kiosk.day_start`, which the day copy's manifest already
    holds) to the next lab day's. A record of the lane is this day's when its
    wall-clock `at` falls inside (the kiosk intake's Task 8 fix round 1):
    the day copy carries the animal's whole record, every day's rows, and a
    row with no run, or of a run open across midnight, names no day itself.
    `None` when the session is no kiosk day."""
    import datetime

    from wl_xsavefile.contracts.kiosk import day_start
    from wl_xsavefile.contracts.manifest import SessionManifest
    from wl_xsavefile.contracts.paths import MANIFEST_FILENAME

    day = read_kiosk_day(session_dir)
    if day is None:
        return None
    started_at = SessionManifest.from_yaml(
        (Path(session_dir) / MANIFEST_FILENAME).read_bytes().decode("utf-8")).started_at
    start = day_start(day.lab_day, started_at)
    end = day_start(day.lab_day + datetime.timedelta(days=1), started_at)
    return start.timestamp(), end.timestamp()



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


# --- the stream joined to the kiosk's word log -----------------------------------------------------

#: How many of the word log's next rows a stream that went on past a killed
#: process's last written word must match where the log takes up again
#: (`join_places`). An engineering default: one payload and a marker.
_RESUME_MATCH = 8


def word_log(session_dir: Path) -> list[tuple[int, int, int]]:
    """`kiosk/words.jsonl`'s words, in file order, as `(process, n, word)`.
    A row that is no word -- an overflow, a torn line -- is passed over, by
    the rule lab time reads the file with (`timebase/labtime.py`); an overflow
    shows here as a gap in its process's `n`."""
    path = Path(session_dir) / KIOSK_DIRNAME / WORD_LOG
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (isinstance(row, dict) and _whole(row.get("process")) and _whole(row.get("n"))
                and _whole(row.get("word")) and 0 <= row["word"] <= 0xFFFF and "lost" not in row):
            rows.append((row["process"], row["n"], row["word"]))
    return rows


def word_log_problem(session_dir: Path) -> str | None:
    """What a kiosk day's record lacks when its `kiosk/words.jsonl` is
    missing, or holds no word: under the sync box (or the NI) no end word of
    the stream then has a place, so none is joined to the session log's row
    naming its animal, and every end is counted as no one's (`join_places`).
    None when the log holds a word. Said as a problem of the day's record,
    beside the other things its record could not be read for (the kiosk
    intake's deferred minor C11, the review's M4)."""
    path = Path(session_dir) / KIOSK_DIRNAME / WORD_LOG
    if not path.is_file():
        how = "missing"
    elif not word_log(session_dir):
        how = "empty"
    else:
        return None
    return (f"{KIOSK_DIRNAME}/{WORD_LOG} is {how}, so no end word of the sync box's stream is joined to the session "
            "log's row naming its animal: every end is counted as no one's")


@dataclass(frozen=True)
class Joined:
    """The stream joined to the word log (`join_places`): `events[i]`, the
    place of decoded event `i`'s first word, or `None` where the log never
    held it; `words`, the place of every word of the stream the log holds;
    `unrecorded`, the place of every logged word the sync box never recorded,
    before its first word, after its last or inside a downtime it records."""

    events: list[Place | None]
    words: frozenset[Place]
    unrecorded: frozenset[Place] = frozenset()


def _disagree(why: str) -> ValueError:
    return ValueError(f"kiosk day: {why}; the stream and {KIOSK_DIRNAME}/{WORD_LOG} disagree, so no end can be "
                      "given to an animal by its row, and the day is refused")


def _stretch(log: list[tuple[int, int, int]], at: int) -> list[int]:
    """The log's words from row `at`, as one unbroken stretch of its
    process's, `_RESUME_MATCH` at most: a gap in `n` or another process ends
    it."""
    process, n, word = log[at]
    ahead = [word]
    for later, (other, m, value) in enumerate(log[at + 1:at + _RESUME_MATCH], start=1):
        if other != process or m != n + later:
            break
        ahead.append(value)
    return ahead


def _down_between(before_s: float, after_s: float, downtimes) -> bool:
    """Whether a recorded downtime lies between two stream words' times."""
    return any(before_s <= stop_s and after_s >= start_s for start_s, stop_s in downtimes)


def _taken_up(codes: list[tuple[float, int]], k: int, log: list[tuple[int, int, int]], index: int,
              downtimes) -> int | None:
    """How many of the log's rows from `index` the sync box never recorded
    before the log takes up again at the stream's word `k`: 0 when the row
    at `index` begins there, else the one later row whose stretch
    (`_stretch`, as far as the stream goes before its next recorded
    downtime) is the stream's from `k`; None when no row's is. Two such rows
    raise, as a resync matching twice does: which words the box missed would
    not be one answer."""
    reach = 1
    while (reach < _RESUME_MATCH and k + reach < len(codes)
           and not _down_between(codes[k + reach - 1][0], codes[k + reach][0], downtimes)):
        reach += 1

    def matches(at: int) -> bool:
        ahead = _stretch(log, at)[:reach]
        return [word for _, word in codes[k:k + len(ahead)]] == ahead

    if matches(index):
        return 0
    found = [lost for lost in range(1, len(log) - index)
             if log[index + lost][2] == codes[k][1] and matches(index + lost)]
    if len(found) > 1:
        raise _disagree(f"the log takes up again at the stream's word {k + 1} after {found[0]} or after "
                        f"{found[1]} words the sync box never recorded, so which it missed is not one answer")
    return found[0] if found else None


def join_places(decoded: list[DecodedEvent], codes: list[tuple[float, int]], log: list[tuple[int, int, int]], *,
                card: bool = True, closed: frozenset[int] = frozenset(),
                downtimes: list[tuple[float, float]] | tuple = ()) -> Joined:
    """Each decoded event's place in `kiosk/words.jsonl` (design section 6.5),
    by order: `codes` is the stream's words, `(session seconds, word)` in
    emission order, that `decoded` was decoded from, and `log` the word log's
    rows in the order the stream holds them (`word_log`).

    **Checked word for word**: a word of the stream that is not the log's at
    the same place raises `ValueError`, naming the first, as does a stream
    longer or shorter than the log allows.

    With `card` (the stream is the sync box's, not the log itself), the
    stream also holds what wl-xcon sent and never logged, where the log says
    so (wl-xcon's `codelog.py`): a gap in a process's `n` is that many words
    sent and lost from the log (an overflow), and a process with no `close`
    clock row (not in `closed`) may have died before its last flush, so the
    stream can go on past its last logged word: there the log takes up again
    at the one stream word from which its next unbroken rows (`_RESUME_MATCH`
    of them at most) match, no later than leaves a stream word for each row
    still to come (or, only where none does, later: the box ended before
    the log did). Those words have no place. **That place must be unique**
    (the Task 7 review, M1): a killed tail holding a copy of the next
    process's words would otherwise give the killed process's own words, an
    end among them, the next one's places. Two matches refuse the day. On
    wl-xcon's wire they never occur: a resumed process's first word is its
    own `SESSION_RESUMED` (its `taskd.py`), which no killed tail holds before
    it, and the words after it carry run, block and trial numbers never
    strobed twice. Without `card`, the stream is the log itself, every word
    placed.

    **And the log holds words the box never recorded**, with `card`, at its
    edges and in its recorded downtimes alone (the user's decision on the
    final review's I2, "Allow edge gaps"): before the box's first word, after
    its last, and between two stream words a downtime in `downtimes`
    (session seconds, `(start, stop)`) lies between. At the first word and
    at each such downtime the log takes up again at the one row whose stretch
    is the stream's there (`_taken_up`); the rows before it, and every row
    once the stream has ended, have no place and are named in
    `Joined.unrecorded`. Anywhere else a word the box lacks refuses the day.

    Each decoded event's first word is found by its time, which decoding
    copies from the word (`decode_stream`); its value is checked too."""
    places: list[Place | None] = []
    unrecorded: list[Place] = []
    crossed: set[int] = set()
    k = 0
    previous: tuple[int, int] | None = None
    index = 0
    while index < len(log):
        process, n, word = log[index]
        if card and k < len(codes) and k not in crossed and (
                k == 0 or _down_between(codes[k - 1][0], codes[k][0], downtimes)):
            crossed.add(k)
            lost = _taken_up(codes, k, log, index, downtimes)
            if lost:
                unrecorded += [(p, m) for p, m, _ in log[index:index + lost]]
                previous = log[index + lost - 1][:2]
                index += lost
                continue
        if card:
            if previous is not None and process != previous[0] and previous[0] not in closed:
                ahead = _stretch(log, index)
                # Every remaining row of the log is a word of the stream, so
                # the log can take up again no later than leaves room for
                # them; later only where the box ended before the log did.
                room = len(codes) - k - (len(log) - index)
                offsets = [s for s in range(max(len(codes) - k, 0))
                           if [w for _, w in codes[k + s:k + s + len(ahead)]] == ahead]
                offsets = [s for s in offsets if s <= room] or offsets
                if not offsets:
                    raise _disagree(f"the stream holds no run of words where process {process} takes up again "
                                    f"(its first logged word, n {n}, is {word})")
                if len(offsets) > 1:
                    raise _disagree(f"process {process}'s logged words ({len(ahead)} from n {n}) are in the stream "
                                    f"at stream words {k + offsets[0] + 1} and {k + offsets[1] + 1}, so where the "
                                    "log takes up again after the killed process before it is not one place")
                skip = offsets[0]
            else:
                skip = n - (previous[1] + 1 if previous is not None and process == previous[0] else 0)
                if skip < 0:
                    raise _disagree(f"process {process}'s n {n} does not follow n {previous[1]}" if previous else
                                    f"process {process}'s first n is {n}")
            if k + skip > len(codes):
                # The box ended inside words the log lost: every row from
                # here is after its last word.
                places += [None] * (len(codes) - k)
                k = len(codes)
            else:
                places += [None] * skip
                k += skip
        if k >= len(codes):
            if card:
                # After the box's last word: no place, named.
                unrecorded += [(p, m) for p, m, _ in log[index:]]
                break
            raise _disagree(f"the stream ends before process {process}, n {n} ({word})")
        at, value = codes[k]
        if value != word:
            raise _disagree(f"the stream's word {k + 1} ({value}, at {at:.6f} s) is not the word at process "
                            f"{process}, n {n} ({word})")
        places.append((process, n))
        k += 1
        previous = (process, n)
        index += 1
    if k < len(codes):
        if not (card and (previous is None or previous[0] not in closed)):
            at, value = codes[k]
            raise _disagree(f"the stream holds {len(codes) - k} word(s) past the log's last, from word {k + 1} "
                            f"({value}, at {at:.6f} s)")
        places += [None] * (len(codes) - k)

    events: list[Place | None] = []
    k = 0
    for event in decoded:
        while k < len(codes) and codes[k][0] != event.time_s:
            k += 1
        if k == len(codes):
            raise _disagree(f"a decoded event at {event.time_s:.6f} s is at no word of the stream")
        first = codes[k][1]
        if (isinstance(event, SimpleEvent) and first != event.code) or (
                isinstance(event, PayloadEvent) and first != event.escape):
            raise _disagree(f"the decoded event at {event.time_s:.6f} s does not begin with the stream's word "
                            f"there ({first})")
        events.append(places[k])
        k += 2 + PAYLOAD_WORD_COUNTS[event.escape] if isinstance(event, PayloadEvent) else 1
    return Joined(events=events, words=frozenset(place for place in places if place is not None),
                  unrecorded=frozenset(unrecorded))


def day_ends(session_dir: Path, animal: str, decoded: list[DecodedEvent], joined: Joined) -> frozenset[Place]:
    """`animal`'s end words (`end_words`), each row checked against the word
    log and the stream: the word at its place in `kiosk/words.jsonl` must be
    the row's `word`, and where the stream holds that place, it must be an
    end marker of that word there. A row that fails either is the session log
    disagreeing with the word log, and raises `ValueError`: the day is
    refused rather than an end given by a misplaced row. So does a place
    another animal's row names too.

    A place the log does not hold joins nothing and gives no end: wl-xcon
    writes the log's rows and the `ended` rows each at a boundary, so a
    process killed between the two leaves a row whose word was sent and never
    logged (`codelog.py`); the stream holds that word unplaced, and it is
    counted as no one's. So does a place the stream does not hold (a process
    lab time could not place)."""
    logged = {(process, n): word for process, n, word in word_log(session_dir)}
    at = {place: event for place, event in zip(joined.events, decoded) if place is not None}
    others = {(row["process"], row["n"]): row["animal"] for row in session_log_rows(session_dir)
              if isinstance(row, dict) and row.get("kind") == ENDED and isinstance(row.get("animal"), str)
              and not same_animal(row["animal"], animal) and _whole(row.get("process")) and _whole(row.get("n"))}
    places = set()
    for place, word in _ended_rows(session_dir, animal):
        if place in others:
            raise ValueError(
                f"kiosk day: {KIOSK_DIRNAME}/{SESSION_LOG}'s ended rows give the word at process {place[0]}, "
                f"n {place[1]} to both {animal} and {others[place]}; the day is refused")
        if place not in logged:
            continue
        if logged[place] != word:
            raise ValueError(
                f"kiosk day: {KIOSK_DIRNAME}/{SESSION_LOG}'s ended row for {animal} names word {word} at process "
                f"{place[0]}, n {place[1]}, where {KIOSK_DIRNAME}/{WORD_LOG} holds word {logged[place]}; the day "
                "is refused")
        if place in joined.words:
            event = at.get(place)
            if not (isinstance(event, SimpleEvent) and event.code == word):
                raise ValueError(
                    f"kiosk day: {KIOSK_DIRNAME}/{SESSION_LOG}'s ended row for {animal} names process {place[0]}, "
                    f"n {place[1]}, which the stream holds inside another event, not as an end; the day is refused")
        places.add(place)
    return frozenset(places)


# --- the stream cut to one animal's day -----------------------------------------------------------


@dataclass(frozen=True)
class CutCounts:
    """What `cut_for_day` did with a stream: the events it `kept`, the trials
    of another animal or day it dropped (`other_trials`, one per trial, its
    words with it), and the events it dropped as no one's (`unattributed`): a
    run or block start not this animal's or not open at any of its day's
    trials, an end no `ended` row gives this animal or whose run or block is
    not this day's, a trial's words whose number was lost, and every other
    code outside a trial (the kiosk's own run codes, the 4136 after a stop,
    `SESSION_RESUMED`).

    `stray_decode_errors` is the kiosk session's, not the day's: the decode
    errors of the whole stream that fall in no trial, or in a trial whose
    number was lost, so that no animal-day keeps them (the user's decision on
    the final review's I4, "Only its own day"). The trials are the stream's,
    the same for every animal, so every day of a kiosk session counts the
    same number. A decode error inside a trial goes with its trial: kept by
    that trial's day, dropped with it from every other."""

    kept: int
    other_trials: int
    unattributed: int
    stray_decode_errors: int = 0
    #: The animal's own trials of the day with a start row and no trial line
    #: (one a kill cut short), each left out with its words: the animal's,
    #: not another's or another day's (the final review's I3).
    own_unlined: int = 0


def _trial_number(words: tuple[int, ...]) -> int:
    """`TRIAL_NUMBER`'s uint32, high word first (`contracts/events.py`)."""
    return (words[0] << 16) | words[1]


def cut_for_day(decoded: list[DecodedEvent], trials: frozenset[int], wire_runs: frozenset[int],
                wire_blocks: frozenset[int], ends: frozenset[Place] = frozenset(),
                places: list[Place | None] | None = None,
                animal_trials: frozenset[int] | None = None,
                unlined: frozenset[int] = frozenset()) -> tuple[list[DecodedEvent], CutCounts]:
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
      `other_trials`, but for the animal's own trial of the day with a start
      row and no trial line (`unlined`, `day_unlined_numbers`), counted in
      `own_unlined`; one whose number was lost is no one's.
    - **a `RUN_START` or `BLOCK_START`** whose wire number is the animal's
      (`wire_runs`, `wire_blocks`: every one its `numbered` rows map,
      `read_numbered`) **and that is the run or block open as one of those
      trials begins** -- the most recent of the animal's seen by then, a
      block no older than its run. Kept once, in its own place (controller
      ruling P2): else a second day would hold every block of the first. A
      start of another animal's, or of no one's, changes nothing for this
      one.
    - **a `BLOCK_END` or `RUN_END`** whose place in `kiosk/words.jsonl`
      (`places[i]`, `join_places`) is in `ends` (the animal's `ended` rows,
      `day_ends`), when the block or run it ends -- the animal's open one --
      was kept above, and the animal's last trial before it is one of the
      day's. A run that goes on into the next day is so assembled unclosed on
      its first, as on a rig, and its end is the later day's; telling the
      animal's trials of other days from other animals' takes
      `animal_trials`, every trial number its record holds (without it, none
      is known). An end of the animal's closes its run or block either way.
      An end at no place, or at one no row gives this animal, is no one's.
    - **a `DecodeError` inside one of those trials**, with its trial's
      words: a decode error counts against the animal-day whose kept trial
      holds it, and no other (the user's decision on the final review's I4,
      "Only its own day"; until then every error was kept in every day, so
      one lost word put every animal-day of a kiosk session at tier D). One
      in no trial, or in a trial whose number was lost, is kept by no day
      and counted as the kiosk session's (`CutCounts.stray_decode_errors`).

    **Every start and end is out of a trial** on wl-xcon's wire (a block's
    `BLOCK_START` just before its trial's `TRIAL_START`, ends at a boundary;
    its `taskd.py`), so each closes an open trial: a kept trial whose
    `TRIAL_END` was lost never takes another animal's start or end, or
    anything after them (the Task 6 review).

    Everything else is dropped and counted (`CutCounts`), never given to an
    animal by guessing."""
    if places is not None and len(places) != len(decoded):
        raise ValueError(f"{len(places)} places for {len(decoded)} decoded events")
    keep: set[int] = set()
    other_trials = unattributed = stray = own_unlined = 0
    # The animal's most recent run and block start, and whether it is kept.
    latest: dict[Escape, int] = {}
    span: list[int] | None = None  # the open trial's words, by index
    span_number: int | None = None
    # Whether the animal's last trial so far is one of the day's: None
    # before any.
    own_day: bool | None = None

    def close() -> None:
        nonlocal span, span_number, other_trials, unattributed, stray, own_unlined
        if span is not None:
            if span_number in trials:
                keep.update(span)
            elif span_number in unlined:
                own_unlined += 1
            elif span_number is not None:
                other_trials += 1
            else:
                errors = sum(1 for index in span if isinstance(decoded[index], DecodeError))
                stray += errors
                unattributed += len(span) - errors
        span, span_number = None, None

    def retire(level: Escape) -> None:
        """The animal's open run or block (`level`, its start) closed."""
        nonlocal unattributed
        for closed in ((Escape.RUN_START, Escape.BLOCK_START) if level is Escape.RUN_START else (level,)):
            # A block lies inside its run, so a run's end or the animal's new
            # run closes its block as well, as `assemble` reads it.
            previous = latest.pop(closed, None)
            if previous is not None and previous not in keep:
                unattributed += 1  # the animal's, but open at none of its day's trials

    for index, event in enumerate(decoded):
        if isinstance(event, DecodeError):
            # Inside a trial it goes with the trial; in none, it is no day's.
            if span is None:
                stray += 1
            else:
                span.append(index)
            continue
        if isinstance(event, PayloadEvent) and event.escape in (Escape.RUN_START, Escape.BLOCK_START):
            close()
            owned = wire_runs if event.escape is Escape.RUN_START else wire_blocks
            if event.words[0] in owned:
                retire(event.escape)
                latest[event.escape] = index
            else:
                unattributed += 1
            continue
        if isinstance(event, SimpleEvent) and event.code in (Marker.RUN_END, Marker.BLOCK_END):
            close()
            level = Escape.RUN_START if event.code == Marker.RUN_END else Escape.BLOCK_START
            place = None if places is None else places[index]
            if place is not None and place in ends:
                if own_day and latest.get(level) in keep:
                    keep.add(index)
                else:
                    unattributed += 1  # the animal's, but its run or block is not this day's
                retire(level)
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
                own_day = True
                keep.update(latest.values())
            elif animal_trials is not None and span_number in animal_trials:
                own_day = False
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
    return kept, CutCounts(kept=len(kept), other_trials=other_trials, unattributed=unattributed,
                           stray_decode_errors=stray, own_unlined=own_unlined)
