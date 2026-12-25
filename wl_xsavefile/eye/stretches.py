"""Where a session's eye map changes (design spec
`2026-12-13-eye-maps-per-rerun-design.md`; the requester's ruling of
2026-12-13).

A session is one stretch until a person calibrates the eyes again and puts
the new map in use. The rig's record says when: each trial's line names the
version in force as it started (`RigTrial.mapping_version`), and
`events/eyemaps.py` which versions are new maps and which only shift one.
**A new stretch starts at the first task trial whose calibration is not the
last task trial's.** So it needs no clock but the recording's own.

- A task trial is one outside a calibration block and not a rerun's own
  (`interlude`).
- A shift starts nothing: drift corrections are recorded, never applied.
- Nor does a map put back in force after a newer one was left out: it is the
  map it was before.
- Version 0 (no map) and none say nothing about the eye, so they start
  nothing either.
- A version no row accounts for leaves the session one stretch, and the note
  says which. Nothing is guessed."""

from __future__ import annotations

import collections
import dataclasses

from wl_xsavefile.events.eyemaps import CHANGES, EYES, EyeMapLog, MapRow
from wl_xsavefile.events.rigtrials import RigTrial
from wl_xsavefile.eye.calibration import CalibrationMap


@dataclasses.dataclass(frozen=True, slots=True)
class TrialAt:
    """One trial of the recording, in session seconds; `calibration` for one
    in a calibration block."""

    trial_id: int
    start_s: float
    stop_s: float
    calibration: bool


@dataclasses.dataclass(frozen=True, slots=True)
class Stretch:
    """`number` counts from 1. The first has no `start_s`, `dots_from_s` or
    `trial_id`: it starts with the session. A calibration dot shown from
    `dots_from_s` on is this stretch's: when the last task trial before it
    ended, or when the first dot its map was made from was shown, whichever is
    earlier. The rig goes on with the task on the old map while a person looks
    at a rerun's new one, so task trials can lie between.
    `version` is the rig's, of its first task trial, and `rig` its map for
    each eye as that trial ran on it, any shift by then included."""

    number: int
    start_s: float | None
    dots_from_s: float | None
    trial_id: int | None
    version: int | None
    rig: dict[str, CalibrationMap | None]


_NO_RIG_MAP = {eye: None for eye in EYES}
#: How the note begins where the record could not be followed; the file's notes
#: look for it (`nwb/eye.py::map_notes`).
UNFOLLOWED = "the rig's eye-map record accounts for no one map behind version"


def _shifted(map_: CalibrationMap, net: tuple[float, float]) -> CalibrationMap:
    """`map_` with `net` degrees added to its output: its constant terms."""
    return dataclasses.replace(map_, x=(map_.x[0] + net[0], *map_.x[1:]), y=(map_.y[0] + net[1], *map_.y[1:]))


def _numbers(map_: CalibrationMap | None) -> tuple | None:
    return None if map_ is None else (map_.model, map_.x, map_.y)


class _Versions:
    """The log's versions, each traced to the one map it is or shifts."""

    def __init__(self, log: EyeMapLog) -> None:
        changes = [row for row in log.rows if row.row in CHANGES]
        counts = collections.Counter(row.version for row in changes)
        self._rows: dict[int, MapRow] = {row.version: row for row in changes if counts[row.version] == 1}

    def base(self, version: int) -> int | None:
        """The version that put `version`'s map in force; None where no row,
        or no one row, says."""
        seen = set()
        while version not in seen:
            seen.add(version)
            row = self._rows.get(version)
            if row is None:
                return None
            if row.row == "map":
                return version
            if row.row == "unused":
                return self._put_back(row)
            version = row.was
        return None

    def _put_back(self, row: MapRow) -> int:
        """The version that first put in force the map `row` puts back: the
        latest before it whose maps are the same numbers, since a block can
        have made several new ones first. The row's own where there is none:
        it holds its map whole."""
        held = [None if row.eye(eye) is None else row.eye(eye).map for eye in EYES]
        same = [version for version, other in self._rows.items() if other.row == "map" and version < row.version
                and [_numbers(None if other.eye(eye) is None else other.eye(eye).map) for eye in EYES]
                == [_numbers(map_) for map_ in held]]
        return max(same, default=row.version)

    def dots(self, version: int) -> tuple[int, ...]:
        """The trials whose dots `version`'s map was made from."""
        return self._rows[self.base(version)].dots

    def rig(self, version: int) -> dict[str, CalibrationMap | None]:
        base, row = self._rows[self.base(version)], self._rows[version]
        out = {}
        for eye in EYES:
            of_map, of_row = base.eye(eye), row.eye(eye)
            map_ = None if of_map is None else of_map.map
            out[eye] = map_ if map_ is None or of_row is None else _shifted(map_, of_row.net)
        return out


def find_stretches(trials: list[TrialAt], lines: dict[int, RigTrial],
                   log: EyeMapLog | None) -> tuple[tuple[Stretch, ...], str]:
    """The session's stretches in time order, and a note where the rig's
    record could not be followed ('' otherwise). `lines` are the rig's trial
    lines by trial number, each number the record names exactly once."""
    whole = Stretch(number=1, start_s=None, dots_from_s=None, trial_id=None, version=None, rig=_NO_RIG_MAP)
    if log is None:
        return (whole,), ""
    versions = _Versions(log)
    shown = {trial.trial_id: trial.start_s for trial in trials}
    found: list[Stretch] = []
    last_base, last_stop, began = None, None, None  # `began`: the last stretch's first task trial
    for trial in sorted(trials, key=lambda trial: trial.start_s):
        line = lines.get(trial.trial_id)
        if trial.calibration or line is None or line.interlude is not None:
            continue
        if line.mapping_version:
            base = versions.base(line.mapping_version)
            if base is None:
                return (whole,), (f"{UNFOLLOWED} "
                                  f"{line.mapping_version}, which trial {trial.trial_id} ran on, so the session "
                                  "has one eye map")
            if base != last_base:
                first = not found
                own = [] if first else [shown[dot] for dot in versions.dots(line.mapping_version)
                                        if dot in shown and shown[dot] > began]
                found.append(Stretch(number=len(found) + 1, start_s=None if first else trial.start_s,
                                     dots_from_s=None if first else min([last_stop, *own]),
                                     trial_id=None if first else trial.trial_id, version=line.mapping_version,
                                     rig=versions.rig(line.mapping_version)))
                last_base, began = base, trial.start_s
        last_stop = trial.stop_s
    return tuple(found) or (whole,), ""


def stretch_of(stretches: tuple[Stretch, ...], start_s: float, calibration: bool) -> Stretch:
    """The stretch a fixation that started at `start_s` is a point of. A dot
    shown for calibration after the last task trial of one stretch is the
    next one's, whose map came from it."""
    out = stretches[0]
    for stretch in stretches[1:]:
        if start_s >= (stretch.dots_from_s if calibration else stretch.start_s):
            out = stretch
    return out
