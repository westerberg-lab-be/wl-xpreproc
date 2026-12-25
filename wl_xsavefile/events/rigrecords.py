"""wl-xcon's training records as it writes them today: `xcon/parameter_changes.jsonl`,
one row per live change the rig applied, and `xcon/controls.jsonl`, one row per
console control (design spec `2026-10-18-training-records-and-backup-clock-design.md`
section 3.1; wl-xcon's `wl_xcon/record.py`, `parameter_change` and `control`).

**Kept as written.** Each row's line is kept whole, and its values as JSON text,
so a field wl-xcon adds (XC-288's change id, instant, trial, meaning and
direction) is kept before any reader here knows it. Who acted is kept as
`core.AcceptedWarning` keeps it.

**Read, never repaired, by `events/rigruns.py`'s rules.** A line that is not a
JSON object naming its setting (a change) or its kind (a control) is reported by
file and line and left out. A value that is not what its field holds (a count
that is not a whole number, an instant that is not a finite number) is read as
none.

**`event_code`, the number the row's act strobed** (spec amendment 2): an
integer, or null when it strobed nothing. A row written before wl-xcon carried
it has no key, which is read as unknown, never as null; so is a value that is
not a 16-bit code. `events/rigtiming.py` joins the rows to the recording by it.

**This session's only:** the caller reads these for a session whose
`config.json` is its own (`events/rigsession.py`'s `of_this_session`).

**The change log by kind** (design spec `2026-11-07-rig-record-fields-design.md`
section 7): since wl-xcon's engine build C3 a change row names its `kind`
(`set`, `hand_back`, `range`, `revert`, `clear`, `drum`, `training`, since
its pop-out search `suggested` and `declined`, and since its console settings
`form`, `shaping` and `withdrawn`; a row written before C3 has
none, and is a `set`), the act it belongs to (`change`, a
revert's rows sharing one), the first trial it applies to, which way it went,
the kind's own fields, and its instant (`at`). Its instant times a row that
strobed nothing through the rig's clock fit, as a control's does; the rest is
read from the stored line when the file is built (`change_fields`), so no
column is added. `acts` counts a person's acts on a setting, since 2026-11-28
a form too. A withdrawn row changes nothing: a person took back a change before
it applied. Its `staged_by`, who had sent it, is read by kind only (`staged_by_kind`); the name and account never leave the stored line.

**A kiosk day's are its own day's, and name no one** (the kiosk intake's
Task 8 fix round 1). The day copy carries the animal's whole record, so a
row is kept only where its wall-clock `at` falls in the lab day
(`events.kiosk.day_window`); one with no `at` is on no day, and is reported
and left out. Who acted is kept by kind only, in every column and in the
stored line itself, which is written again with each actor as its kind
(`_no_names`): a staff member's name is never stored for a kiosk (the
intake's global constraint). A rig's records are read as before.

**No person's name in published text** (design spec
`2026-12-24-rewards-and-tokens-design.md`, goal 1). wl-xcon writes who acted
into its sentences too (`paid out by {by}`, `stopped by {by}`), where
`_no_names`, which reads mappings, cannot see it. `session_people` collects the
name and account of every person in the session's records, and `without_people`
puts the actor's kind in place of each, wherever it stands as a whole word in
text a file or the listing publishes. The stored line stays as written on a
rig; a setting's value (`was`, `now`) is the setting's, and is kept."""

from __future__ import annotations

import collections
import dataclasses
import json
import math
import re
from collections.abc import Iterable
from pathlib import Path

from wl_xsavefile.contracts.paths import XCON_DIRNAME
from wl_xsavefile.events.rigfields import MAPPING, NUMBER, TEXT, WHOLE, Fields

CHANGES_NAME = "parameter_changes.jsonl"
CONTROLS_NAME = "controls.jsonl"
# What every control row carries (`record.py::control`, its `run` passed by
# `taskd.py::_control`); the rest of a row is the control's own detail.
_CONTROL_FIELDS = frozenset({"kind", "by", "at", "at_local", "trial_index", "event_code", "run"})
_COUNT_MAX = 2**32 - 1  # an `int unsigned` column
_CODE_MAX = 0xFFFF


