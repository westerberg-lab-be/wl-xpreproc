"""The rig's own record of every trial: wl-xcon's `xcon/trials.jsonl`
(design spec `2026-09-29-nwb-publishing-design.md` section 2.1).

**Codes own identity and timing; the rig's record owns content.** wl-xcon's own
allocation rule, verbatim: "Event codes carry identity and timing. The session
record carries content." (wl-xcon's S2 event-vocabulary design.) Each line of
the record is one trial -- `wl_xcon/record.py::Recorder.trial` -- with its
`index`, `subject`, `outcome`, the scheduler's `block` and `condition` names,
and `params`, "the whole resolved parameter set, per trial": the stimulus
settings it actually ran with.

**Read, never repaired.** A line that is not a JSON object with those fields is
reported as a problem, by line number, and left out; nothing is guessed. Two
animals routinely share one day's session directory, so the record carries the
subject on every line and only this subject's lines are kept: a line naming the
animal's folder spelling (`Ziggy`) is this animal's (`contracts/animals.py`).

**Each line is keyed by its `trial_number`** (design spec
`2026-10-01-runs-and-trials-design.md` section 3.1). Since wl-xcon's slice
b3a-1 a session holds several runs, each line names its run, and each run
counts its `index` from 0; since its XC-155 each line also carries
`trial_number`, counted from 1 across the session and equal to the stream's
`TRIAL_NUMBER`. That number is the key. A record from before XC-155, whose
lines name no run, is keyed by `index`, which then counted across the
session. A line that names a run but carries no `trial_number` has no key
across the session, so it is reported and left out.

**And what the line says beyond its six** (design spec
`2026-11-07-rig-record-fields-design.md` sections 2 and 3): since wl-xcon's
engine build C2a, what the trial did to its condition's count (`counting`,
never its answer, which `outcome` is), whether its stimulus appeared, which
trial it shows again and whether straight after it, the condition before it,
whether it is a drum's repeat and drumming was on, and the training aids on;
since C2b, the trial structure it played and the values its condition set that
a live edit overrode; since C3, where each drawn setting's range came from, the
settings a person held, those whose live change kept it out of moving up, and
a designed block's planned place; since XC-399, where each stimulus it showed
was and when (`stimuli`); since the pop-out search, each color set it drew
at a luminance its run had not yet realized (`color_realized`); since the
console settings build, the training switch the trial was drawn under
(`shaping`) and each look's size, an object's window and its drawn chromaticity
(`size_deg`, `window_deg`, `light_xy`, on a stimulus entry and on its objects,
by eye in a per-eye one); the fluid it commanded; and since the reward
structure (design spec `2026-12-24-rewards-and-tokens-design.md`; wl-xcon's
`record.py`, read at its `6606760a`), each reward it paid (`rewards`), whose
amounts its sizes are, how long its start waited for the pour before it, the
run clock, and its token balance and each change of it (`tokens`). Each is optional
(`events/rigfields.py`): a line without it reads as before, and one it cannot
read is read as none, said once per field, never left out for it. `carries`
names the ones the line has, so a column is published only where some line
carries its field.
"""

from __future__ import annotations

import dataclasses
import datetime
import json
from pathlib import Path

from wl_xsavefile.contracts.animals import same_animal
from wl_xsavefile.contracts.kiosk import read_kiosk_day
from wl_xsavefile.contracts.paths import XCON_DIRNAME
from wl_xsavefile.events.kiosk import day_lines
from wl_xsavefile.events.rigfields import (
    BOOLEAN,
    DRAWN,
    MAPPING,
    NUMBER,
    OBJECTS,
    TEXT,
    TEXTS,
    WHOLE,
    WHOLES,
    XY,
    XYZ,
    Fields,
    Kind,
)

RECORD_NAME = "trials.jsonl"
_FIELDS = ("index", "subject", "outcome", "block", "condition", "params")
# A kiosk lane's line beside a rig's (wl-xcon's amendments, "What a kiosk's
# record adds, beside a rig's"): the fields read on a kiosk day, and the kind
# of the one row of the file that is no trial.
KIOSK_FIELDS = ("trial_in_animal", "identity_source", "lab_day")
GAP_KIND = "gap"


