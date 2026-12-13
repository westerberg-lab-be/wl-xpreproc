"""A kiosk animal-day's copy, archived (design spec
`2026-12-13-kiosk-intake-design.md` sections 6.3 and 6.11).

Every test lands the synthetic kiosk without its drinker under the four keys
`tests/ingest/test_kiosk_scan.py` lands it under, in the database the whole
suite shares, so the fixture deletes those sessions before and after each
test. A day copy is archived by `wlxpp archive`.
"""

from __future__ import annotations

import dataclasses

import pytest

from tests.ingest.test_kiosk_scan import DAY1, DAY2, DAY_TIMES, _forget_the_kiosk_sessions
from wl_xpreproc.cli.main import main
from wl_xpreproc.ingest.kiosk import day_root
from wl_xpreproc.ingest.watcher import scan_once
from wl_xpreproc.schema import archive, ingest
from wl_xpreproc.synth.kiosk import KIOSK_SPEC, write_kiosk_session

SID = KIOSK_SPEC.session_id
NO_DRINKER = dataclasses.replace(KIOSK_SPEC, drinker=None)
SUBJECTS = {"monkA": "monka", "monkB": "monkb"}


def _key(animal, day):
    return {"subject": SUBJECTS[animal], "session_datetime": DAY_TIMES[day]}


@pytest.fixture
def kiosk(tmp_path, dj_conn, prefix):
    """Factory: the synthetic kiosk written under a scratch root and scanned,
    so each animal-day is copied and landed. Returns `(root, kiosk_dir,
    nas_root)`; the share is a sibling of the scratch root, as a real share is
    never under scratch."""
    archive.activate(prefix=prefix)
    ingest.activate(prefix=prefix)
    _forget_the_kiosk_sessions()

    def _make(spec=NO_DRINKER):
        root = (tmp_path / "scratch").resolve()
        root.mkdir()
        kiosk_dir = write_kiosk_session(root, spec)
        scan_once(root, prefix=prefix)
        nas_root = tmp_path.resolve() / "nas"
        nas_root.mkdir()
        (nas_root / ".wlxpp-archive-share").touch()  # `archive/stage.py::SHARE_MARKER`
        return root, kiosk_dir, nas_root

    yield _make
    _forget_the_kiosk_sessions()


def _copy(root, animal, day):
    return day_root(root, animal, day) / SID


def _archive(root, nas_root, animal, day, prefix):
    code = main(["archive", "--session", str(_copy(root, animal, day)), "--nas-root", str(nas_root),
                 "--host", "vault", "--share", "cold", "--prefix", prefix])
    assert code == 0


# -- the archive keeps each lab day of an animal apart -------------------------


def test_each_lab_day_of_an_animal_archives_to_its_own_artifact(kiosk, prefix):
    """Both of an animal's day copies are folders named by the kiosk's session
    id, so an artifact named by the folder alone would put the second day over
    the first, and the first day's row would describe the second day's bytes."""
    from wl_xpreproc.archive.proof import prove_artifact
    from wl_xpreproc.archive.scratch import recorded_artifact, recorded_digests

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
    from wl_xpreproc.archive.scratch import recorded_digests
    from wl_xpreproc.contracts.done import blake3_file

    root, kiosk_dir, nas_root = kiosk()
    _archive(root, nas_root, "monkB", DAY1, prefix)

    recorded = recorded_digests(_key("monkB", DAY1), prefix=prefix)
    shared = sorted(p.relative_to(kiosk_dir).as_posix() for p in (kiosk_dir / "kiosk").rglob("*")
                    if p.is_file() and p.name != "DONE")
    assert shared and all(recorded.get(path) == blake3_file(kiosk_dir / path) for path in shared)