@dataclasses.dataclass(frozen=True, slots=True)
class ParameterChange:
    """One row of `parameter_changes.jsonl`. `was` and `now` are JSON text,
    None when the row has no such key. `coded` is False when the row does not
    say which code it strobed."""

    line: int
    sequence: int | None
    name: str
    was: str | None
    now: str | None
    run_index: int | None
    event_code: int | None
    coded: bool
    by_kind: str | None
    by_name: str | None
    by_account: str | None
    by_issuer: str | None
    by_token_id: str | None
    row: str
    at: float | None = None  # its instant on the rig's anchored clock, since C3


@dataclasses.dataclass(frozen=True, slots=True)
class Control:
    """One row of `controls.jsonl`. `at` is the rig's anchored wall clock,
    POSIX seconds; `trial_index` is wl-xcon's trial within the run, from 0,
    not a trial number (`taskd.py` counts from 0 at each run's start);
    `detail` is the row's own fields as JSON text."""

    line: int
    kind: str
    at: float | None
    at_local: str | None
    trial_index: int | None
    run_index: int | None
    event_code: int | None
    coded: bool
    detail: str
    by_kind: str | None
    by_name: str | None
    by_account: str | None
    by_issuer: str | None
    by_token_id: str | None
    row: str


@dataclasses.dataclass(frozen=True, slots=True)
class RigRecords:
    changes: tuple[ParameterChange, ...]
    controls: tuple[Control, ...]
    problems: tuple[str, ...]


def _text(value: object) -> str | None:
    return None if value is None else str(value)


def _integer(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _count(value: object) -> int | None:
    number = _integer(value)
    return number if number is not None and 0 <= number <= _COUNT_MAX else None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _json(value: object) -> str:
    """The value's JSON text, keys sorted and ASCII: a lone UTF-16 surrogate
    (half an emoji, from a `\\ud83d` escape) stays escaped, since utf8mb4
    cannot store it (the final review's I1)."""
    return json.dumps(value, sort_keys=True)


def _code(row: dict) -> tuple[int | None, bool]:
    """The row's code and whether it says one: `(None, True)` for a row whose
    act strobed nothing, `(None, False)` for one that does not say."""
    if "event_code" not in row:
        return None, False
    value = row["event_code"]
    if value is None:
        return None, True
    code = _integer(value)
    return (code, True) if code is not None and 1 <= code <= _CODE_MAX else (None, False)


def _actor(row: dict) -> dict:
    by = row.get("by") if isinstance(row.get("by"), dict) else {}
    return {f"by_{field}": _text(by.get(field)) for field in ("kind", "name", "account", "issuer", "token_id")}


def _no_names(value):
    """`value` with every mapping that carries a `name` or an `account`, at any depth (in mappings and lists),
    replaced by `{"kind": its kind}`: an actor is published by kind only, whichever field holds it, known to this
    reader or not (the final review's I2)."""
    if isinstance(value, dict):
        if "name" in value or "account" in value:
            kind = value.get("kind")
            return {"kind": kind if isinstance(kind, str) else None}
        return {key: _no_names(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_no_names(item) for item in value]
    return value


# The kinds of an actor that is a person: wl-xcon's `Box` and `Member`
# (`wl_xcon/actor.py`), and `person`, which this package's own synthetic kiosk
# writes. `system` is a part of the rig, named as such.
PERSON_KINDS = ("box", "member", "person")
# How wl-xcon prints each kind of person (`actor.py`'s `Box` and `Member`).
_PRINTED = {"(box, unverified)": "box", "(wl.works)": "member"}
# The sentence `colordef.proposal` adds to a color set's `source` for a color
# added at a console. A name holding " on " is taken whole: only the date
# stands between the last one and the version's bracket.
_DEFINED_BY = re.compile(r"(defined on .*? by )(.*?)( on [^()]*\(wl-xcon )", re.DOTALL)
# The files whose rows name who acted.
_ACTOR_FILES = (CONTROLS_NAME, CHANGES_NAME, "warnings.jsonl", "runs.jsonl", "eye_maps.jsonl")


def people(rows: Iterable[object]) -> dict[str, str]:
    """Each `name` and `account` of a person (`PERSON_KINDS`) in `rows`, at
    any depth, to the actor's kind; `person` for one that two kinds share. A
    row whose own `by` is text, as wl-xcon wrote it before 2026-10-02, names a
    `person`, as printed and without its mark. A blank one names nobody."""
    found: dict[str, str] = {}

    def keep(name: str, kind: str) -> None:
        name = name.strip()
        if name:
            found[name] = kind if found.get(name, kind) == kind else "person"

    def walk(value: object) -> None:
        if isinstance(value, dict):
            kind = value.get("kind")
            if isinstance(kind, str) and kind in PERSON_KINDS:
                for name in (value.get("name"), value.get("account")):
                    if isinstance(name, str):
                        keep(name, kind)
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    for row in rows:
        walk(row)
        if isinstance(row, dict) and isinstance(row.get("by"), str):
            keep(row["by"], "person")
            for mark in _PRINTED:
                keep(row["by"].strip().removesuffix(mark), "person")
    return found


def without_people(value, people: dict[str, str]):
    """`value` with each of `people` (`people()`) that stands as a whole word
    in any of its strings replaced by that person's kind, the longest first
    and in one pass, so a kind put in is never read as a name. A mapping's
    keys, and anything that is not text, stay as they are."""
    names = sorted((name for name in people if name.strip()), key=len, reverse=True)
    if not names:
        return value
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(name) for name in names) + r")(?!\w)")

    def clean(item):
        if isinstance(item, str):
            return pattern.sub(lambda match: people[match.group()], item)
        if isinstance(item, dict):
            return {key: clean(held) for key, held in item.items()}
        if isinstance(item, list):
            return [clean(held) for held in item]
        return item

    return clean(value)