@dataclasses.dataclass(frozen=True, slots=True)
class Planned:
    """A designed block's planned place for its trial (wl-xcon's engine build
    C3): in a sequence-balanced block its cycle and position, from 0, and
    whether it is in the cycle's lead-in; in a priming block its run of one
    value, from 0, whether it is that run's first, and the value planned."""

    cycle: int | None = None
    position: int | None = None
    lead_in: bool | None = None
    run: int | None = None
    switch: bool | None = None
    value: object = None


def _planned(value):
    if value is None:
        return None, True
    if not isinstance(value, dict):
        return None, False
    wholes, flags = ("cycle", "position", "run"), ("lead_in", "switch")
    if (any(not WHOLE.read(value.get(name))[1] for name in wholes)
            or any(not BOOLEAN.read(value.get(name))[1] for name in flags)):
        return None, False
    return Planned(**{name: value.get(name) for name in (*wholes, *flags)}, value=value.get("value")), True


PLANNED = Kind(_planned, "a planned place")


@dataclasses.dataclass(frozen=True, slots=True)
class Place:
    """Where something was drawn, as the rig's record says (wl-xcon's XC-399):
    its cyclopean per-axis position and its true eccentricity and polar angle,
    in degrees, each None where the record says none."""

    x: float | None = None
    y: float | None = None
    eccentricity: float | None = None
    polar: float | None = None


CONSOLE_KEYS = ("size_deg", "window_deg", "light_xy")


@dataclasses.dataclass(frozen=True, slots=True)
class AsDrawn:
    """What a look was drawn at, as the rig's console build records it: its
    size and an object's window, in degrees, and its drawn chromaticity (CIE
    xy), each None where the record says none or does not say; and, for an
    array's object only, whether it was drawn (False for a place left empty,
    the pop-out revision's XC-543). An entry's own `drawn` is the
    `Stimulus`'s, so an entry's `AsDrawn.drawn` is always None."""

    size_deg: float | None = None
    window_deg: float | None = None
    light_xy: tuple[float, float] | None = None
    drawn: bool | None = None
    # The CIE 1931 XYZ, in cd/m2, of the light the rig drew it with (its Y the
    # CIE luminance, not the macaque luminance a color set holds), null exactly
    # where `light_xy` is (wl-xcon's XC-562).
    light_xyz_cd_m2: tuple[float, float, float] | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class Stimulus:
    """One entry of a trial line's `stimuli` (XC-399): a `Show` that put a
    stimulus up, or an `Update` that changed it while it was up, on the screen
    for at least one frame of the trial. `frame` and `off` are the trial's
    frames, from 1; `off` None while it stayed on to the trial's end. An
    array's `objects` and `target`, how its target is found (`found_by`:
    look, cue or none) and, for one found by none, whose `target` is None,
    the place an odd one would hold (`odd_place`, XC-543); a per-eye
    stimulus's `left` and `right` as
    written, their positions, by eye, in `eye_at`, and their objects, by eye,
    in `eye_objects`."""

    name: str | None
    kind: str | None
    frame: int | None
    off: int | None
    changed: tuple[str, ...]
    drawn: bool | None
    unresolved: str | None
    at: Place
    target: int | None = None
    objects: tuple[Place, ...] | None = None
    left: dict | None = None
    right: dict | None = None
    eye_objects: tuple[tuple[str, tuple[Place, ...]], ...] = ()
    # Each eye's own position, by eye, read as a cyclopean one is (the rig
    # record fields' final review, M4).
    eye_at: tuple[tuple[str, Place], ...] = ()
    # Console settings build: as drawn, on the entry and parallel to its
    # objects (`objects_as_drawn`, and `eye_objects_as_drawn` by eye);
    # `carries` names the CONSOLE_KEYS the entry or any of its objects has,
    # `light_xyz_cd_m2` (XC-562), and the pop-out revision's tokens below.
    as_drawn: AsDrawn = AsDrawn()
    objects_as_drawn: tuple[AsDrawn, ...] = ()
    eye_objects_as_drawn: tuple[tuple[str, tuple[AsDrawn, ...]], ...] = ()
    # The pop-out revision (XC-543): `carries` also names `found_by` and
    # `odd_place` where the entry has them, and `object_drawn` where any of its
    # objects, either eye's included, has `drawn`.
    found_by: str | None = None
    odd_place: int | None = None
    carries: frozenset[str] = frozenset()


