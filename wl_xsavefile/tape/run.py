"""What `wlxsf tape` does: label a pair, write what waits to the cartridge
that is loaded, and say what a person should do next.

The order for each set: its source is proven, the attempt is recorded, the
files are written, the cartridge is unmounted and mounted, every file is read
back, and the check is recorded. A run cut short anywhere leaves an attempt
without a check, which is no copy, and the next run makes another. What the
cartridge itself refuses is a failed check.

**Nothing here deletes from the NAS.**
"""

from __future__ import annotations

import datetime
import errno
import shutil
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from wl_xsavefile.schema import DEFAULT_PREFIX
from wl_xsavefile.tape import cartridge as cartridges
from wl_xsavefile.tape.cartridge import ForeignCartridge, Label, label_for
from wl_xsavefile.tape.drive import Drive, DriveError
from wl_xsavefile.tape.record import LIVE, Record
from wl_xsavefile.tape.sources import Waiting, sources
from wl_xsavefile.tape.write import (
    FileEntry,
    Source,
    SourceNotProven,
    cause,
    check_set,
    digest_of,
    entries_of,
    read_back,
    write_set,
)


class WrongCartridge(Exception):
    """Another cartridge is needed. The text says which."""


class CartridgeFailed(Exception):
    """The cartridge, not the source, gave an error. It is recorded."""


@dataclass
class RunResult:
    written: list[str] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    wants: str | None = None  # what a person should do next; None: nothing waits


def now_utc() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _tables(prefix: str):
    from wl_xsavefile.schema import tape

    tape.activate(prefix=prefix)
    return tape


def _moment(tape, label: str) -> datetime.datetime:
    """Now, but after every change and check of this cartridge: the latest is
    the one that holds, also when the clock was set back."""
    after = [row["changed_at"] for row in
             (tape.CartridgeChange & {"label": label}).to_dicts(order_by="changed_at DESC", limit=1)]
    after += [row["checked_at"] for row in
              (tape.TapeCheck & {"label": label}).to_dicts(order_by="checked_at DESC", limit=1)]
    return max([now_utc(), *(moment + datetime.timedelta(microseconds=1) for moment in after)])


def mark(label: str, state: str | None, reason: str, *, place: str | None = None, request_id: str = "",
         usable_bytes: int | None = None, prefix: str = DEFAULT_PREFIX) -> str:
    """Record a cartridge's new state, its new place, or both; what is not
    given stays. Returns its state."""
    tape = _tables(prefix)
    if not tape.Cartridge & {"label": label}:
        raise ValueError(f"{label} is not in the record")
    latest = (tape.CartridgeChange & {"label": label}).to_dicts(order_by="changed_at DESC", limit=1)
    state = state or (latest[0]["state"] if latest else "retired")
    tape.CartridgeChange.insert1({"label": label, "changed_at": _moment(tape, label), "state": state, "reason": reason,
                                  "place": place or (latest[0]["place"] if latest else "lab"),
                                  "request_id": request_id, "usable_bytes": usable_bytes})
    return state


def _checked(tape, copy: dict, reason: str | None) -> None:
    tape.TapeCheck.insert1({**{name: copy[name] for name in ("set_id", "label", "attempt")},
                            "checked_at": _moment(tape, copy["label"]), "good": reason is None,
                            "reason": (reason or "")[:255]})


def record_cartridge(label: Label, kind: str, capacity_bytes: int, prefix: str) -> None:
    import datajoint as dj

    tape = _tables(prefix)
    with dj.conn().transaction:
        tape.Cartridge.insert1({"label": label.label, "pair": label.pair, "side": label.side, "kind": kind,
                                "capacity_bytes": capacity_bytes, "ours": 1,
                                "made_at": datetime.datetime.fromisoformat(label.made_at)})
        mark(label.label, "open", "made", place="lab", prefix=prefix)


def make_cartridge(drive: Drive, label: Label, kind: str, prefix: str) -> None:
    """Label the loaded blank cartridge and record it. One this same call
    labelled before it was cut short is only recorded."""
    held = cartridges.read_label(drive.mount())
    if held is None:
        cartridges.write_label(drive.mount(), label)
        drive.unmount()
        held = cartridges.read_label(drive.mount())
    if held is None or held.label != label.label:
        raise ForeignCartridge(f"the cartridge loaded is {held.label if held else 'still blank'}, and a blank one is "
                               f"needed for {label.label}")
    if not cartridges.is_unused(drive.mount()):
        raise ForeignCartridge(f"the cartridge loaded is {held.label}, is not in the record, and is not empty: the "
                               "record was lost, or is another lab's. `wlxsf tape rebuild` reads it from cartridges")
    record_cartridge(held, kind, drive.capacity_bytes(), prefix)