def color_source(source: str | None, people: dict[str, str]) -> tuple[str | None, bool]:
    """A color set's `source` with whoever added a color as their kind, and
    whether it was left out. The person who added it need not be in this
    session's records, so wl-xcon's own sentence is read (`_DEFINED_BY`),
    which since its XC-955 gives the kind and no name; a
    text that still has its mark of a person after that is in a form unknown
    here, and is None rather than published."""
    if source is None:
        return None, False

    def kind(match: re.Match) -> str:
        if match[2] in _PRINTED.values():
            return match[0]
        said = next((kind for mark, kind in _PRINTED.items() if match[2].endswith(mark)), "person")
        return f"{match[1]}{said}{match[3]}"

    cleaned = without_people(_DEFINED_BY.sub(kind, source), people)
    if any(mark in cleaned for mark in _PRINTED):
        return None, True
    return cleaned, False


def session_people(session_dir: Path) -> dict[str, str]:
    """`people` of every row the session's record names an actor in, whatever
    animal's day or run it is of, and of a kiosk's shared session log, which
    alone names the staff who stopped a lane. A line that is not JSON names
    nobody here; its own reader reports it."""
    from wl_xsavefile.events.kiosk import session_log_rows

    rows = session_log_rows(session_dir)
    for name in _ACTOR_FILES:
        path = Path(session_dir) / XCON_DIRNAME / name
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else []:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return people(rows)


def _rows(path: Path, problems: list[str], field: str, what: str) -> list[tuple[int, str, dict]]:
    """Each line of `path` that is a JSON object naming its `field`, with its
    number and its text; each other line is a problem, `what` saying what it
    is not."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    rows = []
    for number_of_line, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            problems.append(f"{path.name} line {number_of_line}: not JSON")
            continue
        if not isinstance(row, dict) or not isinstance(row.get(field), str) or not row[field]:
            problems.append(f"{path.name} line {number_of_line}: {what}")
            continue
        rows.append((number_of_line, line, row))
    return rows


# The keys that hold the task's own words, never an actor or a sentence
# (`taskd.py`, read at `6606760a`): a name typed as one of them changes none.
_TASK_WORDS = frozenset({"block", "scope", "size", "from", "to"})
# A row's own keys that say what it is, never who acted or a sentence.
_ROW_SAYS = frozenset({"kind", "name", "code", "event", "how", "by", "at", "at_local"}) | _TASK_WORDS


def _detail(row: dict, known: frozenset[str], people: dict[str, str]) -> str:
    """The JSON text of `row`'s fields but the `known`, naming no person."""
    return _json({key: _no_names(value) if key in _TASK_WORDS else without_people(_no_names(value), people)
                  for key, value in row.items() if key not in known})


