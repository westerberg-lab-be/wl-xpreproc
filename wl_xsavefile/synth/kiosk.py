"""A synthetic group-cage kiosk session, for tests: never a real recording.

In the shapes wl-xcon's kiosk writes, read on its `kiosk-design` at
`3cbac978`: its `docs/pending-wl-preproc-amendments.md`, "What a kiosk's
record adds, beside a rig's", and `wl_xcon/kiosk.py`, `record.py` and
`codes.py` (design spec `2026-12-13-kiosk-intake-design.md` section 2):

- one sync-box stream (`syncbox/`) for every animal, its codes carrying no
  subject, written by `synth/syncbox.py` as a rig's is;
- the shared `kiosk/`: the session log (`session.jsonl`), the card's words
  and the process's clock pairs (`words.jsonl`, `clock.jsonl`, in the shapes
  `synth/peripherals.py::write_lab_time` writes for `xcon/`), each dose as it
  was about to be given (`dose_intents.jsonl`) and a kept face
  (`faces/x.png`);
- one `<animal>/` per animal with a lane: its manifest (`animal_folder` its
  folder) and its lane record, `xcon/`;
- a drinker with no lane: `<drinker>/xcon/doses.jsonl` alone, as
  `Kiosk._flush_doses` files it, and no manifest.

Every folder a marker covers has its `DONE`, listing its files with BLAKE3.

**Numbers.** Trial numbers are one counter for the session, equal to the
stream's `TRIAL_NUMBER`, and given by the spec. Run and block numbers on the
wire are session-wide counters; each lane keeps its own, from 1, and the
session log's `numbered` rows map the two. A restart of `wlx taskd` skips one
of each (its `restarted` row's `skipped`). Here the restart is a kill: the
killed process sends no ends and its runs stay open on the wire; the new
process strobes `SESSION_RESUMED` (4137) once, and each lane still running is
rebuilt, starting a new run, as its animal next arrives.

**A kill inside a trial** (`kill_in_trial`, wl-xcon's `Kiosk._restore` at
`3cbac978`): the process dies after the trial's line is written but before
its `numbered` rows are, and before its word log's next flush, so the words
it sent since the last boundary are on the sync box and not in
`kiosk/words.jsonl` (wl-xcon's `codelog.py`: rows are written at boundaries
only). When that trial opened its block, the block's number was taken and its
`BLOCK_START` is on the wire: the restart skips that number rather than a new
one, and writes the block's `numbered` row itself, `by` `taskd` with the
`trial` it framed, just before its `restarted` row.

**Words.** A lane's run is opened as its lane opens: the allocation's 4135,
then `RUN_START` (its wire number, task code 0, as wl-xcon sends until
wl-xtasks allocates one). A block's `BLOCK_START` goes out with its first
trial, and its `numbered` row is written at that trial's end. Each trial is
`TRIAL_START`, `TRIAL_NUMBER`, its outcome's marker (`left` and
`animal_changed` both `TRIAL_ABORT`) and `TRIAL_END`. A staff stop sends
`BLOCK_END`, `RUN_END` and 4136 at once; the session's End sends them for every
lane still running. No session marker: a kiosk sends none. Each end word has
its session-log `ended` row (`animal`, `level`, `own`, `wire`, `word`, and the
word's place in `kiosk/words.jsonl`, `process` and `n`), kept and written at
the next boundary as wl-xcon's `Kiosk._wire_ended` keeps it; the 4136 after
them has none.

**Lab days.** Each trial starts on its spec's lab day in Brussels: a trial on
a later day than the one before it waits for that day's midnight, and the
first boundary past it writes the session log's `lab_day` row.
"""

from __future__ import annotations

import dataclasses
import datetime
import json
from collections import Counter
from pathlib import Path

