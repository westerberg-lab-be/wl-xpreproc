"""The rows of an eye recording each of the session's eye maps holds over
(design spec `2026-12-13-eye-maps-per-rerun-design.md`).

Where the map changes, gaze can jump, and the jump is no eye movement. So
whatever is computed across samples (glitch repair, velocity, the validity
mask, every detector) runs on each piece apart, and the first row of a piece
after a cut is withheld, so no stored run spans one."""

from __future__ import annotations

import dataclasses

import numpy as np

from wl_xpreproc.eye.calibration import CalibrationMap
from wl_xpreproc.eye.detect.velocity import _HALF_WINDOW

# The fewest rows a piece is read over: one velocity window. Fewer give no
# velocity, and a detector may refuse them (Nystrom-Holmqvist's `np.gradient`
# raises on one row), so such a piece is withheld, like the row after a cut.
MIN_READ_ROWS = 2 * _HALF_WINDOW + 1


@dataclasses.dataclass(frozen=True, slots=True)
class Piece:
    """`map_` is None where the eye has no map there. `after_cut` for a piece
    whose rows directly follow another's."""

    rows: slice
    map_: CalibrationMap | None
    after_cut: bool

    @property
    def read(self) -> slice:
        """The rows anything across samples is computed over."""
        return slice(self.rows.start + self.after_cut, self.rows.stop)

    @property
    def readable(self) -> bool:
        """Whether anything is computed over it: a map, and `MIN_READ_ROWS`."""
        return self.map_ is not None and self.read.stop - self.read.start >= MIN_READ_ROWS


def pieces(maps: list[tuple[float | None, CalibrationMap | None]], times: np.ndarray,
           placed: slice | None) -> list[Piece]:
    """One piece per map that holds over any row it can be read at, in
    `placed` (every row when None). `maps` are `(start_s, map)` in time order, the first's start
    None; `times` is each row's session time, ascending."""
    lo, hi = (0, len(times)) if placed is None else (placed.start, placed.stop)
    starts = [lo, *(min(max(int(np.searchsorted(times, start_s, side="left")), lo), hi)
                    for start_s, _map in maps[1:])]
    out = []
    for (_start, map_), start, stop in zip(maps, starts, [*starts[1:], hi], strict=True):
        if stop > start + bool(out):
            out.append(Piece(rows=slice(start, stop), map_=map_, after_cut=bool(out)))
    return out
