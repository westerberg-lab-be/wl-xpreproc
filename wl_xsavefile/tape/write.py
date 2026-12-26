"""One set written to a cartridge, and read back from it.

**Nothing unproven is written, and nothing half-written has the finished
name.** The source is read once to list its files and prove them against
what was recorded, and again while it is copied, each file compared with that
list. A set gets its folder's name only when its last file is there. A
folder is one attempt's, and never used again.

**A check reads the medium.** It unmounts first, so nothing comes from the
machine's memory (design spec `2026-12-25-storage-and-tape-design.md`,
section 6).
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

import blake3 as _blake3

from wl_xsavefile.contracts.done import blake3_file
from wl_xsavefile.tape.cartridge import SETS_DIR
from wl_xsavefile.tape.drive import Drive

_BLOCK_BYTES = 1 << 24


class SourceNotProven(Exception):
    """What should go to tape is not what was recorded. Nothing counts."""


@dataclass(frozen=True, slots=True)
class FileEntry:
    relative_path: str
    n_bytes: int
    blake3: str


@dataclass(frozen=True, slots=True)
class Source:
    """What goes on tape together, and how to know that it is whole."""

    kind: str
    owner: str
    version: str
    root: Path
    # Only these files under `root`; None: every one, but for `exclude`.
    files: tuple[str, ...] | None = None
    exclude: frozenset[str] = frozenset()
    # The recorded digest of the whole, `archive/store.py::manifest_digest`'s.
    digest: str | None = None
    # A further check, run last before copying: None when it passes, else why
    # it does not.
    proof: Callable[[], str | None] | None = None


def _files_under(root: Path) -> list[str]:
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def entries_of(source: Source) -> tuple[FileEntry, ...]:
    """The source's files, each read whole, in the order of their paths."""
    names = sorted(source.files) if source.files is not None else [
        name for name in _files_under(source.root) if name not in source.exclude]
    return tuple(FileEntry(name, (source.root / name).stat().st_size, blake3_file(source.root / name))
                 for name in names)


def cause(error: OSError) -> str:
    """What went wrong, without the path: this text goes on cartridges, and a
    path can hold a person's name."""
    if isinstance(error, shutil.Error) and error.args and isinstance(error.args[0], list) and error.args[0]:
        # A tree's copy collects (from, to, text), the text as "[Errno 28] ...:
        # 'path'".
        number = re.match(r"\[Errno (\d+)\]", str(error.args[0][0][-1]))
        return os.strerror(int(number[1])) if number else type(error).__name__
    return error.strerror or type(error).__name__


def digest_of(entries: Iterable[FileEntry]) -> str:
    """`manifest_digest` of a tree with just these files."""
    digest = _blake3.blake3()
    # By `Path`, as `manifest_digest` sorts: "a/b" and "a.b" order otherwise
    # as text.
    for entry in sorted(entries, key=lambda entry: Path(entry.relative_path)):
        digest.update(entry.relative_path.encode("utf-8"))
        digest.update(entry.blake3.encode("ascii"))
    return digest.hexdigest()


def prove_source(source: Source, entries: tuple[FileEntry, ...]) -> str | None:
    """None when the source is what was recorded, else why not."""
    if not entries:
        return f"{source.root} holds no file"
    if source.digest is not None and digest_of(entries) != source.digest:
        return (f"{source.root} has changed since it was recorded: its digest is {digest_of(entries)}, "
                f"the recorded one {source.digest}")
    return source.proof() if source.proof is not None else None


def _copy(drive: Drive, source: Path, target: Path, entry: FileEntry) -> None:
    """One file, hashed as it is read."""
    digest = _blake3.blake3()
    target.parent.mkdir(parents=True, exist_ok=True)

    def blocks():
        # Its own errors are the source's, never the cartridge's.
        try:
            with source.open("rb") as reader:
                while block := reader.read(_BLOCK_BYTES):
                    yield block
        except OSError as error:
            raise SourceNotProven(f"{entry.relative_path} cannot be read: {cause(error)}") from error

    with target.open("xb") as writer:
        for block in blocks():
            digest.update(block)
            drive.charge(len(block))
            writer.write(block)
        writer.flush()
        os.fsync(writer.fileno())
    if digest.hexdigest() != entry.blake3:
        raise SourceNotProven(f"{entry.relative_path} changed while it was copied")


def write_set(drive: Drive, source: Source, entries: tuple[FileEntry, ...], begin: Callable[[], str]) -> str:
    """Prove `source` and write it to `sets/<folder>` on the mounted
    cartridge. `begin` names the folder: it is called once the source is
    proven and before the first byte, and records the attempt. Whatever
    fails, the folder's name does not exist afterwards. Returns it."""
    reason = prove_source(source, entries)
    if reason is not None:
        raise SourceNotProven(reason)
    folder = begin()
    sets = drive.mount() / SETS_DIR
    final, partial = sets / folder, sets / f".writing-{folder}"
    if final.exists() or partial.exists():
        raise FileExistsError(f"{folder} is on this cartridge already: an attempt gets a folder of its own")
    partial.mkdir(parents=True)
    for entry in entries:
        _copy(drive, source.root / entry.relative_path, partial / entry.relative_path, entry)
    partial.rename(final)
    return folder


def check_set(drive: Drive, folder: str, entries: tuple[FileEntry, ...]) -> str | None:
    """Every file of the set read back from the medium. None when all are
    there, whole, and nothing else is; else the first thing wrong."""
    drive.unmount()
    root = drive.mount() / SETS_DIR / folder
    if not root.is_dir():
        return f"{folder} is missing from the cartridge"
    found = set(_files_under(root))
    for entry in entries:
        name = entry.relative_path
        if name not in found:
            return f"{name} is missing"
        try:
            n_bytes = (root / name).stat().st_size
            if n_bytes != entry.n_bytes:
                return f"{name} has {n_bytes} bytes, not {entry.n_bytes}"
            if blake3_file(root / name) != entry.blake3:
                return f"{name} reads back otherwise than it was written"
        except OSError as error:
            return f"{name} cannot be read: {cause(error)}"
    extra = sorted(found - {entry.relative_path for entry in entries})
    return f"{extra[0]} was never written there by us" if extra else None


def read_back(drive: Drive, folder: str, digest: str) -> str | None:
    """A copy written earlier, read from the medium and compared with its
    set's digest, for which no list of its files is needed."""
    drive.unmount()
    root = drive.mount() / SETS_DIR / folder
    if not root.is_dir():
        return f"{folder} is missing from the cartridge"
    try:
        found = digest_of(entries_of(Source(kind="", owner="", version="", root=root)))
    except OSError as error:
        return f"a file cannot be read: {cause(error)}"
    return None if found == digest else "it reads back otherwise than it was written"
