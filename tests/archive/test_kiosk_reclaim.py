"""Freeing a kiosk session folder (design spec
`2026-12-13-kiosk-intake-design.md` section 6.11): only once every animal-day
copied from it is archived and verified, and never while any file in it is in
no archived, verified copy.

Every test lands the synthetic kiosk (`KIOSK_SPEC`, or the same without its
drinker) under the four keys `tests/ingest/test_kiosk_scan.py` lands it under,
in the database the whole suite shares, so the fixture deletes those sessions
before and after each test. A day copy is made ready to free as
`tests/cli/test_reclaim_and_rehydrate.py::_ready` makes a rig session ready:
archived by `wlxsf archive`, its timing resolved, and forced, since no
canonical NWB is built here.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from tests.cli.test_reclaim_and_rehydrate import _timing, _verdict
from tests.ingest.test_kiosk_scan import DAY1, DAY2, DAY_TIMES, KEYS, _forget_the_kiosk_sessions
from wl_xsavefile.cli.main import main
from wl_xsavefile.contracts.kiosk import KIOSK_ANIMALS_DIRNAME
from wl_xsavefile.ingest.kiosk import day_root
from wl_xsavefile.ingest.watcher import scan_once
from wl_xsavefile.schema import archive, ingest
from wl_xsavefile.synth.kiosk import KIOSK_SPEC, write_kiosk_session

SID = KIOSK_SPEC.session_id
NO_DRINKER = dataclasses.replace(KIOSK_SPEC, drinker=None)
SUBJECTS = {"monkA": "monka", "monkB": "monkb"}


def _key(animal, day):
    return {"subject": SUBJECTS[animal], "session_datetime": DAY_TIMES[day]}


def _files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@pytest.fixture
def kiosk(tmp_path, dj_conn, prefix):
    """Factory: the synthetic kiosk written under a scratch root and scanned,
    so each animal-day is copied and landed. Returns `(root, kiosk_dir,
    nas_root)`; the share is a sibling of the scratch root, as a real share is
    never under scratch."""
    archive.activate(prefix=prefix)
    ingest.activate(prefix=prefix)
    _forget_the_kiosk_sessions()
    made = []

    def _make(spec=NO_DRINKER, before_scan=None):
        root = (tmp_path / "scratch").resolve()
        root.mkdir()
        kiosk_dir = write_kiosk_session(root, spec)
        if before_scan is not None:
            before_scan(kiosk_dir)
        scan_once(root, prefix=prefix)
        nas_root = tmp_path.resolve() / "nas"
        nas_root.mkdir()
        (nas_root / ".wlxsf-archive-share").touch()  # `archive/stage.py::SHARE_MARKER`
        made.append(kiosk_dir)
        return root, kiosk_dir, nas_root

    yield _make
    _forget_the_kiosk_sessions()
    for kiosk_dir in made:
        (archive.KioskReclamation & {"kiosk_dir": str(kiosk_dir)}).delete_quick()
        (archive.KioskLeftoverVerification & {"kiosk_dir": str(kiosk_dir)}).delete_quick()
        (archive.KioskLeftoverArtifact & {"kiosk_dir": str(kiosk_dir)}).delete_quick()


def _copy(root, animal, day):
    return day_root(root, animal, day) / SID


def _archive(root, nas_root, animal, day, prefix):
    code = main(["archive", "--session", str(_copy(root, animal, day)), "--nas-root", str(nas_root),
                 "--host", "vault", "--share", "cold", "--prefix", prefix])
    assert code == 0


def _ready(root, nas_root, animal, day, prefix):
    """One animal-day archived, timed and forced: what `free_session` needs."""
    _archive(root, nas_root, animal, day, prefix)
    key = _key(animal, day)
    _timing(key, prefix, tier="A")
    _verdict(key, "force", hour=11, prefix=prefix)


def _all_ready(root, nas_root, prefix, *, but=()):
    for animal in SUBJECTS:
        for day in (DAY1, DAY2):
            if (animal, day) not in but:
                _ready(root, nas_root, animal, day, prefix)


def _refused_and_untouched(kiosk_dir, nas_root, prefix):
    """`free_kiosk` refuses, the kiosk folder is as it was, and nothing is
    recorded. Returns the refusal's message."""
    from wl_xsavefile.archive.kiosk import free_kiosk
    from wl_xsavefile.archive.scratch import Refused

    before = _files(kiosk_dir)
    with pytest.raises(Refused) as refused:
        free_kiosk(kiosk_dir, nas_root=nas_root, prefix=prefix, freed_by="person")
    assert _files(kiosk_dir) == before
    assert len(archive.KioskReclamation & {"kiosk_dir": str(kiosk_dir)}) == 0
    assert not (kiosk_dir.parent / f".{kiosk_dir.name}.reclaiming").exists()
    return str(refused.value)


# -- the archive keeps each lab day of an animal apart -------------------------


def test_each_lab_day_of_an_animal_archives_to_its_own_artifact(kiosk, prefix):
    """Both of an animal's day copies are folders named by the kiosk's session
    id, so an artifact named by the folder alone would put the second day over
    the first, and the first day's row would describe the second day's bytes."""
    from wl_xsavefile.archive.proof import prove_artifact
    from wl_xsavefile.archive.scratch import recorded_artifact, recorded_digests

    root, _kiosk_dir, nas_root = kiosk()
    _archive(root, nas_root, "monkA", DAY1, prefix)
    _archive(root, nas_root, "monkA", DAY2, prefix)

    paths = {day: (archive.ArchiveArtifact & _key("monkA", day)).fetch1("archive_path") for day in (DAY1, DAY2)}
    assert paths[DAY1] != paths[DAY2]
    for day in (DAY1, DAY2):
        artifact, digest = recorded_artifact(_key("monkA", day), nas_root, prefix=prefix)
        proof = prove_artifact(artifact, digest, recorded_digests(_key("monkA", day), prefix=prefix))
        assert proof.passed, proof.reason