from wl_xsavefile.contracts.animals import animal_id
from wl_xsavefile.contracts.events import Escape, Marker, encode_payload
from wl_xsavefile.contracts.kiosk import KIOSK_DIRNAME, LAB_ZONE
from wl_xsavefile.contracts.manifest import SCHEMA_VERSION, SessionManifest, StartedAtSource
from wl_xsavefile.contracts.paths import MANIFEST_FILENAME, XCON_DIRNAME
from wl_xsavefile.synth.peripherals import LAB_HOST_LEAD_S
from wl_xsavefile.synth.recipe import BlockSpec, MontageSpec, SessionRecipe, SyntheticTask
from wl_xsavefile.synth.session import write_done_marker
from wl_xsavefile.synth.syncbox import write_syncbox_segments
from wl_xsavefile.synth.timeline import CODE_WORD_SPACING_S, build_timeline

#: The rig outcomes a synthetic trial may end with, and the marker each is
#: strobed as (wl-xcon's `codes.py`: `left` and `animal_changed` are aborts).
OUTCOME_CODES = {
    "correct": Marker.TRIAL_CORRECT.value,
    "error": Marker.TRIAL_ERROR.value,
    "fixation_break": Marker.TRIAL_FIXATION_BREAK.value,
    "no_response": Marker.TRIAL_NO_RESPONSE.value,
    "abort": Marker.TRIAL_ABORT.value,
    "left": Marker.TRIAL_ABORT.value,
    "animal_changed": Marker.TRIAL_ABORT.value,
}

#: The allocation's own run codes, around the escape and the marker (wl-xcon's
#: `docs/design/architecture.md`, XC-205); stored, never read, by this pipeline.
ALLOCATION_RUN_START = 4135
ALLOCATION_RUN_END = 4136
#: Strobed once, through the kiosk's word log, as a restarted process opens
#: (wl-xcon's `Kiosk.resume`, its allocation's `resumed_code`).
SESSION_RESUMED = 4137

TASK = "touch_train"
TASK_CODE = 0

#: Placeholder actors: the repository is public, so no person is named.
STAFF = {"kind": "person", "name": "staff-1"}
TASKD = {"kind": "system", "name": "taskd"}

# Session seconds between the synthetic kiosk's events.
LANE_OPEN_S = 0.5
TRIAL_S = 2.0
TURN_GAP_S = 1.0
RESTART_DOWN_S = 10.0
AFTER_MIDNIGHT_S = 2.0
TAIL_S = 2.0
# Process 0's anchored clock reads the manifest's `started_at` at the open; a
# restarted process is anchored again (lab time, amendment 23), each this
# much further ahead of the host clock.
ANCHOR_LEAD_STEP_S = 3.0
# A pair this often, shorter than a rig fixture's minute so that the process a
# restart kills, a few trials long, still has rows enough to fit its line.
PAIR_EVERY_S = 5.0
DOSE_ML = 0.2
DOSE_PUMP = 2
SEED = 20261213


@dataclasses.dataclass(frozen=True)
class KioskSpec:
    """One synthetic kiosk session. `trials` are `(animal, wire trial number,
    lab day ISO, rig outcome)` in stream order; `restart_after_trial` and
    `staff_stop` name wire trial numbers. `behind` puts `(animal, file, rows)`
    on the session log's `closed` row, a shortfall declared final (design
    section 5.7). `carried` names `(animal, wire trial number)` trials whose
    line the animal's `trials.jsonl` refused: each is carried on the session
    log as a `lane_row` instead (wl-xcon's `record.LANE_ROW`)."""

    session_id: str
    started_at: datetime.datetime
    animals: tuple[str, ...]
    drinker: str | None
    trials: tuple[tuple[str, int, str, str], ...]
    restart_after_trial: int | None = None
    staff_stop: tuple[str, int] | None = None
    behind: tuple[tuple[str, str, int], ...] = ()
    carried: tuple[tuple[str, int], ...] = ()
    #: The restart after `restart_after_trial` kills the process inside that
    #: trial (the module docstring), not between two trials.
    kill_in_trial: bool = False
    #: `(wire trial number, "in" or "after")`: a `CONDITION` payload sent with
    #: a wrong checksum inside that trial (after its `TRIAL_NUMBER`) or just
    #: after its `TRIAL_END`, as wl-xcon sent it, so the card and the word log
    #: both hold it and it decodes as a `DecodeError` (the final review's I4).
    garbled: tuple[tuple[int, str], ...] = ()
    #: `(start, stop)` slices, Python's, of the kiosk's words in the order it
    #: sent them, that the sync box never recorded while the word log kept
    #: them: `(0, k)` a late start, `(-k, None)` an early end, and one inside
    #: a box that was down (the final review's I2).
    box_missed: tuple[tuple[int, int | None], ...] = ()


