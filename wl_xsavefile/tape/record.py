"""The tape record as it stands, and what follows from it.

`Record` is read from the tables at once, and everything here is worked out
from it without a database: what is safe, what a cartridge still lacks, and
what fits where (design spec `2026-12-25-storage-and-tape-design.md`,
section 6).

**A copy** is an attempt whose latest check is good, on a cartridge that is
`open` or `full` now. A check from before the cartridge was last `lost`,
`damaged` or `retired` says nothing about it any more: such a copy is
**unread** until it is read back again. **On tape** is two copies on two
cartridges. An attempt without a check was cut short: it is no copy, and its
room is gone.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from functools import cached_property

from wl_xsavefile.schema import DEFAULT_PREFIX

# Of a cartridge's capacity, for the medium's own use and the indexes.
RESERVED = 0.02
# A set that failed this often on one cartridge is not tried there again: the
# cartridge is what is wrong, and every try takes its room.
MAX_ATTEMPTS = 3
# The same with the attempts that were cut short, which may be the power's
# fault and not the cartridge's.
MAX_UNFINISHED = 6
LIVE = ("open", "full")
# The kind of a cartridge that is a folder standing in for one.
FOLDER = "folder"


@dataclass(frozen=True, slots=True)
class CartridgeRow:
    label: str
    pair: int
    side: str
    capacity_bytes: int
    state: str
    place: str
    made_at: datetime.datetime | None = None
    # What it was found to take in all, where that is less than its maker says.
    measured_bytes: int | None = None
    kind: str = FOLDER

    @property
    def usable_bytes(self) -> int:
        return int(self.capacity_bytes * (1 - RESERVED))


@dataclass(frozen=True, slots=True)
class SetRow:
    set_id: int
    kind: str
    owner: str
    version: str
    digest: str
    n_bytes: int
    pair: int

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.kind, self.owner, self.version)


@dataclass(frozen=True, slots=True)
class CopyRow:
    set_id: int
    label: str
    attempt: int
    folder: str
    good: bool | None  # by its latest check; None: never checked, or unread
    unread: bool = False  # good once, before the cartridge was away


@dataclass
class Record:
    """Read once and never changed: what follows from it is kept."""

    cartridges: dict[str, CartridgeRow] = field(default_factory=dict)
    sets: dict[int, SetRow] = field(default_factory=dict)
    copies: list[CopyRow] = field(default_factory=list)

    @classmethod
    def read(cls, prefix: str = DEFAULT_PREFIX) -> Record:
        from wl_xsavefile.schema import tape

        tape.activate(prefix=prefix)
        latest, away, measured = {}, {}, {}
        for row in tape.CartridgeChange.to_dicts(order_by="changed_at"):
            latest[row["label"]] = row
            if row["state"] not in LIVE:
                away[row["label"]] = row["changed_at"]
            if row["usable_bytes"] is not None:
                measured[row["label"]] = row["usable_bytes"]
        checks = {(row["set_id"], row["label"], row["attempt"]): row for row in tape.TapeCheck.to_dicts(order_by="checked_at")}

        def copy(row: dict) -> CopyRow:
            check, since = checks.get((row["set_id"], row["label"], row["attempt"])), away.get(row["label"])
            unread = check is not None and bool(check["good"]) and since is not None and check["checked_at"] <= since
            return CopyRow(row["set_id"], row["label"], row["attempt"], row["folder"],
                           None if check is None or unread else bool(check["good"]), unread)

        return cls(
            cartridges={row["label"]: CartridgeRow(
                row["label"], row["pair"], row["side"], row["capacity_bytes"],
                # Without a change it was never finished being made.
                latest[row["label"]]["state"] if row["label"] in latest else "retired",
                latest[row["label"]]["place"] if row["label"] in latest else "elsewhere",
                row["made_at"], measured.get(row["label"]), row["kind"])
                for row in tape.Cartridge.to_dicts(order_by="label")},
            sets={row["set_id"]: SetRow(**{name: row[name] for name in SetRow.__slots__})
                  for row in tape.TapeSet.to_dicts(order_by="set_id")},
            copies=[copy(row) for row in tape.TapeCopy.to_dicts(order_by=["set_id", "label", "attempt"])])

    @cached_property
    def _attempts(self) -> dict[tuple[int, str], list[CopyRow]]:
        out = defaultdict(list)
        for copy in self.copies:
            out[(copy.set_id, copy.label)].append(copy)
        return dict(out)

    @cached_property
    def _good(self) -> dict[int, set[str]]:
        out = defaultdict(set)
        for copy in self.copies:
            if copy.good and self.cartridges[copy.label].state in LIVE:
                out[copy.set_id].add(copy.label)
        return dict(out)

    @cached_property
    def _written(self) -> dict[str, int]:
        out = defaultdict(int)
        for copy in self.copies:
            out[copy.label] += self.sets[copy.set_id].n_bytes
        return dict(out)

    @cached_property
    def _by_key(self) -> dict[tuple[str, str, str], SetRow]:
        return {row.key: row for row in self.sets.values()}

    @cached_property
    def _bad(self) -> set[str]:
        return {label for set_id, label in self._attempts if self.given_up(set_id, label)}

    def live(self, pair: int) -> list[CartridgeRow]:
        return [c for c in self.cartridges.values() if c.pair == pair and c.state in LIVE]

    def open_pair(self) -> int | None:
        """The pair that new sets go on: both its cartridges are open, and
        neither keeps failing."""
        pairs = [pair for pair in {c.pair for c in self.cartridges.values()}
                 if len(self.live(pair)) >= 2
                 and all(c.state == "open" and not self.is_bad(c.label) for c in self.live(pair))]
        return max(pairs, default=None)

    def attempts(self, set_id: int, label: str) -> list[CopyRow]:
        return self._attempts.get((set_id, label), [])

    def unread(self, label: str) -> list[CopyRow]:
        """The copies on it that count only when they are read back again."""
        return [copy for copy in self.copies if copy.label == label and copy.unread]

    def copied_to(self, set_id: int) -> set[str]:
        """The cartridges, in a good state, that hold a good copy."""
        return self._good.get(set_id, set())

    def is_safe(self, set_id: int) -> bool:
        return len(self.copied_to(set_id)) >= 2

    def on_tape(self, kind: str, owner: str, version: str) -> bool:
        """Two good copies of exactly this version, on two cartridges."""
        row = self.by_key((kind, owner, version))
        return row is not None and self.is_safe(row.set_id)

    def on_real_tape(self, kind: str, owner: str, version: str) -> bool:
        """`on_tape`, counting no folder that stands in for a cartridge: what
        a deletion may trust."""
        row = self.by_key((kind, owner, version))
        return row is not None and row.digest == version and sum(
            self.cartridges[label].kind != FOLDER for label in self.copied_to(row.set_id)) >= 2

    def written_bytes(self, label: str) -> int:
        return self._written.get(label, 0)

    def room(self, label: str) -> int:
        """What the cartridge still takes, by the record."""
        row = self.cartridges[label]
        usable = row.usable_bytes if row.measured_bytes is None else min(row.usable_bytes, row.measured_bytes)
        return usable - self.written_bytes(label)

    def lacks(self, label: str) -> list[SetRow]:
        """The sets of its pair that need a copy more and have none on it."""
        return [row for row in self.sets.values()
                if row.pair == self.cartridges[label].pair and label not in self.copied_to(row.set_id)
                and not self.is_safe(row.set_id)]

    def stranded(self, row: SetRow) -> bool:
        """Whether its pair cannot give this set its copies any more, so that
        it needs another: no side is left, or one that lacks it is full."""
        live = self.live(row.pair)
        return not live or any(c.label not in self.copied_to(row.set_id) and row.n_bytes > self.room(c.label)
                               for c in live)

    def fits_pair(self, pair: int, n_bytes: int, waiting: Collection[tuple[str, str, str]] | None = None) -> bool:
        """Whether both sides take it beside what is already promised them:
        the sets they lack, of those in `waiting` when it is given. A version
        that was overtaken is never written, so it needs no room."""
        return all(n_bytes <= self.room(c.label) - sum(
            row.n_bytes for row in self.lacks(c.label)
            if (waiting is None or row.key in waiting) and not self.stranded(row)) for c in self.live(pair))

    def given_up(self, set_id: int, label: str) -> bool:
        tried = [copy for copy in self.attempts(set_id, label) if not copy.good and not copy.unread]
        return sum(copy.good is False for copy in tried) >= MAX_ATTEMPTS or len(tried) >= MAX_UNFINISHED

    def is_bad(self, label: str) -> bool:
        """Whether it failed one set too often: nothing more goes on it."""
        return label in self._bad

    def by_key(self, key: tuple[str, str, str]) -> SetRow | None:
        return self._by_key.get(key)

    def unplaced(self, keys: Iterable[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
        """Of what waits, in its order: what no pair was chosen for, or
        what its pair cannot take any more."""
        out = []
        for key in keys:
            row = self.by_key(key)
            if row is None or (not self.is_safe(row.set_id) and self.stranded(row)):
                out.append(key)
        return out

    def short(self, keys: Iterable[tuple[str, str, str]]) -> list[SetRow]:
        """The sets that were begun and have fewer than two good copies, each
        owner's present version only: the one in `keys`, else the newest."""
        present = {key[:2]: key for key in (row.key for _, row in sorted(self.sets.items()))}
        present.update({key[:2]: key for key in keys})
        return [row for _, row in sorted(self.sets.items())
                if present[row.key[:2]] == row.key and not self.is_safe(row.set_id)]