def test_a_day_copys_kiosk_folder_is_verified_against_its_marker(kiosk, prefix):
    """The copy holds the kiosk's shared `kiosk/` with its `DONE`, as it holds
    each system's: archiving verifies its files against that marker, so what
    the archive recorded of them is what freeing the kiosk folder compares."""
    from wl_xsavefile.archive.scratch import recorded_digests
    from wl_xsavefile.contracts.done import blake3_file

    root, kiosk_dir, nas_root = kiosk()
    _archive(root, nas_root, "monkB", DAY1, prefix)

    recorded = recorded_digests(_key("monkB", DAY1), prefix=prefix)
    shared = sorted(p.relative_to(kiosk_dir).as_posix() for p in (kiosk_dir / "kiosk").rglob("*")
                    if p.is_file() and p.name != "DONE")
    assert shared and all(recorded.get(path) == blake3_file(kiosk_dir / path) for path in shared)


def test_a_day_copy_whose_kiosk_file_no_longer_matches_its_marker_is_not_archived(kiosk, prefix):
    """A byte of the copy's `kiosk/` changed after it landed: archiving
    refuses, and no row says the copy is archived or verified."""
    root, _kiosk_dir, nas_root = kiosk()
    words = _copy(root, "monkA", DAY1) / "kiosk" / "words.jsonl"
    words.write_bytes(words.read_bytes()[:-2] + b"9\n")

    code = main(["archive", "--session", str(_copy(root, "monkA", DAY1)), "--nas-root", str(nas_root),
                 "--host", "vault", "--share", "cold", "--prefix", prefix])

    assert code == 1
    assert len(archive.ArchiveArtifact & _key("monkA", DAY1)) == 0
    assert len(archive.ArchiveVerification & _key("monkA", DAY1)) == 0


# -- what keeps the kiosk folder ------------------------------------------------


def test_kept_while_an_animal_day_is_unarchived(kiosk, prefix):
    from wl_xsavefile.archive.kiosk import kiosk_blockers

    root, kiosk_dir, nas_root = kiosk()
    _all_ready(root, nas_root, prefix, but={("monkB", DAY2)})

    blockers = kiosk_blockers(kiosk_dir, prefix=prefix)

    assert len(blockers) == 1
    assert "monkB" in blockers[0] and "2027-03-15" in blockers[0] and "artifact_present" in blockers[0]
    assert _refused_and_untouched(kiosk_dir, nas_root, prefix) == blockers[0]


def test_kept_while_an_animal_is_quarantined(kiosk, prefix):
    def change_a_byte(kiosk_dir):
        trials = kiosk_dir / "monkA" / "xcon" / "trials.jsonl"
        trials.write_bytes(trials.read_bytes().replace(b"correct", b"CORRECT", 1))

    from wl_xsavefile.archive.kiosk import kiosk_blockers

    root, kiosk_dir, nas_root = kiosk(before_scan=change_a_byte)
    assert not (root / KIOSK_ANIMALS_DIRNAME / "monkA").exists()
    for day in (DAY1, DAY2):
        _ready(root, nas_root, "monkB", day, prefix)

    blockers = kiosk_blockers(kiosk_dir, prefix=prefix)

    assert blockers[0] == "monkA is quarantined (checksum_mismatch), so no day of it is copied"
    assert any(b.startswith("monkA/: ") and "in no archived, verified copy" in b for b in blockers)
    assert _refused_and_untouched(kiosk_dir, nas_root, prefix) == blockers[0]


def test_a_quarantine_superseded_by_every_day_landing_after_it_keeps_nothing(kiosk, prefix):
    """A quarantine row is history and stays (the final review's I1, the
    controller's ruling): it keeps the folder only while it is the animal's
    latest outcome. Once the cause is cleared and every lab day has landed
    after it, the folder is freed, and the report no longer calls the animal
    quarantined."""
    import datetime

    from wl_xsavefile.archive.kiosk import free_kiosk, kiosk_blockers
    from wl_xsavefile.cli.report import _kiosk_folder_lines

    original = {}

    def change_a_byte(kiosk_dir):
        trials = kiosk_dir / "monkA" / "xcon" / "trials.jsonl"
        original["bytes"] = trials.read_bytes()
        trials.write_bytes(original["bytes"].replace(b"correct", b"CORRECT", 1))

    root, kiosk_dir, nas_root = kiosk(before_scan=change_a_byte)
    assert len(ingest.Quarantine & {"session_dir": str(kiosk_dir / "monkA")}) == 1
    (kiosk_dir / "monkA" / "xcon" / "trials.jsonl").write_bytes(original["bytes"])
    scan_once(root, prefix=prefix, now=datetime.datetime.now(datetime.UTC) + datetime.timedelta(minutes=1))
    assert len(ingest.Quarantine & {"session_dir": str(kiosk_dir / "monkA")}) == 1  # history, kept
    _all_ready(root, nas_root, prefix)

    assert kiosk_blockers(kiosk_dir, prefix=prefix) == []
    assert not any("quarantined" in line for line in _kiosk_folder_lines(root, prefix=prefix))
    assert free_kiosk(kiosk_dir, nas_root=nas_root, prefix=prefix, freed_by="person") > 0


