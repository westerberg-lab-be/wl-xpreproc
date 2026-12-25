"""What layout 3 adds to the file (over layout 2, the kiosk's), unit by unit (design spec
`2026-12-13-eye-maps-per-rerun-design.md`, "What happens" 7)."""

from __future__ import annotations

import datetime
import json
import math
import shutil
from pathlib import Path

import numpy as np

EXAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "xcon" / "eye_maps.example.jsonl"


def _nwb():
    from pynwb import NWBFile

    return NWBFile(session_description="d", identifier="i",
                   session_start_time=datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc))


def _log(tmp_path):
    from wl_xsavefile.events.eyemaps import read_eye_maps

    (tmp_path / "xcon").mkdir()
    shutil.copyfile(EXAMPLE, tmp_path / "xcon" / "eye_maps.jsonl")
    return read_eye_maps(tmp_path)


def _calibration(eye, number=1, start_s=None, source="fitted"):
    from wl_xsavefile.nwb.eye import CALIBRATION_FIELDS

    return {"eye": eye, "map_number": number, "start_s": start_s,
            **{field: 1.0 for field in CALIBRATION_FIELDS}, "n_points": 9,
            "calibration_source": source, "calibration_model": "affine", "reason": ""}


def test_each_trial_carries_its_map_version_and_whether_it_was_a_rerun():
    from tests.nwb.test_trial_record import _rig, _trials
    from wl_xsavefile.nwb.trial_record import record_columns

    matched = {1: _rig(1, 0, mapping_version=1),
               2: _rig(2, -1, mapping_version=1, interlude="eye_calibration"),
               3: _rig(3, 1, mapping_version=0), 4: _rig(4, 2, mapping_version=None)}
    columns, _notes = record_columns(_trials(1, 2, 3, 4, 5), matched, {})

    assert columns["mapping_version"] == [1, 1, 0, -1, -1]
    assert columns["interlude"] == ["", "eye_calibration", "", "", ""]
    assert "mapping_version" not in record_columns(_trials(1), {1: _rig(1, 0)}, {})[0]


def test_one_map_is_written_as_layout_1_wrote_it():
    from wl_xsavefile.nwb.eye import CALIBRATION_FIELDS, add_eye_tables

    nwb = _nwb()
    add_eye_tables(nwb, [_calibration("right"), _calibration("left")], {}, {})
    table = nwb.processing["behavior"]["eye_calibration"]
    assert table.colnames == ("eye", *CALIBRATION_FIELDS)
    assert list(table["eye"][:]) == ["left", "right"]


def test_each_later_map_is_a_row_with_its_number_and_start():
    from wl_xsavefile.nwb.eye import add_eye_tables

    nwb = _nwb()
    add_eye_tables(nwb, [_calibration("left", 2, 54.0), _calibration("right"), _calibration("left"),
                         _calibration("right", 2, 54.0, "refused")], {}, {})
    table = nwb.processing["behavior"]["eye_calibration"]
    assert table.colnames[:3] == ("eye", "map_number", "start_time")
    assert list(zip(table["eye"][:], table["map_number"][:])) == [("left", 1), ("left", 2), ("right", 1), ("right", 2)]
    np.testing.assert_array_equal(table["start_time"][:], [np.nan, 54.0, np.nan, 54.0])


def test_the_rigs_map_rows_are_written_whole_without_a_name(tmp_path):
    from wl_xsavefile.nwb.rig_record import add_rig_tables, eye_map_rows

    log = _log(tmp_path)
    rows = eye_map_rows(log)
    nwb = _nwb()
    add_rig_tables(nwb, {"eye_map_log": rows})
    table = nwb.processing["rig_record"]["eye_map_log"]

    assert len(table) == len(log.rows) == len(EXAMPLE.read_text().splitlines())
    assert list(table["kind"][:]) == [row.row for row in log.rows]
    assert list(table["version"][:]) == [row.version for row in log.rows]
    choice = next(row for row in rows if row["kind"] == "choice")
    assert (choice["choice"], choice["by_kind"], choice["trial_id"], choice["rig_clock_s"]) == ("anyway", "box", 8, 120.0)
    assert json.loads(choice["details"])["scores"] == {"left": 0.3, "right": 1.2}
    assert "a person" not in " ".join(str(value) for row in rows for value in row.values())


def test_a_field_the_row_lacks_is_empty():
    from wl_xsavefile.events.eyemaps import EyeMapLog, MapRow
    from wl_xsavefile.nwb.rig_record import eye_map_rows

    (row,) = eye_map_rows(EyeMapLog(rows=(MapRow(row="setting", version=1, was=1, at=None, trial_number=None,
                                                by_kind=None, why=None, choice=None, left=None, right=None,
                                                text="{}"),), problems=()))
    assert (row["trial_id"], row["by_kind"], row["choice"], row["why"]) == (-1, "", "", "")
    assert math.isnan(row["rig_clock_s"])


def test_the_notes_say_when_there_is_more_than_one_map():
    from wl_xsavefile.nwb.eye import map_notes

    assert map_notes([_calibration("left"), _calibration("right")]) == []
    (note,) = map_notes([_calibration("left"), _calibration("left", 2, 54.0), _calibration("right"),
                         _calibration("right", 2, 54.0, "refused")])
    assert "2 eye maps" in note and "54.000 s" in note
    assert "left fitted" in note and "right refused, so it has no gaze there" in note


def test_the_notes_say_when_the_rigs_maps_could_not_be_followed():
    from wl_xsavefile.eye.stretches import UNFOLLOWED
    from wl_xsavefile.nwb.eye import map_notes

    said = f"{UNFOLLOWED} 3, which trial 9 ran on, so the session has one eye map"
    rows = [{**_calibration(eye), "reason": f"4 fixations dropped; {said}"} for eye in ("left", "right")]
    (note,) = map_notes(rows)
    assert UNFOLLOWED in note and "one eye map" in note


def test_layout_6_only_adds_to_layout_5():
    """Layout 6 is layout 5 with the eye maps' additions: it keeps every
    object, column and meaning layout 5 declares. One text says more: what a
    color set's `source` says of who added a color (wl-xcon's XC-955)."""
    from wl_xsavefile.nwb.read_layouts.declared import load

    five, six = load(5)["objects"], load(6)["objects"]
    assert set(six) - set(five) == {"/processing/rig_record/eye_map_log"}
    assert set(five) <= set(six)
    old, new = (layout["/intervals/runs"]["optional"].pop("color_sets") for layout in (five, six))
    end = " As JSON text ('' if none)."
    assert new["kind"] == old["kind"] and new["means"].startswith(old["means"].removesuffix(end))
    tables = {"/processing/behavior/eye_calibration", "/processing/behavior/calibration_coarse"}
    changed = {key for key in five if five[key] != six[key]}
    assert changed == {"/intervals/trials", *tables}
    for key in changed:
        assert five[key]["required"] == six[key]["required"]
        assert five[key]["optional"].items() <= six[key]["optional"].items()
    assert set(six["/intervals/trials"]["optional"]) - set(five["/intervals/trials"]["optional"]) == {
        "mapping_version", "interlude"}
    for key in tables:
        assert set(six[key]["optional"]) == {"map_number", "start_time"}
