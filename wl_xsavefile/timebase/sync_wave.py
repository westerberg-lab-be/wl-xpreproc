"""A probe's clock against the NI card's, from the 1 Hz square wave that both record (design spec
`2026-12-25-neural-signals-design.md` section 1).

Every Neuropixels headstage samples on a clock of its own. SpikeGLX starts a probe's file and the NI card's together
and then lets them drift: 10 ppm between them is ordinary, and is 0.29 s after 8 hours. The wave has the same edges in
both files, so its edges say what the one clock read when the other read something else.

**Edges are paired by time, never by order.** The wave's edges are all alike, so one that is missing from one file
would shift every later pair by a period, and the fit would look perfect.

Pure numbers: no file is read here and nothing is stored.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

#: How far from its predicted place an edge may be and still be paired, in periods.
MAX_OFF_PERIODS = 0.25

#: Fewer pairs than this are no wave. It is twice `_NEIGHBOURS`, the fewest that can all have neighbours on one side.
MIN_PAIRS = 10

# The walk's step, in periods. The offset is carried from one stretch to the next, so a stretch must be too short for
# the drift inside it to matter: until the rate is known, 200 ppm over the 7.5 s from one stretch's middle to the
# next one's end is 1.5 ms, less than half of the 5 ms that a doubled edge may be from its original.
_FIRST_STRETCH_PERIODS = 5
_STRETCH_PERIODS = 60

# A stretch with fewer pairs than this moves neither the offset nor the rate. Beside a gap a stretch can hold one
# pair, and that one a false edge, up to a quarter period off.
_STRETCH_MIN_PAIRS = 5

# The walk goes on at the middle of the rates between this many stretches, so that a step in the offset, which is one
# of them, is not taken for a rate.
_RATE_STRETCHES = 11

# A pair must agree with its neighbours to this. Each side knows an edge to a sample (33 us at 30 kHz), and clocks do
# not jump, so an edge further off is not the wave's: a line pulled out while it was high, or a bounce.
_AGREE_S = 0.25e-3
_NEIGHBOURS = 5


class NoWave(ValueError):
    """There is no wave to pair. The text names the side it is missing from: the probe, the NI card, or both."""


@dataclass(frozen=True, slots=True, eq=False)
class Edges:
    """The wave's edges in one file, in order, in seconds of that file at its header's rate. A level that the file
    starts with is not an edge."""

    rising_s: np.ndarray
    falling_s: np.ndarray

    def __len__(self) -> int:
        return len(self.rising_s) + len(self.falling_s)


@dataclass(frozen=True, slots=True, eq=False)
class Paired:
    """The edges that both files have, in order: `probe_s[i]` and `ni_s[i]` are one edge.

    `longest_gap_s` is the longest stretch of the NI file without a pair, the one before the first pair included. What
    follows the last pair is not, since how long the file goes on isn't known here."""

    probe_s: np.ndarray
    ni_s: np.ndarray
    n_unpaired_probe: int
    n_unpaired_ni: int
    longest_gap_s: float


def pair(probe: Edges, ni: Edges, period_s: float = 1.0) -> Paired:
    """The edges of `probe` and `ni` that are the same edge of the wave. Raises `NoWave` below `MIN_PAIRS`.

    The walk goes through the probe's edges a stretch at a time, from the files' common start. It predicts each edge's
    place on the NI card from the offset and the rate found so far, and pairs it with the nearest of its own kind,
    each the other's nearest, within `MAX_OFF_PERIODS`. Then a pair that disagrees with the pairs around it is
    dropped: an edge can be within a quarter period of the wave's without being the wave's."""
    few = [name for name, edges in (("the probe", probe), ("the NI card", ni)) if len(edges) < MIN_PAIRS]
    if few:
        where = "both the probe and the NI card have" if len(few) == 2 else f"{few[0]} has"
        raise NoWave(f"{where} no wave: fewer than {MIN_PAIRS} edges on its line")
    probe_s, ni_s = _walk(probe, ni, period_s)
    if len(probe_s) >= MIN_PAIRS:
        probe_s, ni_s = _agreeing(probe_s, ni_s)
    if len(probe_s) < MIN_PAIRS:
        raise NoWave(f"both files have edges, and only {len(probe_s)} of them are the same wave's: {len(probe)} on the "
                     f"probe, {len(ni)} on the NI card, paired within {MAX_OFF_PERIODS * period_s:g} s")
    return Paired(
        probe_s=probe_s,
        ni_s=ni_s,
        n_unpaired_probe=len(probe) - len(probe_s),
        n_unpaired_ni=len(ni) - len(ni_s),
        longest_gap_s=float(np.max(np.diff(ni_s, prepend=0.0))),
    )


