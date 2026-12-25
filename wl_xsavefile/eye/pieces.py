"""The rows of one eye file each of the session's eye maps holds over (design
spec `2026-12-13-eye-maps-per-rerun-design.md`, amendment 3).

Where the map changes, gaze can jump, and the jump is no eye movement. So
whatever is computed across samples (glitch repair, velocity, the validity
mask, every detector) runs on each cut apart, as it runs on each file apart,
and the first row after a change of map is withheld, so no event spans one."""

from __future__ import annotations

import dataclasses

import numpy as np

from wl_xsavefile.eye.detect.velocity import _HALF_WINDOW

# The fewest rows a cut is read over: one velocity window. Fewer give no
# velocity, and a detector may refuse them (Nystrom-Holmqvist's `np.gradient`
# raises on one row), so such a cut is withheld, like the row after a change.
MIN_READ_ROWS = 2 * _HALF_WINDOW + 1


@dataclasses.dataclass(frozen=True, slots=True)
class Cut:
    """`rows` of one file, under the map `number` (from 0, in time order).
    `placed`, counted from the cut's first row, are those anything across
    samples is computed over: the ones inside the covered span, less the
    first after a change of map, and none where fewer than `MIN_READ_ROWS`
    are left. `None` is every row. `inside` says whether any of its rows lies
    inside the span."""

    rows: slice
    number: int
    placed: slice | None
    inside: bool


def cuts(starts: list[float], times: np.ndarray, placed: slice | None) -> list[Cut]:
    """One file's rows cut where its map changes, tiling every row. `starts`
    are when the second map and each after it start to hold; `times` is each
    row's session time, ascending; `placed` the file's rows inside the covered
    span, None for all. A file under one map is one cut, its rows inside the
    span as they are: only a change of map withholds anything."""
    n = len(times)
    edges = [0, *(int(np.searchsorted(times, start_s, side="left")) for start_s in starts), n]
    found = [(number, start, stop) for number, (start, stop) in enumerate(zip(edges, edges[1:])) if stop > start]
    if len(found) <= 1:
        return [Cut(slice(0, n), number, placed, placed is None or placed.stop > placed.start)
                for number, _start, _stop in found]
    lo, hi = (0, n) if placed is None else (placed.start, placed.stop)
    out: list[Cut] = []
    for number, start, stop in found:
        first, last = max(start, lo), max(min(stop, hi), max(start, lo))
        inside = last > first
        if inside and any(cut.inside for cut in out):
            first += 1
        if last - first < MIN_READ_ROWS:
            first = last = start
        out.append(Cut(slice(start, stop), number, slice(first - start, last - start), inside))
    return out