def _place(entry: dict, fields: Fields, field: str) -> Place:
    """A position's four numbers. Its polar angle is wl-xcon's `direction`
    until its rename to `polar` (the requester's decision of 2026-10-30, and
    wl-xcon's PI's of 2026-11-04), so either is read."""
    angle = "polar" if "polar" in entry else "direction"
    return Place(**{name: fields.read(entry, key, NUMBER, field=f"{field}.{key}")
                    for name, key in (("x", "x"), ("y", "y"), ("eccentricity", "eccentricity"), ("polar", angle))})


def _as_drawn(entry: dict, fields: Fields, field: str, *, object_drawn: bool = False) -> AsDrawn:
    """An entry's or object's `AsDrawn`; `drawn` is read for an object only."""
    return AsDrawn(size_deg=fields.read(entry, "size_deg", NUMBER, field=f"{field}.size_deg"),
                   window_deg=fields.read(entry, "window_deg", NUMBER, field=f"{field}.window_deg"),
                   light_xy=fields.read(entry, "light_xy", XY, field=f"{field}.light_xy"),
                   light_xyz_cd_m2=fields.read(entry, "light_xyz_cd_m2", XYZ, field=f"{field}.light_xyz_cd_m2"),
                   drawn=fields.read(entry, "drawn", BOOLEAN, field=f"{field}.drawn") if object_drawn else None)


def _places(entry: dict, fields: Fields, field: str) -> tuple[tuple[Place, ...], tuple[AsDrawn, ...], set[str]] | None:
    """An entry's objects: where each was, what each was drawn at, and the
    console keys any carries; None when it names no objects."""
    objects = fields.read(entry, "objects", OBJECTS, field=f"{field}.objects")
    if objects is None:
        return None
    carried = {key for item in objects for key in (*CONSOLE_KEYS, "light_xyz_cd_m2") if key in item}
    if any("drawn" in item for item in objects):
        carried.add("object_drawn")
    return (tuple(_place(item, fields, f"{field}.objects[]") for item in objects),
            tuple(_as_drawn(item, fields, f"{field}.objects[]", object_drawn=True) for item in objects), carried)


def _stimuli(row: dict, fields: Fields) -> tuple[Stimulus, ...] | None:
    entries = fields.read(row, "stimuli", OBJECTS)
    if entries is None:
        return None
    out = []
    for entry in entries:
        eyes = {eye: fields.read(entry, eye, MAPPING, field=f"stimuli[].{eye}") for eye in ("left", "right")}
        eye_objects, eye_at, eye_drawn = [], [], []
        carried = {key for key in (*CONSOLE_KEYS, "light_xyz_cd_m2", "found_by", "odd_place") if key in entry}
        for eye, value in eyes.items():
            if value is not None:
                eye_at.append((eye, _place(value, fields, f"stimuli[].{eye}")))
            objects = None if value is None else _places(value, fields, f"stimuli[].{eye}")
            if objects is not None:
                eye_objects.append((eye, objects[0]))
                eye_drawn.append((eye, objects[1]))
                carried |= objects[2]
        placed = _places(entry, fields, "stimuli[]")
        if placed is not None:
            carried |= placed[2]
        out.append(Stimulus(
            name=fields.read(entry, "name", TEXT, field="stimuli[].name"),
            kind=fields.read(entry, "kind", TEXT, field="stimuli[].kind"),
            frame=fields.read(entry, "frame", WHOLE, field="stimuli[].frame"),
            off=fields.read(entry, "off", WHOLE, field="stimuli[].off"),
            changed=fields.read(entry, "changed", TEXTS, field="stimuli[].changed"),
            drawn=fields.read(entry, "drawn", BOOLEAN, field="stimuli[].drawn"),
            unresolved=fields.read(entry, "unresolved", TEXT, field="stimuli[].unresolved"),
            at=_place(entry, fields, "stimuli[]"), target=fields.read(entry, "target", WHOLE, field="stimuli[].target"),
            objects=None if placed is None else placed[0], left=eyes["left"], right=eyes["right"],
            eye_objects=tuple(eye_objects), eye_at=tuple(eye_at),
            as_drawn=_as_drawn(entry, fields, "stimuli[]"),
            objects_as_drawn=() if placed is None else placed[1], eye_objects_as_drawn=tuple(eye_drawn),
            found_by=fields.read(entry, "found_by", TEXT, field="stimuli[].found_by"),
            odd_place=fields.read(entry, "odd_place", WHOLE, field="stimuli[].odd_place"),
            carries=frozenset(carried)))
    return tuple(out)


