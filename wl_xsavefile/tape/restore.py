"""Bringing back what is on tape to its place on the NAS.

A request is a row, and what happens to it is a history (`schema/tape.py`).
Where it stands follows from both and from the tape record: which cartridge
it waits for changes by itself when one is lost or fails.

**Nothing on the NAS is written over.** The files are copied beside their
place, compared there with what was written to tape, and only then moved into
it. What is in the way is moved aside, under a name of its own, for a person
to look at (design spec `2026-12-25-storage-and-tape-design.md`, section 8).

**The place is looked at twice**: before the copy, which can take hours, and
again directly before the files are moved. Whatever changed meanwhile, by an
archive made again, an annotation or a correction, is newer than the tape, so
the request waits and the next run looks anew. Between that second look and
the rename lies a moment that no lock covers; what is in the way then is moved
aside, never lost.
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from sys import exception

from wl_xsavefile.schema import DEFAULT_PREFIX
from wl_xsavefile.tape import cartridge as cartridges
from wl_xsavefile.tape import run
from wl_xsavefile.tape.drive import Drive
from wl_xsavefile.tape.record import LIVE, Record, SetRow
from wl_xsavefile.tape.sources import Place, archive_owner, nwb_mismatches, place_of
from wl_xsavefile.tape.write import FileEntry, Source, cause, digest_of, entries_of, read_back

# How long a restored copy stays on the NAS at least.
KEEP_DAYS = 14
DONE = ("restored", "failed", "withdrawn")


class NotOnTape(Exception):
    """What was asked for is on no cartridge. The text says what is."""


@dataclass(frozen=True, slots=True)
class State:
    request_id: str
    key: tuple[str, str, str]
    state: str  # waiting_for_cartridge, restoring, restored, failed
    code: str
    label: str | None  # to load, or read from
    place: str | None
    keep_until: datetime.datetime | None
    changed_at: datetime.datetime  # when it came to stand like this


def ask(key: tuple[str, str, str], *, request_id: str | None = None, asked_by: str = "command",
        prefix: str = DEFAULT_PREFIX) -> str:
    """Record that this set is wanted on the NAS. Returns the request's id.
    The same id for the same set again is no second request."""
    tape, record = run._tables(prefix), Record.read(prefix)
    now = run.now_utc()
    request_id = request_id or f"cmd-{now:%Y%m%dT%H%M%S%f}"
    # First: what became of its cartridges since changes no answer.
    if held := (tape.RestoreRequest & {"request_id": request_id}).to_dicts():
        if (held[0]["kind"], held[0]["owner"], held[0]["version"]) != key:
            raise ValueError(f"request {request_id} was made for something else")
        return request_id
    row = record.by_key(key)
    if row is None or not _readable(record, row):
        raise NotOnTape(f"{key[0]} {key[1]}: no cartridge in a good state holds this version")
    tape.RestoreRequest.insert1({"request_id": request_id, "asked_at": now, "asked_by": asked_by,
                                 "kind": key[0], "owner": key[1], "version": key[2]})
    return request_id


def withdraw(request_id: str, *, prefix: str = DEFAULT_PREFIX) -> None:
    """End an open request. Raises `ValueError` when it is not one."""
    if request_id not in {one.request_id for one in states(Record.read(prefix), prefix=prefix)
                          if one.state not in DONE or one.code == "no_copy"}:
        raise ValueError(f"{request_id} is no request that is still open")
    _event(run._tables(prefix), [request_id], "withdrawn")


def _newest(record: Record, kind: str, owner: str) -> SetRow | None:
    """The owner's last version on tape that a cartridge still holds."""
    held = [row for _, row in sorted(record.sets.items()) if (row.kind, row.owner) == (kind, owner)]
    return next((row for row in reversed(held) if _readable(record, row)), held[-1] if held else None)


def version_on_tape(kind: str, owner: str, *, prefix: str = DEFAULT_PREFIX) -> tuple[str, str, str]:
    """The key of the version that belongs on the NAS now. An NWB file's is
    its latest on tape, as nothing else records what it held."""
    from wl_xsavefile.schema import archive

    archive.activate(prefix=prefix)
    record = Record.read(prefix)
    versions = [row.version for _, row in sorted(record.sets.items()) if (row.kind, row.owner) == (kind, owner)]
    if kind == "archive":
        present = [row["manifest_digest"] for row in archive.ArchiveArtifact.to_dicts() if archive_owner(row) == owner]
    elif kind == "kiosk_leftovers":
        present = (archive.KioskLeftoverArtifact & {"kiosk_session": owner}).to_arrays("manifest_digest").tolist()
    else:
        newest = _newest(record, kind, owner)
        present = [newest.version] if newest else []
    if not present:
        raise NotOnTape(f"{kind} {owner}: nothing of this name is recorded")
    if present[0] not in versions:
        older = f", though {len(versions)} older version(s) are" if versions else ""
        raise NotOnTape(f"{kind} {owner}: its present version is not on tape{older}")
    return (kind, owner, present[0])


