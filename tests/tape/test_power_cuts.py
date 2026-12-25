"""The drive fails at each of its steps in turn. Whatever is called on tape
afterwards is whole on two cartridges."""

from __future__ import annotations

import itertools

from wl_xsavefile.archive.stage import SENTINEL_NAME
from wl_xsavefile.tape import run
from wl_xsavefile.tape.drive import FolderDrive
from wl_xsavefile.tape.record import Record


class _Power(BaseException):
    """Not an `Exception`: nothing may catch it and go on."""


class _Cut(FolderDrive):
    """A drive whose power goes at its `at`-th step."""

    at = 0
    steps = 0

    def _step(self):
        self.steps += 1
        if self.steps == self.at:
            raise _Power

    def mount(self):
        self._step()
        return super().mount()

    def unmount(self):
        self._step()
        super().unmount()

    def charge(self, n_bytes):
        self._step()
        super().charge(n_bytes)


def _whole_copies(shelf, store):
    files = {p.relative_to(store): p.read_bytes() for p in store.rglob("*") if p.is_file() and p.name != SENTINEL_NAME}
    return [folder for name in ("WL0001A", "WL0001B") for folder in (shelf._shelf / name / "sets").glob("[0-9]*")
            if {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()} == files]


def test_no_cut_makes_an_unfinished_copy_count(pair, nas, shelf, swap, prefix, tape):
    labels = pair()
    one = nas.archive("tpcut1")
    owner = "tpcut1 @ 2027-05-01 09:00:00"

    def on_tape():
        return Record.read(prefix).on_tape("archive", owner, one["digest"])

    for label in labels:
        for at in itertools.count(1):
            drive = _Cut(shelf._shelf, 10_000_000)
            drive.load(label)
            drive.at = at
            try:
                run.write_loaded(drive, nas.root, {}, prefix=prefix)
            except _Power:
                record = Record.read(prefix)
                good = set().union(*(record.copied_to(n) for n in record.sets), set())
                assert len({folder.parent.parent.name for folder in _whole_copies(shelf, one["store"])}) >= len(good)
                continue
            break
        assert at > 5  # it was cut at every step before this run went through
        assert on_tape() is (label == labels[1])
    # And the sides hold it whole, both.
    assert {folder.parent.parent.name for folder in _whole_copies(shelf, one["store"])} == set(labels)
