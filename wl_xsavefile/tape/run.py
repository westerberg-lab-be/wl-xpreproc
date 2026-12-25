"""What `wlxsf tape` does: label a pair, write what waits to the cartridge
that is loaded, and say what a person should do next.

The order for each set: its source is proven, the attempt is recorded, the
files are written, the cartridge is unmounted and mounted, every file is read
back, and the check is recorded. A run cut short anywhere leaves an attempt
without a check, which is no copy, and the next run makes another.

**Nothing here deletes from the NAS.**
"""

from __future__ import annotations

import datetime
import errno
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from wl_xsavefile.schema import DEFAULT_PREFIX
from wl_xsavefile.tape import cartridge as cartridges
from wl_xsavefile.tape.cartridge import ForeignCartridge, Label, label_for
from wl_xsavefile.tape.drive import Drive, DriveError
from wl_xsavefile.tape.record import LIVE, Record
from wl_xsavefile.tape.sources import Waiting, sources
from wl_xsavefile.tape.write import FileEntry, Source, SourceNotProven, check_set, digest_of, entries_of, write_set


class WrongCartridge(Exception):
    """Another cartridge is needed. The text says which."""


@dataclass
class RunResult:
    written: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    wants: str | None = None  # what a person should do next; None: nothing waits


def now_utc() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _tables(prefix: str):
    from wl_xsavefile.schema import tape

    tape.activate(prefix=prefix)
    return tape


def mark(label: str, state: str, reason: str, *, place: str | None = None, request_id: str = "",
         prefix: str = DEFAULT_PREFIX) -> None:
    """Record a cartridge's new state. Its place stays unless given."""
    tape = _tables(prefix)
    if not tape.Cartridge & {"label": label}:
        raise ValueError(f"{label} is not in the record")
    latest = (tape.CartridgeChange & {"label": label}).to_dicts(order_by="changed_at DESC", limit=1)
    changed_at = now_utc()
    if latest:
        # Two changes in one microsecond, or a clock set back, keep their order.
        changed_at = max(changed_at, latest[0]["changed_at"] + datetime.timedelta(microseconds=1))
    tape.CartridgeChange.insert1({"label": label, "changed_at": changed_at, "state": state, "reason": reason,
                                  "place": place or (latest[0]["place"] if latest else "lab"),
                                  "request_id": request_id})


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
    label = label_for(pair, side, made_at=now_utc().isoformat(timespec="seconds"))
    make_cartridge(drive, label, kind, prefix)
    return label.label, f"load a blank cartridge for {label.partner}" if side == "A" else None