@dataclasses.dataclass(frozen=True, slots=True)
class Reward:
    """One reward a trial paid, as wl-xcon's `sizes.Entry.as_record` writes it:
    the size's name, whose amounts it is (`kind`, `animal` or `task`), what
    chose it, the mL paid (`ml`), asked before any cap (`uncapped_ml`) and after
    the cap before rounding to whole doses (`exact_ml`), whether capped, its
    doses (None with no dose calibration) and their groups, and when it was
    earned on the rig's anchored wall clock (`at`, POSIX seconds). Each is None
    where the line does not say."""

    size: str | None = None
    kind: str | None = None
    why: str | None = None
    ml: float | None = None
    uncapped_ml: float | None = None
    exact_ml: float | None = None
    capped: bool | None = None
    doses: int | None = None
    form: str | None = None
    groups: tuple[int, ...] | None = None
    gap_s: float | None = None
    delay_s: float | None = None
    at: float | None = None


_REWARD = {"size": TEXT, "kind": TEXT, "why": TEXT, "ml": NUMBER, "uncapped_ml": NUMBER, "exact_ml": NUMBER,
           "capped": BOOLEAN, "doses": WHOLE, "form": TEXT, "groups": WHOLES, "gap_s": NUMBER, "delay_s": NUMBER,
           "at": NUMBER}


@dataclasses.dataclass(frozen=True, slots=True)
class TokenChange:
    """One change of the token balance in a trial, as wl-xcon's
    `tokens.Row.as_record` writes it: `kind` gain, loss, exchange or refused;
    `count` signed, for `refused` the part not taken; `frame` the trial's, None
    for an exchange, at the boundary; `spent` and `kept` an exchange's only."""

    kind: str | None = None
    count: int | None = None
    reason: str | None = None
    frame: int | None = None
    spent: int | None = None
    kept: int | None = None


_CHANGE = {"kind": TEXT, "count": WHOLE, "reason": TEXT, "frame": WHOLE, "spent": WHOLE, "kept": WHOLE}


@dataclasses.dataclass(frozen=True, slots=True)
class Tokens:
    """A trial's token balance as it started and as its line was written,
    which may be below zero (a task allowing debt), and each change between, ()
    for none and None where they could not be read."""

    start: int | None = None
    end: int | None = None
    changes: tuple[TokenChange, ...] | None = ()


# wl-xcon writes no actor into a reward or a token change, so neither is
# searched for names: a name typed as a size's own would change the size.
def _rewards(row: dict, fields: Fields) -> tuple[Reward, ...] | None:
    entries = fields.read(row, "rewards", OBJECTS)
    if entries is None:
        return None
    return tuple(Reward(**{name: fields.read(entry, name, kind, field=f"rewards[].{name}")
                           for name, kind in _REWARD.items()}) for entry in entries)


def _tokens(row: dict, fields: Fields) -> Tokens | None:
    held = fields.read(row, "tokens", MAPPING)
    if held is None:
        return None
    changes = fields.read(held, "changes", OBJECTS, field="tokens.changes")
    return Tokens(
        start=fields.read(held, "start", WHOLE, field="tokens.start"),
        end=fields.read(held, "end", WHOLE, field="tokens.end"),
        changes=None if changes is None else tuple(
            TokenChange(**{name: fields.read(change, name, kind, field=f"tokens.changes[].{name}")
                           for name, kind in _CHANGE.items()}) for change in changes))


