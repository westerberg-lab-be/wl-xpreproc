"""A kiosk animal's contracts: the manifest field, the kiosk marker's system
name and the day file that says which lab day a session stands for."""

from __future__ import annotations

import datetime
import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from wl_sync.session import SessionId

from wl_xsavefile.contracts.done import DoneMarker
from wl_xsavefile.contracts.kiosk import (
    KIOSK_ANIMALS_DIRNAME,
    KIOSK_DAY_FILENAME,
    KIOSK_DIRNAME,
    LAB_ZONE,
    XCON_MANIFEST_COPY,
    KioskDay,
    day_start,
    read_kiosk_day,
    write_kiosk_day,
)
from wl_xsavefile.contracts.manifest import SessionManifest
from wl_xsavefile.contracts.paths import SYSTEMS, SessionLayout

AWARE = datetime.datetime(2027, 1, 4, 12, 0, tzinfo=datetime.timezone.utc)
BASE = dict(
    schema_version=1,
    session_id="2027-01-04_01",
    subject="monkA",
    rig="kiosk-a",
    started_at=AWARE,
    started_at_source="behavioral_control",
    expected_systems=["syncbox"],
)


def test_a_manifest_without_animal_folder_reads_as_before():
    assert SessionManifest(**BASE).animal_folder is None


def test_animal_folder_is_kept():
    assert SessionManifest(**BASE, animal_folder="monkA").animal_folder == "monkA"


@pytest.mark.parametrize("bad", ["a/b", "", ".", ".."])
def test_animal_folder_refuses_a_slash_dot_or_empty(bad):
    with pytest.raises(ValidationError):
        SessionManifest(**BASE, animal_folder=bad)


def test_a_kiosk_marker_names_its_system():
    marker = DoneMarker(schema_version=1, system="kiosk", transfer_finished_at=AWARE, files=[])
    assert marker.system == "kiosk"


def test_kiosk_is_not_an_acquisition_system():
    assert "kiosk" not in SYSTEMS
    layout = SessionLayout(Path("/scratch"), SessionId.parse("2027-01-04_01"))
    with pytest.raises(ValueError):
        layout.system_dir("kiosk")


def test_the_names():
    assert (KIOSK_DIRNAME, KIOSK_ANIMALS_DIRNAME) == ("kiosk", "kiosk-animals")
    assert (KIOSK_DAY_FILENAME, XCON_MANIFEST_COPY) == (
        "kiosk-day.json",
        "xcon-session_manifest.yaml",
    )


def test_kiosk_day_round_trips(tmp_path):
    day = KioskDay("2027-01-04_01", "monkA", datetime.date(2027, 1, 5), "/s/2027-01-04_01")
    write_kiosk_day(tmp_path, day)
    assert read_kiosk_day(tmp_path) == day


def test_no_kiosk_day_file_is_none(tmp_path):
    assert read_kiosk_day(tmp_path) is None


def test_a_kiosk_day_with_a_missing_key_is_refused(tmp_path):
    (tmp_path / KIOSK_DAY_FILENAME).write_text(json.dumps({"session_id": "x"}))
    with pytest.raises(ValueError):
        read_kiosk_day(tmp_path)


def test_a_kiosk_day_with_a_bad_date_is_refused(tmp_path):
    body = dict(session_id="x", animal_folder="a", lab_day="not-a-date", kiosk_dir="/k")
    (tmp_path / KIOSK_DAY_FILENAME).write_text(json.dumps(body))
    with pytest.raises(ValueError):
        read_kiosk_day(tmp_path)


@pytest.mark.parametrize("name", ["session_id", "animal_folder", "kiosk_dir"])
@pytest.mark.parametrize("value", [None, 7])
def test_a_kiosk_day_whose_name_is_not_text_is_refused(tmp_path, name, value):
    """A null or a number where a name belongs is refused, as a null
    `lab_day` is, never read as the text "None" or "7" (the deferred minor
    C9)."""
    body = {**dict(session_id="2027-01-04_01", animal_folder="monkA", lab_day="2027-01-05", kiosk_dir="/k"),
            name: value}
    (tmp_path / KIOSK_DAY_FILENAME).write_text(json.dumps(body))
    with pytest.raises(ValueError, match=name):
        read_kiosk_day(tmp_path)


def test_a_kiosk_day_that_is_not_json_is_refused(tmp_path):
    (tmp_path / KIOSK_DAY_FILENAME).write_text("{nope")
    with pytest.raises(ValueError):
        read_kiosk_day(tmp_path)


def test_day_start_is_the_session_start_on_its_first_day_and_midnight_after():
    started = datetime.datetime(2027, 1, 4, 15, 30, tzinfo=LAB_ZONE)
    assert day_start(datetime.date(2027, 1, 4), started) == started
    assert day_start(datetime.date(2027, 1, 5), started) == datetime.datetime(
        2027, 1, 5, tzinfo=LAB_ZONE
    )


def test_day_start_compares_in_the_lab_zone():
    # 23:30 UTC on the 4th is 00:30 on the 5th in Brussels.
    started = datetime.datetime(2027, 1, 4, 23, 30, tzinfo=datetime.timezone.utc)
    assert day_start(datetime.date(2027, 1, 5), started) == started
    assert day_start(datetime.date(2027, 1, 4), started) == datetime.datetime(
        2027, 1, 4, tzinfo=LAB_ZONE
    )
    assert day_start(datetime.date(2027, 1, 4), started).tzinfo is not None
