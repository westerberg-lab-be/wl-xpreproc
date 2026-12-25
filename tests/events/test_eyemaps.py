"""`events/eyemaps.py`: wl-xcon's `xcon/eye_maps.jsonl`, read on the rows its
own code wrote (`tests/fixtures/xcon/eye_maps.example.jsonl`, made-up numbers,
its `wl_xcon/eyemaps.py` at 8f597d80)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from wl_xsavefile.events.eyemaps import read_eye_maps
from wl_xsavefile.eye.calibration import CalibrationModel

EXAMPLE = Path(__file__).parents[1] / "fixtures" / "xcon" / "eye_maps.example.jsonl"


@pytest.fixture
def session(tmp_path):
    (tmp_path / "xcon").mkdir()
    shutil.copy(EXAMPLE, tmp_path / "xcon" / "eye_maps.jsonl")
    return tmp_path


def _write(session, *rows):
    (session / "xcon" / "eye_maps.jsonl").write_text("\n".join(
        row if isinstance(row, str) else json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def test_a_session_without_the_record_has_none(tmp_path):
    assert read_eye_maps(tmp_path) is None


def test_the_rows_wl_xcon_writes_are_read(session):
    log = read_eye_maps(session)
    assert log.problems == ()
    assert [(row.row, row.version, row.was, row.trial_number) for row in log.rows] == [
        ("map", 1, 0, 7), ("choice", 1, 1, 8), ("shift", 2, 1, 12), ("map", 3, 2, 7)]
    first, choice, shift, _second = log.rows
    assert first.left.map.model is CalibrationModel.AFFINE
    assert first.left.map.x == (0.0, 1.0, 0.0)
    assert first.right.map.model is CalibrationModel.SECOND_ORDER
    assert len(first.right.map.x) == len(first.right.map.y) == 6
    assert (first.right.quality, first.right.miss_deg) == ("poor", 1.2)  # the kind in force's own miss
    assert choice.choice == "anyway" and choice.left is None
    assert shift.left.map is None and shift.left.net == (0.2, 0.0)
    assert shift.right.net == (0.0, -0.1)
    assert first.by_kind == "box" and first.at == 100.0


def test_no_text_kept_names_a_person(session):
    for row in read_eye_maps(session).rows:
        assert "a person" not in row.text
        assert json.loads(row.text)["by"] == {"kind": "box"}


def test_an_eye_without_a_map_is_read_as_none(session):
    rows = [json.loads(line) for line in EXAMPLE.read_text(encoding="utf-8").splitlines()]
    rows[0]["left"].update(kind=None, x=None, y=None, conditioning=None, n_points=None)
    _write(session, rows[0])
    (row,) = read_eye_maps(session).rows
    assert row.left.map is None and row.right.map is not None


@pytest.mark.parametrize("break_it, says", [
    (lambda row: '{"row": "map", "vers', "line 2: not JSON"),
    (lambda row: {key: value for key, value in row.items() if key != "version"}, "line 2"),
    (lambda row: {**row, "left": {**row["left"], "x": [1.0]}}, "line 2"),
    (lambda row: {**row, "left": {**row["left"], "x": [0.0, None, 0.0]}}, "line 2"),
    (lambda row: {**row, "left": {**row["left"], "kind": "cubic"}}, "line 2"),
])
def test_a_damaged_row_is_named_and_the_rest_are_read(session, break_it, says):
    rows = [json.loads(line) for line in EXAMPLE.read_text(encoding="utf-8").splitlines()]
    _write(session, rows[0], break_it(rows[3]), rows[2])
    log = read_eye_maps(session)
    assert [row.version for row in log.rows] == [1, 2]
    assert len(log.problems) == 1 and says in log.problems[0]


def test_a_map_names_the_trials_its_dots_were_shown_in(session):
    rows = [json.loads(line) for line in EXAMPLE.read_text(encoding="utf-8").splitlines()]
    hold = {"dot": [0.0, 0.0], "raw": [0.0, 0.0], "good": True, "why": "", "by_hand": False}
    rows[0]["left"]["holds"] = [{**hold, "trial_number": 6}, {**hold, "trial_number": 4}, hold, "damaged"]
    rows[0]["right"]["holds"] = [{**hold, "trial_number": 5}, {**hold, "trial_number": 6}]
    rows[3]["left"]["holds"] = None
    rows[3]["right"]["holds"] = []
    _write(session, *rows)
    log = read_eye_maps(session)
    assert log.problems == ()
    assert [row.dots for row in log.rows] == [(4, 5, 6), (), (), ()]


def test_no_sentence_kept_names_a_person_the_sessions_record_names(session):
    """wl-xcon writes who acted into sentences too (`rigrecords.without_people`,
    design spec `2026-12-24-rewards-and-tokens-design.md`, goal 1). The rig's
    own words for what a row is are kept, whoever is named like one."""
    rows = [json.loads(line) for line in EXAMPLE.read_text(encoding="utf-8").splitlines()]
    rows[1]["by"] = {"kind": "box", "name": "anyway"}
    rows[1]["why"] = "kept by Typed Name after anyway looked"
    rows[1]["optical_setup"] = "Typed Name's mirror"
    rows[2]["by"] = {"kind": "member", "name": "Typed Name", "account": "typed"}
    _write(session, *rows)
    log = read_eye_maps(session)
    choice = log.rows[1]
    assert choice.why == "kept by member after box looked" and choice.choice == "anyway"
    held = json.loads(choice.text)
    assert (held["why"], held["optical_setup"], held["choice"]) == (choice.why, "member's mirror", "anyway")
    assert not [row for row in log.rows if "Typed Name" in row.text]


def _eye(const, offset=(0.0, 0.0)):
    return {"kind": "affine", "x": [const, 1.0, 0.0], "y": [0.0, 0.0, 1.0], "offset": list(offset), "quality": "good",
            "miss_deg": {"affine": 0.3}, "holds": [], "conditioning": 0.9, "rms_residual_deg": 0.1, "n_points": 9}


def _unused(**changes):
    """The row wl-xcon's `EyeMaps.put_back` writes (its main at 67fae89a)."""
    return {"row": "unused", "version": 3, "was": 2, "left_out": 2, "at": 130.0, "trial_number": 9, "by": None,
            "why": "the run stopped before its choice", "anyway": False, "carried": False, "carried_from": None,
            "targets": [], "left": _eye(0.5, (0.2, -0.1)), "right": {**_eye(0.0), "kind": None, "x": None, "y": None},
            **changes}