def test_a_quarantine_after_some_days_landed_still_keeps_the_folder(kiosk, prefix):
    """A quarantine newer than every landing is the animal's latest outcome,
    so it still keeps the folder and is named, even with every day landed."""
    import datetime

    from wl_xsavefile.archive.kiosk import kiosk_blockers
    from wl_xsavefile.ingest import landing

    root, kiosk_dir, nas_root = kiosk()
    _all_ready(root, nas_root, prefix)
    landing.quarantine(str(kiosk_dir / "monkA"), reason="unexpected_failure", detail={"error": "a read failed"},
                       prefix=prefix,
                       now=datetime.datetime.now(datetime.UTC) + datetime.timedelta(minutes=1))
    try:
        blockers = kiosk_blockers(kiosk_dir, prefix=prefix)
    finally:
        (ingest.Quarantine & {"session_dir": str(kiosk_dir / "monkA")}).delete_quick()

    assert blockers == ["monkA was quarantined (unexpected_failure) after its last lab day landed, "
                        "and nothing on record has superseded it"]


def test_an_animal_with_a_manifest_and_no_trial_lines_blocks_freeing(kiosk, prefix):
    """Task 4's ruling: an animal with a manifest whose lab days have no copy
    keeps the kiosk folder, even one with no trial line at all, or its `xcon/`
    would be freed without ever landing."""
    from wl_xsavefile.archive.kiosk import kiosk_blockers
    from wl_xsavefile.synth.session import write_done_marker

    root, kiosk_dir, nas_root = kiosk()
    _all_ready(root, nas_root, prefix)
    lone = kiosk_dir / "monkD"
    (lone / "xcon").mkdir(parents=True)
    (lone / "xcon" / "notes.txt").write_text("arrived, never worked\n", encoding="utf-8")
    write_done_marker(lone / "xcon", "xcon", KIOSK_SPEC.started_at)
    manifest = (kiosk_dir / "monkA" / "session_manifest.yaml").read_text(encoding="utf-8")
    (lone / "session_manifest.yaml").write_text(manifest.replace("monkA", "monkD"), encoding="utf-8")

    blockers = kiosk_blockers(kiosk_dir, prefix=prefix)

    assert blockers[0] == "monkD has a manifest and no trial line, so no day of it is copied"
    assert _refused_and_untouched(kiosk_dir, nas_root, prefix) == blockers[0]


def test_an_unlisted_file_is_reported_and_blocks_freeing(kiosk, prefix):
    from wl_xsavefile.archive.kiosk import kiosk_blockers
    from wl_xsavefile.cli.report import _kiosk_folder_lines, build_report

    root, kiosk_dir, nas_root = kiosk()
    _all_ready(root, nas_root, prefix)
    (kiosk_dir / "kiosk" / "stray.txt").write_text("no marker lists me\n", encoding="utf-8")

    blockers = kiosk_blockers(kiosk_dir, prefix=prefix)

    assert blockers == ["1 file(s) no marker lists: kiosk/stray.txt"]
    assert _refused_and_untouched(kiosk_dir, nas_root, prefix) == blockers[0]
    assert _kiosk_folder_lines(root, prefix=prefix) == [
        f"- `{SID}` — waits on: 1 file(s) no marker lists: kiosk/stray.txt"]
    body = build_report(root, prefix=prefix)
    assert "## Kiosk folders awaiting freeing — 1" in body
    assert f"- `{SID}` — waits on: 1 file(s) no marker lists: kiosk/stray.txt" in body


def test_a_drinkers_doses_block_freeing(kiosk, prefix):
    """The drinker lands nothing, so its `doses.jsonl` is in no copy, and the
    kiosk folder is not freed with it until the leftovers archive holds it
    (the user's decision, "Archive it apart")."""
    from wl_xsavefile.archive.kiosk import kiosk_blockers

    root, kiosk_dir, nas_root = kiosk(spec=KIOSK_SPEC)
    _all_ready(root, nas_root, prefix)
    said = ("a drinker's doses (monkC) are in no archive yet: the daemon archives the kiosk folder's leftovers "
            "once every animal-day copied from it is archived")

    assert kiosk_blockers(kiosk_dir, prefix=prefix) == [said]
    assert _refused_and_untouched(kiosk_dir, nas_root, prefix) == said


# -- the leftovers: files no day copy carries, archived apart --------------------


def _leftovers(nas_root, prefix):
    """The daemon's leftovers stage, as `run_once` runs it after archiving."""
    from wl_xsavefile import daemon

    return daemon._kiosk_leftovers_stage(nas_root, "vault", "cold", prefix=prefix)


