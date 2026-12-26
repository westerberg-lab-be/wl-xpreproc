"""One set to a cartridge and back: nothing unproven is written, nothing
half-written has the finished name, and a check reads the medium."""

from __future__ import annotations

import errno

import pytest

from wl_xsavefile.archive.stage import SENTINEL_NAME
from wl_xsavefile.archive.store import manifest_digest
from wl_xsavefile.tape.drive import FolderDrive
from wl_xsavefile.tape.write import (
    Source, SourceNotProven, check_set, digest_of, entries_of, prove_source, write_set)

FILES = {"a.bin": b"alpha" * 100, "inner/b.bin": b"", "inner/deep/c.bin": b"gamma"}


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "nas" / "one.zarr"
    for name, content in FILES.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(content)
    (root / SENTINEL_NAME).write_text("")
    return root


@pytest.fixture
def drive(tmp_path):
    drive = FolderDrive(tmp_path / "shelf", capacity_bytes=100_000)
    drive.load("one")
    drive.mount()
    return drive


def _source(root, **changes) -> Source:
    digest = manifest_digest(root, exclude=frozenset({SENTINEL_NAME}))
    return Source(**{"kind": "archive", "owner": "s @ t", "version": digest, "root": root, "digest": digest,
                     "exclude": frozenset({SENTINEL_NAME}), **changes})


def _on_tape(drive):
    root = drive.mount() / "sets"
    return sorted(entry.name for entry in root.iterdir()) if root.exists() else []


def test_the_entries_digest_is_the_archives_own(store):
    source = _source(store)
    entries = entries_of(source)
    assert [entry.relative_path for entry in entries] == sorted(FILES)
    assert digest_of(entries) == source.digest
    assert sum(entry.n_bytes for entry in entries) == sum(map(len, FILES.values()))


def test_named_files_only_are_taken_where_named(store):
    entries = entries_of(_source(store, files=("inner/deep/c.bin", "a.bin"), digest=None))
    assert [entry.relative_path for entry in entries] == ["a.bin", "inner/deep/c.bin"]


def test_a_set_goes_there_and_reads_back(drive, store):
    source = _source(store)
    entries = entries_of(source)
    write_set(drive, source, entries, lambda: "1-1")
    assert check_set(drive, "1-1", entries) is None
    folder = drive.mount() / "sets" / "1-1"
    assert {name: (folder / name).read_bytes() for name in FILES} == FILES
    assert not (folder / SENTINEL_NAME).exists()


def test_a_damaged_source_is_refused_before_anything_is_written(drive, store):
    source = _source(store)
    (store / "a.bin").write_bytes(b"alphb" + b"alpha" * 99)
    free = drive.free_bytes()
    begun = []
    with pytest.raises(SourceNotProven, match="digest"):
        write_set(drive, source, entries_of(source), lambda: begun.append(1) or "1-1")
    assert begun == [] and _on_tape(drive) == [] and drive.free_bytes() == free


def test_an_archive_without_its_sentinel_is_refused(drive, store):
    source = _source(store, proof=lambda: "no completion sentinel")
    with pytest.raises(SourceNotProven, match="sentinel"):
        write_set(drive, source, entries_of(source), lambda: "1-1")
    assert _on_tape(drive) == []


def test_an_empty_source_is_never_proven(tmp_path):
    (tmp_path / "none").mkdir()
    source = Source(kind="archive", owner="s", version="v", root=tmp_path / "none")
    assert "no file" in prove_source(source, entries_of(source))


@pytest.mark.parametrize("changed", [b"other", b"alpha" * 101])
def test_a_file_that_changes_under_the_copy_is_no_finished_set(drive, store, changed):
    source = _source(store)
    entries = entries_of(source)

    def change():
        (store / "a.bin").write_bytes(changed)
        return None

    # The proof is the last thing before the copy: it changes the file here.
    with pytest.raises(SourceNotProven, match="a.bin"):
        write_set(drive, _source(store, digest=source.digest, proof=change), entries, lambda: "1-1")
    assert _on_tape(drive) == [".writing-1-1"]


def _spoil_missing(folder):
    (folder / "a.bin").unlink()


def _spoil_extra(folder):
    (folder / "inner" / "more.bin").write_bytes(b"x")


def _spoil_byte(folder):
    (folder / "a.bin").write_bytes(b"alphb" + b"alpha" * 99)


def _spoil_short(folder):
    (folder / "a.bin").write_bytes(b"alpha" * 99)


@pytest.mark.parametrize(("spoil", "says"), [
    (_spoil_missing, "a.bin is missing"), (_spoil_extra, "more.bin was never written"),
    (_spoil_byte, "a.bin reads back otherwise"), (_spoil_short, "a.bin has 495 bytes, not 500")])
def test_a_check_names_the_file_and_what_is_wrong(drive, store, spoil, says):
    source = _source(store)
    entries = entries_of(source)
    write_set(drive, source, entries, lambda: "1-1")
    spoil(drive.mount() / "sets" / "1-1")
    assert says in check_set(drive, "1-1", entries)


def test_a_check_of_a_set_that_is_not_there_says_so(drive, store):
    assert "missing" in check_set(drive, "9-1", entries_of(_source(store)))


def test_a_file_that_cannot_be_read_is_a_failed_check_and_no_crash(drive, store, tmp_path):
    source = _source(store)
    entries = entries_of(source)
    write_set(drive, source, entries, lambda: "1-1")
    # By the shelf: a path through the mount does not outlive the check.
    path = tmp_path / "shelf" / "one" / "sets" / "1-1" / "a.bin"
    path.chmod(0)
    try:
        assert "a.bin cannot be read" in check_set(drive, "1-1", entries)
    finally:
        path.chmod(0o644)


class _Forgets(FolderDrive):
    """A drive that had the last file only in memory."""

    def unmount(self):
        if self._mounted is not None:
            for path in self._mounted.glob("sets/*/inner/deep/c.bin"):
                path.unlink()
        super().unmount()


def test_a_check_reads_what_an_unmount_left(tmp_path, store):
    drive = _Forgets(tmp_path / "shelf", capacity_bytes=100_000)
    drive.load("one")
    drive.mount()
    source = _source(store)
    entries = entries_of(source)
    write_set(drive, source, entries, lambda: "1-1")
    assert (drive.mount() / "sets" / "1-1" / "inner" / "deep" / "c.bin").exists()
    assert "c.bin is missing" in check_set(drive, "1-1", entries)


def test_a_cartridge_that_fills_leaves_no_finished_set(tmp_path, store):
    drive = FolderDrive(tmp_path / "small", capacity_bytes=502)
    drive.load("one")
    drive.mount()
    source = _source(store)
    with pytest.raises(OSError) as caught:
        write_set(drive, source, entries_of(source), lambda: "1-1")
    assert caught.value.errno == errno.ENOSPC
    assert _on_tape(drive) == [".writing-1-1"]


def test_a_folder_is_never_used_twice(drive, store):
    source = _source(store)
    entries = entries_of(source)
    write_set(drive, source, entries, lambda: "1-1")
    with pytest.raises(FileExistsError):
        write_set(drive, source, entries, lambda: "1-1")