def _readable(record: Record, row: SetRow) -> list[str]:
    """The cartridges to read it from, those in the lab first. One that was
    away and was not read since comes last."""
    good = record.copied_to(row.set_id)
    unread = {copy.label for copy in record.copies
              if copy.set_id == row.set_id and copy.unread and record.cartridges[copy.label].state in LIVE}
    return sorted(good | unread, key=lambda label: (label not in good, record.cartridges[label].place != "lab", label))


def states(record: Record, *, prefix: str = DEFAULT_PREFIX) -> list[State]:
    """Where each request stands, the oldest first."""
    tape = run._tables(prefix)
    latest = {row["request_id"]: row for row in tape.RestoreEvent.to_dicts(order_by="happened_at")}
    out = []
    for asked in tape.RestoreRequest.to_dicts(order_by=["asked_at", "request_id"]):
        key, event = (asked["kind"], asked["owner"], asked["version"]), latest.get(asked["request_id"])
        since = event["happened_at"] if event else asked["asked_at"]
        code, label, until = (event["code"], event["label"], event["keep_until"]) if event else ("", None, None)
        if event and event["what"] in DONE:
            state = event["what"]
        else:
            row = record.by_key(key)
            labels = _readable(record, row) if row else []
            label = labels[0] if labels else None
            state = "restoring" if event and event["what"] == "begun" else "waiting_for_cartridge"
            if label is None:
                state, code = "failed", "no_copy"
        out.append(State(asked["request_id"], key, state, code, label,
                         record.cartridges[label].place if label in record.cartridges else None, until, since))
    return out


def open_requests(record: Record, *, prefix: str = DEFAULT_PREFIX) -> list[State]:
    return [one for one in states(record, prefix=prefix) if one.state not in DONE]


def _event(tape, request_ids: list[str], what: str, **more) -> None:
    for request_id in request_ids:
        latest = (tape.RestoreEvent & {"request_id": request_id}).to_dicts(order_by="happened_at DESC", limit=1)
        moment = run.now_utc()
        if latest:
            moment = max(moment, latest[0]["happened_at"] + datetime.timedelta(microseconds=1))
        tape.RestoreEvent.insert1({"request_id": request_id, "happened_at": moment, "what": what, **more})


def _entries(root: Path, files: tuple[str, ...] | None = None) -> tuple[FileEntry, ...]:
    from wl_xsavefile.archive.stage import SENTINEL_NAME

    return entries_of(Source(kind="", owner="", version="", root=root, files=files,
                             exclude=frozenset({SENTINEL_NAME})))


def _present(place: Place) -> tuple[str, ...]:
    """What is there now of an NWB file and its description."""
    names = (place.file, Path(place.file).with_suffix(".json").name)
    return tuple(name for name in names if (place.root / name).exists())


def _signature(place: Place) -> tuple:
    """What is at the place, without reading it: whoever writes to a file, or
    puts another there, changes this."""
    if place.file is not None:
        paths = [place.root / name for name in _present(place)]
    else:
        paths = sorted(path for path in place.root.rglob("*") if path.is_file()) if place.root.exists() else []
    return tuple((str(path), stat.st_size, stat.st_ino, stat.st_mtime_ns) for path in paths for stat in [path.stat()])


def _description_is_as_recorded(place: Place, path: Path) -> bool:
    from wl_xsavefile.schema import nwb as nwb_schema

    recorded = (nwb_schema.NwbFile & dict(place.activation)).fetch1("description")
    try:
        return recorded is not None and json.loads(path.read_text()) == json.loads(json.dumps(recorded))
    except (OSError, ValueError):
        return False


def _standing(tape, record: Record, row: SetRow, place: Place) -> str:
    """How what is at the place compares with the set: `whole`, the set
    itself; `newer`, which is never replaced; or `free`: nothing, or something
    damaged or older. Raises `NotReadInTime` when that cannot be told."""
    from wl_xsavefile.nwb.checksums import NotReadable

    if place.file is None:
        if place.version != row.version:
            return "newer"
        return "whole" if place.root.exists() and digest_of(_entries(place.root)) == row.digest else "free"
    if _newest(record, row.kind, row.owner) != row:
        return "newer"
    names = _present(place)
    if place.file not in names:
        return "free"
    here = _entries(place.root, names)
    if digest_of(here) == row.digest:
        return "whole"
    if digest_of(here) in {other.digest for other in record.sets.values()
                           if (other.kind, other.owner) == (row.kind, row.owner)}:
        return "free"  # an older one, that is on tape as well
    taped = {file["relative_path"]: file["blake3"] for file in (tape.TapeSet.File & {"set_id": row.set_id}).to_dicts()}
    now = {entry.relative_path: entry.blake3 for entry in here}
    if now[place.file] == taped[place.file]:
        # Only the description differs: written anew by a correction, or
        # damaged.
        return "newer" if len(names) == 2 and _description_is_as_recorded(place, place.root / names[1]) else "free"
    try:
        return "free" if nwb_mismatches(dict(place.activation), place.root / place.file) else "newer"
    except NotReadable:
        return "free"