# What a line may carry beyond its six, and how each is read.
OPTIONAL: dict[str, Kind] = {
    "counting": TEXT, "shown": BOOLEAN, "repeat_of": WHOLE, "at_once": BOOLEAN, "previous": TEXT,
    "drummed": BOOLEAN, "drumming": TEXT, "aids": TEXTS,  # engine build C2a
    "structure": TEXT, "overridden": TEXTS,  # C2b
    "drawn": DRAWN, "live": TEXTS, "eased": TEXTS, "planned": PLANNED,  # C3
    "fluid_ml": NUMBER,  # XC-026
    # Each color set the trial drew at a luminance its run had not yet
    # realized, by set name; null on every other line (the pop-out search's
    # XC-491, accepted 2026-11-14 and named `color_realized` at our ask).
    "color_realized": MAPPING,
    # The training switch as the trial was drawn: on, frozen or full
    # (wl-xcon's console settings build).
    "shaping": TEXT,
    # The kind of trial it was (normal, or a special kind's name; null for a
    # task declaring none) and whether its outcome counted on its block's
    # staircase (null where the block has none): the pop-out revision's
    # XC-543, accepted 2026-11-19, its `kind` renamed `trial_kind` at our ask.
    "trial_kind": TEXT, "stepped": BOOLEAN,
    # The eye map in force as the trial started (0 with no map, null in a
    # session with no gaze; `events/eyemaps.py`), and, on a trial run while
    # the task stood aside, what it was for: `eye_calibration`, a rerun of the
    # dots (wl-xcon's calibration block, its names settled 2026-12-13).
    "mapping_version": WHOLE, "interlude": TEXT,
    # The reward structure's: whose amounts the sizes are (animal or task);
    # true on every line from the first trial a person's change to a task's own
    # amount applied to, and on no other line at all; how long the trial's
    # start waited for the previous pour (null on a kiosk lane's line); and the
    # run clock at its end.
    "reward_sizes": TEXT, "task_amounts_changed": BOOLEAN, "pour_wait_s": NUMBER, "run_s": NUMBER,
    # The rig's online estimate of the reaction time, by its own count of
    # frames; no key on a line whose trial had none (wl-xcon's XC-953).
    "rig_rt_s": NUMBER,
}
# The three that are no single value, each read by its own function.
_NESTED = ("stimuli", "rewards", "tokens")


@dataclasses.dataclass(frozen=True, slots=True)
class RigTrial:
    number: int  # the stream's TRIAL_NUMBER: `trial_number`, or `index` before XC-155
    index: int
    outcome: str
    block: str
    condition: str
    params: dict
    run: int | None = None  # wl-xcon's, from 0; None before its slice b3a-1
    counting: str | None = None
    shown: bool | None = None
    repeat_of: int | None = None  # the `index`, in this run, of the trial it shows again
    at_once: bool | None = None
    previous: str | None = None
    drummed: bool | None = None
    drumming: str | None = None
    aids: tuple[str, ...] = ()
    structure: str | None = None
    overridden: tuple[str, ...] = ()
    drawn: dict | None = None
    live: tuple[str, ...] = ()
    eased: tuple[str, ...] = ()
    planned: Planned | None = None
    fluid_ml: float | None = None
    color_realized: dict | None = None
    shaping: str | None = None
    trial_kind: str | None = None
    stepped: bool | None = None
    mapping_version: int | None = None
    interlude: str | None = None  # its `index` is -1, which no other line of its run is joined by
    reward_sizes: str | None = None
    task_amounts_changed: bool | None = None
    pour_wait_s: float | None = None
    run_s: float | None = None
    rig_rt_s: float | None = None
    stimuli: tuple[Stimulus, ...] | None = None
    # In the order paid, () for a trial that paid none; None where not recorded.
    rewards: tuple[Reward, ...] | None = None
    # None for a task declaring no tokens, or where not recorded.
    tokens: Tokens | None = None
    carries: frozenset[str] = frozenset()
    # A kiosk lane's line only (`KIOSK_FIELDS`; None on a rig's): the
    # animal's own count of its trials, from 1 (None for a trial ended
    # `animal_changed`, no trial of that animal's), who confirmed the animal
    # (`camera` or `staff_asserted`), and the Brussels date its trial started
    # on. The line's `asserted_by`, a staff member's name, is read nowhere:
    # `staff_asserted` is all this record keeps of it.
    trial_in_animal: int | None = None
    identity_source: str | None = None
    lab_day: datetime.date | None = None

    @property
    def staff_asserted(self) -> bool:
        """Whether a staff member, not the camera, confirmed the animal."""
        return self.identity_source == "staff_asserted"


