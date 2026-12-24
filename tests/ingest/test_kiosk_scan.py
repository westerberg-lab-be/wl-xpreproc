"""The scan takes a kiosk session in, one animal-day at a time (design spec
`2026-12-13-kiosk-intake-design.md` sections 6.1 to 6.4): each animal with a
manifest is checked where it lies, each of its lab days copied under
`kiosk-animals/` and landed as its own session, and an `ingest.KioskCopy` row
says where each came from.

Every test here lands the same synthetic kiosk (`KIOSK_SPEC`) under the same
four keys, in one database shared by the whole suite, so the `kiosk_root`
fixture deletes those four sessions before and after each test: no test sees
another's landing as ALREADY."""

from __future__ import annotations

import datetime
import os
import shutil
from pathlib import Path

import pytest

from wl_xsavefile.contracts.kiosk import KIOSK_ANIMALS_DIRNAME
from wl_xsavefile.contracts.manifest import SessionManifest
from wl_xsavefile.contracts.paths import SessionLayout
from wl_xsavefile.ingest import landing, watcher
from wl_xsavefile.ingest.kiosk import build_day_copy, check_animal, day_root
from wl_xsavefile.ingest.verify import Integrity
from wl_xsavefile.ingest.watcher import Outcome, scan_once
from wl_xsavefile.schema import ingest, pipeline
from wl_xsavefile.synth.kiosk import KIOSK_SPEC, write_kiosk_session
from wl_xsavefile.synth.recipe import CI_RECIPE
from wl_xsavefile.synth.session import generate_session

DAY1, DAY2 = datetime.date(2027, 3, 14), datetime.date(2027, 3, 15)
SID = KIOSK_SPEC.session_id
# Each animal-day's key: the session's own start on its first day (23:58 in
# Brussels, 22:58 UTC), Brussels midnight on the next (23:00 UTC).
DAY_TIMES = {DAY1: datetime.datetime(2027, 3, 14, 22, 58), DAY2: datetime.datetime(2027, 3, 14, 23, 0)}
KEYS = [{"subject": subject, "session_datetime": when}
        for subject in ("monka", "monkb") for when in DAY_TIMES.values()]


def _forget_the_kiosk_sessions() -> None:
    for key in KEYS:
        (pipeline.Session & key).delete(prompt=False)


@pytest.fixture
def kiosk_root(tmp_path, dj_conn, prefix):
    """A storage root holding the synthetic kiosk session, resolved as the scan
    resolves it, so the paths it reports compare equal."""
    ingest.activate(prefix=prefix)
    _forget_the_kiosk_sessions()
    root = tmp_path.resolve()
    kiosk = write_kiosk_session(root, KIOSK_SPEC)
    yield root, kiosk, prefix
    _forget_the_kiosk_sessions()


def _copy(root, animal, day):
    return day_root(root, animal, day) / SID


def _copies(root):
    return {str(_copy(root, animal, day)) for animal in KIOSK_SPEC.animals for day in (DAY1, DAY2)}


def test_each_animal_day_lands_as_its_own_session(kiosk_root):
    root, kiosk, prefix = kiosk_root
    outcomes = scan_once(root, prefix=prefix).outcomes
    assert outcomes == {copy: Outcome.INGESTED for copy in _copies(root)}
    for animal, subject in (("monkA", "monka"), ("monkB", "monkb")):
        for day, when in DAY_TIMES.items():
            key = {"subject": subject, "session_datetime": when}
            assert (ingest.Ingestion & key).fetch1("session_dir") == str(_copy(root, animal, day))
            row = (ingest.KioskCopy & key).fetch1()
            assert (row["kiosk_dir"], row["animal_folder"], row["lab_day"]) == (str(kiosk), animal, day)
            assert isinstance(row["copied_at"], datetime.datetime)
    assert len(ingest.Ingestion & KEYS) == 4
    assert len(ingest.KioskCopy & KEYS) == 4


def test_the_drinker_lands_nothing(kiosk_root):
    root, kiosk, prefix = kiosk_root
    drinker = KIOSK_SPEC.drinker
    outcomes = scan_once(root, prefix=prefix).outcomes
    assert not any(drinker in key for key in outcomes)
    assert not (root / KIOSK_ANIMALS_DIRNAME / drinker).exists()
    assert len(ingest.Ingestion & {"subject": drinker.lower()}) == 0
    assert len(ingest.Quarantine & {"session_dir": str(kiosk / drinker)}) == 0


