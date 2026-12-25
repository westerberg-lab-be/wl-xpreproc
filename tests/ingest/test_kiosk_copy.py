"""One kiosk animal's lab days, each copied whole into a session of its own
(design spec `2026-12-13-kiosk-intake-design.md` sections 5.3 and 6.3)."""

from __future__ import annotations

import dataclasses
import datetime
import errno
import os
import shutil
from pathlib import Path

import pytest

from wl_xsavefile.contracts.kiosk import (
    KIOSK_ANIMALS_DIRNAME,
    KIOSK_DAY_FILENAME,
    LAB_ZONE,
    XCON_MANIFEST_COPY,
    read_kiosk_day,
)
from wl_xsavefile.contracts.manifest import SessionManifest
from wl_xsavefile.contracts.paths import MANIFEST_FILENAME
from wl_xsavefile.ingest.kiosk import build_day_copy, check_animal, day_root, lab_days
from wl_xsavefile.synth.kiosk import KIOSK_SPEC, write_kiosk_session

DAY1, DAY2 = datetime.date(2027, 3, 14), datetime.date(2027, 3, 15)


def _setup(tmp_path):
    kiosk = write_kiosk_session(tmp_path, KIOSK_SPEC)
    animal = kiosk / "monkA"
    _, manifest = check_animal(kiosk, animal, verify=True)
    return kiosk, animal, manifest


def _files(folder):
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def test_two_lab_days_make_two_copies_each_whole(tmp_path):
    kiosk, animal, manifest = _setup(tmp_path)
    assert lab_days(animal, "monkA") == [DAY1, DAY2]
    copies = [build_day_copy(kiosk, animal, manifest, day, tmp_path) for day in (DAY1, DAY2)]
    assert copies[0] == day_root(tmp_path, manifest.animal_folder, DAY1) / manifest.session_id
    assert copies[0].is_relative_to(tmp_path / KIOSK_ANIMALS_DIRNAME)
    for copy in copies:
        for part in ("xcon", "kiosk"):
            source = animal / part if part == "xcon" else kiosk / part
            assert _files(source) == _files(copy / part)
        for system in manifest.expected_systems:
            assert _files(kiosk / system) == _files(copy / system)
        assert not (copy / "monkB").exists()
    assert list(tmp_path.glob(f"{KIOSK_ANIMALS_DIRNAME}/**/*.part-*")) == []


def test_each_day_manifest_has_its_own_started_at(tmp_path):
    kiosk, animal, manifest = _setup(tmp_path)
    one = build_day_copy(kiosk, animal, manifest, DAY1, tmp_path)
    two = build_day_copy(kiosk, animal, manifest, DAY2, tmp_path)
    read = lambda copy: SessionManifest.from_yaml((copy / MANIFEST_FILENAME).read_text("utf-8"))
    assert read(one).started_at == manifest.started_at
    assert read(two).started_at == datetime.datetime(2027, 3, 15, 0, 0, tzinfo=LAB_ZONE)


def test_xcon_manifest_is_kept_byte_for_byte(tmp_path):
    kiosk, animal, manifest = _setup(tmp_path)
    copy = build_day_copy(kiosk, animal, manifest, DAY2, tmp_path)
    assert (copy / XCON_MANIFEST_COPY).read_bytes() == (animal / MANIFEST_FILENAME).read_bytes()


def test_the_kiosk_day_file_names_the_day(tmp_path):
    kiosk, animal, manifest = _setup(tmp_path)
    copy = build_day_copy(kiosk, animal, manifest, DAY2, tmp_path)
    assert (copy / KIOSK_DAY_FILENAME).is_file()
    day = read_kiosk_day(copy)
    assert (day.session_id, day.animal_folder, day.lab_day, day.kiosk_dir) == (
        manifest.session_id, manifest.animal_folder, DAY2, kiosk.name)


def test_a_failed_copy_leaves_no_session(tmp_path, monkeypatch):
    kiosk, animal, manifest = _setup(tmp_path)
    monkeypatch.setattr("wl_xsavefile.ingest.verify.blake3_file", lambda path: "0" * 64)
    with pytest.raises(ValueError, match=r"blake3"):
        build_day_copy(kiosk, animal, manifest, DAY1, tmp_path)
    parent = day_root(tmp_path, manifest.animal_folder, DAY1)
    assert not (parent / manifest.session_id).exists()
    assert list(parent.glob("*")) == []


def test_an_existing_copy_is_not_rewritten(tmp_path):
    kiosk, animal, manifest = _setup(tmp_path)
    copy = build_day_copy(kiosk, animal, manifest, DAY1, tmp_path)
    os.utime(copy / MANIFEST_FILENAME, (1_000_000, 1_000_000))
    again = build_day_copy(kiosk, animal, manifest, DAY1, tmp_path)
    assert again == copy
    assert (copy / MANIFEST_FILENAME).stat().st_mtime == 1_000_000