def new_pair(drive: Drive, kind: str, *, prefix: str = DEFAULT_PREFIX) -> tuple[str, str | None]:
    """Label the loaded blank cartridge: the next pair's A, or its B when A is
    made. Returns the label, and what is needed next."""
    record = Record.read(prefix)
    newest = max((c.pair for c in record.cartridges.values()), default=0)
    sides = {c.side for c in record.cartridges.values() if c.pair == newest}
    if newest and sides == {"A"}:
        pair, side = newest, "B"
    elif (open_pair := record.open_pair()) is not None:
        raise WrongCartridge(f"pair {open_pair} is open and has room: one pair is filled at a time")
    else:
        pair, side = newest + 1, "A"
    label = label_for(pair, side, made_at=now_utc().isoformat(timespec="microseconds"))
    make_cartridge(drive, label, kind, prefix)
    return label.label, f"load a blank cartridge for {label.partner}" if side == "A" else None


def _index(label: str, prefix: str) -> dict:
    """What a cartridge's index says: all sets and copies, with the files of
    its own, every hold, and what a person released and what left the NAS. Who held and in what words stays out: nobody
    can take it off a cartridge again."""
    import collections

    from wl_xsavefile.schema import archive

    tape = _tables(prefix)
    archive.activate(prefix=prefix)
    text = lambda moment: moment.isoformat()  # noqa: E731
    changes, copies, checks = (collections.defaultdict(list) for _ in range(3))
    for row in tape.CartridgeChange.to_dicts(order_by="changed_at"):
        changes[row["label"]].append({**{k: row[k] for k in ("state", "place", "reason", "request_id", "usable_bytes")},
                                      "changed_at": text(row["changed_at"])})
    for row in tape.TapeCheck.to_dicts(order_by="checked_at"):
        checks[(row["set_id"], row["label"], row["attempt"])].append(
            {"checked_at": text(row["checked_at"]), "good": bool(row["good"]), "reason": row["reason"]})
    for row in tape.TapeCopy.to_dicts(order_by=["set_id", "label", "attempt"]):
        copies[row["set_id"]].append({"label": row["label"], "attempt": row["attempt"], "folder": row["folder"],
                                      "begun_at": text(row["begun_at"]),
                                      "checks": checks[(row["set_id"], row["label"], row["attempt"])]})
    own, elsewhere = [], []
    for row in tape.TapeSet.to_dicts(order_by="set_id"):
        one = {**row, "chosen_at": text(row["chosen_at"]), "copies": copies[row["set_id"]]}
        if any(copy["label"] == label for copy in one["copies"]):
            files = (tape.TapeSet.File & {"set_id": row["set_id"]}).to_dicts(order_by="file_no")
            own.append({**one, "files": [[f["relative_path"], f["n_bytes"], f["blake3"]] for f in files]})
        else:
            elsewhere.append(one)
    holds = [[row["subject"], text(row["session_datetime"]), text(row["held_at"]), row["verdict"]]
             for row in archive.ReclamationHold.to_dicts(order_by=["subject", "session_datetime", "held_at"])]
    decided = {name: [{**row, "happened_at": text(row["happened_at"])} for row in table.to_dicts(order_by="KEY")]
               for name, table in (("releases", tape.NasRelease), ("removals", tape.NasRemoval))}
    return {"label": label, "sets": own, "elsewhere": elsewhere, "holds": holds, **decided,
            "cartridges": [{**row, "made_at": text(row["made_at"]), "ours": bool(row["ours"]),
                            "changes": changes[row["label"]]} for row in tape.Cartridge.to_dicts(order_by="label")]}


def write_index(drive: Drive, label: str, prefix: str) -> str | None:
    """The cartridge's index, unless its newest says the same. None when it
    reads back, else what is wrong."""
    wanted = _index(label, prefix)

    def says_so() -> bool:
        held = cartridges.latest_index(drive.mount())
        return held is not None and all(held.get(key) == value for key, value in wanted.items())

    try:
        if says_so():
            return None
        cartridges.write_index(drive.mount(), {**wanted, "written_at": now_utc().isoformat()})
        drive.unmount()
        return None if says_so() else f"{label}: its index does not read back as it was written"
    except OSError as error:
        return f"{label}: its index cannot be written: {cause(error)}"


