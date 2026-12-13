"""One kiosk animal's lab days, each copied whole into a session of its own
(design spec `2026-12-13-kiosk-intake-design.md` sections 5.3 and 6.3)."""

from __future__ import annotations

import datetime
import os

import pytest

from wl_xpreproc.contracts.kiosk import (
    KIOSK_ANIMALS_DIRNAME,
    KIOSK_DAY_FILENAME,
    LAB_ZONE,
    XCON_MANIFEST_COPY,
    read_kiosk_day,
)
from wl_xpreproc.contracts.manifest import SessionManifest
from wl_xpreproc.contracts.paths import MANIFEST_FILENAME
from wl_xpreproc.ingest.kiosk import build_day_copy, check_animal, day_root, lab_days
from wl_xpreproc.synth.kiosk import KIOSK_SPEC, write_kiosk_session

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
    monkeypatch.setattr("wl_xpreproc.ingest.verify.blake3_file", lambda path: "0" * 64)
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