def test_second_scan_copies_nothing_and_lands_already(kiosk_root):
    root, _kiosk, prefix = kiosk_root
    scan_once(root, prefix=prefix)
    before = sorted(p.relative_to(root).as_posix() for p in (root / KIOSK_ANIMALS_DIRNAME).rglob("*"))
    copied_at = sorted((ingest.KioskCopy & KEYS).to_arrays("copied_at").tolist())
    later = datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=1)

    outcomes = scan_once(root, prefix=prefix, now=later).outcomes

    assert outcomes == {copy: Outcome.ALREADY for copy in _copies(root)}
    after = sorted(p.relative_to(root).as_posix() for p in (root / KIOSK_ANIMALS_DIRNAME).rglob("*"))
    assert after == before
    assert sorted((ingest.KioskCopy & KEYS).to_arrays("copied_at").tolist()) == copied_at
    assert len(ingest.KioskCopy & KEYS) == 4


def test_a_left_part_folder_is_never_a_session(kiosk_root):
    """What a SIGKILL mid-copy leaves: `<dest>.part-<hex>` beside the copy's
    place, holding a whole session, manifest and all. The scan takes only the
    exact `<sid>` folder of a day root, never a part folder."""
    root, kiosk, prefix = kiosk_root
    # A whole copy of monkA's first day, renamed to the part folder a kill
    # leaves: everything there but the final `os.rename`.
    animal = kiosk / "monkA"
    _status, manifest = check_animal(kiosk, animal, verify=True)
    built = build_day_copy(kiosk, animal, manifest, DAY1, root)
    part = built.with_name(f"{SID}.part-0123456789abcdef")
    os.rename(built, part)
    assert (part / "session_manifest.yaml").is_file()

    outcomes = scan_once(root, prefix=prefix).outcomes

    assert str(part) not in outcomes
    assert not any(".part-" in key for key in outcomes)
    assert outcomes == {copy: Outcome.INGESTED for copy in _copies(root)}
    assert len(ingest.Ingestion & {"session_dir": str(part)}) == 0
    assert len(ingest.Quarantine & {"session_dir": str(part)}) == 0
    assert (ingest.Ingestion & KEYS[0]).fetch1("session_dir") == str(_copy(root, "monkA", DAY1))


def _break_monka_by_a_changed_byte(kiosk):
    trials = kiosk / "monkA" / "xcon" / "trials.jsonl"
    trials.write_bytes(trials.read_bytes().replace(b"correct", b"CORRECT", 1))
    return "checksum_mismatch"


def _break_monka_by_a_failing_copy(kiosk, patch):
    real = watcher.build_day_copy

    def failing(kiosk_dir, animal_dir, *args, **kwargs):
        if animal_dir.name == "monkA":
            raise OSError("disk went away mid-copy")
        return real(kiosk_dir, animal_dir, *args, **kwargs)

    patch.setattr(watcher, "build_day_copy", failing)
    return "unexpected_failure"


@pytest.mark.parametrize("how", ["changed_byte", "failing_copy"])
def test_a_quarantined_animal_does_not_stop_the_other(kiosk_root, monkeypatch, how):
    root, kiosk, prefix = kiosk_root
    if how == "changed_byte":
        reason = _break_monka_by_a_changed_byte(kiosk)
    else:
        reason = _break_monka_by_a_failing_copy(kiosk, monkeypatch)

    outcomes = scan_once(root, prefix=prefix).outcomes

    animal = kiosk / "monkA"
    assert outcomes[str(animal)] is Outcome.QUARANTINED
    assert (ingest.Quarantine & {"session_dir": str(animal)}).fetch1("reason") == reason
    assert not (root / KIOSK_ANIMALS_DIRNAME / "monkA").exists()
    assert len(ingest.Ingestion & {"subject": "monka"} & KEYS) == 0
    for day in (DAY1, DAY2):
        assert outcomes[str(_copy(root, "monkB", day))] is Outcome.INGESTED
    assert len(ingest.KioskCopy & {"subject": "monkb"} & KEYS) == 2