def test_a_drinkers_doses_are_freed_once_the_leftovers_archive_holds_them(kiosk, prefix):
    """The user's decision on the drinker, "Archive it apart": one small
    archive per kiosk session of exactly the files no day copy carries, in
    the archive's own format and verified as it is, at `_kiosk/<kiosk
    session>.zarr` on the share; each file recorded by path and BLAKE3. The
    daemon makes it once every day copy is archived, and the kiosk folder is
    then freed, the archive proven first."""
    from wl_xsavefile.archive.kiosk import free_kiosk, kiosk_blockers
    from wl_xsavefile.archive.proof import prove_artifact
    from wl_xsavefile.contracts.done import blake3_file

    root, kiosk_dir, nas_root = kiosk(spec=KIOSK_SPEC)
    _all_ready(root, nas_root, prefix, but={("monkB", DAY2)})
    assert _leftovers(nas_root, prefix) == (0, [])  # a day copy is not archived yet
    _ready(root, nas_root, "monkB", DAY2, prefix)

    assert _leftovers(nas_root, prefix) == (1, [])

    row = (archive.KioskLeftoverArtifact & {"kiosk_dir": str(kiosk_dir)}).fetch1()
    assert (row["archive_host"], row["archive_share"], row["archive_path"]) == ("vault", "cold", f"_kiosk/{SID}.zarr")
    files = {r["relative_path"]: r["expected_blake3"]
             for r in (archive.KioskLeftoverVerification & {"kiosk_dir": str(kiosk_dir)}).to_dicts()}
    assert set(files) == {"monkC/xcon/doses.jsonl", "monkC/xcon/DONE"}
    assert all(files[path] == blake3_file(kiosk_dir / path) for path in files)
    assert prove_artifact(nas_root / row["archive_path"], row["manifest_digest"], files).passed
    assert _leftovers(nas_root, prefix) == (0, [])  # made once
    assert kiosk_blockers(kiosk_dir, prefix=prefix) == []

    assert free_kiosk(kiosk_dir, nas_root=nas_root, prefix=prefix, freed_by="person") > 0
    assert not kiosk_dir.exists()


def test_a_leftover_changed_after_its_archive_blocks_freeing(kiosk, prefix):
    root, kiosk_dir, nas_root = kiosk(spec=KIOSK_SPEC)
    _all_ready(root, nas_root, prefix)
    assert _leftovers(nas_root, prefix) == (1, [])
    doses = kiosk_dir / "monkC" / "xcon" / "doses.jsonl"
    doses.write_bytes(doses.read_bytes() + b"\n")

    blockers = kiosk_blockers_of(kiosk_dir, prefix)

    assert blockers == ["monkC/: 1 file(s) differ from what their archived copies recorded: monkC/xcon/doses.jsonl"]
    assert _refused_and_untouched(kiosk_dir, nas_root, prefix) == blockers[0]


def test_a_leftovers_archive_changed_on_the_share_refuses_freeing(kiosk, prefix):
    """`free_kiosk` proves the leftovers archive on the share before deleting,
    as it proves each copy's."""
    root, kiosk_dir, nas_root = kiosk(spec=KIOSK_SPEC)
    _all_ready(root, nas_root, prefix)
    assert _leftovers(nas_root, prefix) == (1, [])
    from wl_xsavefile.archive.stage import SENTINEL_NAME

    (nas_root / "_kiosk" / f"{SID}.zarr" / SENTINEL_NAME).unlink()

    assert kiosk_blockers_of(kiosk_dir, prefix) == []
    assert "sentinel" in _refused_and_untouched(kiosk_dir, nas_root, prefix)


def test_a_lane_animals_folder_without_its_manifest_blocks_and_is_not_archived_apart(kiosk, prefix):
    """Only a drinker by wl-xcon's own record is archived apart: an animal on
    the kiosk's group (its `opened` row's `enrolled`) that no `lane_opened` row names, whose folder
    holds its doses alone. An animal with a lane whose manifest is missing
    is not one: its days cannot land, so it keeps the kiosk folder, named,
    and nothing of it goes into the leftovers archive (the controller's
    ruling on the re-review's N1)."""
    from wl_xsavefile.archive.kiosk import kiosk_blockers
    from wl_xsavefile.contracts.paths import MANIFEST_FILENAME

    root, kiosk_dir, nas_root = kiosk(before_scan=lambda folder: (folder / "monkB" / MANIFEST_FILENAME).unlink())
    assert (kiosk_dir / "monkB" / "xcon" / "trials.jsonl").is_file()
    for day in (DAY1, DAY2):
        _ready(root, nas_root, "monkA", day, prefix)

    assert _leftovers(nas_root, prefix) == (0, [])

    assert len(archive.KioskLeftoverArtifact & {"kiosk_dir": str(kiosk_dir)}) == 0
    assert not (nas_root / "_kiosk").exists()
    said = ("monkB has an xcon/ and no manifest, and the kiosk's session log does not name it an animal with no "
            "lane: none of its days can land")
    assert kiosk_blockers(kiosk_dir, prefix=prefix) == [said]
    assert _refused_and_untouched(kiosk_dir, nas_root, prefix) == said


def test_the_leftovers_archive_refuses_a_path_a_session_archive_owns(kiosk, prefix):
    """`_kiosk/<kiosk session>.zarr` shares the share's namespace with
    `<subject>/<sid>.zarr`: a session archive recorded at that path is never
    deleted or replaced by the leftovers archive (the re-review's N2)."""
    from wl_xsavefile.archive.kiosk import archive_leftovers
    from wl_xsavefile.archive.scratch import Refused

    root, kiosk_dir, nas_root = kiosk(spec=KIOSK_SPEC)
    _all_ready(root, nas_root, prefix)
    owned = nas_root / "_kiosk" / f"{SID}.zarr"
    owned.mkdir(parents=True)
    (owned / "held").write_text("a verified session archive's bytes", encoding="utf-8")
    key = _key("monkA", DAY1)
    archive.ArchiveArtifact.update1({**key, "archive_path": f"_kiosk/{SID}.zarr"})
    before = _files(owned)

    with pytest.raises(Refused, match="ArchiveArtifact"):
        archive_leftovers(kiosk_dir, nas_root, "vault", "cold", prefix=prefix)

    assert _files(owned) == before
    assert len(archive.KioskLeftoverArtifact & {"kiosk_dir": str(kiosk_dir)}) == 0


