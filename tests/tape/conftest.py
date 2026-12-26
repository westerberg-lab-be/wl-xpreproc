"""A NAS with archives in it, the tape tables, and a shelf of cartridges."""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest

CAPACITY = 100_000
NOW = datetime.datetime(2027, 6, 1, 12, 0)


class Nas:
    """Archives as `archive_session` leaves them: files, sentinel, rows."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.keys: list[dict] = []

    def archive(self, subject: str, *, day: int = 1, content: bytes = b"data", n_bytes: int | None = None) -> dict:
        from wl_xsavefile.archive.stage import SENTINEL_NAME
        from wl_xsavefile.archive.store import manifest_digest
        from wl_xsavefile.schema import archive, pipeline

        key = {"subject": subject, "session_datetime": datetime.datetime(2027, 5, day, 9, 0)}
        if key not in self.keys:
            pipeline.subject.Subject.insert1(
                {"subject": subject, "sex": "M", "subject_birth_date": datetime.date(2020, 1, 1),
                 "subject_description": ""}, skip_duplicates=True)
            pipeline.Session.insert1(key, skip_duplicates=True)
            self.keys.append(key)
        self.forget(key)
        path = f"{subject}/{day}.zarr"
        store = self.root / path
        (store / "inner").mkdir(parents=True, exist_ok=True)
        body = content if n_bytes is None else content.ljust(n_bytes, b".")
        (store / "a.bin").write_bytes(body)
        (store / "inner" / "b.bin").write_bytes(b"")
        digest = manifest_digest(store, exclude=frozenset({SENTINEL_NAME}))
        (store / SENTINEL_NAME).write_text("")
        archive.ArchiveArtifact.insert1({
            **key, "archive_host": "vault", "archive_share": "cold", "archive_path": path, "codec": "zstd", "clevel": 5,
            "compressed_bytes": len(body), "manifest_digest": digest, "compressed_at": NOW})
        archive.ArchiveVerification.insert1({
            **key, "relative_path": "a.bin", "expected_blake3": "x", "actual_blake3": "x", "matched": 1,
            "verified_at": NOW})
        return {**key, "digest": digest, "store": store}

    def forget(self, key: dict) -> None:
        """What `archive_session` does to the rows before it archives again."""
        from wl_xsavefile.schema import archive

        (archive.ArchiveArtifact & key).delete(prompt=False)


@pytest.fixture
def tape(dj_conn, prefix):
    from wl_xsavefile.schema import archive, nwb, request, tape

    for module in (archive, request, nwb, tape):
        module.activate(prefix=prefix)
    # The tape code reads every published file, archive and hold there is, and
    # the suite has one database: what the modules before this one left behind
    # would wait for a cartridge too.
    for left in (nwb.NwbFile, nwb.NwbCorrecting, archive.ArchiveArtifact, archive.KioskLeftoverArtifact,
                 archive.ReclamationHold):
        left().delete(prompt=False)
    yield tape
    for table in (tape.TapeCheck, tape.TapeCopy, tape.TapeSet.File, tape.TapeSet, tape.CartridgeChange, tape.Cartridge,
                  tape.NwbContent, tape.RestoreEvent, tape.RestoreRequest, tape.NasSwitch, tape.NasListing,
                  tape.NasRelease, tape.NasRemoval, tape.NasRefusal):
        table().delete_quick()


@pytest.fixture
def nas(tape, tmp_path):
    from wl_xsavefile.schema import pipeline

    from wl_xsavefile.archive.stage import SHARE_MARKER

    nas = Nas(tmp_path / "nas")
    nas.root.mkdir()
    (nas.root / SHARE_MARKER).touch()
    yield nas
    for key in nas.keys:
        nas.forget(key)
        (pipeline.Session & key).delete(prompt=False)


@pytest.fixture
def shelf(tmp_path):
    from wl_xsavefile.tape.drive import FolderDrive

    return FolderDrive(tmp_path / "shelf", capacity_bytes=CAPACITY)


@pytest.fixture
def swap(shelf):
    """Take out what is in the drive, and load the cartridge named."""
    def do(name: str) -> None:
        shelf.unmount()
        shelf.eject()
        shelf.load(name)

    return do


@pytest.fixture
def pair(tape, shelf, swap, prefix):
    """Factory: the next pair, labelled, its A loaded."""
    from wl_xsavefile.tape.run import new_pair

    def make() -> tuple[str, str]:
        labels = []
        for _ in "AB":
            blank = f"blank{len(list(shelf._shelf.iterdir()))}"
            swap(blank)
            labels.append(new_pair(shelf, "folder", prefix=prefix)[0])
            shelf.unmount()
            shelf.eject()
            (shelf._shelf / blank).rename(shelf._shelf / labels[-1])
            state = shelf._state()
            state["used"][labels[-1]] = state["used"].pop(blank, 0)
            shelf._save(state)
        shelf.load(labels[0])
        return labels[0], labels[1]

    return make