def _walk(probe: Edges, ni: Edges, period_s: float) -> tuple[np.ndarray, np.ndarray]:
    """Every pair within a quarter period of its predicted place, in order."""
    kinds = ((np.asarray(probe.rising_s, dtype=float), np.asarray(ni.rising_s, dtype=float)),
             (np.asarray(probe.falling_s, dtype=float), np.asarray(ni.falling_s, dtype=float)))
    every = np.sort(np.concatenate([on_probe for on_probe, _ in kinds]))
    max_off_s = MAX_OFF_PERIODS * period_s
    # Where the walk stands: at `at_s` of the probe's file, the probe is `offset_s` ahead of the NI card, and gets
    # further ahead by `rate` a second.
    at_s, offset_s, rate, rate_known = 0.0, 0.0, 0.0, False
    stands: list[tuple[float, float]] = []
    found: list[np.ndarray] = []
    done = 0
    while done < len(every):
        start_s = every[done]
        stop_s = start_s + (_STRETCH_PERIODS if rate_known else _FIRST_STRETCH_PERIODS) * period_s
        done = int(np.searchsorted(every, stop_s))
        pairs = []
        for on_probe, on_ni in kinds:
            here = on_probe[slice(*np.searchsorted(on_probe, (start_s, stop_s)))]
            if not len(here) or not len(on_ni):
                continue
            predicted = here - offset_s - rate * (here - at_s)
            partner = on_ni[_nearest(on_ni, predicted)]
            # Of a doubled edge only the nearer is the partner's own nearest.
            back = partner + (here - predicted)
            mine = on_probe[_nearest(on_probe, back)] == here
            keep = mine & (np.abs(partner - predicted) <= max_off_s)
            pairs.append(np.column_stack((here[keep], partner[keep])))
        stretch = np.concatenate(pairs) if pairs else np.empty((0, 2))
        if not len(stretch):
            continue
        found.append(stretch)
        if len(stretch) < _STRETCH_MIN_PAIRS:
            continue
        # The middle of the stretch's offsets, not its last pair's: one false edge does not move it.
        middle_s = float(np.median(stretch[:, 0]))
        ahead = stretch[:, 0] - stretch[:, 1] - rate * (stretch[:, 0] - middle_s)
        at_s, offset_s = middle_s, float(np.median(ahead))
        stands.append((at_s, offset_s))
        if len(stands) > 1:
            steps = np.diff(np.array(stands[-_RATE_STRETCHES - 1:]), axis=0)
            rate, rate_known = float(np.median(steps[:, 1] / steps[:, 0])), True
    if not found:
        return np.empty(0), np.empty(0)
    pairs = np.concatenate(found)
    pairs = pairs[np.argsort(pairs[:, 0], kind="stable")]
    return pairs[:, 0], pairs[:, 1]


def _nearest(times: np.ndarray, wanted: np.ndarray) -> np.ndarray:
    """The index in `times`, which is in order, of the one nearest to each of `wanted`."""
    if len(times) == 1:
        return np.zeros(len(wanted), dtype=int)
    after = np.clip(np.searchsorted(times, wanted), 1, len(times) - 1)
    return after - (wanted - times[after - 1] <= times[after] - wanted)


def _agreeing(probe_s: np.ndarray, ni_s: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The pairs whose offset is that of the pairs just before them or just after them.

    Either will do: next to a gap, or to a step where the probe lost samples, only one side is like the pair itself."""
    offset = probe_s - ni_s
    lag = min(20, len(offset) // 2)
    # The offset without the drift, so that the neighbours of a fast clock agree as those of a true one do.
    level = offset - np.median((offset[lag:] - offset[:-lag]) / (ni_s[lag:] - ni_s[:-lag])) * ni_s
    middles = np.median(np.lib.stride_tricks.sliding_window_view(level, _NEIGHBOURS), axis=1)
    agrees = np.zeros(len(level), dtype=bool)
    # `middles[i]` is of the pairs i to i + _NEIGHBOURS - 1.
    agrees[_NEIGHBOURS:] |= np.abs(level[_NEIGHBOURS:] - middles[:-1]) <= _AGREE_S
    agrees[:-_NEIGHBOURS] |= np.abs(level[:-_NEIGHBOURS] - middles[1:]) <= _AGREE_S
    return probe_s[agrees], ni_s[agrees]