def kiosk_blockers_of(kiosk_dir, prefix):
    from wl_xsavefile.archive.kiosk import kiosk_blockers

    return kiosk_blockers(kiosk_dir, prefix=prefix)


def test_a_byte_changed_after_the_copies_landed_blocks_freeing(kiosk, prefix):
    """The copies were checked as they were made; the kiosk folder's bytes are
    looked at again only when freeing (Task 4's ruling)."""
    from wl_xsavefile.archive.kiosk import kiosk_blockers

    root, kiosk_dir, nas_root = kiosk()
    _all_ready(root, nas_root, prefix)
    words = kiosk_dir / "kiosk" / "words.jsonl"
    words.write_bytes(words.read_bytes()[:-2] + b"9\n")

    blockers = kiosk_blockers(kiosk_dir, prefix=prefix)

    assert blockers == ["kiosk/: 1 file(s) differ from what their archived copies recorded: kiosk/words.jsonl"]
    assert _refused_and_untouched(kiosk_dir, nas_root, prefix) == blockers[0]


def test_a_changed_manifest_is_refused_against_the_archive(kiosk, prefix):
    """An animal's manifest is named by no marker, so no recorded digest
    holds it: `free_kiosk` compares it with the copy's archived copy of it."""
    from wl_xsavefile.archive.kiosk import kiosk_blockers

    root, kiosk_dir, nas_root = kiosk()
    _all_ready(root, nas_root, prefix)
    manifest = kiosk_dir / "monkB" / "session_manifest.yaml"
    manifest.write_bytes(manifest.read_bytes() + b"# edited after landing\n")

    assert kiosk_blockers(kiosk_dir, prefix=prefix) == []
    refusal = _refused_and_untouched(kiosk_dir, nas_root, prefix)
    assert "monkB/session_manifest.yaml" in refusal and "archive" in refusal


# -- freeing --------------------------------------------------------------------


def test_freeing_one_animal_day_leaves_the_kiosk_folder_and_the_others(kiosk, prefix):
    from wl_xsavefile.archive.kiosk import kiosk_blockers
    from wl_xsavefile.archive.scratch import free_session

    root, kiosk_dir, nas_root = kiosk()
    _ready(root, nas_root, "monkA", DAY1, prefix)
    kept = {"kiosk": _files(kiosk_dir)}
    kept |= {f"{a} {d}": _files(_copy(root, a, d)) for a in SUBJECTS for d in (DAY1, DAY2) if (a, d) != ("monkA", DAY1)}

    free_session(_copy(root, "monkA", DAY1), _key("monkA", DAY1), nas_root, prefix=prefix)

    assert not _copy(root, "monkA", DAY1).exists()
    assert _files(kiosk_dir) == kept.pop("kiosk")
    for name, files in kept.items():
        animal, day = name.split()
        assert _files(_copy(root, animal, DAY1 if day == str(DAY1) else DAY2)) == files
    blockers = kiosk_blockers(kiosk_dir, prefix=prefix)
    assert len([b for b in blockers if "artifact_present" in b]) == 3
    assert any(b.startswith("monkB/: ") for b in blockers)


def test_freed_once_every_day_is_archived(kiosk, prefix):
    """One day copy freed first, so the kiosk folder is freed both beside a
    copy on scratch and after one: a freed copy's files are known by what its
    archive recorded."""
    from wl_xsavefile.archive.kiosk import free_kiosk, kiosk_blockers
    from wl_xsavefile.archive.scratch import free_session

    root, kiosk_dir, nas_root = kiosk()
    _all_ready(root, nas_root, prefix)
    free_session(_copy(root, "monkB", DAY2), _key("monkB", DAY2), nas_root, prefix=prefix)
    copies = {(a, d): _files(_copy(root, a, d)) for a in SUBJECTS for d in (DAY1, DAY2) if (a, d) != ("monkB", DAY2)}
    size = sum(len(b) for b in _files(kiosk_dir).values())
    assert kiosk_blockers(kiosk_dir, prefix=prefix) == []

    assert free_kiosk(kiosk_dir, nas_root=nas_root, prefix=prefix, freed_by="person") == size

    assert not kiosk_dir.exists()
    assert not (kiosk_dir.parent / f".{kiosk_dir.name}.reclaiming").exists()
    rows = (archive.KioskReclamation & {"kiosk_dir": str(kiosk_dir)}).to_dicts()
    assert [(r["bytes_freed"], r["freed_by"]) for r in rows] == [(size, "person")]
    for (animal, day), files in copies.items():
        assert _files(_copy(root, animal, day)) == files


