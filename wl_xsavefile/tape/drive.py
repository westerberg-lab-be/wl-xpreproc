"""The one interface that touches a cartridge.

Every step a person's hands or a library's robot takes goes through `Drive`,
so that a second kind of drive changes nothing else (design spec
`2026-12-25-storage-and-tape-design.md`, section 6). `FolderDrive` is a shelf
of folders, one of them loaded: what the tests, and any try-out before a real
drive exists, write to.
"""

from __future__ import annotations

import errno
import json
from pathlib import Path
from typing import Protocol


class DriveError(Exception):
    """The drive cannot do it now. The text says what a person should do."""


class NoCartridge(DriveError):
    """Nothing is loaded."""


class Drive(Protocol):
    def mount(self) -> Path:
        """The loaded cartridge's folder. `NoCartridge` when none is loaded."""

    def unmount(self) -> None:
        """Everything written is on the medium after this, and nothing read
        after the next `mount` comes from memory."""

    def capacity_bytes(self) -> int:
        """What an empty cartridge of this kind holds."""

    def free_bytes(self) -> int:
        """What the mounted cartridge still takes."""

    def charge(self, n_bytes: int) -> None:
        """Called before each block is written; raises `OSError` (ENOSPC)
        where the drive itself could not say so."""


_STATE = ".state.json"


class FolderDrive:
    """A shelf of folders. `load` and `eject` are what a person's hands do.

    As on tape, a deleted file gives no room back: what was written is
    counted, not what lies there. Each `mount` hands out a new path, so that a
    path kept across an unmount fails instead of quietly working."""

    def __init__(self, shelf: Path, capacity_bytes: int) -> None:
        self._shelf = shelf
        self._capacity = capacity_bytes
        shelf.mkdir(parents=True, exist_ok=True)
        # A mount left by a process that died is no mount of this one.
        for link in shelf.glob(".mount-*"):
            link.unlink()
        self._loaded: str | None = None
        self._mounted: Path | None = None

    def _state(self) -> dict:
        path = self._shelf / _STATE
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"mounts": 0, "used": {}}

    def _save(self, state: dict) -> None:
        (self._shelf / _STATE).write_text(json.dumps(state), encoding="utf-8")

    def load(self, name: str) -> None:
        if self._loaded is not None:
            raise DriveError(f"{self._loaded} is loaded: eject it first")
        (self._shelf / name).mkdir(exist_ok=True)
        self._loaded = name

    def eject(self) -> None:
        if self._mounted is not None:
            raise DriveError("the cartridge is mounted: unmount it first")
        self._loaded = None

    def mount(self) -> Path:
        if self._loaded is None:
            raise NoCartridge("no cartridge is in the drive: load one")
        if self._mounted is None:
            state = self._state()
            state["mounts"] += 1
            self._save(state)
            self._mounted = self._shelf / f".mount-{state['mounts']}"
            self._mounted.symlink_to(self._shelf / self._loaded, target_is_directory=True)
        return self._mounted

    def unmount(self) -> None:
        if self._mounted is not None:
            self._mounted.unlink()
            self._mounted = None

    def capacity_bytes(self) -> int:
        return self._capacity

    def _used(self) -> int:
        if self._mounted is None:
            raise DriveError("no cartridge is mounted")
        return self._state()["used"].get(self._loaded, 0)

    def free_bytes(self) -> int:
        return self._capacity - self._used()

    def charge(self, n_bytes: int) -> None:
        used = self._used() + n_bytes
        if used > self._capacity:
            raise OSError(errno.ENOSPC, "the cartridge is full")
        state = self._state()
        state["used"][self._loaded] = used
        self._save(state)