def _begin(tape, source, entries: tuple[FileEntry, ...], set_id: int | None, pair: int, label: str) -> tuple[int, int]:
    """Record the set (or that it moves to `pair`) and one more attempt."""
    import datajoint as dj

    with dj.conn().transaction:
        if set_id is None:
            tape.TapeSet.insert1({
                "kind": source.kind, "owner": source.owner, "version": source.version, "digest": digest_of(entries),
                "n_bytes": sum(e.n_bytes for e in entries), "n_files": len(entries), "pair": pair,
                "chosen_at": now_utc().replace(microsecond=0)})
            set_id = int(dj.conn().query("SELECT LAST_INSERT_ID()").fetchone()[0])
            tape.TapeSet.File.insert({"set_id": set_id, "file_no": number, "relative_path": e.relative_path,
                                      "n_bytes": e.n_bytes, "blake3": e.blake3}
                                     for number, e in enumerate(entries, start=1))
        else:
            tape.TapeSet.update1({"set_id": set_id, "pair": pair})
        tried = (tape.TapeCopy & {"set_id": set_id, "label": label}).to_arrays("attempt")
        attempt = int(max(tried, default=0)) + 1
        tape.TapeCopy.insert1({"set_id": set_id, "label": label, "attempt": attempt, "folder": f"{set_id}-{attempt}",
                               "begun_at": now_utc().replace(microsecond=0)})
    return set_id, attempt


def _measure(drive: Drive, tape, label: str, prefix: str, *, free: int | None = None) -> None:
    """Record that the cartridge takes less than its maker says."""
    if free is None:
        drive.mount()
        free = max(drive.free_bytes(), 0)
    mark(label, None, "measured", usable_bytes=Record.read(prefix).written_bytes(label) + free, prefix=prefix)


def _write_one(drive: Drive, tape, one: Waiting, set_id: int | None, pair: int, label: str, prefix: str) -> str | None:
    """One attempt, from proof to check. None when it is a good copy, else
    why not. `CartridgeFailed` when the medium itself gave an error, but for
    a full one, which is only recorded as full."""
    try:
        entries = entries_of(one.source)
    except OSError as error:
        raise SourceNotProven(f"a file of it cannot be read: {cause(error)}") from error
    if set_id is not None:
        # Compared before writing: a source that was damaged since the first
        # copy must not take tape on every run. By the digest, which is there
        # also when a rebuilt record lacks the list of files.
        if digest_of(entries) != (tape.TapeSet & {"set_id": set_id}).fetch1("digest"):
            raise SourceNotProven("the NAS copy is not what the first tape copy was made from")
    begun: dict = {}

    def begin() -> str:
        begun["set_id"], begun["attempt"] = _begin(tape, one.source, entries, set_id, pair, label)
        return f"{begun['set_id']}-{begun['attempt']}"

    try:
        reason = check_set(drive, write_set(drive, one.source, entries, begin), entries)
    except OSError as error:
        if not begun:
            raise CartridgeFailed(cause(error)) from error
        _checked(tape, {**begun, "label": label}, f"it could not be written: {cause(error)}")
        if error.errno != errno.ENOSPC:
            raise CartridgeFailed(cause(error)) from error
        _measure(drive, tape, label, prefix, free=0)
        return "the cartridge is full, earlier than the record says"
    _checked(tape, {**begun, "label": label}, reason)
    return reason


def _loaded(drive: Drive, record: Record) -> str:
    """The label of the loaded cartridge, when it may be written."""
    held = cartridges.read_label(drive.mount())
    if held is None:
        raise WrongCartridge("the cartridge loaded is blank: label it with `wlxsf tape new-pair`")
    row = record.cartridges.get(held.label)
    if row is None or (row.pair, row.side, row.made_at) != (
            held.pair, held.side, datetime.datetime.fromisoformat(held.made_at)):
        raise ForeignCartridge(f"{held.label} is not in the record as its label says: nothing was written. If the "
                               "record was lost, `wlxsf tape rebuild` reads it from cartridges")
    if row.state not in LIVE:
        raise WrongCartridge(f"{held.label} is marked {row.state}: nothing is written to it. If it is good after all, "
                             f"`wlxsf tape mark {held.label} full --reason found`, and it is read again")
    return held.label


