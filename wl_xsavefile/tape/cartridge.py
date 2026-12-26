"""What a cartridge says about itself: its label, and its index.

**The index can make the record again.** It lists every cartridge, set, copy
and check known when it was written, and each file of this cartridge's own
sets, with what was recorded that decides a deletion (design spec
`2026-12-25-storage-and-tape-design.md`, sections 6 and 10). It is written
beside the older ones, never over them: a tape gives no room back, and a
write cut short must leave the last good one.

**No name of a person goes on a cartridge**, because nobody can take it off
again. Reasons and places are codes (`schema/tape.py`).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import blake3 as _blake3

LABEL_NAME = "wlxsf-cartridge.json"
# A label being written. One cut short leaves the cartridge blank.
_LABEL_PART = "wlxsf-cartridge.part"
INDEX_DIR = "index"
SETS_DIR = "sets"
LABEL_SCHEMA = "wlxsf-cartridge/1"
INDEX_SCHEMA = "wlxsf-tape-index/2"
SIDES = "ABCDEF"  # A and B at first; C on for a replacement of either


class ForeignCartridge(Exception):
    """Not a cartridge this software labelled, or not blank: never written."""


@dataclass(frozen=True, slots=True)
class Label:
    label: str
    pair: int
    side: str
    partner: str
    made_at: str


def _name(pair: int, side: str) -> str:
    return f"WL{pair:04d}{side}"


def label_for(pair: int, side: str, *, made_at: str, partner_side: str | None = None) -> Label:
    """The label of one side of a pair. `partner_side` is needed for a
    replacement, whose partner is the side that is left."""
    if not 1 <= pair <= 9999:
        raise ValueError(f"pair {pair}: labels go from 1 to 9999")
    if side not in SIDES:
        raise ValueError(f"side {side!r}: one of {', '.join(SIDES)}")
    partner = partner_side or {"A": "B", "B": "A"}.get(side)
    if partner is None or partner not in SIDES or partner == side:
        raise ValueError(f"side {side}: name the side it is the partner of")
    return Label(label=_name(pair, side), pair=pair, side=side, partner=_name(pair, partner), made_at=made_at)


def read_label(root: Path) -> Label | None:
    """The cartridge's label, None for a blank one. Anything else on it
    without a label of ours raises `ForeignCartridge`."""
    path = root / LABEL_NAME
    if not path.exists():
        found = sorted(entry.name for entry in root.iterdir() if entry.name != _LABEL_PART)
        if found:
            raise ForeignCartridge(f"the cartridge has no label of ours and is not blank: it holds {found[0]!r}")
        return None
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
        if held.pop("schema") != LABEL_SCHEMA:
            raise ValueError("another schema")
        return Label(**held)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ForeignCartridge(f"the cartridge's label cannot be read as ours: {error}") from error


def write_label(root: Path, label: Label) -> None:
    """Label a blank cartridge; one that is not blank is refused."""
    existing = read_label(root)
    if existing is not None:
        raise ForeignCartridge(f"the cartridge is already labelled {existing.label}")
    part = root / _LABEL_PART
    part.write_text(json.dumps({"schema": LABEL_SCHEMA, **asdict(label)}, indent=1), encoding="utf-8")
    part.rename(root / LABEL_NAME)


def is_unused(root: Path) -> bool:
    """Whether a labelled cartridge holds nothing but its label."""
    return not (root / INDEX_DIR).exists() and not (root / SETS_DIR).exists()


def _digest(index: dict) -> str:
    rest = {key: value for key, value in index.items() if key != "blake3"}
    return _blake3.blake3(json.dumps(rest, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _numbered(root: Path) -> list[tuple[int, Path]]:
    """The cartridge's index files, the newest first."""
    folder = root / INDEX_DIR
    if not folder.is_dir():
        return []
    return sorted(((int(path.stem), path) for path in folder.glob("*.json") if path.stem.isdigit()), reverse=True)


def write_index(root: Path, index: dict) -> Path:
    """Write the next index. Returns where it lies."""
    held = _numbered(root)
    number = held[0][0] + 1 if held else 1
    body = {"schema": INDEX_SCHEMA, **index}
    body["blake3"] = _digest(body)
    path = root / INDEX_DIR / f"{number:08d}.json"
    path.parent.mkdir(exist_ok=True)
    # "x": a number that is somehow taken is an error, never written over.
    with path.open("x", encoding="utf-8") as handle:
        json.dump(body, handle)
    return path


def latest_index(root: Path) -> dict | None:
    """The newest index that is whole, None when there is none."""
    for _, path in _numbered(root):
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(body, dict) and body.get("blake3") == _digest(body):
            return body
    return None