def _predates_a_correction(place: Place, staged: Path) -> bool:
    """Whether the proven copy is not what the database describes any more."""
    if place.file is None:
        return False
    described = staged / Path(place.file).with_suffix(".json").name
    from wl_xsavefile.schema import nwb as nwb_schema

    recorded = (nwb_schema.NwbFile & dict(place.activation)).fetch1("description")
    if recorded is not None and described.exists() and not _description_is_as_recorded(place, described):
        return True
    return bool(nwb_mismatches(dict(place.activation), staged / place.file))


def _aside(path: Path, set_id: int) -> None:
    """Move what is in the way to a name of its own."""
    number = 1
    while (kept := path.with_name(f"{path.name}.aside-{set_id}-{number}")).exists():
        number += 1
    path.rename(kept)


def _kept_aside(place: Place, set_id: int) -> list[str]:
    """All that was moved aside for this set, by this run or one before it."""
    folder = place.root if place.file is not None else place.root.parent
    names = (place.file, Path(place.file).with_suffix(".json").name) if place.file is not None else (place.root.name,)
    try:
        return sorted(path.name for path in folder.iterdir()
                      if path.name.startswith(tuple(f"{name}.aside-{set_id}-" for name in names)))
    except OSError:
        return []


def _seal(place: Place) -> None:
    from wl_xsavefile.archive.stage import SENTINEL_NAME

    if place.file is None and not (place.root / SENTINEL_NAME).exists():
        (place.root / SENTINEL_NAME).write_text(run.now_utc().isoformat(), encoding="utf-8")