def test_a_map_put_back_is_read_whole_with_its_shift(session):
    _write(session, _unused())
    log = read_eye_maps(session)
    assert log.problems == ()
    (row,) = log.rows
    assert (row.row, row.version, row.was, row.dots) == ("unused", 3, 2, ())
    assert row.left.map.x == (0.5, 1.0, 0.0) and row.left.net == (0.2, -0.1)
    assert row.right.map is None


def test_a_map_put_back_without_its_shift_is_damaged(session):
    broken = _unused()
    del broken["left"]["offset"]
    _write(session, broken)
    log = read_eye_maps(session)
    assert log.rows == () and "offset" in log.problems[0]


@pytest.mark.parametrize("kind, name, was, now", [
    ("switch", "automatic", "off", "on"), ("setting", "good_deg", 0.5, 0.7), ("setting", "fewest", 10, 12)])
def test_a_setting_changed_is_kept_as_written(session, kind, name, was, now):
    """These rows use `was` and `name` for the setting's own (wl-xcon's
    `taskd.py`), and name the map in force by `version` alone."""
    _write(session, {"row": kind, "version": 4, "was": was, "name": name, "now": now, "at": 5.0, "trial_number": None,
                     "by": {"kind": "box", "name": "Typed Name"}, "why": "a person's change, from the next trial"})
    log = read_eye_maps(session)
    assert log.problems == ()
    (row,) = log.rows
    assert (row.version, row.was, row.why) == (4, 4, "a person's change, from the next trial")
    held = json.loads(row.text)
    assert (held["row"], held["name"], held["was"], held["now"]) == (kind, name, was, now)
    assert held["by"] == {"kind": "box"} and "Typed Name" not in row.text


def test_a_row_of_another_kind_that_names_someone_is_not_published(session):
    _write(session, {"row": "new kind", "version": 4, "was": 4, "name": "Typed Name", "kind": "box"})
    (row,) = read_eye_maps(session).rows
    assert "Typed Name" not in row.text
