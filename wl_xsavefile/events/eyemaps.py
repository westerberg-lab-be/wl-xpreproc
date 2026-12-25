"""wl-xcon's record of a session's eye maps, `xcon/eye_maps.jsonl` (its
calibration block's design `2026-12-12-eye-calibration-block-design.md`
section 12; its writer `wl_xcon/eyemaps.py`, read at 67fae89a): one row per
new map, per shift of one, per map put back, and per decision about one.

- A `map` row puts both eyes' maps in force as a new version. An eye it could
  not map has a null `kind`.
- A `shift` row moves the map of the version before it (`was`): `net`, in
  degrees added to the map's output, is the sum of every shift since that map
  was put in force; `offset` is this one alone.
- An `unused` row leaves out the map in force (`left_out`) and puts an earlier
  one back as a new version: a calibration block stopped on a result nobody
  chose. It holds that map whole, and `offset` is the whole shift it has.
- Any other row (`choice`, `switch`, `setting`) changes no map, and is about
  the one in force, `version`. A `switch` or `setting` row's `name`, `was` and
  `now` are the setting's own.

**Read, never repaired.** A row that is not whole is reported by its line and
left out, so a map is never read from half a row. Who acted is kept by kind
only: `text`, the row as it goes into a file, has no one's name, nor has any
sentence in it or in `why` (`rigrecords.session_people`)."""

from __future__ import annotations

import dataclasses
import json
import math
from pathlib import Path

from wl_xsavefile.contracts.paths import XCON_DIRNAME
from wl_xsavefile.events.rigrecords import _no_names, session_people, without_people
from wl_xsavefile.eye.calibration import CalibrationMap, CalibrationModel, n_terms

RECORD_NAME = "eye_maps.jsonl"
EYES = ("left", "right")
# The keys that hold the rig's own word for what a row is, never a sentence: a
# person named as one of them changes none.
_ROW_SAYS = frozenset({"row", "choice", "source", "view", "by"})
# The rows that put a version in force, and those about a setting, whose own
# name and values are the rig's words too.
CHANGES = ("map", "shift", "unused")
_SETTINGS = ("switch", "setting")
_SETTING_SAYS = frozenset({"name", "was", "now"})


@dataclasses.dataclass(frozen=True, slots=True)
class EyeOfRow:
    """What a `map`, `shift` or `unused` row says of one eye. `map` is the map
    without any shift, None on a shift and for an eye the rig could not map;
    `net` is its whole shift; `miss_deg` is the map's own kind's."""

    map: CalibrationMap | None
    net: tuple[float, float] = (0.0, 0.0)
    quality: str | None = None
    miss_deg: float | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class MapRow:
    row: str
    version: int  # in force after the row
    was: int
    at: float | None  # the rig's anchored clock, POSIX seconds
    trial_number: int | None
    by_kind: str | None
    why: str | None
    choice: str | None
    left: EyeOfRow | None
    right: EyeOfRow | None
    text: str
    dots: tuple[int, ...] = ()  # the trials whose holds a `map` row's maps were made from, either eye's

    def eye(self, which: str) -> EyeOfRow | None:
        return {"left": self.left, "right": self.right}[which]


@dataclasses.dataclass(frozen=True, slots=True)
class EyeMapLog:
    rows: tuple[MapRow, ...]
    problems: tuple[str, ...]


class _Damaged(ValueError):
    """A row that is not what wl-xcon writes; its message says how."""


def _whole(row: dict, name: str) -> int:
    value = row.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise _Damaged(f"its `{name}` is not a whole number")
    return value


def _is_finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _numbers(entry: dict, name: str, count: int, eye: str) -> tuple[float, ...]:
    values = entry.get(name)
    if not isinstance(values, list) or len(values) != count or not all(_is_finite(value) for value in values):
        raise _Damaged(f"the {eye} eye's `{name}` is not {count} finite numbers")
    return tuple(float(value) for value in values)


def _optional(value: object) -> float | None:
    return float(value) if _is_finite(value) else None


