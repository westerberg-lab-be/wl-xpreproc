"""Landed synthetic sessions whose eye map changes partway, with the true map
on each side known (design spec `2026-12-13-eye-maps-per-rerun-design.md`,
"How it is proved"). One trial per `Shown`, each holding the gaze at a raw
position while a target is named; the target's degrees are the true map of
that position, so a fit can be checked against the truth. The target
is exact, as a task's is: computed from the recorded position, its noise
would make one place shown twice two targets.

The rig's files are written here in wl-xcon's shape (its
`wl_xcon/eyemaps.py`, and its calibration block's design section 12)."""

from __future__ import annotations

import dataclasses
import json

from tests.identities import new_animal
from tests.schema.test_eye_populate import (
    TRIAL_DURATION_S, _fixation_words, _held_gaze_recipe, _land)
from wl_xsavefile.contracts.events import TaskEvent
from wl_xsavefile.synth.recipe import SyntheticTask
from wl_xsavefile.synth.session import generate_session
from wl_xsavefile.synth.syncbox import write_syncbox_log

# Raw positions in the tracker's pixels, hundreds apart as a real field is:
# the synthetic recording's fixed jitter of some pixels is then about a tenth
# of a degree, as a real tracker's is. At tens of pixels and a larger gain it
# was over a degree, and the mask broke a hold into a run every few rows.
GRID = [(x, y) for x in (-350.0, 0.0, 350.0) for y in (-250.0, 0.0, 250.0)]
CENTER = (0.0, 0.0)
GAIN = 0.02  # degrees per pixel
LINE = [(-350.0, 0.0), (350.0, 0.0)]  # with the center, no map can be fitted


@dataclasses.dataclass(frozen=True)
class True_:
    """A true map: `gaze = offset + 0.02 * raw`."""

    x: float
    y: float

    def of(self, raw) -> tuple[float, float]:
        return (self.x + GAIN * raw[0], self.y + GAIN * raw[1])

    def coefficients(self) -> dict:
        return {"x": [self.x, GAIN, 0.0], "y": [self.y, 0.0, GAIN]}


BEFORE = True_(0.0, 0.0)
AFTER = True_(5.0, -3.0)


@dataclasses.dataclass(frozen=True)
class Shown:
    raw: tuple[float, float]
    truth: True_ = BEFORE
    version: int | None = 1
    dot: bool = False  # a trial of a rerun of the dots
    named: bool = True  # whether the trial strobes a target and a hold


def shown(positions, **fields) -> list[Shown]:
    return [Shown(raw=raw, **fields) for raw in positions]


def map_row(version: int, was: int, left: True_ | None, right: True_ | None = None, trial: int = 1) -> dict:
    """A `map` row as wl-xcon writes one, both eyes `left` unless `right` is
    given."""
    def eye(truth):
        if truth is None:
            return {"kind": None, "x": None, "y": None, "offset": [0.0, 0.0], "quality": "no map", "holds": [],
                    "miss_deg": {"affine": None, "second_order": None}, "conditioning": None,
                    "rms_residual_deg": None, "n_points": None}
        return {"kind": "affine", **truth.coefficients(), "offset": [0.0, 0.0], "quality": "good", "holds": [],
                "miss_deg": {"affine": 0.2, "second_order": 0.9}, "conditioning": 0.9, "rms_residual_deg": 0.1,
                "n_points": 9}
    return {"row": "map", "version": version, "was": was, "at": 1.8e9 + version, "at_local": "",
            "trial_number": trial, "by": {"kind": "box", "name": "Typed Name"}, "why": "a pass ended",
            "source": "simulated", "speed_hz": 500.0, "optical_setup": "a", "view": "direct",
            "targets": [], "left": eye(left), "right": eye(left if right is None else right)}


def shift_row(version: int, was: int, net: tuple[float, float], trial: int = 1) -> dict:
    eye = {"offset": list(net), "net": list(net), "fixations": []}
    return {**map_row(version, was, None, trial=trial), "row": "shift", "why": "drift", "left": eye, "right": eye}


def write_record(session_dir, trials: list[Shown], rows: list[dict] | None) -> None:
    """Each trial's line gains its map version and rerun mark, and the map
    rows are written, or no such record where `rows` is None."""
    path = session_dir / "xcon" / "trials.jsonl"
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == len(trials)
    index = 0
    for line, trial in zip(lines, trials, strict=True):
        line["mapping_version"] = trial.version
        line["index"] = -1 if trial.dot else index
        index += 0 if trial.dot else 1
        if trial.dot:
            line["interlude"] = "eye_calibration"
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    if rows is not None:
        (session_dir / "xcon" / "eye_maps.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), "utf-8")


def land(tmp_path_factory, trials: list[Shown], rows: list[dict] | None, *, session=None, recipe_update=None,
         task_type=SyntheticTask.RF_MAP):
    """Generates and lands the session, not yet computed. Returns its key,
    its folder and its eye recording's segment row, the first of them where
    `recipe_update` splits the recording into two files."""
    from wl_xsavefile.schema import core, timebase
    from wl_xsavefile.synth.recipe import SessionRecipe

    session = session or new_animal().session()
    recipe = _held_gaze_recipe(session.session_id, session.subject, 1213, holds_px=[trial.raw for trial in trials],
                               task_type=task_type)
    if recipe_update:
        recipe = SessionRecipe.model_validate({**recipe.model_dump(), **recipe_update})
    root = tmp_path_factory.mktemp("eyemaps")
    truth = generate_session(root, recipe)
    session_dir = root / recipe.session_id
    key = _land(root, recipe, session.session_datetime, acquisition_systems=recipe.systems)
    timebase.SystemTimebase.populate()
    core.Segment.populate()
    segment = (core.Segment & {**key, "system": recipe.systems[-1]}).to_dicts(order_by="segment_id")[0]

    starts = [index * TRIAL_DURATION_S for index in range(len(trials))]
    words, dots = [], [index for index, trial in enumerate(trials) if trial.dot]
    for index, trial in enumerate(trials):
        if trial.named:
            words.extend(_fixation_words(starts[index] + 1.0, trial.truth.of(trial.raw)))
        # An epoch opens at a rerun's first trial and closes at its last.
        if trial.dot and index - 1 not in dots:
            words.append((starts[index] + 0.5, int(TaskEvent.CALIBRATION_START)))
        if trial.dot and index + 1 not in dots:
            words.append((starts[index] + 2.5, int(TaskEvent.CALIBRATION_END)))
    merged = tuple(sorted((*truth.code_words, *words), key=lambda pair: pair[0]))
    write_syncbox_log(session_dir / "syncbox" / "seg-000.log", recipe,
                      dataclasses.replace(truth, code_words=merged), drift_ppm=0.0)
    write_record(session_dir, trials, rows)
    return key, session_dir, segment


def rerun(first: list[Shown] | None = None) -> tuple[list[Shown], list[dict]]:
    """A session calibrated, then rerun on a moved tracker and the new map put
    in use: nine grid fixations, nine dots, three task trials."""
    first = shown(GRID) if first is None else first
    trials = [*first, *shown(GRID, truth=AFTER, dot=True), *shown([CENTER] * 3, truth=AFTER, version=2)]
    return trials, [map_row(1, 0, BEFORE), map_row(2, 1, AFTER, trial=len(first) + 9)]