def _read_again(drive: Drive, tape, record: Record, label: str, copies: list, result: RunResult) -> None:
    """Read copies on the loaded cartridge back, and record what is found."""
    for copy in copies:
        row = record.sets[copy.set_id]
        reason = read_back(drive, copy.folder, row.digest)
        _checked(tape, {"set_id": copy.set_id, "label": label, "attempt": copy.attempt}, reason)
        name = f"{row.kind} {row.owner} on {label}"
        if reason is None:
            result.checked.append(name)
        else:
            result.failed.append(f"{name}: {reason}")


def check_loaded(drive: Drive, *, prefix: str = DEFAULT_PREFIX) -> RunResult:
    """Read every copy on the loaded cartridge again."""
    tape, record, result = _tables(prefix), Record.read(prefix), RunResult()
    label = _loaded(drive, record)
    _read_again(drive, tape, record, label, [c for c in record.copies if c.label == label and (c.good or c.unread)],
                result)
    if problem := write_index(drive, label, prefix):
        result.failed.append(problem)
    return result


def _load(record: Record, label: str) -> str:
    place = record.cartridges[label].place
    return f"load {label}" + ("" if place == "lab" else f", which is {place}")


def _largest(record: Record, pair: int) -> int:
    return min(c.usable_bytes for c in record.live(pair))


_WHEN = {"no_room": " when the NAS has room", "nas_failed": " when the NAS can take it",
         "no_place": " when its place on the NAS is known"}


def restore_step(record: Record, asked: Iterable) -> str | None:
    """What to do for those who wait (`restore.py::State`), one that nothing
    but its cartridge holds up before the others."""
    for one in sorted(asked, key=lambda one: one.code in _WHEN):
        return (f"{_load(record, one.label)}, and run `wlxsf tape restore`{_WHEN.get(one.code, '')}: "
                f"{one.key[0]} {one.key[1]} was asked for")
    return None


def wants(record: Record, waiting: list[Waiting], asked: Iterable = ()) -> str | None:
    """What a person should do next: first for those who wait, then for the
    writing, which goes on meanwhile. None only when nobody waits, all that
    waits is on tape, and every present version that was begun has its two
    copies."""
    restoring, writing = restore_step(record, asked), _writing_step(record, waiting)
    return f"{restoring}. For writing: {writing}" if restoring and writing else restoring or writing


def _writing_step(record: Record, waiting: list[Waiting]) -> str | None:
    keys = {one.key for one in waiting}
    live = sorted(label for label, row in record.cartridges.items() if row.state in LIVE)
    for label in live:
        if record.unread(label):
            return f"{_load(record, label)}: what it holds counts again when it has been read"
        if not record.is_bad(label) and any(
                lacking.key in keys and not record.stranded(lacking) for lacking in record.lacks(label)):
            return _load(record, label)
    unplaced = set(record.unplaced(one.key for one in waiting))
    sizes = [one.n_bytes for one in waiting if one.key in unplaced]
    pair = record.open_pair()
    if pair is not None and any(size <= _largest(record, pair) for size in sizes):
        # Also when none fits any more: that run closes the pair.
        return _load(record, record.live(pair)[0].label)
    if sizes and pair is None:
        return "load a blank cartridge and run `wlxsf tape new-pair`"
    for row in record.short(keys):
        for label in sorted(record.copied_to(row.set_id)):
            bad = [c.label for c in record.live(record.cartridges[label].pair) if record.is_bad(c.label)]
            first = f"mark {bad[0]} damaged, then " if bad and bad[0] != label else ""
            return f"{first}make the second copy of what is on {label}: `wlxsf tape copy {label}`"
    left = sum(not record.on_tape(*key) for key in keys)
    return f"{left} of what waits cannot go on any cartridge there is: see the lines above" if left else None


def _staged(staging: Path, set_id: int, digest: str) -> Path:
    return staging / f"wlxsf-set-{set_id}-{digest[:12]}"


