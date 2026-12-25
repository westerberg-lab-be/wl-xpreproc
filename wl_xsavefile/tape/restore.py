"""Bringing back what is on tape to its place on the NAS.

A request is a row, and what happens to it is a history (`schema/tape.py`).
Where it stands follows from both and from the tape record: which cartridge
it waits for changes by itself when one is lost or fails.

**Nothing on the NAS is written over.** The files are copied beside their
place, compared there with what was written to tape, and only then moved into
it. A damaged copy that is in the way is moved aside, under a name of its own,
for a person to look at (design spec
`2026-12-25-storage-and-tape-design.md`, section 8).
"""

from __future__ import annotations

import datetime
import shutil
from dataclasses import dataclass
from pathlib import Path

from wl_xsavefile.schema import DEFAULT_PREFIX
from wl_xsavefile.tape import cartridge as cartridges
from wl_xsavefile.tape import run
from wl_xsavefile.tape.drive import Drive
from wl_xsavefile.tape.record import LIVE, Record, SetRow
from wl_xsavefile.tape.sources import Place, archive_owner, place_of
from wl_xsavefile.tape.write import FileEntry, Source, cause, digest_of, entries_of, read_back

# How long a restored copy stays on the NAS at least.
KEEP_DAYS = 14
DONE = ("restored", "failed")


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


def ask(key: tuple[str, str, str], *, request_id: str | None = None, asked_by: str = "command",
        prefix: str = DEFAULT_PREFIX) -> str:
    """Record that this set is wanted on the NAS. Returns the request's id.
    The same id for the same set again is no second request."""
    tape, record = run._tables(prefix), Record.read(prefix)
    row = record.by_key(key)
    if row is None or not _readable(record, row):
        raise NotOnTape(f"{key[0]} {key[1]}: no cartridge in a good state holds this version")
    now = run.now_utc()
    request_id = request_id or f"cmd-{now:%Y%m%dT%H%M%S%f}"
    if held := (tape.RestoreRequest & {"request_id": request_id}).to_dicts():
        if (held[0]["kind"], held[0]["owner"], held[0]["version"]) != key:
            raise ValueError(f"request {request_id} was made for something else")
        return request_id
    tape.RestoreRequest.insert1({"request_id": request_id, "asked_at": now, "asked_by": asked_by,
                                 "kind": key[0], "owner": key[1], "version": key[2]})
    return request_id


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
        present = versions[-1:]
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
                         record.cartridges[label].place if label in record.cartridges else None, until))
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


def _aside(path: Path, set_id: int) -> str:
    """Move what is in the way to a name of its own."""
    number = 1
    while (kept := path.with_name(f"{path.name}.damaged-{set_id}-{number}")).exists():
        number += 1
    path.rename(kept)
    return kept.name


def _seal(root: Path) -> None:
    from wl_xsavefile.archive.stage import SENTINEL_NAME

    if not (root / SENTINEL_NAME).exists():
        (root / SENTINEL_NAME).write_text(run.now_utc().isoformat(), encoding="utf-8")


def _whole_folder_is_there(root: Path, digest: str) -> bool:
    try:
        return root.is_dir() and digest_of(_entries(root)) == digest
    except OSError:
        return False


def _put(staged: Path, place: Place, row: SetRow, entries: tuple[FileEntry, ...]) -> list[str]:
    """Move the proven files into place. Returns what was moved aside."""
    aside = []
    if place.whole_folder:
        if place.root.exists():
            aside.append(_aside(place.root, row.set_id))
        staged.rename(place.root)
        _seal(place.root)
        return aside
    # The description first: the NWB file is what says that all is there.
    for entry in sorted(entries, key=lambda entry: entry.relative_path.endswith(".nwb")):
        target = place.root / entry.relative_path
        if target.exists():
            try:
                if _entries(place.root, (entry.relative_path,)) == (entry,):
                    continue  # left by a run that was cut short, or never damaged
            except OSError:
                pass
            aside.append(_aside(target, row.set_id))
        (staged / entry.relative_path).rename(target)
    shutil.rmtree(staged)  # this command's own folder, with only what was there already
    return aside


