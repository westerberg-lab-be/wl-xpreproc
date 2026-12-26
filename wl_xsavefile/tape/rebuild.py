"""The tape record read back from cartridges, when the database is lost.

A cartridge's newest index holds every cartridge, set, copy and check known
when it was written, and the files of its own sets
(`tape/run.py::_index`). So the newest cartridge gives nearly all, and each
other one its lists of files. What is added never contradicts what is there:
a disagreement refuses the whole cartridge.

**It switches leaving the NAS off** (`tape/leaving.py`).

**Holds are only told, never entered**: the index leaves out who held and
why, and a hold is a person's (design spec
`2026-12-25-storage-and-tape-design.md`, section 10).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field

from wl_xsavefile.schema import DEFAULT_PREFIX
from wl_xsavefile.tape.cartridge import INDEX_SCHEMA, latest_index, read_label
from wl_xsavefile.tape.drive import Drive


class Disagrees(Exception):
    """The cartridge cannot be read into this record. Nothing was changed."""


@dataclass
class Rebuilt:
    label: str
    added: int = 0
    without_files: list[int] = field(default_factory=list)
    load_for_files: list[str] = field(default_factory=list)
    holds: list[list[str]] = field(default_factory=list)
    releases: list[str] = field(default_factory=list)  # in force on the cartridge
    written_at: str = ""


def _moments(row: dict, *names: str) -> dict:
    return {**row, **{name: datetime.datetime.fromisoformat(row[name]) for name in names}}


def _rows(tape, index: dict) -> list[tuple[type, tuple[str, ...], list[dict]]]:
    """Each table, its key, and the index's rows for it, masters first."""
    cartridges, changes, sets, files, copies, checks = ([] for _ in range(6))
    for one in index["cartridges"]:
        row = _moments(one, "made_at")
        changes += [_moments({**change, "label": one["label"]}, "changed_at") for change in row.pop("changes")]
        cartridges.append(row)
    for one in index["sets"] + index["elsewhere"]:
        row = _moments(one, "chosen_at")
        files += [{"set_id": one["set_id"], "file_no": number, "relative_path": path, "n_bytes": size,
                   "blake3": digest} for number, (path, size, digest) in enumerate(row.pop("files", []), start=1)]
        for copy in row.pop("copies"):
            key = {"set_id": one["set_id"], "label": copy["label"], "attempt": copy["attempt"]}
            copies.append(_moments({**key, "folder": copy["folder"], "begun_at": copy["begun_at"]}, "begun_at"))
            checks += [_moments({**key, **check}, "checked_at") for check in copy["checks"]]
        sets.append(row)
    copy_key = ("set_id", "label", "attempt")
    version = ("kind", "owner", "version")
    releases, removals = ([_moments(row, "happened_at") for row in index[name]] for name in ("releases", "removals"))
    return [(tape.Cartridge, ("label",), cartridges), (tape.CartridgeChange, ("label", "changed_at"), changes),
            (tape.TapeSet, ("set_id",), sets), (tape.TapeSet.File, ("set_id", "file_no"), files),
            (tape.TapeCopy, copy_key, copies), (tape.TapeCheck, (*copy_key, "checked_at"), checks),
            (tape.NasRelease, (*version, "line", "happened_at"), releases),
            (tape.NasRemoval, (*version, "happened_at"), removals)]


def rebuild(drive: Drive, *, prefix: str = DEFAULT_PREFIX) -> Rebuilt:
    """Add what the loaded cartridge's index knows to the tables."""
    import datajoint as dj

    from wl_xsavefile.schema import tape
    from wl_xsavefile.tape import leaving

    tape.activate(prefix=prefix)
    label = read_label(drive.mount())
    index = latest_index(drive.mount()) if label is not None else None
    if index is None:
        raise Disagrees("the cartridge loaded has no whole index")
    if index["schema"] != INDEX_SCHEMA or index["label"] != label.label:
        raise Disagrees(f"its index is of {index['label']}, as {index['schema']}; this software reads {INDEX_SCHEMA} "
                        f"of {label.label}")
    found = Rebuilt(label=label.label, holds=index["holds"], written_at=index["written_at"])
    lines = {}
    for row in sorted(index["releases"], key=lambda row: row["happened_at"]):
        lines[(row["owner"], row["line"])] = row["released"]
    found.releases = [f"`{line}` of {owner}" for (owner, line), released in sorted(lines.items()) if released]
    # One transaction: a refusal halfway takes everything back.
    with dj.conn().transaction:
        known = {(row["kind"], row["owner"], row["version"]): row["set_id"] for row in tape.TapeSet.to_dicts()}
        for one in index["sets"] + index["elsewhere"]:
            other = known.get((one["kind"], one["owner"], one["version"]), one["set_id"])
            if other != one["set_id"]:
                raise Disagrees(f"{one['kind']} {one['owner']} is set {one['set_id']} on the cartridge and {other} in "
                                "the record: something was written after the record was lost and before it was read "
                                "back. A person has to settle it")
        for table, key, rows in _rows(tape, index):
            # By the sets' numbers, and never one condition for each row: a
            # set can have thousands of files.
            numbers = sorted({row["set_id"] for row in rows}) if "set_id" in key else []
            within = table & f"set_id IN ({', '.join(map(str, numbers))})" if numbers else table
            held = {tuple(row[name] for name in key): row for row in (within.to_dicts() if rows else [])}
            new = []
            for row in rows:
                there = held.get(tuple(row[name] for name in key))
                if there is None:
                    new.append(row)
                    continue
                # A set may have moved to a later pair since: the later holds.
                if table is tape.TapeSet and row["pair"] != there["pair"]:
                    if row["pair"] > there["pair"]:
                        tape.TapeSet.update1({"set_id": row["set_id"], "pair": row["pair"]})
                    row = {**row, "pair": there["pair"]}
                if any(there[name] != value for name, value in row.items()):
                    raise Disagrees(f"{table.__name__} {', '.join(str(row[name]) for name in key)} is otherwise in the "
                                    "record than on the cartridge")
            table.insert(new)
            found.added += len(new)
        # Holds and marks newer than the cartridge are not known any more, so
        # nothing leaves the NAS until a person has looked.
        for kind in leaving.KINDS:
            if leaving.on_since(kind, prefix=prefix) is not None:
                leaving.switch(kind, False, reason="rebuilt", prefix=prefix)
    with_files = set(tape.TapeSet.File.to_arrays("set_id").tolist())
    found.without_files = [int(n) for n in sorted(tape.TapeSet.to_arrays("set_id")) if n not in with_files]
    if found.without_files:
        rows = (tape.TapeCopy & [{"set_id": n} for n in found.without_files]).to_dicts()
        found.load_for_files = sorted({row["label"] for row in rows})
    return found