def _stage(drive: Drive, tape, record: Record, label: str, staging: Path, set_ids: list[int], result: RunResult) -> None:
    """Read sets off the loaded cartridge into `staging`, as many as its disk
    takes. One that does not read back is recorded as a failed check: the
    record must not go on calling it a copy."""
    staged = 0
    for set_id in set_ids:
        row = record.sets[set_id]
        final, name = _staged(staging, set_id, row.digest), f"{row.kind} {row.owner} on {label}"
        if final.exists():
            staged += 1
            continue
        if shutil.disk_usage(staging).free < row.n_bytes * 1.05:
            if not staged:
                result.failed.append(f"{name}: the disk of --staging has no room for its {row.n_bytes} bytes")
            break
        partial = staging / f".part-{final.name}"
        if partial.exists():
            shutil.rmtree(partial)  # this command's own, from a run cut short
        copy = [one for one in record.attempts(set_id, label) if one.good][-1]
        try:
            shutil.copytree(drive.mount() / cartridges.SETS_DIR / copy.folder, partial)
            whole = digest_of(entries_of(Source(kind=row.kind, owner=row.owner, version=row.version,
                                                root=partial))) == row.digest
        except OSError:  # `shutil.Error` is one
            whole = False
        if whole:
            partial.rename(final)
            staged += 1
            continue
        # The cartridge, or the disk? Only the cartridge's fault is recorded.
        reason = read_back(drive, copy.folder, row.digest)
        if reason is None:
            result.failed.append(f"{name}: the cartridge is good, but it could not be copied to --staging whole")
            break
        _checked(tape, {"set_id": set_id, "label": label, "attempt": copy.attempt}, reason)
        result.failed.append(f"{name}: {reason}")


def replace_partner(drive: Drive, label: str, staging: Path, kind: str, *, prefix: str = DEFAULT_PREFIX) -> RunResult:
    """One step of making `label` a new partner, by what is loaded: `label`
    itself is read into `staging`; a blank cartridge becomes the partner; and
    the partner takes what is staged. `RunResult.wants` says what to load
    next, None when every set on `label` has two copies again."""
    tape, record = _tables(prefix), Record.read(prefix)
    kept = record.cartridges.get(label)
    if kept is None or kept.state not in LIVE:
        raise WrongCartridge(f"{label} is not a cartridge in a good state, so nothing can be copied from it")
    others = [c for c in record.live(kept.pair) if c.label != label]
    held = cartridges.read_label(drive.mount())
    result = RunResult()
    # Blank, or labelled by a run that was cut short before it recorded that.
    if held is None or held.label not in record.cartridges:
        if others:
            raise WrongCartridge(f"{label} has a partner, {others[0].label}: mark that lost, damaged or retired first")
        used = {c.side for c in record.cartridges.values() if c.pair == kept.pair}
        free = [side for side in cartridges.SIDES if side not in used]
        if not free:
            raise WrongCartridge(f"pair {kept.pair} has used up its labels: copy its sessions to a new pair")
        made = label_for(kept.pair, free[0], partner_side=kept.side,
                         made_at=now_utc().isoformat(timespec="microseconds"))
        make_cartridge(drive, made, kind, prefix)
        if kept.state == "full":
            mark(made.label, "full", "replaced", prefix=prefix)
        record = Record.read(prefix)
        others, held = [record.cartridges[made.label]], made
    if held.label in (label, *(c.label for c in others)):
        _loaded(drive, record)  # the very cartridge, not one of the same name
        if again := record.unread(held.label):
            _read_again(drive, tape, record, held.label, again, result)
            record = Record.read(prefix)
    needed = [row.set_id for row in record.sets.values()
              if label in record.copied_to(row.set_id) and len(record.copied_to(row.set_id)) < 2]
    staging.mkdir(parents=True, exist_ok=True)
    if held.label == label:
        _stage(drive, tape, record, label, staging, needed, result)
    elif others and held.label == others[0].label:
        for set_id in needed:
            row = record.sets[set_id]
            root, name = _staged(staging, set_id, row.digest), f"{row.kind} {row.owner} on {held.label}"
            if not root.exists():
                continue
            if Record.read(prefix).is_bad(held.label):
                result.failed.append(f"{held.label} failed one set too often. Mark it damaged and make another")
                break
            one = Waiting(Source(kind=row.kind, owner=row.owner, version=row.version, root=root, digest=row.digest),
                          now_utc(), row.n_bytes)
            try:
                reason = _write_one(drive, tape, one, set_id, row.pair, held.label, prefix)
            except SourceNotProven as error:
                reason = str(error)
            except CartridgeFailed as error:
                result.failed.append(f"{name}: {error}")
                break
            if reason is None:
                result.written.append(name)
                shutil.rmtree(root)  # staged by this command, and now on tape
            else:
                result.failed.append(f"{name}: {reason}")
    else:
        raise WrongCartridge(f"{held.label} is loaded: load {label}, or a blank cartridge for its partner")
    problem = write_index(drive, held.label, prefix)
    if problem:
        result.failed.append(problem)
    record = Record.read(prefix)
    left = [set_id for set_id in needed
            if label in record.copied_to(set_id) and len(record.copied_to(set_id)) < 2]
    if left:
        if others and record.is_bad(others[0].label):
            result.wants = f"mark {others[0].label} damaged, then load a blank cartridge for {label}'s partner"
        elif any(_staged(staging, set_id, record.sets[set_id].digest).exists() for set_id in left):
            result.wants = f"load {others[0].label}" if others else f"load a blank cartridge for {label}'s partner"
        elif held.label == label and result.failed:
            result.wants = f"nothing was copied from {label}: see the lines above"
        else:
            result.wants = f"load {label}"
    return result