def test_a_freed_day_copy_is_not_rebuilt_by_the_next_scan(kiosk, prefix):
    """A day copy freed while its kiosk folder remains, the normal order under
    `--auto-reclaim`: the next scan finds its `KioskCopy` row and leaves the
    day alone. Rebuilt, it would be on scratch while recorded as freed, so the
    daemon would skip it for good and rehydration would refuse its path."""
    from wl_xsavefile.archive.kiosk import free_kiosk, kiosk_blockers
    from wl_xsavefile.archive.scratch import free_session
    from wl_xsavefile.ingest.watcher import Outcome

    root, kiosk_dir, nas_root = kiosk()
    _all_ready(root, nas_root, prefix)
    freed = _copy(root, "monkB", DAY2)
    free_session(freed, _key("monkB", DAY2), nas_root, prefix=prefix)
    blockers = kiosk_blockers(kiosk_dir, prefix=prefix)

    outcomes = scan_once(root, prefix=prefix).outcomes

    assert not freed.exists()
    assert outcomes[str(freed)] is Outcome.ALREADY
    assert Outcome.QUARANTINED not in outcomes.values()
    copies = [str(_copy(root, a, d)) for a in SUBJECTS for d in (DAY1, DAY2)]
    assert len(ingest.Quarantine & [{"session_dir": str(kiosk_dir / a)} for a in SUBJECTS]
               + [{"session_dir": c} for c in copies]) == 0
    assert kiosk_blockers(kiosk_dir, prefix=prefix) == blockers == []
    assert free_kiosk(kiosk_dir, nas_root=nas_root, prefix=prefix, freed_by="person") > 0


def test_the_daemon_frees_a_kiosk_folder_after_its_sessions_and_reports_a_blocked_one(kiosk, prefix, monkeypatch):
    from wl_xsavefile.archive import auto_reclaim

    root, kiosk_dir, nas_root = kiosk()
    _all_ready(root, nas_root, prefix)
    order = []
    real = auto_reclaim.free_kiosk_folders
    monkeypatch.setattr(auto_reclaim, "eligible", lambda now, prefix, limit: order.append("sessions") or [])
    monkeypatch.setattr(auto_reclaim, "free_kiosk_folders",
                        lambda nas_root, *, prefix: order.append("kiosks") or real(nas_root, prefix=prefix))

    freed, errors = auto_reclaim.auto_reclaim(nas_root, prefix=prefix)

    assert order == ["sessions", "kiosks"]
    assert errors == []
    assert [row for row in freed if row.get("kiosk_dir") == str(kiosk_dir)][0]["bytes_freed"] > 0
    assert not kiosk_dir.exists()
    assert (archive.KioskReclamation & {"kiosk_dir": str(kiosk_dir)}).fetch1("freed_by") == "daemon"


def test_the_daemon_leaves_a_blocked_kiosk_folder_without_an_error(kiosk, prefix):
    from wl_xsavefile.archive import auto_reclaim

    root, kiosk_dir, nas_root = kiosk(spec=KIOSK_SPEC)
    _all_ready(root, nas_root, prefix)
    before = _files(kiosk_dir)

    freed, errors = auto_reclaim.free_kiosk_folders(nas_root, prefix=prefix)

    assert [row for row in freed if row.get("kiosk_dir") == str(kiosk_dir)] == []
    assert not [line for line in errors if str(kiosk_dir) in line]
    assert _files(kiosk_dir) == before


# -- freeing one kiosk folder by hand ---------------------------------------------


def test_a_person_frees_a_kiosk_folder_through_the_cli_with_its_guardrail(kiosk, prefix, capsys):
    """`wlxsf reclaim-kiosk`: a dry run by default, which frees nothing and
    says what keeps the folder; a real run needs `--confirm` repeating the
    folder and `--nas-root`, as `wlxsf reclaim` does, and frees it through
    `free_kiosk`."""
    from wl_xsavefile.cli.report import _kiosk_folder_lines

    root, kiosk_dir, nas_root = kiosk()
    _all_ready(root, nas_root, prefix)
    before = _files(kiosk_dir)
    base = ["reclaim-kiosk", "--kiosk", str(kiosk_dir), "--prefix", prefix]
    assert _kiosk_folder_lines(root, prefix=prefix) == [
        f"- `{SID}` — nothing keeps it; `wlxsf reclaim-kiosk --kiosk {kiosk_dir}` frees it (the daemon frees it "
        "too, when it runs with --auto-reclaim)"]

    assert main(base) == 0
    out = capsys.readouterr().out
    assert "nothing keeps it" in out and "DRY RUN" in out
    assert main([*base, "--no-dry-run", "--nas-root", str(nas_root)]) == 2
    assert main([*base, "--no-dry-run", "--confirm", str(kiosk_dir)]) == 2
    assert _files(kiosk_dir) == before

    assert main([*base, "--no-dry-run", "--confirm", str(kiosk_dir), "--nas-root", str(nas_root)]) == 0

    assert not kiosk_dir.exists()
    assert (archive.KioskReclamation & {"kiosk_dir": str(kiosk_dir)}).fetch1("freed_by") == "person"


def test_the_cli_refuses_a_kept_kiosk_folder_naming_why(kiosk, prefix, capsys):
    root, kiosk_dir, nas_root = kiosk()
    _all_ready(root, nas_root, prefix, but={("monkB", DAY2)})
    before = _files(kiosk_dir)

    code = main(["reclaim-kiosk", "--kiosk", str(kiosk_dir), "--prefix", prefix, "--no-dry-run",
                 "--confirm", str(kiosk_dir), "--nas-root", str(nas_root)])

    assert code == 1
    out = capsys.readouterr().out
    assert "refusing:" in out and "monkB" in out
    assert _files(kiosk_dir) == before