#: Two animals interleaved over two lab days, a drinker, a restart between the
#: days, a trial ended `left`, one ended `animal_changed`, and monkB's lane
#: stopped by staff. Opened two minutes before Brussels midnight.
KIOSK_SPEC = KioskSpec(
    session_id="2027-03-14_07",
    started_at=datetime.datetime(2027, 3, 14, 23, 58, 0, tzinfo=LAB_ZONE),
    animals=("monkA", "monkB"),
    drinker="monkC",
    trials=(
        ("monkA", 1, "2027-03-14", "correct"),
        ("monkB", 2, "2027-03-14", "error"),
        ("monkA", 3, "2027-03-14", "left"),
        ("monkB", 4, "2027-03-14", "correct"),
        ("monkA", 5, "2027-03-15", "correct"),
        ("monkB", 6, "2027-03-15", "animal_changed"),
        ("monkB", 7, "2027-03-15", "correct"),
        ("monkA", 8, "2027-03-15", "correct"),
        ("monkA", 9, "2027-03-15", "correct"),
    ),
    restart_after_trial=4,
    staff_stop=("monkB", 7),
)


def _local(wall: float) -> str:
    return datetime.datetime.fromtimestamp(wall, LAB_ZONE).isoformat()


def _day(wall: float) -> datetime.date:
    return datetime.datetime.fromtimestamp(wall, LAB_ZONE).date()


def _line(row: dict) -> str:
    return json.dumps(row, sort_keys=True) + "\n"


@dataclasses.dataclass
class _Lane:
    animal: str
    runs: int = 0  # own runs opened, so the open one's number
    blocks: int = 0  # own blocks opened
    block_open: bool = False
    wire_run: int = 0
    wire_block: int = 0
    stopped: bool = False
    # Its run is open in this process: a restart leaves it to be rebuilt as
    # its animal next arrives (wl-xcon's `Kiosk.resume`).
    live: bool = False
    in_run: int = 0
    in_block: int = 0
    in_task: int = 0
    blocks_in_run: int = 0
    counted: int = 0  # trial_in_animal's count
    last_trial: int | None = None
    last_end: float | None = None
    # What happened since its last trial: the gap row's fields.
    others: Counter = dataclasses.field(default_factory=Counter)
    restarts: int = 0
    killed_at: float | None = None
    lab_days: list = dataclasses.field(default_factory=list)
    trials: list = dataclasses.field(default_factory=list)
    starts: list = dataclasses.field(default_factory=list)
    run_rows: list = dataclasses.field(default_factory=list)
    doses: list = dataclasses.field(default_factory=list)