def _index(label: str, prefix: str) -> dict:
    """What a cartridge's index says: all sets and copies, with the files of
    its own, and every hold. Who held and in what words stays out: nobody
    can take it off a cartridge again."""
    import collections

    from wl_xsavefile.schema import archive

    tape = _tables(prefix)
    archive.activate(prefix=prefix)
    text = lambda moment: moment.isoformat()  # noqa: E731
    changes, copies, checks = (collections.defaultdict(list) for _ in range(3))
    for row in tape.CartridgeChange.to_dicts(order_by="changed_at"):
        changes[row["label"]].append({**{k: row[k] for k in ("state", "place", "reason", "request_id")},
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
            files = (tape.TapeSet.File & {"set_id": row["set_id"]}).to_dicts(order_by="relative_path")
            own.append({**one, "files": [[f["relative_path"], f["n_bytes"], f["blake3"]] for f in files]})
        else:
            elsewhere.append(one)
    holds = [[row["subject"], text(row["session_datetime"]), text(row["held_at"]), row["verdict"]]
             for row in archive.ReclamationHold.to_dicts(order_by=["subject", "session_datetime", "held_at"])]
    return {"label": label, "sets": own, "elsewhere": elsewhere, "holds": holds,
            "cartridges": [{**row, "made_at": text(row["made_at"]), "ours": bool(row["ours"]),
                            "changes": changes[row["label"]]} for row in tape.Cartridge.to_dicts(order_by="label")]}


def write_index(drive: Drive, label: str, prefix: str) -> str | None:
    """The cartridge's index, unless its newest says the same. None when it
    reads back, else what is wrong."""
    wanted = _index(label, prefix)
    held = cartridges.latest_index(drive.mount())
    if held is not None and all(held.get(key) == value for key, value in wanted.items()):
        return None
    cartridges.write_index(drive.mount(), {**wanted, "written_at": now_utc().isoformat()})
    drive.unmount()
    held = cartridges.latest_index(drive.mount())
    same = held is not None and all(held.get(key) == value for key, value in wanted.items())
    return None if same else f"{label}: its index does not read back as it was written"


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
            tape.TapeSet.File.insert({"set_id": set_id, "relative_path": e.relative_path, "n_bytes": e.n_bytes,
                                      "blake3": e.blake3} for e in entries)
        else:
            tape.TapeSet.update1({"set_id": set_id, "pair": pair})
        tried = (tape.TapeCopy & {"set_id": set_id, "label": label}).to_arrays("attempt")
        attempt = int(max(tried, default=0)) + 1
        tape.TapeCopy.insert1({"set_id": set_id, "label": label, "attempt": attempt, "folder": f"{set_id}-{attempt}",
                               "begun_at": now_utc().replace(microsecond=0)})
    return set_id, attempt


def _write_one(drive: Drive, tape, one: Waiting, set_id: int | None, pair: int, label: str) -> str | None:
    """One attempt, from proof to check. None when it is a good copy."""
    entries = entries_of(one.source)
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

    folder = write_set(drive, one.source, entries, begin)
    reason = check_set(drive, folder, entries)
    tape.TapeCheck.insert1({**begun, "label": label, "checked_at": now_utc(), "good": reason is None,
                            "reason": (reason or "")[:255]})
    return reason


def _loaded(drive: Drive, record: Record) -> str:
    """The label of the loaded cartridge, when it may be written."""
    held = cartridges.read_label(drive.mount())
    if held is None:
        raise WrongCartridge("the cartridge loaded is blank: label it with `wlxsf tape new-pair`")
    row = record.cartridges.get(held.label)
    if row is None or (row.pair, row.side) != (held.pair, held.side):
        raise ForeignCartridge(f"{held.label} is not in the record as its label says: nothing was written. If the "
                               "record was lost, `wlxsf tape rebuild` reads it from cartridges")
    if row.state not in LIVE:
        raise WrongCartridge(f"{held.label} is marked {row.state}: nothing is written to it")
    return held.label


def wants(record: Record, waiting: list[Waiting]) -> str | None:
    """What a person should do next, None when all that waits is on tape."""
    keys = {one.key for one in waiting}
    for label, row in sorted(record.cartridges.items()):
        if row.state in LIVE and any(
                lacking.key in keys and len(record.copied_to(lacking.set_id)) < 2 and not record.stranded(lacking)
                and not record.given_up(lacking.set_id, label) for lacking in record.lacks(label)):
            return f"load {label}"
    unplaced = set(record.unplaced(one.key for one in waiting))
    sizes = [one.n_bytes for one in waiting if one.key in unplaced]
    pair = record.open_pair()
    if pair is not None and any(record.fits_pair(pair, size) for size in sizes):
        return f"load {record.live(pair)[0].label}"
    if sizes and pair is None:
        return "load a blank cartridge and run `wlxsf tape new-pair`"
    return None


def _staged(staging: Path, set_id: int) -> Path:
    return staging / f"wlxsf-set-{set_id}"


def _stage(drive: Drive, tape, record: Record, label: str, staging: Path, set_ids: list[int], result: RunResult) -> None:
    """Read sets off the loaded cartridge into `staging`, as many as its disk
    takes. One that does not read back is recorded as a failed check: the
    record must not go on calling it a copy."""
    for set_id in set_ids:
        row, final = record.sets[set_id], _staged(staging, set_id)
        if final.exists():
            continue
        if shutil.disk_usage(staging).free < row.n_bytes * 1.05:
            break
        partial = staging / f".part-{final.name}"
        if partial.exists():
            shutil.rmtree(partial)  # this command's own, from a run cut short
        copy = [one for one in record.attempts(set_id, label) if one.good][-1]
        try:
            shutil.copytree(drive.mount() / cartridges.SETS_DIR / copy.folder, partial)
            entries = entries_of(Source(kind=row.kind, owner=row.owner, version=row.version, root=partial))
            reason = None if digest_of(entries) == row.digest else "it reads back otherwise than it was written"
        except OSError as error:  # `shutil.Error` is one
            reason = f"it cannot be read: {error}"
        if reason is None:
            partial.rename(final)
            continue
        tape.TapeCheck.insert1({"set_id": set_id, "label": label, "attempt": copy.attempt, "checked_at": now_utc(),
                                "good": False, "reason": reason[:255]})
        result.failed.append(f"{row.kind} {row.owner} on {label}: {reason}")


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
    if held is None:
        if others:
            raise WrongCartridge(f"{label} has a partner, {others[0].label}: mark that lost, damaged or retired first")
        used = {c.side for c in record.cartridges.values() if c.pair == kept.pair}
        free = [side for side in cartridges.SIDES if side not in used]
        if not free:
            raise WrongCartridge(f"pair {kept.pair} has used up its labels: copy its sessions to a new pair")
        made = label_for(kept.pair, free[0], partner_side=kept.side,
                         made_at=now_utc().isoformat(timespec="seconds"))
        make_cartridge(drive, made, kind, prefix)
        if kept.state == "full":
            mark(made.label, "full", "replaced", prefix=prefix)
        record = Record.read(prefix)
        others, held = [record.cartridges[made.label]], made
    needed = [row.set_id for row in record.sets.values()
              if label in record.copied_to(row.set_id) and len(record.copied_to(row.set_id)) < 2]
    staging.mkdir(parents=True, exist_ok=True)
    if held.label == label:
        _stage(drive, tape, record, label, staging, needed, result)
    elif others and held.label == others[0].label:
        for set_id in needed:
            row, root = record.sets[set_id], _staged(staging, set_id)
            if not root.exists():
                continue
            one = Waiting(Source(kind=row.kind, owner=row.owner, version=row.version, root=root, digest=row.digest),
                          now_utc(), row.n_bytes)
            name = f"{row.kind} {row.owner} on {held.label}"
            try:
                reason = _write_one(drive, tape, one, set_id, row.pair, held.label)
            except (OSError, SourceNotProven) as error:
                reason = str(error)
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
        if any(_staged(staging, set_id).exists() for set_id in left):
            result.wants = f"load {others[0].label}" if others else f"load a blank cartridge for {label}'s partner"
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
    pair, by_key = record.cartridges[label].pair, {one.key: one for one in waiting}

    def attempt(one: Waiting, set_id: int | None) -> bool:
        """False when the cartridge took no more."""
        nonlocal record
        name = f"{one.source.kind} {one.source.owner}"
        try:
            reason = _write_one(drive, tape, one, set_id, pair, label)
            if reason is None:
                result.written.append(f"{name} on {label}")
            else:
                result.failed.append(f"{name} on {label}: {reason}")
        except SourceNotProven as error:
            result.failed.append(f"{name}: {error}")
        except OSError as error:
            result.failed.append(f"{name} on {label}: {error}")
            return error.errno != errno.ENOSPC
        finally:
            record = Record.read(prefix)
        return True

    going = True
    for lacking in record.lacks(label):
        one = by_key.get(lacking.key)
        if one is None or len(record.copied_to(lacking.set_id)) >= 2 or record.stranded(lacking):
            continue
        if record.given_up(lacking.set_id, label):
            result.failed.append(f"{lacking.kind} {lacking.owner}: {label} failed it too often. Mark it damaged and "
                                 "make its replacement")
            continue
        if not (going := attempt(one, lacking.set_id)):
            break
    if going and record.open_pair() == pair:
        largest = min(c.usable_bytes for c in record.live(pair))
        for key in record.unplaced(one.key for one in waiting):
            one, row = by_key[key], record.by_key(key)
            if one.n_bytes > largest:
                result.failed.append(f"{one.source.kind} {one.source.owner}: its {one.n_bytes} bytes are more than an "
                                     f"empty cartridge takes ({largest})")
            elif record.fits_pair(pair, one.n_bytes) and one.n_bytes <= drive.free_bytes():
                if not (going := attempt(one, row.set_id if row else None)):
                    break
        left = [by_key[key].n_bytes for key in record.unplaced(one.key for one in waiting)]
        left = [size for size in left if size <= largest]
        if not going or (left and not any(record.fits_pair(pair, size) for size in left)):
            for side in record.live(pair):
                mark(side.label, "full", "no_room", prefix=prefix)
            record = Record.read(prefix)
    problem = write_index(drive, label, prefix)
    if problem:
        result.failed.append(problem)
    result.wants = wants(record, waiting)
    return result