def test_an_animal_folder_too_long_to_record_is_quarantined_by_name(kiosk_root):
    """An animal folder name longer than `ingest.KioskCopy.animal_folder`
    holds (64 characters) is refused before anything lands, by a named
    reason, never left to the database to reject after the copy has landed
    (the review's M6). The other animal lands as ever."""
    import yaml

    from wl_xsavefile.contracts.paths import MANIFEST_FILENAME

    root, kiosk, prefix = kiosk_root
    name = "monkA" + "x" * 60
    animal = kiosk / name
    (kiosk / "monkA").rename(animal)
    manifest = animal / MANIFEST_FILENAME
    body = yaml.safe_load(manifest.read_text("utf-8"))
    body["animal_folder"] = name
    manifest.write_text(yaml.safe_dump(body, sort_keys=False), encoding="utf-8")

    outcomes = scan_once(root, prefix=prefix).outcomes

    assert outcomes[str(animal)] is Outcome.QUARANTINED
    row = (ingest.Quarantine & {"session_dir": str(animal)}).fetch1()
    assert row["reason"] == "manifest_invalid"
    assert row["detail"] == {"animal_folder": name,
                             "error": "animal_folder is 65 characters, more than the 64 a kiosk copy's record holds"}
    assert not (root / KIOSK_ANIMALS_DIRNAME / name).exists()
    assert len(ingest.Ingestion & {"subject": "monka"} & KEYS) == 0
    for day in (DAY1, DAY2):
        assert outcomes[str(_copy(root, "monkB", day))] is Outcome.INGESTED


def test_an_animal_still_waiting_is_deferred(kiosk_root):
    root, kiosk, prefix = kiosk_root
    (kiosk / "monkA" / "xcon" / "DONE").unlink()

    outcomes = scan_once(root, prefix=prefix).outcomes

    assert outcomes[str(kiosk / "monkA")] is Outcome.DEFERRED
    assert not (root / KIOSK_ANIMALS_DIRNAME / "monkA").exists()
    assert len(ingest.Quarantine & {"session_dir": str(kiosk / "monkA")}) == 0
    assert outcomes[str(_copy(root, "monkB", DAY1))] is Outcome.INGESTED


def test_tight_scratch_refuses_and_copies_nothing(kiosk_root, monkeypatch):
    root, kiosk, prefix = kiosk_root
    monkeypatch.setattr(watcher, "scratch_headroom", lambda path: (0, False))

    outcomes = scan_once(root, prefix=prefix).outcomes

    assert outcomes == {str(kiosk / animal): Outcome.REFUSED for animal in KIOSK_SPEC.animals}
    assert not (root / KIOSK_ANIMALS_DIRNAME).exists()
    assert len(ingest.Ingestion & KEYS) == 0
    assert len(ingest.KioskCopy & KEYS) == 0


def test_a_rig_session_beside_a_kiosk_lands_as_before(kiosk_root):
    root, _kiosk, prefix = kiosk_root
    recipe = CI_RECIPE.model_copy(update={"subject": "kioskrig"})
    (pipeline.Session & {"subject": "kioskrig"}).delete(prompt=False)
    generate_session(root, recipe)
    rig = str(SessionLayout(root, recipe.session_id).dir)

    outcomes = scan_once(root, prefix=prefix).outcomes

    assert outcomes == {rig: Outcome.INGESTED, **{copy: Outcome.INGESTED for copy in _copies(root)}}
    row = (ingest.Ingestion & {"session_dir": rig}).fetch1()
    assert row["subject"] == "kioskrig"
    assert len(ingest.KioskCopy & {"subject": "kioskrig"}) == 0
    (pipeline.Session & {"subject": "kioskrig"}).delete(prompt=False)


def test_a_row_a_crash_left_unwritten_is_written_by_the_next_scan(kiosk_root):
    """A kill between a copy's landing and its `KioskCopy` row: the next scan
    finds the copy ALREADY landed from that folder and writes the row, so the
    kiosk folder is not kept for good over a missing row."""
    root, kiosk, prefix = kiosk_root
    scan_once(root, prefix=prefix)
    (ingest.KioskCopy & KEYS[0]).delete_quick()

    outcomes = scan_once(root, prefix=prefix).outcomes

    assert outcomes[str(_copy(root, "monkA", DAY1))] is Outcome.ALREADY
    assert (ingest.KioskCopy & KEYS[0]).fetch1("kiosk_dir") == str(kiosk)


def test_a_key_another_folder_landed_is_never_claimed(kiosk_root):
    """A session landed under a copy's key from some other folder: the copy is
    ALREADY, and no `KioskCopy` row says it came from the kiosk."""
    root, _kiosk, prefix = kiosk_root
    landing.land_session(
        SessionLayout(root, "elsewhere"),
        SessionManifest.from_yaml((root / SID / "monkA" / "session_manifest.yaml").read_text("utf-8")),
        {}, Integrity.SKIPPED, "0" * 64, prefix=prefix)

    outcomes = scan_once(root, prefix=prefix).outcomes

    assert outcomes[str(_copy(root, "monkA", DAY1))] is Outcome.ALREADY
    assert len(ingest.KioskCopy & KEYS[0]) == 0
    assert len(ingest.KioskCopy & KEYS[1]) == 1