class _Kiosk:
    def __init__(self, spec: KioskSpec) -> None:
        self.spec = spec
        self.zero = spec.started_at.timestamp()
        self.t = 0.0
        self.process = 0
        self.n: dict[int, int] = {}
        self.words: list[tuple[float, int]] = []  # session seconds, for the sync box
        self.word_rows: list[str] = []
        self.clock_rows: list[str] = []
        self.log: list[str] = []
        self.intents: list[str] = []
        self.wired = {"run": 0, "block": 0}
        self.owed: list[tuple[float, dict]] = []
        # Rows other than `numbered` kept for the next boundary: the `ended`
        # rows (wl-xcon's `_rows_owed`).
        self.rows_owed: list[tuple[str, float, dict]] = []
        # Where the word log was last flushed: the rows a kill loses.
        self.flushed = 0
        self.dose = 0
        self.lanes: dict[str, _Lane] = {}
        self.drinker_doses: list[dict] = []
        self.day = _day(self.zero)
        self.process_opened = 0.0
        self.asserted = False

    # --- clocks and words ---------------------------------------------------

    def wall(self, t: float | None = None) -> float:
        """The kiosk's wall at session time `t` (now, by default): its
        process's anchored clock, which every row's `at` is on (wl-xcon's
        `Kiosk.wall`, whose instant is a process's `opened`)."""
        return self.zero + (self.t if t is None else t) + ANCHOR_LEAD_STEP_S * self.process

    def emit(self, *codes: int) -> None:
        for code in codes:
            if self.words:
                self.t = max(self.t, self.words[-1][0] + CODE_WORD_SPACING_S)
            self.words.append((self.t, code))
            n = self.n.get(self.process, 0)
            self.n[self.process] = n + 1
            self.word_rows.append(_line({"at": self.wall(), "n": n, "process": self.process, "word": code}))

    def clock(self, kind: str, t: float, **extra) -> None:
        wall = self.wall(t)
        sync = {"source": "chrony", "synchronized": True, "offset": LAB_HOST_LEAD_S, "error": 0.005,
                "read_at": wall}
        # The host clock is lab time: session time on the wall, synchronised.
        self.clock_rows.append(json.dumps({"kind": kind, "process": self.process, "at": wall,
                                           "host": self.zero + t + LAB_HOST_LEAD_S, "spread": 0.0, "sync": sync,
                                           **extra}) + "\n")

    def open_process(self) -> None:
        self.process_opened = self.t
        self.clock("open", self.t, opened=self.wall())

    def pairs_until(self, end: float) -> None:
        """This process's pairs, one every `PAIR_EVERY_S` from its open."""
        k = 1
        while self.process_opened + k * PAIR_EVERY_S < end:
            self.clock("pair", self.process_opened + k * PAIR_EVERY_S)
            k += 1

    def row(self, kind: str, **fields) -> None:
        wall = self.wall()
        self.log.append(_line({"kind": kind, "at": wall, "at_local": _local(wall), **fields}))

    # --- lanes ----------------------------------------------------------------

    def open_lane(self, lane: _Lane, resumed: bool) -> None:
        self.row("lane_opened", animal=lane.animal, task=TASK, plan=None, version=1, approved_by=STAFF,
                 acknowledged=[], goes_on=None, torn=None, rewards={}, passed={}, resumed=resumed, state="running")
        lane.runs += 1
        self.wired["run"] += 1
        lane.wire_run = self.wired["run"]
        self.row("numbered", animal=lane.animal, level="run", own=lane.runs, wire=lane.wire_run)
        self.emit(ALLOCATION_RUN_START, *encode_payload(Escape.RUN_START, [lane.wire_run, TASK_CODE]))
        wall = self.wall()
        lane.run_rows.append({"event": "start", "run": lane.runs - 1, "at": wall,
                              "at_local": _local(wall), "task": TASK, "run_in_session": lane.runs})
        lane.block_open, lane.in_run, lane.blocks_in_run, lane.live = False, 0, 0, True

    def end_word(self, lane: _Lane, level: str) -> None:
        """An end word on the card, and its `ended` row kept for the next
        boundary (wl-xcon's `Kiosk._wire_ended`): the lane's animal, the run or
        block it ends, the word and its place in `kiosk/words.jsonl`."""
        word = Marker.BLOCK_END.value if level == "block" else Marker.RUN_END.value
        self.emit(word)
        own, wire = (lane.blocks, lane.wire_block) if level == "block" else (lane.runs, lane.wire_run)
        self.rows_owed.append(("ended", self.wall(), {
            "animal": lane.animal, "level": level, "own": own, "wire": wire, "word": word,
            "process": self.process, "n": self.n[self.process] - 1}))

    def boundary(self) -> None:
        """The rows kept for a boundary, written: `numbered` first, then the
        rest, as wl-xcon's `_flush_numbered` writes them; and the word log
        flushed."""
        for at, fields in self.owed:
            self.log.append(_line({"kind": "numbered", "at": at, "at_local": _local(at), **fields}))
        self.owed.clear()
        for kind, at, fields in self.rows_owed:
            self.log.append(_line({"kind": kind, "at": at, "at_local": _local(at), **fields}))
        self.rows_owed.clear()
        self.flushed = len(self.word_rows)

    def end_lane(self, lane: _Lane, why: str) -> None:
        if lane.block_open:
            self.end_word(lane, "block")
        self.end_word(lane, "run")
        self.emit(ALLOCATION_RUN_END)
        wall = self.wall()
        lane.run_rows.append({"event": "end", "run": lane.runs - 1, "at": wall,
                              "at_local": _local(wall), "stopped_because": why, "stop_kind": "operator"})
        lane.block_open = False

    def trial(self, animal: str, number: int, lab_day: str, outcome: str, asserted: bool) -> None:
        lane = self.lanes[animal]
        day = datetime.date.fromisoformat(lab_day)
        if day < self.day:
            raise ValueError(f"trial {number} is on lab day {lab_day}, before the trial before it")
        if day > self.day:
            midnight = datetime.datetime.combine(day, datetime.time(), tzinfo=LAB_ZONE).timestamp()
            self.t = max(self.t, self.t + midnight - self.wall() + AFTER_MIDNIGHT_S)
            entered = [(self.day + datetime.timedelta(days=k)).isoformat()
                       for k in range(1, (day - self.day).days + 1)]
            self.row("lab_day", day=lab_day, was=self.day.isoformat(), entered=entered)
            for other in self.lanes.values():
                other.lab_days += entered
            self.day = day
        if not lane.live:
            self.t += LANE_OPEN_S
            self.open_lane(lane, resumed=lane.runs > 0)
        self.t += TURN_GAP_S
        if not lane.block_open:
            lane.blocks += 1
            lane.blocks_in_run += 1
            self.wired["block"] += 1
            lane.block_open, lane.in_block, lane.wire_block = True, 0, self.wired["block"]
            self.owed.append((self.wall(), {"animal": animal, "level": "block", "own": lane.blocks,
                                            "wire": self.wired["block"]}))
            self.emit(*encode_payload(Escape.BLOCK_START, [self.wired["block"], TASK_CODE]))
        start = self.wall()
        if _day(start) != day:
            raise ValueError(f"trial {number} starts on {_day(start)} in Brussels, not on its lab day {lab_day}")
        if lane.last_trial is not None and (lane.others or lane.restarts or lane.lab_days):
            began, began_from = ((lane.killed_at, "restart") if lane.restarts else (lane.last_end, "trial"))
            lane.trials.append({
                "kind": "gap", "subject": animal, "began": began, "began_local": _local(began),
                "began_from": began_from, "ended": start, "ended_local": _local(start), "seconds": start - began,
                "after_trial": lane.last_trial, "before_trial": number, "others": dict(sorted(lane.others.items())),
                "idle_s": 0.0, "faults": [], "pauses": [], "restarts": lane.restarts, "lab_days": list(lane.lab_days)})
        lane.in_run += 1
        lane.in_block += 1
        lane.in_task += 1
        position = {"trial_number": number, "trial_in_task": lane.in_task, "trial_in_run": lane.in_run,
                    "trial_in_block": lane.in_block, "block_in_session": lane.blocks, "block_in_task": lane.blocks,
                    "block_in_run": lane.blocks_in_run, "run_in_session": lane.runs, "run_in_task": lane.runs,
                    "task_in_session": 1}
        lane.starts.append({"run": lane.runs - 1, "task": TASK, **position, "at": start,
                            "at_local": _local(start), "lab_day": lab_day})
        self.emit(Marker.TRIAL_START.value, *encode_payload(Escape.TRIAL_NUMBER, [number >> 16, number & 0xFFFF]))
        if (number, "in") in self.spec.garbled:
            self.emit(*_garbled())
        self.t += TRIAL_S
        self.emit(OUTCOME_CODES[outcome], Marker.TRIAL_END.value)
        if (number, "after") in self.spec.garbled:
            self.emit(*_garbled())
        end = self.wall()
        if outcome != "animal_changed":
            lane.counted += 1
        identity, asserted_by = ("staff_asserted", STAFF) if asserted else ("camera", None)
        line = {
            "index": lane.in_run - 1, "run": lane.runs - 1, **position, "subject": animal, "outcome": outcome,
            "params": {}, "block": "block-1", "condition": "touch",
            "trial_in_animal": None if outcome == "animal_changed" else lane.counted,
            "identity_source": identity, "asserted_by": asserted_by, "lab_day": lab_day}
        if (animal, number) in self.spec.carried:
            self.row("lane_row", animal=animal, file="trials.jsonl", row=line)
        else:
            lane.trials.append(line)
        # Killed here (`kill_in_trial`): its line is written, and nothing
        # after it is, neither the boundary's rows nor a reward.
        if not (self.spec.kill_in_trial and self.spec.restart_after_trial == number):
            self.boundary()
            if outcome == "correct":
                self.give(lane, number, lab_day, identity, asserted_by, end)
        lane.others.clear()
        lane.restarts, lane.lab_days, lane.last_trial, lane.last_end = 0, [], number, end
        if outcome != "animal_changed":
            for other in self.lanes.values():
                if other is not lane:
                    other.others[animal] += 1

    def give(self, lane: _Lane, number: int, lab_day: str, identity: str, asserted_by, wall: float) -> None:
        """A reward for a correct trial: its intent, its `charged` row and its
        `attributed` row; the session's first reward is drunk by the drinker,
        when there is one."""
        self.dose += 1
        drinker = self.spec.drinker if (self.dose == 1 and self.spec.drinker) else lane.animal
        common = {"dose": self.dose, "earned_by": lane.animal, "ml": DOSE_ML, "doses": DOSE_PUMP,
                  "lab_day": lab_day, "at": wall, "at_local": _local(wall)}
        self.intents.append(_line({"kind": "dose", **common, "source": identity, "asserted_by": asserted_by,
                                   "drinker": drinker, "trial_number": number}))
        lane.doses.append({"kind": "charged", "subject": lane.animal, **common, "source": identity,
                           "asserted_by": asserted_by, "drinker": drinker})
        attributed = {"kind": "attributed", **common, "received_by": drinker, "basis": "seen_drinking",
                      "identity_source": "camera", "asserted_by": None, "by": None}
        lane.doses.append({**attributed, "subject": lane.animal})
        if drinker != lane.animal:
            self.drinker_doses.append({**attributed, "subject": drinker})

    def restart(self, issued: int) -> None:
        """A kill and a new process: no ends, one run and one block number
        skipped, `SESSION_RESUMED` strobed as the new process opens, and each
        lane still running rebuilt as its animal next arrives. `issued` is the
        last trial number taken (wl-xcon's `_issued`)."""
        killed = self.wall()
        self.pairs_until(self.t)
        # A kill inside a trial: the rows it kept and its words since the last
        # boundary die with it. A block that trial opened keeps its number,
        # which is the one skipped, and the restart writes its row.
        opened = [fields for _, fields in self.owed if fields["level"] == "block"]
        if self.spec.kill_in_trial:
            del self.word_rows[self.flushed:]
            self.owed.clear()
            self.rows_owed.clear()
        self.t += RESTART_DOWN_S
        self.process += 1
        skipped = {}
        for level in self.wired:
            if not (level == "block" and opened and self.spec.kill_in_trial):
                self.wired[level] += 1
            skipped[level] = self.wired[level]
        if opened and self.spec.kill_in_trial:
            self.row("numbered", by=TASKD, **opened[0], trial=issued)
        self.row("restarted", by=TASKD, held=None, torn=0, issued=issued, doses=self.dose,
                 skipped=skipped, lanes={a: "stopped" if lane.stopped else "running"
                                         for a, lane in sorted(self.lanes.items()) if lane.runs})
        self.open_process()
        self.emit(SESSION_RESUMED)
        for lane in self.lanes.values():
            lane.restarts += 1
            lane.killed_at = killed
            lane.live = lane.block_open = False

    def run(self) -> None:
        spec = self.spec
        self.row("opened", by=STAFF, cage="cage-1", group="group-1",
                 enrolled=sorted([*spec.animals, *([spec.drinker] if spec.drinker else [])]),
                 # wl-xcon opens a kiosk with an empty roster unless the console names animals: any
                 # enrolled face may work (its `identity.Group.may_work`, b4aae09e).
                 roster=[],
                 session_kind="training")
        self.open_process()
        self.lanes = {animal: _Lane(animal) for animal in spec.animals}
        restarted = False
        for animal, number, lab_day, outcome in spec.trials:
            # The first trial after the restart is the one staff asserted
            # (or the session's first, without one).
            asserted = (restarted or spec.restart_after_trial is None) and not self.asserted
            self.asserted = self.asserted or asserted
            self.trial(animal, number, lab_day, outcome, asserted)
            if spec.staff_stop == (animal, number):
                self.t += TURN_GAP_S
                lane = self.lanes[animal]
                self.end_lane(lane, "stopped by staff at the kiosk")
                lane.stopped = True
                self.row("lane_stopped", animal=animal, by=STAFF, why="stopped by staff at the kiosk")
            if spec.restart_after_trial == number:
                self.restart(number)
                restarted = True
        self.t += TURN_GAP_S
        for animal in spec.animals:
            lane = self.lanes[animal]
            if lane.live and not lane.stopped:
                self.end_lane(lane, "the kiosk session ended")
        self.boundary()
        self.pairs_until(self.t)
        self.clock("close", self.t)
        behind: dict[str, dict[str, int]] = {}
        for animal, name, rows in spec.behind:
            behind.setdefault(animal, {})[name] = rows
        self.row("closed", by=STAFF, **({"behind": behind} if behind else {}))