def _eye(kind: str, entry: object, eye: str) -> EyeOfRow | None:
    if entry is None:
        return None
    if not isinstance(entry, dict):
        raise _Damaged(f"its {eye} eye is not an object")
    if kind == "shift":
        return EyeOfRow(map=None, net=_numbers(entry, "net", 2, eye))
    quality = entry.get("quality") if isinstance(entry.get("quality"), str) else None
    if entry.get("kind") is None:
        return EyeOfRow(map=None, quality=quality)
    try:
        model = CalibrationModel(entry["kind"])
    except ValueError:
        raise _Damaged(f"the {eye} eye's map is of an unknown kind, {entry['kind']!r}") from None
    points, conditioning = entry.get("n_points"), _optional(entry.get("conditioning"))
    misses = entry.get("miss_deg")
    return EyeOfRow(
        net=_numbers(entry, "offset", 2, eye) if kind == "unused" else (0.0, 0.0),
        map=CalibrationMap(model=model, x=_numbers(entry, "x", n_terms(model), eye),
                           y=_numbers(entry, "y", n_terms(model), eye),
                           n_points=points if isinstance(points, int) and not isinstance(points, bool) else 0,
                           conditioning=float("nan") if conditioning is None else conditioning),
        quality=quality, miss_deg=_optional(misses.get(model.value)) if isinstance(misses, dict) else None)


def _dots(row: dict) -> tuple[int, ...]:
    """The trial numbers its eyes' `holds` name, in order. A hold that names
    none is left out: the map itself is whole without it."""
    numbers = set()
    for eye in EYES:
        entry = row.get(eye)
        holds = entry.get("holds") if isinstance(entry, dict) else None
        for hold in holds if isinstance(holds, list) else ():
            number = hold.get("trial_number") if isinstance(hold, dict) else None
            if isinstance(number, int) and not isinstance(number, bool):
                numbers.add(number)
    return tuple(sorted(numbers))


def _unnamed(value: object) -> object:
    """`value` with every `by` in it reduced to its kind."""
    if isinstance(value, dict):
        return {key: {"kind": _kind(one)} if key == "by" else _unnamed(one) for key, one in value.items()}
    if isinstance(value, list):
        return [_unnamed(one) for one in value]
    return value


def _kind(by: object) -> str | None:
    kind = by.get("kind") if isinstance(by, dict) else None
    return kind if isinstance(kind, str) else None


def _published(row: dict, people: dict[str, str]) -> dict:
    """The row as it goes into a file: every actor its kind only, and so each
    of `people` in its text. A `name` at a row's top is a setting's only where
    the row is about one; any other row with one says who."""
    says, bare = _ROW_SAYS, _unnamed(row)
    if row["row"] in _SETTINGS:
        says, bare = says | _SETTING_SAYS, {key: _no_names(value) for key, value in bare.items()}
    else:
        bare = _no_names(bare)
    return {key: value if key in says else without_people(value, people) for key, value in bare.items()}


def _row(row: object, people: dict[str, str]) -> MapRow:
    if not isinstance(row, dict) or not isinstance(row.get("row"), str):
        raise _Damaged("it names no kind of row")
    kind, said = row["row"], _published(row, people)
    changes = kind in CHANGES
    version = _whole(row, "version")
    number = row.get("trial_number")
    return MapRow(
        row=kind, version=version, was=_whole(row, "was") if changes else version, at=_optional(row.get("at")),
        trial_number=number if isinstance(number, int) and not isinstance(number, bool) else None,
        by_kind=_kind(row.get("by")), why=said["why"] if isinstance(said.get("why"), str) else None,
        choice=row["choice"] if isinstance(row.get("choice"), str) else None,
        left=_eye(kind, row.get("left"), "left") if changes else None,
        right=_eye(kind, row.get("right"), "right") if changes else None,
        text=json.dumps(said, sort_keys=True), dots=_dots(row) if kind == "map" else ())


def read_eye_maps(session_dir: Path) -> EyeMapLog | None:
    """The session's eye maps, or None when the rig wrote no such record."""
    path = Path(session_dir) / XCON_DIRNAME / RECORD_NAME
    if not path.is_file():
        return None
    rows, problems = [], []
    who = session_people(session_dir)
    for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(_row(json.loads(line), who))
        except json.JSONDecodeError:
            problems.append(f"line {number}: not JSON")
        except _Damaged as damage:
            problems.append(f"line {number}: {damage}")
    return EyeMapLog(rows=tuple(rows), problems=tuple(problems))
