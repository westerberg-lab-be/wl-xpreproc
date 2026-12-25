"""`eye/stretches.py`: where a session's eye map changes (design spec
`2026-12-13-eye-maps-per-rerun-design.md`, "What happens" 1, 2 and 4).

Trial `n` starts at `10 n` and stops at `10 n + 5`."""

from __future__ import annotations

import dataclasses

import pytest

from wl_xsavefile.events.eyemaps import EyeMapLog, EyeOfRow, MapRow
from wl_xsavefile.events.rigtrials import RigTrial
from wl_xsavefile.eye.calibration import CalibrationMap, CalibrationModel
from wl_xsavefile.eye.stretches import TrialAt, find_stretches, stretch_of


def _map(const):
    return CalibrationMap(model=CalibrationModel.AFFINE, x=(const, 1.0, 0.0), y=(-const, 0.0, 1.0), n_points=9,
                          conditioning=0.5)


def _row(kind, version, was, net=(0.0, 0.0), right=True, dots=()):
    if kind == "map":
        left = EyeOfRow(map=_map(float(version)))
    elif kind == "shift":
        left = EyeOfRow(map=None, net=net)
    else:
        left = None
    return MapRow(row=kind, version=version, was=was, at=None, trial_number=None, by_kind="box", why="", choice=None,
                  left=left, right=left if right else None, text="{}", dots=dots)


def _put_back(version, was, of, net=(0.0, 0.0)):
    """wl-xcon's `unused` row: version `of`'s map in force again."""
    left = EyeOfRow(map=_map(float(of)), net=net)
    return dataclasses.replace(_row("choice", version, was), row="unused", left=left, right=left)


def _session(*trials, rows):
    """`trials`: a version, or `(version, "dot")` for a rerun's trial, or
    `(version, "block")` for one in a calibration block, or None for a trial
    with no line."""
    at, lines = [], {}
    for number, trial in enumerate(trials, start=1):
        version, what = trial if isinstance(trial, tuple) else (trial, "task")
        at.append(TrialAt(trial_id=number, start_s=10.0 * number, stop_s=10.0 * number + 5, calibration=what == "block"))
        if trial is not None:
            lines[number] = RigTrial(number=number, index=number, outcome="correct", block="b", condition="c",
                                     params={}, mapping_version=version,
                                     interlude="eye_calibration" if what == "dot" else None)
    return find_stretches(at, lines, EyeMapLog(rows=tuple(rows), problems=()))


def _starts(stretches):
    return [(stretch.number, stretch.start_s, stretch.trial_id, stretch.version) for stretch in stretches]


def test_a_rerun_put_in_use_starts_a_stretch_at_its_first_task_trial():
    found, note = _session(1, 1, (1, "dot"), (1, "dot"), 2, 2, rows=[_row("map", 1, 0), _row("map", 2, 1)])
    assert note == ""
    assert _starts(found) == [(1, None, None, 1), (2, 50.0, 5, 2)]
    assert found[1].dots_from_s == 25.0  # trial 2's stop


@pytest.mark.parametrize("trials, rows", [
    ((1, (1, "dot"), (1, "dot"), 1, 1), [_row("map", 1, 0), _row("choice", 1, 1)]),  # the old map kept
    ((1, 2, 3, 3), [_row("map", 1, 0), _row("shift", 2, 1, (0.2, 0.0)), _row("shift", 3, 2, (0.3, 0.0))]),
    (((1, "block"), (2, "block"), (3, "block"), 4, 4), [_row("map", n, n - 1) for n in (1, 2, 3, 4)]),
    ((None, None), [_row("map", 1, 0)]),
    ((0, 0, 1, 1), [_row("map", 1, 0)]),  # a map at last, after none
], ids=["kept", "shifts", "session start", "no lines", "none then one"])
def test_what_starts_no_stretch(trials, rows):
    found, note = _session(*trials, rows=rows)
    assert len(found) == 1 and found[0].start_s is None and note == ""


def test_a_whole_calibration_block_between_tasks_starts_one():
    found, _ = _session(1, (1, "block"), (2, "block"), 3, rows=[_row("map", n, n - 1) for n in (1, 2, 3)])
    assert _starts(found) == [(1, None, None, 1), (2, 40.0, 4, 3)]


def test_a_new_map_after_a_shift_starts_one_and_a_shift_of_it_does_not():
    rows = [_row("map", 1, 0), _row("shift", 2, 1, (0.5, 0.0)), _row("map", 3, 2), _row("shift", 4, 3, (0.1, 0.0))]
    found, _ = _session(1, 2, 3, 4, rows=rows)
    assert _starts(found) == [(1, None, None, 1), (2, 30.0, 3, 3)]


def test_losing_the_map_starts_nothing_and_the_next_map_does():
    found, _ = _session(1, 0, 0, (0, "block"), 3, rows=[_row("map", 1, 0), _row("map", 3, 0)])
    assert _starts(found) == [(1, None, None, 1), (2, 50.0, 5, 3)]
    assert found[1].dots_from_s == 35.0


def test_a_trial_with_no_line_is_passed_over():
    found, note = _session(1, None, 2, rows=[_row("map", 1, 0), _row("map", 2, 1)])
    assert _starts(found) == [(1, None, None, 1), (2, 30.0, 3, 2)] and note == ""