def kiosk_day_rows(rows: list[tuple[int, str, dict]], window: tuple[float, float] | None, name: str,
                   problems: list[str], values: frozenset[str] = frozenset(),
                   people: dict[str, str] | None = None) -> list[tuple[int, str, dict]]:
    """`rows` as a kiosk day keeps them: those whose `at` falls in `window`,
    each with every actor in it as its kind only, its line written again so;
    all of `rows`, as read, where `window` is None (a rig's session). The
    keys in `values` hold a setting's value, never an actor, and are kept
    whole: a value that is a mapping with a `name` is the setting's. Each of
    `people` is taken out of the row's text too, but not of what says which row
    it is (`_ROW_SAYS`)."""
    if window is None:
        return rows
    kept = []
    for line, _text, row in rows:
        at = _number(row.get("at"))
        if at is None:
            problems.append(f"{name} line {line}: names no instant, so on a kiosk it is on no lab day and is left out")
            continue
        if window[0] <= at < window[1]:
            cleaned = {key: value if key in values else _no_names(value) if key in _ROW_SAYS
                       else without_people(_no_names(value), people or {}) for key, value in row.items()}
            kept.append((line, json.dumps(cleaned), cleaned))
    return kept


def read_rig_records(session_dir: Path) -> RigRecords:
    """The session's training records from `<session>/xcon/`; none where a
    file is absent. On a kiosk day, the day's own, naming no one
    (`kiosk_day_rows`)."""
    from wl_xsavefile.events.kiosk import day_window

    xcon = Path(session_dir) / XCON_DIRNAME
    window = day_window(session_dir)
    who = session_people(session_dir)
    problems: list[str] = []
    changes = []
    for line, text, row in kiosk_day_rows(_rows(xcon / CHANGES_NAME, problems, "name",
                                                "not a change naming its setting"), window, CHANGES_NAME, problems,
                                          frozenset({"was", "now"}), who):
        code, coded = _code(row)
        changes.append(ParameterChange(
            line=line, sequence=_count(row.get("sequence")), name=row["name"],
            was=_json(row["was"]) if "was" in row else None, now=_json(row["now"]) if "now" in row else None,
            run_index=_integer(row.get("run")), event_code=code, coded=coded, **_actor(row), row=text,
            at=_number(row.get("at"))))
    controls = []
    for line, text, row in kiosk_day_rows(_rows(xcon / CONTROLS_NAME, problems, "kind",
                                                "not a control naming its kind"), window, CONTROLS_NAME, problems,
                                          people=who):
        code, coded = _code(row)
        controls.append(Control(
            line=line, kind=row["kind"], at=_number(row.get("at")), at_local=_text(row.get("at_local")),
            trial_index=_count(row.get("trial_index")), run_index=_integer(row.get("run")), event_code=code,
            coded=coded, detail=_detail(row, _CONTROL_FIELDS, who),
            **_actor(row), row=text))
    return RigRecords(changes=tuple(changes), controls=tuple(controls), problems=tuple(problems))


# The kinds that change a setting, as a person's act; a clear and the two
# switches are not (the requester's decision of 2026-11-07).
SETTING_KINDS = ("set", "hand_back", "range", "revert", "form")
# Every kind wl-xcon's change log holds (`wl_xcon/record.py::KINDS`, read at
# engine-c3 `7ea7913`), and the pop-out search's two (agreed with wl-xcon on
# 2026-11-07, its `docs/pending-wl-preproc-amendments.md` at `35a3d18`; their
# shape its `record.py::KINDS` at `389a0e7`): the rig's suggestion of a move,
# named `block`, was and now the stages, by nobody, and a person's declining
# it, neither strobed nor a person's act on a setting; and the console
# settings' three (wl-xcon `293a66e1`): `form`, a person's draw or scaling, its
# `now` the form; `shaping`, the training switch (on, frozen or full); and
# `withdrawn`, a change a person took back before it applied. One outside them
# is published as written and counted nowhere.
KINDS = ("set", "hand_back", "range", "revert", "clear", "drum", "training", "suggested", "declined", "form",
         "shaping", "withdrawn")
