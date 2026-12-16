# One eye map per calibration — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.
> Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A rerun of the eye-calibration dots that is put in use starts a new fitted map, and everything that reads
gaze uses the right map on each side of it.

**Architecture:** Two pure modules find the stretches: `events/eyemaps.py` reads `xcon/eye_maps.jsonl`, and
`eye/stretches.py` cuts the session by the trials' own `mapping_version`. `EyeCalibration.make()` resolves one map per
stretch. The first stays in its row and later ones go in a part table, `EyeCalibration.LaterMap`. `session_maps()` is
the only way to read them. Mask, detectors and the NWB builder run per piece (stretch ∩ covered span).

**Tech Stack:** Python 3.11/3.13, NumPy, DataJoint 2.3 on MySQL testcontainers, pynwb/h5py, pytest.

**Spec:** `docs/superpowers/specs/2026-12-13-eye-maps-per-rerun-design.md`, with its Amendment 1.

## Global Constraints

- **A session with one stretch stores exactly the rows it stores today.** No existing table's columns change.
- **Cut:** `TRIAL_START` of the first task trial whose calibration differs from the previous task trial's. A task
  trial has no `interlude` and sits outside a block with code 101. A version's calibration is its nearest `map` row,
  following `was` back through `shift` rows. Versions 0 and null change nothing.
- **Points:** a calibration hold at or after the end of the previous stretch's last task trial goes to the new
  stretch. Every other hold goes to the stretch holding its start.
- **Later stretch:** fit its calibration holds alone; else all its points; else borrow within
  `MAX_VALIDATION_ERROR_DEG` from the rig's map, then the nearest fitted stretch (a tie goes to the earlier), then the
  same day's other session; else refused.
- **The rig's map** has the `net` shift in force at the stretch's first task trial.
- **No event crosses a cut:** the first row of each later stretch is withheld as `invalid`, and repair, velocity, mask
  and detectors run per piece.
- **An unreadable record means one map and a stated reason,** never a guess. `eye_maps.jsonl` absent means today's
  path, with no note.
- **No person's name** reaches the file: `by` becomes `by_kind`.
- Reasons stay within `varchar(255)` through `_combine_reason`.
- **Tests:** `cd $WT && PYTHONPATH=$WT TC_MAX_TRIES=600 <main checkout>/.venv/bin/python -m pytest <files> -q
  -p no:cacheprovider`. Every task also runs `tests/schema/test_guardrails.py`. The full suite runs once, at the merge,
  on both interpreters with every reference set.

## Review Focus