def restore_loaded(drive: Drive, nas_root: Path, nwb_shares: dict[str, Path], *,
                   prefix: str = DEFAULT_PREFIX) -> run.RunResult:
    """Serve every open request that the loaded cartridge can."""
    tape, record, result = run._tables(prefix), Record.read(prefix), run.RunResult()
    label = run._loaded(drive, record)
    asked: dict[tuple[str, str, str], list[str]] = {}
    for one in open_requests(record, prefix=prefix):
        asked.setdefault(one.key, []).append(one.request_id)
    wanted = {record.by_key(key).set_id for key in asked}
    if again := [copy for copy in record.unread(label) if copy.set_id in wanted]:
        run._read_again(drive, tape, record, label, again, result)
        record = Record.read(prefix)
    for key, requests in asked.items():
        row, name = record.by_key(key), f"{key[0]} {key[1]}"
        if label not in record.copied_to(row.set_id):
            continue
        place = place_of(*key, nas_root, nwb_shares, prefix=prefix)
        if place is None:
            result.failed.append(f"{name}: its place on the NAS is not known here. An NWB file needs its --nwb-share")
            continue
        if place.share_problem:
            result.failed.append(f"{name}: {place.share_problem}")
            continue
        if place.overtaken:
            _event(tape, requests, "failed", code="overtaken")
            result.failed.append(f"{name}: a newer version is recorded for its place, so this one is not put there")
            continue
        until = run.now_utc().replace(microsecond=0) + datetime.timedelta(days=KEEP_DAYS)
        if place.whole_folder and _whole_folder_is_there(place.root, row.digest):
            _seal(place.root)
            _event(tape, requests, "restored", keep_until=until)
            result.written.append(f"{name}: it was on the NAS already, whole")
            continue
        _event(tape, requests, "begun", label=label)
        copy = [one for one in record.attempts(row.set_id, label) if one.good][-1]
        staged = place.root.parent / f".wlxsf-restoring-{row.set_id}" if place.whole_folder else \
            place.root / f".wlxsf-restoring-{row.set_id}"
        try:
            staged.parent.mkdir(parents=True, exist_ok=True)
            if staged.exists():
                shutil.rmtree(staged)  # this command's own, from a run cut short
            if shutil.disk_usage(staged.parent).free < row.n_bytes * 1.05:
                _event(tape, requests, "waits", code="no_room", label=label)
                result.failed.append(f"{name}: the NAS has no room for its {row.n_bytes} bytes")
                continue
            shutil.copytree(drive.mount() / cartridges.SETS_DIR / copy.folder, staged)
            entries = _entries(staged)
            if digest_of(entries) != row.digest:
                raise OSError("the copy is not what was read")
            aside = _put(staged, place, row, entries)
        except OSError as error:
            # The cartridge, or the NAS? Only the cartridge's fault is its.
            reason = read_back(drive, copy.folder, row.digest)
            if reason is None:
                _event(tape, requests, "waits", code="nas_failed", label=label)
                result.failed.append(f"{name}: {label} is good, but the NAS could not take it: {cause(error)}")
            else:
                run._checked(tape, {"set_id": row.set_id, "label": label, "attempt": copy.attempt}, reason)
                _event(tape, requests, "waits", label=label)
                result.failed.append(f"{name} on {label}: {reason}")
            continue
        _event(tape, requests, "restored", label=label, keep_until=until)
        result.written.append(f"{name}: back on the NAS")
        result.written += [f"{name}: what was there is damaged, and is kept as {kept}" for kept in aside]
    if problem := run.write_index(drive, label, prefix):
        result.failed.append(problem)
    record = Record.read(prefix)
    left = states(record, prefix=prefix)
    result.failed += [f"{one.key[0]} {one.key[1]}: no good copy is left" for one in left
                      if one.code == "no_copy" and one.key in asked]
    result.wants = run.wants(record, [], [one for one in left if one.state not in DONE])
    return result