def _settle(root: Path) -> None:
    """Get every file to the disk, and out of this computer's memory where
    that can be asked, so that reading them back reads the NAS."""
    for path in root.rglob("*"):
        if path.is_file():
            with path.open("rb") as handle:
                os.fsync(handle.fileno())
                if hasattr(os, "posix_fadvise"):
                    os.posix_fadvise(handle.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


def _put(staged: Path, place: Place, row: SetRow, entries: tuple[FileEntry, ...]) -> None:
    """Move the proven files into place."""
    if place.file is None:
        if place.root.exists():
            _aside(place.root, row.set_id)
        staged.rename(place.root)
        _seal(place)
        return
    # The description first: the NWB file is what says that all is there.
    for entry in sorted(entries, key=lambda entry: entry.relative_path == place.file):
        target = place.root / entry.relative_path
        if target.exists():
            try:
                if _entries(place.root, (entry.relative_path,)) == (entry,):
                    continue  # left by a run that was cut short, or never damaged
            except OSError:
                pass
            _aside(target, row.set_id)
        (staged / entry.relative_path).rename(target)


class _Restoring:
    """One loading of a cartridge, for its open requests."""

    def __init__(self, drive: Drive, nas_root: Path, nwb_shares: dict[str, Path], prefix: str) -> None:
        self.drive, self.nas_root, self.nwb_shares, self.prefix = drive, nas_root, nwb_shares, prefix
        self.tape, self.result = run._tables(prefix), run.RunResult()
        self.read_a_copy = False  # whether the cartridge's own record changed

    def _place(self, key: tuple[str, str, str]) -> Place | str:
        return place_of(key[0], key[1], self.nas_root, self.nwb_shares, prefix=self.prefix)

    def _waits(self, requests: list[str], code: str, text: str, label: str) -> None:
        self.result.failed.append(text)
        for request_id in requests:
            latest = (self.tape.RestoreEvent & {"request_id": request_id}).to_dicts(
                order_by="happened_at DESC", limit=1)
            if not latest or (latest[0]["what"], latest[0]["code"]) != ("waits", code):
                _event(self.tape, [request_id], "waits", code=code, label=label)

    def _restored(self, requests: list[str], text: str, label: str | None = None) -> None:
        until = run.now_utc().replace(microsecond=0) + datetime.timedelta(days=KEEP_DAYS)
        _event(self.tape, requests, "restored", label=label, keep_until=until)
        self.result.written.append(text)

    def serve(self, record: Record, label: str, row: SetRow, requests: list[str]) -> None:
        from wl_xsavefile.nwb.checksums import NotReadInTime

        name = f"{row.kind} {row.owner}"
        place = self._place(row.key)
        if isinstance(place, str):
            return self._waits(requests, "no_place", f"{name}: {place}", label)
        if place.problem:
            return self._waits(requests, "nas_failed", f"{name}: {place.problem}", label)
        staged = (place.root.parent if place.file is None else place.root) / f".wlxsf-restoring-{row.set_id}"
        copy = [one for one in record.attempts(row.set_id, label) if one.good][-1]
        copying = False
        try:
            if staged.exists():
                shutil.rmtree(staged)  # this command's own, from a run cut short
            seen = _signature(place)
            standing = _standing(self.tape, record, row, place)
            if standing == "newer":
                _event(self.tape, requests, "failed", code="overtaken")
                self.result.failed.append(f"{name}: a newer version belongs in its place, so this one is not put there")
                return None
            if standing == "whole":
                _seal(place)
                return self._restored(requests, f"{name}: it was on the NAS already, whole")
            if self._changed(row, place, seen):  # the look can take long too
                return self._waits(requests, "changed", f"{name}: its place on the NAS changed meanwhile", label)
            staged.parent.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(staged.parent).free < row.n_bytes * 1.05:
                return self._waits(requests, "no_room", f"{name}: the NAS has no room for its {row.n_bytes} bytes", label)
            _event(self.tape, requests, "begun", label=label)
            copying = True
            shutil.copytree(self.drive.mount() / cartridges.SETS_DIR / copy.folder, staged)
            _settle(staged)
            entries = _entries(staged)
            if digest_of(entries) != row.digest:
                raise OSError("the copy is not what was read")
            copying = False
            if _predates_a_correction(place, staged):
                _event(self.tape, requests, "failed", code="overtaken")
                self.result.failed.append(f"{name}: it was corrected after it went on tape, so this copy is not as "
                                          "recorded any more and is not put there")
                return None
            if self._changed(row, place, seen):
                return self._waits(requests, "changed", f"{name}: its place on the NAS changed while the tape was read, "
                                   "and was left as it is", label)
            _put(staged, place, row, entries)
        except NotReadInTime as error:
            return self._waits(requests, "nas_failed", f"{name}: what is in its place cannot be judged: {error}. If it is "
                               f"damaged, move {place.file} away by hand and run this again", label)
        except OSError as error:
            # The cartridge, or the NAS? Only the cartridge's fault is its.
            reason = read_back(self.drive, copy.folder, row.digest) if copying else None
            if reason is None:
                return self._waits(requests, "nas_failed", f"{name}: the NAS could not take it: {cause(error)}", label)
            run._checked(self.tape, {"set_id": row.set_id, "label": label, "attempt": copy.attempt}, reason)
            self.read_a_copy = True
            return self._waits(requests, "", f"{name} on {label}: {reason}", label)
        finally:
            for kept in _kept_aside(place, row.set_id):
                self.result.written.append(f"{name}: what was in its place is kept as {kept}")
            # Not on the way out of a run cut short: the next one does it.
            if staged.exists() and exception() is None:
                shutil.rmtree(staged, ignore_errors=True)
        return self._restored(requests, f"{name}: back on the NAS", label)

    def _changed(self, row: SetRow, place: Place, seen: tuple) -> bool:
        return self._place(row.key) != place or _signature(place) != seen


def restore_loaded(drive: Drive, nas_root: Path, nwb_shares: dict[str, Path], *,
                   prefix: str = DEFAULT_PREFIX) -> run.RunResult:
    """Serve every open request that the loaded cartridge can."""
    record, work = Record.read(prefix), _Restoring(drive, nas_root, nwb_shares, prefix)
    label = run._loaded(drive, record)
    asked: dict[tuple[str, str, str], list[str]] = {}
    for one in open_requests(record, prefix=prefix):
        asked.setdefault(one.key, []).append(one.request_id)
    wanted = {record.by_key(key).set_id for key in asked}
    if again := [copy for copy in record.unread(label) if copy.set_id in wanted]:
        run._read_again(drive, work.tape, record, label, again, work.result)
        record, work.read_a_copy = Record.read(prefix), True
    for key, requests in asked.items():
        row = record.by_key(key)
        if label in record.copied_to(row.set_id):
            work.serve(record, label, row, requests)
    if work.read_a_copy and (problem := run.write_index(drive, label, prefix)):
        work.result.failed.append(problem)
    record = Record.read(prefix)
    left = states(record, prefix=prefix)
    work.result.failed += [f"{one.key[0]} {one.key[1]}: no good copy is left" for one in left
                           if one.code == "no_copy" and one.key in asked]
    work.result.wants = run.restore_step(record, [one for one in left if one.state not in DONE])
    return work.result