1. **The first stretch holds only central fixations** (tasks ran on last session's map, then the dots were shown). It
   borrows, and is never refused while another stretch's map fits it. (Task 3)
2. **A cut outside the covered span, or before the eye file starts.** Pieces clip and none is empty. (Task 4)
3. **One eye has no map in one stretch.** The other eye, and the other stretch, keep their events. (Task 4)
4. **A resumed session:** versions 0 and then higher numbers. 0 cuts nothing and the next map does. (Task 2)
5. **A trial line missing, repeated or with no `mapping_version`.** It is skipped in finding cuts. (Task 2)

---

### Task 1: Read the rig's map record, and the two new trial keys

**Files:** create `wl_xpreproc/events/eyemaps.py`, `tests/events/test_eyemaps.py`; modify
`wl_xpreproc/events/rigtrials.py`, `wl_xpreproc/nwb/trial_record.py` (`places`), `wl_xpreproc/nwb/conditions.py`,
`wl_xpreproc/nwb/gather.py` (`_conditions`); tests `tests/events/test_rigtrials.py`, `tests/nwb/test_conditions.py`,
`tests/nwb/test_run_record.py`.

**Produces:**
- `RigTrial.mapping_version: int | None`, `RigTrial.interlude: str | None` (both in `OPTIONAL`).
- `EyeOfRow(map: CalibrationMap | None, net: tuple[float, float], quality: str | None, miss_deg: float | None)`
- `MapRow(row: str, version: int, was: int, at: float | None, trial_number: int | None, by_kind: str | None,
  why: str | None, choice: str | None, left: EyeOfRow | None, right: EyeOfRow | None, text: str)`; `text` is the
  row's JSON with `by` reduced to its kind.
- `EyeMapLog(rows: tuple[MapRow, ...], problems: tuple[str, ...])`, `read_eye_maps(session_dir) -> EyeMapLog | None`.

- [ ] **Tests:** wl-xcon's example (copied to `tests/fixtures/xcon/eye_maps.example.jsonl`) gives kinds
  `map, choice, shift, map`, versions `1, 1, 2, 3`; the shift's left `net == (0.2, 0.0)`; the right map is second-order
  with six terms per axis. A torn last line is a problem and the rest is read. No `text` holds `"a person"`. No file
  gives None.
- [ ] **Tests:** three interlude lines in run 0 leave `places` as it is without them, and `run_record` prints no
  presentations note; `block_conditions` leaves interlude trials out of a condition's `total`.
- [ ] Run, see them fail, implement, run green with `tests/events tests/nwb`, commit.

### Task 2: Find the stretches

**Files:** create `wl_xpreproc/eye/stretches.py`, `tests/eye/test_stretches.py`.

**Consumes:** Task 1's types. **Produces:**
- `TrialAt(trial_id: int, start_s: float, stop_s: float, calibration: bool)`
- `Stretch(number: int, start_s: float | None, dots_from_s: float | None, trial_id: int | None, version: int | None,
  rig: dict[str, CalibrationMap | None])`; the first has `number == 1` and `start_s is None`.
- `find_stretches(trials: list[TrialAt], lines: dict[int, RigTrial], log: EyeMapLog | None) ->
  tuple[tuple[Stretch, ...], str]` (the string is the note, "" for none).
- `stretch_of(stretches, start_s: float, calibration: bool) -> Stretch`.

- [ ] **Tests**, each naming its trials' versions: a rerun put in use cuts at its first task trial; a rerun kept, a
  shift, and session-start passes 1 to 4 cut nothing; two maps with no task trial between cut once; `[1, 0, 0, 3]` cuts
  once, at 3; a missing line is skipped; an unknown version gives one stretch and a note naming it; a calibration hold
  after the last old-map task trial goes to the new stretch and a task fixation does not; `rig` has the net shift in
  force at the first task trial and not a later one.
- [ ] Fail, implement, green, commit.

### Task 3: One map per stretch in the database

**Files:** modify `wl_xpreproc/eye/calibration.py`, `wl_xpreproc/schema/eye.py`; tests
`tests/eye/test_calibration_resolve.py`, `tests/schema/test_eye_maps_populate.py` (create),
`tests/schema/test_eye_schema.py`; modify `wl_xpreproc/synth/recipe.py`, `synth/peripherals.py`.

**Produces:**
- `resolve_stretch(dots, points, online, others, carried) -> Calibration`, `dots` and `points` each `(raw, target)`;
  `others: list[tuple[CalibrationMap, str]]`, nearest first.
- `EyeCalibration.LaterMap` (part): `map_number : tinyint unsigned`, `start_s : double`, `first_trial_id : int
  unsigned`, `rig_version : int unsigned`, then the master's columns from `calibration_source` to `reason`.
- `SessionMap(number: int, start_s: float | None, map_: CalibrationMap | None, row: dict)`,
  `session_maps(session_key, eye) -> list[SessionMap]` ([] when not computed).
- `_best_carry_forward_candidate` takes the nearest session's nearest fitted map: an earlier session's last, a later
  session's first.
- A synthetic session can be given eye maps per trial and writes `eye_maps.jsonl` and the trial keys in wl-xcon's shape.

- [ ] **Tests (populated):** two true maps, the second from a rerun: both fitted, each within 0.1° of its truth, and
  today's single fit is worse than 1° on one side. A central-only first stretch takes the second's map, with
  `carried_forward`, this session's own datetime, and `reason` naming map 2. A later stretch with nothing usable is
  refused and the first keeps its map. Block residuals use each point's own map. A one-stretch session's rows equal those
  computed with `eye_maps.jsonl` deleted, and `LaterMap` is empty.
- [ ] Fail, implement, green with `tests/schema/test_eye_populate.py tests/schema/test_eye_schema.py`, commit.

### Task 4: The mask and the detectors, per piece

**Files:** create `wl_xpreproc/eye/pieces.py`, `tests/eye/test_pieces.py`; modify `wl_xpreproc/schema/detect.py`;
test `tests/schema/test_eye_maps_populate.py`.

**Produces:** `Piece(rows: slice, map_: CalibrationMap | None, after_cut: bool)`,
`pieces(maps: list[SessionMap], times: np.ndarray, placed: slice | None) -> list[Piece]`, and one gaze function used by
mask, detection and NWB, in place of `_repaired_gaze`'s single map.

- [ ] **Tests:** pieces tile `placed` exactly; a cut before, after or at the edge of the rows gives no empty piece; one
  map gives one piece equal to `placed`.
- [ ] **Tests (populated):** gaze with a 5° step in raw position at the cut, undone by the new map: no event of any
  default detector, on any trace, has `run_start < cut_row < run_stop`, and none starts at the cut; events on both sides
  are found. One eye refused in the second stretch: the other eye's events and both traces of the first stay. A
  one-stretch session's `EyeValidity` and `EyeDetection` rows are unchanged.
- [ ] Fail, implement, green with `test_detect_populate.py test_partial_sync_box.py test_eye_by_copy.py`, commit.

### Task 5: The published file, layout 2

*(Built as layout 2; renumbered layout 3 on 2026-12-16, after the kiosk intake took layout 2 on main. The files
below are now `read_layouts/v3.py`, `layout-3.json` and `v3/`.)*

**Files:** modify `wl_xpreproc/nwb/{layout,eye,gather,trial_record,rig_record,write,describe,read}.py`; create
`wl_xpreproc/nwb/read_layouts/v2.py`, `docs/fixtures/nwb/layout-2.json`, `docs/fixtures/nwb/v2/`; tests
`tests/nwb/test_read.py`, `tests/nwb/test_writers.py`, `tests/schema/test_nwb_eye_maps.py` (create), the layout and
freeze tests.

**Produces:** `trials.mapping_version` (-1 for none), `trials.interlude` (''), `eye_calibration.map_number` and
`.start_time` only with more than one map, and table `eye_map_log`: `kind`, `version`, `was`, `trial_id`, `by_kind`,
`choice`, `why`, `details` (JSON text), `rig_clock_s`.

- [ ] **Tests:** a rerun session's file holds both maps' gaze, continuous with the truth across the cut; the log holds
  every row and no name anywhere in the file; the description states the number of maps; `read` returns the two trial
  columns; a layout 1 frozen file still reads to its `expected.json`.
- [ ] Fail, implement, freeze the layout 2 set, green with `tests/nwb` and `tests/schema/test_nwb_*.py`, commit.

### Task 6: The report and the records

**Files:** modify `wl_xpreproc/cli/report.py`, `docs/learnings.md` if a lesson was paid for, `wl.yaml` (`artifacts`
naming layout 2), `docs/CHECKPOINT.md`, `docs/handoffs/2026-12-13-eye-maps.md` (create).

- [ ] **Test:** the report's line for a session with two maps names the second map's source, and the running totals
  count it.
- [ ] Fail, implement, green, `wl-check`, commit.

### Then

One whole-branch review on the most capable model, one fix pass, the full suite on both interpreters. **Merging waits**
for the requester's go-ahead, 101 on wl-xtasks' main, and wl-xcon's real output.
