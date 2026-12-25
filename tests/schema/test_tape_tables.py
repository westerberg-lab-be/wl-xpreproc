"""The tape record's tables (design spec `2026-12-25-storage-and-tape-design.md`
section 10): what they refuse, and that they outlive what they describe."""

from __future__ import annotations

import datetime

import datajoint as dj
import pymysql
import pytest

NOW = datetime.datetime(2027, 6, 1, 12, 0)


@pytest.fixture
def tape(dj_conn, prefix):
    from wl_xsavefile.schema import tape

    tape.activate(prefix=prefix)
    yield tape
    with dj.config.override(safemode=False):
        for table in (tape.TapeCheck, tape.TapeCopy, tape.TapeSet, tape.CartridgeChange, tape.Cartridge):
            table().delete()


def _cartridge(tape, label="WL0001A"):
    tape.Cartridge.insert1({"label": label, "pair": int(label[2:6]), "side": label[6], "kind": "LTO-9",
                            "capacity_bytes": 18 * 10**12, "made_at": NOW, "ours": 1})


def _set(tape, owner="tapesub1 @ 2027-05-01 09:00:00") -> int:
    tape.TapeSet.insert1({"kind": "archive", "owner": owner, "version": "ab" * 32, "digest": "ab" * 32,
                          "n_bytes": 3, "n_files": 1, "pair": 1, "chosen_at": NOW})
    return int(max(tape.TapeSet.to_arrays("set_id")))


def test_a_cartridges_change_takes_a_code_and_no_sentence(tape):
    _cartridge(tape)
    row = {"label": "WL0001A", "changed_at": NOW, "state": "lost", "place": "offsite", "reason": "missing"}
    tape.CartridgeChange.insert1(row)
    with pytest.raises(pymysql.err.DataError, match="truncated"):
        tape.CartridgeChange.insert1({**row, "changed_at": NOW + datetime.timedelta(1),
                                      "reason": "somebody left it in the car"})
    with pytest.raises(pymysql.err.DataError, match="truncated"):
        tape.CartridgeChange.insert1({**row, "changed_at": NOW + datetime.timedelta(1), "place": "a person's desk"})


def test_a_copy_can_be_tried_and_checked_more_than_once(tape):
    _cartridge(tape)
    set_id = _set(tape)
    for attempt in (1, 2):
        copy = {"set_id": set_id, "label": "WL0001A", "attempt": attempt}
        tape.TapeCopy.insert1({**copy, "written_at": NOW, "folder": f"{set_id}-{attempt}"})
        tape.TapeCheck.insert1({**copy, "checked_at": NOW, "good": attempt - 1, "reason": ""})
    assert len(tape.TapeCheck & {"set_id": set_id}) == 2


def test_the_record_outlives_the_archives_row(tape, prefix):
    """An archive made again deletes its row (`archive/stage.py`); the tape's
    record of the version on the shelf must not go with it."""
    from tests.archive.test_reclaim import _archive_and_verify
    from wl_xsavefile.schema import archive, pipeline

    archive.activate(prefix=prefix)
    pipeline.subject.Subject.insert1({"subject": "tapesub1", "sex": "M", "subject_description": "",
                                      "subject_birth_date": datetime.date(2020, 1, 1)}, skip_duplicates=True)
    key = {"subject": "tapesub1", "session_datetime": datetime.datetime(2027, 5, 1, 9, 0)}
    pipeline.Session.insert1(key, skip_duplicates=True)
    _archive_and_verify(key, n_files=1)
    set_id = _set(tape)
    with dj.config.override(safemode=False):
        (archive.ArchiveArtifact & key).delete()
    assert len(tape.TapeSet & {"set_id": set_id}) == 1