def test_a_landed_animal_is_not_hashed_again(kiosk_root, monkeypatch):
    """Once every day is copied, the kiosk folder's files are not hashed on
    each later scan, and a byte changed in them then holds nothing back."""
    root, kiosk, prefix = kiosk_root
    scan_once(root, prefix=prefix)
    _break_monka_by_a_changed_byte(kiosk)
    from wl_xsavefile.ingest import kiosk as kiosk_module

    hashed = []
    real = kiosk_module._check_files
    monkeypatch.setattr(kiosk_module, "_check_files", lambda *args: hashed.append(args) or real(*args))

    outcomes = scan_once(root, prefix=prefix).outcomes

    assert outcomes == {copy: Outcome.ALREADY for copy in _copies(root)}
    assert hashed == []
    assert len(ingest.Quarantine & {"session_dir": str(kiosk / "monkA")}) == 0


def test_overlapping_scans_quarantine_nothing(kiosk_root, monkeypatch):
    """Another scan, building the same day at once, moves its copy into place
    first: this scan lands that copy, and quarantines nothing."""
    root, kiosk, prefix = kiosk_root
    real = os.rename
    raced = []

    def racing(src, dst):
        if ".part-" in str(src) and not raced:
            raced.append(dst)
            shutil.copytree(src, dst)
        real(src, dst)

    monkeypatch.setattr(os, "rename", racing)

    outcomes = scan_once(root, prefix=prefix).outcomes

    assert raced
    assert outcomes == {copy: Outcome.INGESTED for copy in _copies(root)}
    assert len(ingest.Quarantine & [{"session_dir": str(kiosk / animal)} for animal in KIOSK_SPEC.animals]) == 0
    assert list(root.glob(f"{KIOSK_ANIMALS_DIRNAME}/*/*/*.part-*")) == []


@pytest.mark.parametrize("verify", [True, False])
def test_a_bad_byte_in_a_copy_is_a_checksum_mismatch(kiosk_root, monkeypatch, verify):
    """A byte that changes between the kiosk folder and its copy refuses the
    copy as `checksum_mismatch`, naming the file, with `--no-verify` too: the
    copy's check is what keeps a changed shared file out of every animal's
    session, so it is never skipped."""
    root, kiosk, prefix = kiosk_root
    real = shutil.copytree

    def copytree(src, dst, *args, **kwargs):
        made = real(src, dst, *args, **kwargs)
        if Path(src).name == "xcon" and Path(src).parent.name == "monkA":
            trials = Path(dst) / "trials.jsonl"
            trials.write_bytes(trials.read_bytes().replace(b"correct", b"CORRECT", 1))
        return made

    monkeypatch.setattr(shutil, "copytree", copytree)

    outcomes = scan_once(root, prefix=prefix, verify=verify).outcomes

    animal = kiosk / "monkA"
    assert outcomes[str(animal)] is Outcome.QUARANTINED
    row = (ingest.Quarantine & {"session_dir": str(animal)}).fetch1()
    assert row["reason"] == "checksum_mismatch"
    assert [(m["system"], m["path"], m["problem"]) for m in row["detail"]["mismatches"]] == [
        ("xcon", "trials.jsonl", "blake3")]
    # Its day roots may be made; no copy and no part folder is left in one.
    assert list(root.glob(f"{KIOSK_ANIMALS_DIRNAME}/monkA/*/*")) == []
    for day in (DAY1, DAY2):
        assert outcomes[str(_copy(root, "monkB", day))] is Outcome.INGESTED


def test_a_day_whose_trials_were_all_carried_lands(kiosk_root):
    """monkA's first day's trial lines are all on the session log (`lane_row`),
    none in its file: that day is still copied and landed, never counted as
    copied for want of a line."""
    import dataclasses

    from wl_xsavefile.events.rigtrials import read_rig_trials

    root, kiosk, prefix = kiosk_root
    shutil.rmtree(kiosk)
    write_kiosk_session(root, dataclasses.replace(KIOSK_SPEC, carried=(("monkA", 1), ("monkA", 3))))

    outcomes = scan_once(root, prefix=prefix).outcomes

    assert outcomes == {copy: Outcome.INGESTED for copy in _copies(root)}
    assert (ingest.Ingestion & KEYS[0]).fetch1("session_dir") == str(_copy(root, "monkA", DAY1))
    assert [trial.number for trial in read_rig_trials(_copy(root, "monkA", DAY1), "monka").trials] == [1, 3]