# What every change row carries (`wl_xcon/record.py`'s change row, read at
# engine-c3 `7ea7913`); the rest of a row is its kind's own fields, a clear's
# and a switch's being its control row's.
_CHANGE_FIELDS = frozenset({"change", "kind", "name", "was", "now", "by", "at", "at_local", "trial_number", "run",
                            "meaning", "offered", "odds", "event_code", "sequence", "staged_by"})


@dataclasses.dataclass(frozen=True, slots=True)
class ChangeFields:
    """What a stored change line says beyond its setting and values (C3):
    `kind` (`set` for a row written before C3), the act's id, the first trial
    it applies to, which way it went and by how much, a hand-back's `to`, a
    range's draw (`from`) and `block`, a revert's `moment` (0 the run's
    start), whether its act strobed nothing, and `detail`, the row's own
    fields beyond those every change row carries as JSON text, a clear's and
    a switch's control fields among them (`{}` if none). `staged_by_kind` is the
    kind of the actor who staged a withdrawn change, never its name or account
    (`staged_by` is left out of `detail`, and any other mapping that carries a
    `name` or an `account` is reduced there to its `kind`)."""

    kind: str
    change: int | None
    trial_number: int | None
    went: str | None
    step: float | None
    to: str | None
    from_draw: str | None
    block: str | None
    moment: int | None
    strobed_nothing: bool
    detail: str = "{}"
    staged_by_kind: str | None = None


def change_fields(rows: list[str], people: dict[str, str] | None = None) -> tuple[list[ChangeFields], list[str]]:
    """Each stored line's `ChangeFields`, and what could not be read, once
    per field (`events/rigfields.py`'s rule), and each kind outside `KINDS`,
    once: published as written and counted nowhere (`acts`). `people`
    (`session_people`) are taken out of each `detail`'s text."""
    fields = Fields(("change row", "change rows"))
    out, unknown, unsaid = [], collections.Counter(), 0
    for text in rows:
        row = json.loads(text)
        meaning = row.get("meaning") if isinstance(row.get("meaning"), dict) else {}
        # No `kind`: written before C3, when every row was a set. One it
        # cannot read is none, published as '' (the final review's M2).
        kind = "set" if "kind" not in row else fields.read(row, "kind", TEXT) or ""
        if kind and kind not in KINDS:
            unknown[kind] += 1
        if "kind" in row and row["kind"] in (None, ""):
            unsaid += 1
        staged_by = fields.read(row, "staged_by", MAPPING)
        out.append(ChangeFields(
            kind=kind, change=fields.read(row, "change", WHOLE), trial_number=fields.read(row, "trial_number", WHOLE),
            went=fields.read(meaning, "went", TEXT, field="meaning.went"),
            step=fields.read(meaning, "step", NUMBER, field="meaning.step"), to=fields.read(row, "to", TEXT),
            from_draw=fields.read(row, "from", TEXT), block=fields.read(row, "block", TEXT),
            moment=fields.read(row, "moment", WHOLE),
            strobed_nothing="event_code" in row and row["event_code"] is None,
            detail=_detail(row, _CHANGE_FIELDS, people or {}),
            staged_by_kind=fields.read(staged_by or {}, "kind", TEXT, field="staged_by.kind")))
    return out, [*fields.problems(), *(
        [f"{unsaid} change {'row' if unsaid == 1 else 'rows'}: `kind` is null or empty, so "
         f"{'it is' if unsaid == 1 else 'they are'} published as '' and not counted as a person's act"]
        if unsaid else []), *(
        f"{n} change {'row' if n == 1 else 'rows'}: `kind` is {kind!r}, which no build of wl-xcon this reader knows "
        "writes, so it is published as written and not counted as a person's act" for kind, n in sorted(unknown.items()))]


def acts(changes: list[ChangeFields]) -> int:
    """A person's acts on a setting: one per act id among rows of
    `SETTING_KINDS`, a row with no id (written before C3) an act of its own."""
    ids, alone = set(), 0
    for change in changes:
        if change.kind not in SETTING_KINDS:
            continue
        if change.change is None:
            alone += 1
        else:
            ids.add(change.change)
    return len(ids) + alone
