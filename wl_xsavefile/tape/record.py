"""The tape record as it stands, and what follows from it.

`Record` is read from the tables at once, and everything here is worked out
from it without a database: what is safe, what a cartridge still lacks, and
what fits where (design spec `2026-12-25-storage-and-tape-design.md`,
section 6).

**A copy** is an attempt whose latest check is good, on a cartridge that is
`open` or `full`. **On tape** is two copies on two cartridges. An attempt
without a check was cut short: it is no copy, and its room is gone.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from wl_xsavefile.schema import DEFAULT_PREFIX

# Of a cartridge's capacity, for the medium's own use and the indexes.
RESERVED = 0.02
# A set that fails its check this often on one cartridge is not tried there
# again: the cartridge is what is wrong, and every try takes its room.
MAX_ATTEMPTS = 3
LIVE = ("open", "full")


@dataclass(frozen=True, slots=True)
class CartridgeRow:
    label: str
    pair: int
    side: str
    capacity_bytes: int
    state: str
    place: str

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
    good: bool | None  # by its latest check; None: never checked


@dataclass
class Record:
    cartridges: dict[str, CartridgeRow] = field(default_factory=dict)
    sets: dict[int, SetRow] = field(default_factory=dict)
    copies: list[CopyRow] = field(default_factory=list)

    @classmethod
    def read(cls, prefix: str = DEFAULT_PREFIX) -> Record:
        from wl_xsavefile.schema import tape

        tape.activate(prefix=prefix)
        latest = {row["label"]: row for row in tape.CartridgeChange.to_dicts(order_by="changed_at")}
        checks = {(row["set_id"], row["label"], row["attempt"]): bool(row["good"])
                  for row in tape.TapeCheck.to_dicts(order_by="checked_at")}
        return cls(
            cartridges={row["label"]: CartridgeRow(
                row["label"], row["pair"], row["side"], row["capacity_bytes"],
                # Without a change it was never finished being made.
                latest[row["label"]]["state"] if row["label"] in latest else "retired",
                latest[row["label"]]["place"] if row["label"] in latest else "elsewhere")
                for row in tape.Cartridge.to_dicts(order_by="label")},
            sets={row["set_id"]: SetRow(**{name: row[name] for name in SetRow.__slots__})
                  for row in tape.TapeSet.to_dicts(order_by="set_id")},
            copies=[CopyRow(row["set_id"], row["label"], row["attempt"], row["folder"],
                            checks.get((row["set_id"], row["label"], row["attempt"])))
                    for row in tape.TapeCopy.to_dicts(order_by=["set_id", "label", "attempt"])])

    def live(self, pair: int) -> list[CartridgeRow]:
        return [c for c in self.cartridges.values() if c.pair == pair and c.state in LIVE]

    def open_pair(self) -> int | None:
        """The pair that new sets go on: both its cartridges are open."""
        pairs = [pair for pair in {c.pair for c in self.cartridges.values()}
                 if len(self.live(pair)) >= 2 and all(c.state == "open" for c in self.live(pair))]
        return max(pairs, default=None)

    def attempts(self, set_id: int, label: str) -> list[CopyRow]:
        return [copy for copy in self.copies if copy.set_id == set_id and copy.label == label]

    def copied_to(self, set_id: int) -> set[str]:
        """The cartridges, in a good state, that hold a good copy."""
        return {copy.label for copy in self.copies
                if copy.set_id == set_id and copy.good and self.cartridges[copy.label].state in LIVE}

    def on_tape(self, kind: str, owner: str, version: str) -> bool:
        """Two good copies of exactly this version, on two cartridges."""
        return any(row.key == (kind, owner, version) and len(self.copied_to(row.set_id)) >= 2
                   for row in self.sets.values())

    def written_bytes(self, label: str) -> int:
        return sum(self.sets[copy.set_id].n_bytes for copy in self.copies if copy.label == label)

    def room(self, label: str) -> int:
        """What the cartridge still takes, by the record."""
        return self.cartridges[label].usable_bytes - self.written_bytes(label)

    def lacks(self, label: str) -> list[SetRow]:
        """The sets of its pair that the cartridge has no good copy of."""
        return [row for row in self.sets.values()
                if row.pair == self.cartridges[label].pair and label not in self.copied_to(row.set_id)]

    def stranded(self, row: SetRow) -> bool:
        """Whether a side of its pair that lacks this set cannot take it any
        more, so that it needs another pair."""
        return any(label not in self.copied_to(row.set_id) and row.n_bytes > self.room(label)
                   for label in (c.label for c in self.live(row.pair)))

    def fits_pair(self, pair: int, n_bytes: int) -> bool:
        """Whether both sides take it beside what is already promised them."""
        return all(n_bytes <= self.room(c.label) - sum(
            row.n_bytes for row in self.lacks(c.label) if not self.stranded(row)) for c in self.live(pair))

    def given_up(self, set_id: int, label: str) -> bool:
        return sum(copy.good is False for copy in self.attempts(set_id, label)) >= MAX_ATTEMPTS

    def by_key(self, key: tuple[str, str, str]) -> SetRow | None:
        return next((row for row in self.sets.values() if row.key == key), None)

    def unplaced(self, keys: Iterable[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
        """Of what waits, in its order: what no pair was chosen for, or
        what its pair cannot take any more."""
        out = []
        for key in keys:
            row = self.by_key(key)
            if row is None or (len(self.copied_to(row.set_id)) < 2 and self.stranded(row)):
                out.append(key)
        return out