def _another_scan_moves_in_first(monkeypatch):
    """`os.rename` as it goes when another scan, building the same day at
    once, moved its own whole copy into place first: the destination is
    there, not empty, by the time this call's part folder is renamed."""
    real = os.rename

    def racing(src, dst):
        shutil.copytree(src, dst)
        (Path(dst) / "from-the-other-scan").write_text("")
        real(src, dst)

    monkeypatch.setattr(os, "rename", racing)


def test_a_copy_another_scan_moved_in_first_is_returned(tmp_path, monkeypatch):
    kiosk, animal, manifest = _setup(tmp_path)
    _another_scan_moves_in_first(monkeypatch)
    copy = build_day_copy(kiosk, animal, manifest, DAY1, tmp_path)
    assert copy == day_root(tmp_path, manifest.animal_folder, DAY1) / manifest.session_id
    assert (copy / "from-the-other-scan").is_file()
    assert [p.name for p in copy.parent.iterdir()] == [manifest.session_id]


def test_any_other_failed_rename_still_raises(tmp_path, monkeypatch):
    kiosk, animal, manifest = _setup(tmp_path)

    def refused(src, dst):
        raise PermissionError(errno.EACCES, "refused", str(dst))

    monkeypatch.setattr(os, "rename", refused)
    with pytest.raises(PermissionError):
        build_day_copy(kiosk, animal, manifest, DAY1, tmp_path)
    assert list(day_root(tmp_path, manifest.animal_folder, DAY1).iterdir()) == []


def test_a_bad_byte_in_the_copy_names_its_mismatches(tmp_path, monkeypatch):
    from wl_xsavefile.ingest.kiosk import CopyMismatch

    kiosk, animal, manifest = _setup(tmp_path)
    _corrupt_the_copied_trials(monkeypatch, "monkA")
    with pytest.raises(CopyMismatch) as raised:
        build_day_copy(kiosk, animal, manifest, DAY1, tmp_path)
    assert [(m.system, m.path, m.problem) for m in raised.value.mismatches] == [("xcon", "trials.jsonl", "blake3")]
    assert isinstance(raised.value, ValueError)


def _corrupt_the_copied_trials(monkeypatch, animal_name):
    """`shutil.copytree` as it goes when a byte changes on the way: the
    animal's `xcon/trials.jsonl` lands in the copy one byte different from
    the file its marker lists, which itself is untouched."""
    real = shutil.copytree

    def copytree(src, dst, *args, **kwargs):
        made = real(src, dst, *args, **kwargs)
        if Path(src).name == "xcon" and Path(src).parent.name == animal_name:
            trials = Path(dst) / "trials.jsonl"
            trials.write_bytes(trials.read_bytes().replace(b"correct", b"CORRECT", 1))
        return made

    monkeypatch.setattr(shutil, "copytree", copytree)


# Monkey A's first day's every trial line refused by its file and carried on
# the session log as a `lane_row` (wl-xcon's `record.LANE_ROW`).
CARRIED_DAY1 = dataclasses.replace(KIOSK_SPEC, carried=(("monkA", 1), ("monkA", 3)))


def test_a_day_whose_trials_were_all_carried_is_still_a_day(tmp_path):
    """The animal's lab days are read by wl-xcon's rule (`whole_lines`): the
    file's rows and the rows the session log carried for it, so a day whose
    only trial lines are on the log still gets its copy."""
    from wl_xsavefile.events.rigtrials import read_rig_trials

    kiosk = write_kiosk_session(tmp_path, CARRIED_DAY1)
    animal = kiosk / "monkA"
    held = {line.split('"lab_day": "')[1][:10] for line in (animal / "xcon" / "trials.jsonl").read_text("utf-8")
            .splitlines() if '"lab_day"' in line}
    assert held == {"2027-03-15"}
    assert lab_days(animal, "monka") == [DAY1, DAY2]
    _, manifest = check_animal(kiosk, animal, verify=True)
    copy = build_day_copy(kiosk, animal, manifest, DAY1, tmp_path)
    assert [trial.number for trial in read_rig_trials(copy, "monka").trials] == [1, 3]


def test_a_torn_trial_line_does_not_stop_the_days_being_read(tmp_path):
    """A process killed mid-write leaves half a line; wl-xcon's rule passes
    over it, and so does the day split, rather than failing the animal."""
    kiosk = write_kiosk_session(tmp_path, KIOSK_SPEC)
    trials = kiosk / "monkA" / "xcon" / "trials.jsonl"
    trials.write_text(trials.read_text("utf-8") + '{"lab_day": "2027-03-16", "trial_nu', encoding="utf-8")
    assert lab_days(kiosk / "monkA", "monka") == [DAY1, DAY2]