@pytest.mark.parametrize("rows", [
    [_row("map", 1, 0)],  # version 2 has no row
    [_row("map", 1, 0), _row("shift", 2, 7)],  # a shift of a map no row makes
    [_row("map", 1, 0), _row("shift", 2, 2)],  # a shift of itself
    [_row("map", 1, 0), _row("map", 2, 1), _row("map", 2, 1)],  # two rows make version 2
])
def test_a_version_that_names_no_one_map_leaves_one_stretch_and_says_so(rows):
    found, note = _session(1, 2, rows=rows)
    assert len(found) == 1
    assert "version 2" in note and "trial 2" in note
    assert found[0].rig == {"left": None, "right": None}


def test_no_record_is_one_stretch_with_nothing_said():
    found, note = find_stretches([TrialAt(1, 10.0, 15.0, False)], {}, None)
    assert len(found) == 1 and found[0].version is None and note == ""


def test_a_dot_shown_between_two_stretches_is_the_later_ones():
    found, _ = _session(1, 1, (1, "dot"), 2, rows=[_row("map", 1, 0), _row("map", 2, 1)])
    assert stretch_of(found, 31.0, calibration=True).number == 2
    assert stretch_of(found, 31.0, calibration=False).number == 1  # a task's own fixation
    assert stretch_of(found, 21.0, calibration=True).number == 1  # an epoch before the last old-map trial ended
    assert stretch_of(found, 40.0, calibration=False).number == 2


def test_the_rigs_map_has_the_shift_in_force_at_the_first_task_trial_only():
    rows = [_row("map", 1, 0), _row("shift", 2, 1, (3.0, -2.0)), _row("shift", 3, 2, (3.5, -2.0)),
            _row("map", 4, 3, right=False)]
    found, _ = _session((1, "block"), 2, 3, 4, rows=rows)
    assert found[0].rig["left"].x == (1.0 + 3.0, 1.0, 0.0)
    assert found[0].rig["left"].y == (-1.0 - 2.0, 0.0, 1.0)
    assert found[1].rig["left"].x == (4.0, 1.0, 0.0) and found[1].rig["right"] is None


def test_task_trials_run_on_the_old_map_after_a_rerun_leave_its_dots_to_the_new_one():
    """The rig goes on with the task while a person looks at the new map
    (wl-xcon's sample of 2026-12-24 ran two trials so)."""
    found, note = _session(1, 1, (1, "dot"), (1, "dot"), 1, 1, 2,
                           rows=[_row("map", 1, 0), _row("map", 2, 1, dots=(3, 4))])
    assert _starts(found) == [(1, None, None, 1), (2, 70.0, 7, 2)] and note == ""
    assert found[1].dots_from_s == 30.0  # trial 3's start, not trial 6's stop
    assert [stretch_of(found, 10.0 * n + 1, n in (3, 4)).number for n in range(1, 8)] == [1, 1, 2, 2, 1, 1, 2]


def test_dots_of_a_rerun_whose_map_was_not_kept_stay_with_the_stretch_they_were_shown_in():
    found, _ = _session(1, (1, "dot"), 1, (1, "dot"), 1, 2, rows=[_row("map", 1, 0), _row("map", 2, 1, dots=(4,))])
    assert [stretch_of(found, 10.0 * n + 1, True).number for n in (2, 4)] == [1, 2]


def test_a_map_that_also_names_dots_from_before_the_last_stretch_takes_none_of_them():
    found, _ = _session((0, "block"), 1, 1, (1, "dot"), 1, 2,
                        rows=[_row("map", 1, 0, dots=(1,)), _row("map", 2, 1, dots=(1, 4))])
    assert found[1].dots_from_s == 40.0


def test_a_map_put_back_is_the_one_it_was_and_starts_nothing():
    """A block stopped on a result nobody chose puts the earlier map back as
    a new version; a later rerun still starts a stretch."""
    rows = [_row("map", 1, 0), _row("map", 2, 1), _put_back(3, 2, of=1), _row("map", 4, 3)]
    found, note = _session(1, 1, (1, "block"), 3, 3, (3, "dot"), 4, rows=rows)
    assert note == ""
    assert _starts(found) == [(1, None, None, 1), (2, 70.0, 7, 4)]


def test_a_map_put_back_after_several_new_ones_is_known_by_what_it_is():
    rows = [_row("map", 1, 0), _row("shift", 2, 1, (0.5, 0.0)), _row("map", 3, 2), _row("map", 4, 3),
            _put_back(5, 4, of=1, net=(0.5, 0.0)), _row("shift", 6, 5, (0.7, 0.0))]
    found, note = _session(1, 2, (2, "block"), 5, 6, rows=rows)
    assert note == "" and _starts(found) == [(1, None, None, 1)]


def test_the_rigs_map_put_back_has_the_shift_it_had():
    rows = [_row("map", 1, 0), _row("shift", 2, 1, (3.0, -2.0)), _row("map", 3, 2), _put_back(4, 3, of=1, net=(3.0, -2.0))]
    found, _ = _session((1, "block"), 4, rows=rows)
    assert found[0].rig["left"].x == (1.0 + 3.0, 1.0, 0.0)
    assert found[0].rig["left"].y == (-1.0 - 2.0, 0.0, 1.0)


def test_a_map_put_back_that_no_row_made_is_one_of_its_own():
    """Its row holds it whole, so what it is needs no other row."""
    found, note = _session(1, 3, rows=[_row("map", 1, 0), _row("map", 2, 1), _put_back(3, 2, of=9)])
    assert note == "" and _starts(found) == [(1, None, None, 1), (2, 20.0, 2, 3)]