def write_loaded(drive: Drive, nas_root: Path | None, nwb_shares: dict[str, Path], *,
                 prefix: str = DEFAULT_PREFIX) -> RunResult | None:
    """Write and check everything that waits for the loaded cartridge. None
    without `nas_root`: nothing was checked."""
    found = sources(nas_root, nwb_shares, prefix=prefix)
    if found is None:
        return None
    waiting, problems = found
    tape, record = _tables(prefix), Record.read(prefix)
    result = RunResult(failed=list(problems))
    label = _loaded(drive, record)
    if again := record.unread(label):
        _read_again(drive, tape, record, label, again, result)
        record = Record.read(prefix)
    pair, by_key = record.cartridges[label].pair, {one.key: one for one in waiting}

    def takes(n_bytes: int) -> bool:
        """Whether the cartridge itself still has the room that the record
        says it has. Where not, that is recorded, or every run would ask for
        this cartridge again."""
        nonlocal record
        drive.mount()
        if n_bytes <= drive.free_bytes():
            return True
        _measure(drive, tape, label, prefix)
        record = Record.read(prefix)
        return False

    def attempt(one: Waiting, set_id: int | None) -> bool:
        """False when nothing more should be tried on this cartridge now."""
        nonlocal record
        name = f"{one.source.kind} {one.source.owner}"
        try:
            reason = _write_one(drive, tape, one, set_id, pair, label, prefix)
        except SourceNotProven as error:
            result.failed.append(f"{name}: {error}")
        except CartridgeFailed as error:
            result.failed.append(f"{name} on {label}: {error}")
            return False
        else:
            if reason is None:
                result.written.append(f"{name} on {label}")
            else:
                result.failed.append(f"{name} on {label}: {reason}")
        finally:
            record = Record.read(prefix)
        return not record.is_bad(label)

    going = not record.is_bad(label)
    for lacking in record.lacks(label) if going else []:
        one = by_key.get(lacking.key)
        if one is None or record.stranded(lacking) or not takes(lacking.n_bytes):
            continue
        if not (going := attempt(one, lacking.set_id)):
            break
    if going and record.open_pair() == pair:
        largest = _largest(record, pair)
        for key in record.unplaced(by_key):
            one, row = by_key[key], record.by_key(key)
            if one.n_bytes > largest:
                result.failed.append(f"{one.source.kind} {one.source.owner}: its {one.n_bytes} bytes are more than an "
                                     f"empty cartridge takes ({largest})")
            elif record.fits_pair(pair, one.n_bytes, by_key) and takes(one.n_bytes):
                if not (going := attempt(one, row.set_id if row else None)):
                    break
        left = [size for size in (by_key[key].n_bytes for key in record.unplaced(by_key)) if size <= largest]
        if going and left and not any(record.fits_pair(pair, size, by_key) for size in left):
            for side in record.live(pair):
                mark(side.label, "full", "no_room", prefix=prefix)
            record = Record.read(prefix)
    if record.is_bad(label):
        result.failed.append(f"{label} failed one set too often, and nothing more goes on it. Mark it damaged and make "
                             "its replacement")
    problem = write_index(drive, label, prefix)
    if problem:
        result.failed.append(problem)
    from wl_xsavefile.tape.restore import open_requests

    result.wants = wants(record, waiting, open_requests(record, prefix=prefix))
    return result
