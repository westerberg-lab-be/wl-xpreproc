"""Finding a kiosk's animals and checking each in place (design spec
`2026-12-13-kiosk-intake-design.md` sections 5.2, 5.4 and 6.1-6.2)."""

from __future__ import annotations

import pytest
import yaml

from wl_xsavefile.contracts.kiosk import KIOSK_ANIMALS_DIRNAME, KIOSK_DIRNAME
from wl_xsavefile.contracts.paths import MANIFEST_FILENAME
from wl_xsavefile.ingest.kiosk import animal_dirs, check_animal, kiosk_folders, unlisted_files
from wl_xsavefile.synth.kiosk import KIOSK_SPEC, write_kiosk_session


def _kiosk(tmp_path):
    return write_kiosk_session(tmp_path, KIOSK_SPEC)


def _edit_manifest(animal_dir, **changes):
    path = animal_dir / MANIFEST_FILENAME
    body = yaml.safe_load(path.read_text("utf-8"))
    body.update(changes)
    path.write_text(yaml.safe_dump(body, sort_keys=False), encoding="utf-8")


def test_kiosk_folders_skip_rig_sessions_and_kiosk_animals(tmp_path):
    kiosk = _kiosk(tmp_path)
    # A rig session, even one holding a folder named kiosk/: its own manifest
    # makes it a session, never a kiosk folder.
    rig = tmp_path / "2027-03-14_01"
    (rig / KIOSK_DIRNAME).mkdir(parents=True)
    (rig / MANIFEST_FILENAME).write_text("schema_version: 1\n", encoding="utf-8")
    # The copies' root, and a folder that is neither.
    (tmp_path / KIOSK_ANIMALS_DIRNAME / KIOSK_DIRNAME).mkdir(parents=True)
    (tmp_path / "scratch").mkdir()
    assert kiosk_folders(tmp_path) == [kiosk.resolve()]


def test_kiosk_folders_of_a_missing_root_are_none(tmp_path):
    assert kiosk_folders(tmp_path / "absent") == []


def test_animal_dirs_skip_the_drinker(tmp_path):
    kiosk = _kiosk(tmp_path)
    assert animal_dirs(kiosk) == [kiosk / animal for animal in sorted(KIOSK_SPEC.animals)]


def test_a_ready_animal(tmp_path):
    kiosk = _kiosk(tmp_path)
    check, manifest = check_animal(kiosk, kiosk / "monkA", verify=True)
    assert check == "ready"
    assert manifest is not None and manifest.animal_folder == "monkA"


def test_waiting_without_kiosk_done(tmp_path):
    kiosk = _kiosk(tmp_path)
    (kiosk / KIOSK_DIRNAME / "DONE").unlink()
    assert check_animal(kiosk, kiosk / "monkA", verify=True)[0] == "waiting"


def test_waiting_without_its_own_xcon_done_or_a_listed_systems_marker(tmp_path):
    kiosk = _kiosk(tmp_path)
    (kiosk / "monkA" / "xcon" / "DONE").unlink()
    assert check_animal(kiosk, kiosk / "monkA", verify=True)[0] == "waiting"
    assert check_animal(kiosk, kiosk / "monkB", verify=True)[0] == "ready"
    (kiosk / "syncbox" / "DONE").unlink()
    assert check_animal(kiosk, kiosk / "monkB", verify=True)[0] == "waiting"


def test_an_unreadable_manifest_is_invalid(tmp_path):
    kiosk = _kiosk(tmp_path)
    (kiosk / "monkA" / MANIFEST_FILENAME).write_text("schema_version: [\n", encoding="utf-8")
    check, manifest = check_animal(kiosk, kiosk / "monkA", verify=True)
    assert check[:2] == ("quarantine", "manifest_invalid") and manifest is None


def test_session_id_disagreeing_with_the_kiosk_folder(tmp_path):
    kiosk = _kiosk(tmp_path)
    _edit_manifest(kiosk / "monkA", session_id="2027-03-14_99")
    check, manifest = check_animal(kiosk, kiosk / "monkA", verify=True)
    assert check == ("quarantine", "session_id_mismatch",
                     {"manifest": "2027-03-14_99", "directory": KIOSK_SPEC.session_id})
    assert manifest is not None


def test_animal_folder_disagreeing_with_its_folder(tmp_path):
    kiosk = _kiosk(tmp_path)
    _edit_manifest(kiosk / "monkA", animal_folder="monkB")
    check, _ = check_animal(kiosk, kiosk / "monkA", verify=True)
    assert check[:2] == ("quarantine", "manifest_invalid")
    assert check[2]["animal_folder"] == "monkB"