@dataclasses.dataclass(frozen=True, slots=True)
class RigRecord:
    trials: tuple[RigTrial, ...]
    problems: tuple[str, ...]


def _lab_day(value: object) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _name(value: object) -> str:
    """A block's or condition's name; '' for the null of a trial of none, a
    rerun of the eye-calibration dots."""
    return "" if value is None else str(value)


def read_rig_trials(session_dir: Path, subject: str) -> RigRecord | None:
    """This subject's trials from `<session>/xcon/trials.jsonl`, or `None`
    when the session has no such record.

    **A kiosk day** (a session with `kiosk-day.json`, `contracts/kiosk.py`)
    reads the animal's file by wl-xcon's rule, its rows the file refused read
    back from the session log (`events.kiosk.day_lines`), and keeps only the
    lines of the copy's lab day. A `gap` row stands between two trials: it is
    a break, never a trial or a problem. Each line's `trial_in_animal`,
    `identity_source` and `lab_day` are read (`KIOSK_FIELDS`); a line with no
    readable `lab_day` is on no day, so it is reported and left out."""
    path = Path(session_dir) / XCON_DIRNAME / RECORD_NAME
    day = read_kiosk_day(session_dir)
    if day is None:
        if not path.is_file():
            return None
        lines = [(f"line {number}", line)
                 for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)]
    else:
        lines = day_lines(session_dir, RECORD_NAME)
        if not path.is_file() and not lines:
            return None
    trials, problems = [], []
    fields = Fields(("trial line", "trial lines"))
    for where, line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            problems.append(f"{where}: not JSON")
            continue
        if day is not None and isinstance(row, dict) and row.get("kind") == GAP_KIND:
            continue
        if not isinstance(row, dict) or any(field not in row for field in _FIELDS):
            problems.append(f"{where}: missing one of {', '.join(_FIELDS)}")
            continue
        if not isinstance(row["index"], int) or isinstance(row["index"], bool) or not isinstance(row["params"], dict):
            problems.append(f"{where}: index is not an integer or params is not an object")
            continue
        if not (isinstance(row["subject"], str) and same_animal(row["subject"], subject)):
            continue
        if "trial_number" in row:
            number = row["trial_number"]
            if not isinstance(number, int) or isinstance(number, bool):
                problems.append(f"{where}: trial_number is not an integer")
                continue
        elif "run" in row:
            problems.append(f"{where}: it names a run but carries no trial_number, so it has no "
                            "number across the session and joins nothing")
            continue
        else:
            number = row["index"]
        kiosk = {}
        if day is not None:
            lab_day = _lab_day(row.get("lab_day"))
            if lab_day is None:
                problems.append(f"{where}: trial {number} names no lab day, so it is on no day's record")
                continue
            if lab_day != day.lab_day:
                continue
            kiosk = {"trial_in_animal": fields.read(row, "trial_in_animal", WHOLE),
                     "identity_source": fields.read(row, "identity_source", TEXT), "lab_day": lab_day}
        carries = frozenset(name for name in (*OPTIONAL, *_NESTED, *(KIOSK_FIELDS if kiosk else ()))
                            if name in row)
        trials.append(RigTrial(number=number, index=row["index"], outcome=str(row["outcome"]),
                               block=_name(row["block"]), condition=_name(row["condition"]), params=row["params"],
                               run=fields.read(row, "run", WHOLE),
                               **{name: fields.read(row, name, kind) for name, kind in OPTIONAL.items()},
                               stimuli=_stimuli(row, fields), rewards=_rewards(row, fields),
                               tokens=_tokens(row, fields), carries=carries, **kiosk))
    return RigRecord(trials=tuple(trials), problems=(*problems, *fields.problems()))