# -- the kiosk intake's deferred minors ------------------------------------------


def test_the_scan_names_a_freed_day_by_its_archive_not_its_vanished_folder(kiosk, prefix, capsys):
    """A day copy freed while its kiosk folder remains: `wlxsf ingest` finds
    it landed (ALREADY), and its line names the archive that holds it, not
    the folder that is no longer on scratch (the deferred minor A1)."""
    from wl_xsavefile.archive.scratch import free_session

    root, kiosk_dir, nas_root = kiosk()
    _all_ready(root, nas_root, prefix)
    freed = _copy(root, "monkB", DAY2)
    free_session(freed, _key("monkB", DAY2), nas_root, prefix=prefix)
    capsys.readouterr()

    assert main(["ingest", "--root", str(root), "--prefix", prefix]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert not [line for line in lines if str(freed) in line]
    path = (archive.ArchiveArtifact & _key("monkB", DAY2)).fetch1("archive_path")
    assert [line for line in lines if path in line] == [
        f"  [already] monkB's lab day {DAY2} of kiosk {SID}: freed from scratch; held in its archive "
        f"vault:cold/{path}"]
    on_scratch = _copy(root, "monkA", DAY1)
    assert f"  [already] {on_scratch}" in lines


@pytest.mark.parametrize("archived", [True, False], ids=["archived", "never-archived"])
def test_the_scan_never_calls_a_day_copy_removed_by_hand_freed(kiosk, prefix, capsys, archived):
    """A day copy gone from scratch with no reclamation of it recorded was
    removed by hand, not freed: its line says so and names where it was,
    and names its archive only when one is recorded (the review's M3)."""
    import shutil

    root, kiosk_dir, nas_root = kiosk()
    if archived:
        _all_ready(root, nas_root, prefix)
    gone = _copy(root, "monkB", DAY2)
    shutil.rmtree(gone)
    capsys.readouterr()

    assert main(["ingest", "--root", str(root), "--prefix", prefix]) == 0

    lines = [line for line in capsys.readouterr().out.splitlines() if f"monkB's lab day {DAY2}" in line]
    held = "no archive of it is recorded"
    if archived:
        path = (archive.ArchiveArtifact & _key("monkB", DAY2)).fetch1("archive_path")
        held = f"its archive is vault:cold/{path}"
    assert lines == [f"  [already] monkB's lab day {DAY2} of kiosk {SID}: gone from scratch at {gone}, though no "
                     f"reclamation of it is recorded; {held}"]


def test_a_manifest_any_copy_holds_otherwise_refuses_freeing_naming_that_copy(kiosk, prefix):
    """An animal's manifest is held by each of its day copies (as wl-xcon's
    manifest kept beside the day's), and no marker names it: every copy
    holding it must agree with the kiosk folder's, not the first alone. Here
    the second day's copy holds another manifest, so the folder is not freed,
    and the refusal names that copy (the deferred minor A2)."""
    from wl_xsavefile.contracts.kiosk import XCON_MANIFEST_COPY

    root, kiosk_dir, nas_root = kiosk()
    kept = _copy(root, "monkA", DAY2) / XCON_MANIFEST_COPY
    kept.write_bytes(kept.read_bytes() + b"# another manifest than the kiosk folder's\n")
    _all_ready(root, nas_root, prefix)

    refusal = _refused_and_untouched(kiosk_dir, nas_root, prefix)

    where = f"monkA's lab day {DAY2} ({SUBJECTS['monkA']} @ {DAY_TIMES[DAY2]:%Y-%m-%d %H:%M})"
    assert refusal == (f"1 file(s) no marker names differ between the archived copies, the kiosk folder's "
                       f"matching another copy's: monkA/session_manifest.yaml (in {where}). {DISAGREE_NEXT}")


def test_a_kiosk_file_the_copies_recorded_apart_blocks_freeing_naming_the_copy(kiosk, prefix):
    """The kiosk/ mismatch: one day copy's kiosk/ differs from the others'
    and from the kiosk folder's (its marker written over it, so its own
    archive verified). The kiosk folder's bytes are those of every other
    copy, and still it is not freed: the copies disagree, and the blocker
    names the copy that differs (the deferred minors A2 and A5)."""
    from wl_xsavefile.archive.kiosk import kiosk_blockers
    from wl_xsavefile.ingest.sentinel import read_marker_at
    from wl_xsavefile.synth.session import write_done_marker

    root, kiosk_dir, nas_root = kiosk()
    shared = _copy(root, "monkB", DAY2) / "kiosk"
    words = shared / "words.jsonl"
    words.write_bytes(words.read_bytes() + b"\n")
    _state, marker = read_marker_at(shared / "DONE")
    write_done_marker(shared, "kiosk", marker.transfer_finished_at)
    _all_ready(root, nas_root, prefix)

    blockers = kiosk_blockers(kiosk_dir, prefix=prefix)

    where = f"monkB's lab day {DAY2} ({SUBJECTS['monkB']} @ {DAY_TIMES[DAY2]:%Y-%m-%d %H:%M})"
    assert blockers == [f"kiosk/words.jsonl differs from what {where} recorded, though the other copies recorded "
                        f"it as it is: the copies disagree. {DISAGREE_NEXT}"]
    assert _refused_and_untouched(kiosk_dir, nas_root, prefix) == blockers[0]


#: What a disagreement between copies asks of a person (the review's M2):
#: waiting never clears it.
DISAGREE_NEXT = ("Waiting will not clear this: the copies were archived from this one folder, so a person must find "
                 "out why they differ before the folder can be freed")


def test_a_file_every_copy_holds_otherwise_is_counted_once_and_would_be_lost(kiosk, prefix):
    """An animal's manifest changed in the kiosk folder after both its day
    copies were archived: it differs from every copy's, so freeing would lose
    it, and it is one file, however many copies hold it (the review's M2)."""
    root, kiosk_dir, nas_root = kiosk()
    _all_ready(root, nas_root, prefix)
    manifest = kiosk_dir / "monkB" / "session_manifest.yaml"
    manifest.write_bytes(manifest.read_bytes() + b"# edited after landing\n")

    refusal = _refused_and_untouched(kiosk_dir, nas_root, prefix)

    assert refusal == ("1 file(s) no marker names differ from every archived copy of them, so freeing would lose "
                       "them: monkB/session_manifest.yaml")


def test_a_leftovers_archive_that_keeps_failing_verification_is_named_with_why(kiosk, prefix):
    """Every animal-day is archived and the daemon makes the leftovers
    archive, but a drinker's doses no longer hash as its marker names, so
    verification fails on every pass. The blocker says the leftovers archive
    failed verification, and which file, not that the daemon has yet to make
    it (the deferred minor A3, the re-review's N5)."""
    root, kiosk_dir, nas_root = kiosk(spec=KIOSK_SPEC)
    _all_ready(root, nas_root, prefix)
    doses = kiosk_dir / "monkC" / "xcon" / "doses.jsonl"
    doses.write_bytes(doses.read_bytes() + b"\n")

    passes = [_leftovers(nas_root, prefix) for _ in range(2)]

    said = ("the kiosk folder's leftovers archive failed verification, so the drinker's doses (monkC) are in no "
            "verified archive: 1 of 2 file(s) did not match what their marker names: monkC/xcon/doses.jsonl")
    assert kiosk_blockers_of(kiosk_dir, prefix) == [said]
    assert _refused_and_untouched(kiosk_dir, nas_root, prefix) == said
    for made, errors in passes:
        assert made == 0 and len(errors) == 1 and errors[0].endswith(
            "verification failed: 1 of 2 file(s) did not match what their marker names: monkC/xcon/doses.jsonl")
    assert len(archive.KioskLeftoverArtifact & {"kiosk_dir": str(kiosk_dir)}) == 0


def test_a_kiosk_folder_the_daemon_freed_has_its_own_line_in_the_daily_report(kiosk, prefix, monkeypatch):
    """A kiosk folder freed by `--auto-reclaim` is not counted with the
    sessions the pass freed, and the daily report gives it a line of its own
    under its own heading, not under the sessions' (the deferred minor A4)."""
    import datetime

    from wl_xsavefile import daemon
    from wl_xsavefile.archive import auto_reclaim
    from wl_xsavefile.cli.report import _auto_reclaim_lines

    root, kiosk_dir, nas_root = kiosk()
    _all_ready(root, nas_root, prefix)
    monkeypatch.setattr(auto_reclaim, "eligible", lambda now, prefix, limit: [])

    sessions, errors = daemon._auto_reclaim_stage(nas_root, enabled=True, prefix=prefix)

    assert (sessions, errors) == (0, [])
    assert not kiosk_dir.exists()
    row = (archive.KioskReclamation & {"kiosk_dir": str(kiosk_dir)}).fetch1()
    lines = _auto_reclaim_lines(datetime.datetime.now(datetime.UTC), prefix=prefix)
    heading = [n for n, line in enumerate(lines) if line.startswith("## Kiosk folders freed automatically (24 h)")]
    assert len(heading) == 1
    mine = [n for n, line in enumerate(lines) if str(kiosk_dir) in line]
    assert [lines[n] for n in mine] == [
        f"- `{kiosk_dir}` — {row['bytes_freed'] / 1024**3:.1f} GiB, at {row['freed_at']:%Y-%m-%d %H:%M}"]
    following = [n for n, line in enumerate(lines) if line.startswith("## ") and n > heading[0]]
    assert heading[0] < mine[0] < (following[0] if following else len(lines))


def test_the_leftovers_archive_is_on_the_tape_manifest_as_a_sessions_archive_is(kiosk, prefix, capsys):
    """`wlxsf tape-manifest` lists every verified archive whose sentinel is on
    the share: a kiosk folder's leftovers archive too, by its path, bytes and
    manifest digest, once every file of it verified (the deferred minor A6,
    the re-review's N6)."""
    root, kiosk_dir, nas_root = kiosk(spec=KIOSK_SPEC)
    _all_ready(root, nas_root, prefix)
    assert _leftovers(nas_root, prefix) == (1, [])
    row = (archive.KioskLeftoverArtifact & {"kiosk_dir": str(kiosk_dir)}).fetch1()
    capsys.readouterr()

    assert main(["tape-manifest", "--nas-root", str(nas_root), "--prefix", prefix]) == 0

    out = capsys.readouterr().out
    assert (f"kiosk {SID} leftovers ({kiosk_dir})\n    path   _kiosk/{SID}.zarr\n"
            f"    bytes  {row['compressed_bytes']}\n    digest {row['manifest_digest']}\n") in out
    for animal in SUBJECTS:
        for day in (DAY1, DAY2):
            assert (archive.ArchiveArtifact & _key(animal, day)).fetch1("archive_path") in out