def _garbled() -> list[int]:
    """A `CONDITION` payload whose checksum is wrong: one `DecodeError`."""
    words = encode_payload(Escape.CONDITION, [0, 1])
    return [*words[:-1], words[-1] ^ 1]


def _validate(spec: KioskSpec) -> None:
    if spec.started_at.tzinfo is None or spec.started_at.utcoffset() is None:
        raise ValueError("started_at must be timezone-aware")
    if spec.drinker is not None and spec.drinker in spec.animals:
        raise ValueError(f"the drinker {spec.drinker!r} has a lane")
    numbers = [number for _, number, _, _ in spec.trials]
    if any(b <= a for a, b in zip(numbers, numbers[1:])) or (numbers and numbers[0] < 1):
        raise ValueError(f"wire trial numbers must rise from 1 or more: {numbers}")
    for animal, number, _, outcome in spec.trials:
        if animal not in spec.animals:
            raise ValueError(f"trial {number} names {animal!r}, which has no lane")
        if outcome not in OUTCOME_CODES:
            raise ValueError(f"trial {number}'s outcome {outcome!r} is none of {sorted(OUTCOME_CODES)}")
    for number, where in spec.garbled:
        if number not in numbers or where not in ("in", "after"):
            raise ValueError(f"garbled {(number, where)} is not (a trial's number, 'in' or 'after')")
    for carried in spec.carried:
        if carried not in {(a, n) for a, n, _, _ in spec.trials}:
            raise ValueError(f"carried {carried} is not a trial of that animal")
    if spec.restart_after_trial is not None and spec.restart_after_trial not in numbers:
        raise ValueError(f"restart_after_trial {spec.restart_after_trial} is no trial's number")
    if spec.kill_in_trial and spec.restart_after_trial is None:
        raise ValueError("kill_in_trial needs restart_after_trial, the trial the kill falls in")
    if spec.kill_in_trial and spec.staff_stop is not None and spec.staff_stop[1] == spec.restart_after_trial:
        raise ValueError("a staff stop after the trial a kill falls in never happens")
    if spec.staff_stop is not None:
        animal, after = spec.staff_stop
        if (animal, after) not in {(a, n) for a, n, _, _ in spec.trials}:
            raise ValueError(f"staff_stop {spec.staff_stop} is not a trial of that animal")
        if any(a == animal and n > after for a, n, _, _ in spec.trials):
            raise ValueError(f"{animal} has trials after staff stopped its lane")