def test_an_animal_folder_left_unset_is_invalid(tmp_path):
    kiosk = _kiosk(tmp_path)
    _edit_manifest(kiosk / "monkA", animal_folder=None)
    check, _ = check_animal(kiosk, kiosk / "monkA", verify=True)
    assert check[:2] == ("quarantine", "manifest_invalid")
    assert check[2]["animal_folder"] is None


def test_animal_folder_compares_like_subjects(tmp_path):
    kiosk = _kiosk(tmp_path)
    (kiosk / "monkA").rename(kiosk / "monka")
    _edit_manifest(kiosk / "monka", animal_folder="MonkA")
    assert check_animal(kiosk, kiosk / "monka", verify=True)[0] == "ready"


def test_a_changed_shared_byte_is_a_checksum_mismatch(tmp_path):
    kiosk = _kiosk(tmp_path)
    path = kiosk / KIOSK_DIRNAME / "session.jsonl"
    data = bytearray(path.read_bytes())
    data[10] ^= 0x01
    path.write_bytes(bytes(data))
    check, manifest = check_animal(kiosk, kiosk / "monkA", verify=True)
    assert check[:2] == ("quarantine", "checksum_mismatch")
    assert check[2]["mismatches"] == [{"system": "kiosk", "path": "session.jsonl", "problem": "blake3"}]
    assert manifest is not None
    # Unverified, the same folder is ready: the hashes are what found it.
    assert check_animal(kiosk, kiosk / "monkA", verify=False)[0] == "ready"


def test_a_changed_byte_in_its_own_record_is_a_checksum_mismatch(tmp_path):
    kiosk = _kiosk(tmp_path)
    path = kiosk / "monkB" / "xcon" / "trials.jsonl"
    path.write_bytes(path.read_bytes() + b"\n")
    check, _ = check_animal(kiosk, kiosk / "monkB", verify=True)
    assert check[:2] == ("quarantine", "checksum_mismatch")
    assert check[2]["mismatches"] == [{"system": "xcon", "path": "trials.jsonl", "problem": "size"}]
    assert check_animal(kiosk, kiosk / "monkA", verify=True)[0] == "ready"


def test_unlisted_files_names_a_stray(tmp_path):
    kiosk = _kiosk(tmp_path)
    assert unlisted_files(kiosk) == []
    (kiosk / KIOSK_DIRNAME / "notes.txt").write_text("left by staff\n", encoding="utf-8")
    assert unlisted_files(kiosk) == ["kiosk/notes.txt"]


def test_unlisted_files_names_what_a_missing_marker_would_list(tmp_path):
    kiosk = _kiosk(tmp_path)
    (kiosk / "monkB" / "xcon" / "DONE").unlink()
    (kiosk / "stray.txt").write_text("x", encoding="utf-8")
    unlisted = unlisted_files(kiosk)
    assert "stray.txt" in unlisted
    assert "monkB/xcon/trials.jsonl" in unlisted
    assert not [path for path in unlisted if path.startswith(("monkA/", "kiosk/", "syncbox/"))]


def test_a_stray_manifest_outside_an_animal_folder_is_named(tmp_path):
    kiosk = _kiosk(tmp_path)
    (kiosk / KIOSK_DIRNAME / MANIFEST_FILENAME).write_text("x", encoding="utf-8")
    (kiosk / "syncbox" / MANIFEST_FILENAME).write_text("x", encoding="utf-8")
    assert unlisted_files(kiosk) == ["kiosk/session_manifest.yaml", "syncbox/session_manifest.yaml"]


def test_an_unreadable_folder_raises_rather_than_hiding_its_files(tmp_path):
    kiosk = _kiosk(tmp_path)
    hidden = kiosk / KIOSK_DIRNAME / "hidden"
    hidden.mkdir()
    (hidden / "stray.txt").write_text("x", encoding="utf-8")
    hidden.chmod(0)
    try:
        with pytest.raises(OSError):
            unlisted_files(kiosk)
    finally:
        hidden.chmod(0o755)


def test_a_symlink_is_named_never_followed(tmp_path):
    kiosk = _kiosk(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "inside.txt").write_text("x", encoding="utf-8")
    (kiosk / KIOSK_DIRNAME / "linked").symlink_to(elsewhere, target_is_directory=True)
    (kiosk / KIOSK_DIRNAME / "linked.txt").symlink_to(elsewhere / "inside.txt")
    assert unlisted_files(kiosk) == ["kiosk/linked", "kiosk/linked.txt"]


def test_a_shared_folder_holding_a_manifest_is_no_animal(tmp_path):
    kiosk = _kiosk(tmp_path)
    (kiosk / KIOSK_DIRNAME / MANIFEST_FILENAME).write_text("x", encoding="utf-8")
    (kiosk / "syncbox" / MANIFEST_FILENAME).write_text("x", encoding="utf-8")
    assert animal_dirs(kiosk) == [kiosk / animal for animal in sorted(KIOSK_SPEC.animals)]