def _write_lines(path: Path, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(row if isinstance(row, str) else _line(row) for row in rows), encoding="utf-8")


def write_kiosk_session(root: Path, spec: KioskSpec) -> Path:
    """The kiosk session `spec` describes, at `<root>/<session_id>/`; returns
    that folder. Synthetic: never a real recording."""
    _validate(spec)
    kiosk = _Kiosk(spec)
    kiosk.run()
    folder = Path(root) / spec.session_id
    folder.mkdir(parents=True, exist_ok=True)
    finished_at = spec.started_at + datetime.timedelta(seconds=kiosk.t + TAIL_S)

    # The sync box, timed by its own synthetic timeline: its barcodes, and the
    # kiosk's words in place of a recipe's.
    duration = kiosk.t + TAIL_S
    recipe = SessionRecipe(
        session_id=spec.session_id, subject=animal_id(spec.animals[0]), rig="kiosk-1", systems=("syncbox",),
        blocks=(BlockSpec(task_type=SyntheticTask.RF_MAP, n_trials=1, trial_duration_s=duration),),
        montages=(MontageSpec(start_s=0.0, end_s=duration),), n_ap_channels=1, ap_sample_rate_hz=30_000.0,
        seed=SEED)
    missed = {index for start, stop in spec.box_missed for index in range(len(kiosk.words))[slice(start, stop)]}
    recorded = tuple(word for index, word in enumerate(kiosk.words) if index not in missed)
    truth = dataclasses.replace(build_timeline(recipe), code_words=recorded)
    syncbox = folder / "syncbox"
    syncbox.mkdir(exist_ok=True)
    write_syncbox_segments(syncbox, recipe, truth)
    write_done_marker(syncbox, "syncbox", finished_at)

    shared = folder / KIOSK_DIRNAME
    _write_lines(shared / "session.jsonl", kiosk.log)
    _write_lines(shared / "words.jsonl", kiosk.word_rows)
    _write_lines(shared / "clock.jsonl", kiosk.clock_rows)
    _write_lines(shared / "dose_intents.jsonl", kiosk.intents)
    (shared / "faces").mkdir(exist_ok=True)
    (shared / "faces" / "x.png").write_bytes(b"\x89PNG\r\n\x1a\nsynthetic face")
    write_done_marker(shared, KIOSK_DIRNAME, finished_at)

    for animal in spec.animals:
        lane = kiosk.lanes[animal]
        xcon = folder / animal / XCON_DIRNAME
        _write_lines(xcon / "trials.jsonl", lane.trials)
        _write_lines(xcon / "trial_starts.jsonl", lane.starts)
        _write_lines(xcon / "runs.jsonl", lane.run_rows)
        _write_lines(xcon / "doses.jsonl", lane.doses)
        (xcon / "config.json").write_text(json.dumps(
            {"session_id": spec.session_id, "subject": animal, "session_kind": "training"}, sort_keys=True),
            encoding="utf-8")
        write_done_marker(xcon, XCON_DIRNAME, finished_at)
        manifest = SessionManifest(
            schema_version=SCHEMA_VERSION, session_id=spec.session_id, subject=animal_id(animal), rig="kiosk-1",
            started_at=spec.started_at, started_at_source=StartedAtSource.BEHAVIORAL_CONTROL,
            expected_systems=["syncbox"], expects_rig_record=True, notes="synthetic kiosk session",
            animal_folder=animal, synthetic=True)
        (folder / animal / MANIFEST_FILENAME).write_text(manifest.to_yaml(), encoding="utf-8")

    if spec.drinker is not None:
        # No lane and no manifest: its received doses alone, filed as wl-xcon
        # files them. Its `DONE` is this fixture's assumption (see the task's
        # report): without one no marker lists the file.
        xcon = folder / spec.drinker / XCON_DIRNAME
        _write_lines(xcon / "doses.jsonl", kiosk.drinker_doses)
        write_done_marker(xcon, XCON_DIRNAME, finished_at)
    return folder
