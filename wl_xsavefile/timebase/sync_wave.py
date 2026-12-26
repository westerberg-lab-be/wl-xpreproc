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

#: The least part of either file's edges that must have a partner, of those where both have the wave. A few edges of
#: anything, noise or a square of another rate, lie near the wave's by accident, and a line that bounces at every edge
#: has two false edges for each true one.
MIN_PAIRED_SHARE = 0.5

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


def edges_of(levels: tuple[tuple[int, int], ...]) -> Edges:
    """The edges in what `timebase/channels.py::bit_edges` gives, whose first entry is the level at the file's start."""
    ticks_us, level = np.array(levels[1:], dtype=np.int64).reshape(-1, 2).T
    times_s = ticks_us / 1e6
    return Edges(times_s[level == 1], times_s[level == 0])


@dataclass(frozen=True, slots=True, eq=False)
class Paired:
    """The edges that both files have, in order: `probe_s[i]` and `ni_s[i]` are one edge.

    `longest_gap_s` is the longest stretch of the NI file without a pair, the one before the first pair included. What
    follows the last pair is not, since how long the file goes on isn't known here: `longest_gap_s()` adds it.

    `unpaired_share` is the part of a file's edges that have no partner, of the file where it is larger, counted only
    where both files have the wave."""

    probe_s: np.ndarray
    ni_s: np.ndarray
    n_unpaired_probe: int
    n_unpaired_ni: int
    unpaired_share: float
    longest_gap_s: float


def pair(probe: Edges, ni: Edges, period_s: float = 1.0) -> Paired:
    """The edges of `probe` and `ni` that are the same edge of the wave. Raises `NoWave` below `MIN_PAIRS`,
    and where fewer than `MIN_PAIRED_SHARE` of either file's edges have a partner.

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
    unpaired = _unpaired_shares(probe, ni, probe_s, ni_s, period_s)
    if low := [name for name, share in zip(("the probe", "the NI card"), unpaired, strict=True)
               if 1.0 - share < MIN_PAIRED_SHARE]:
        raise NoWave(f"fewer than half of {' and of '.join(f"{name}'s" for name in low)} edges are the other file's "
                     f"too, where both have any: {len(probe_s)} pairs, {len(probe)} edges on the probe, {len(ni)} on "
                     "the NI card, so one of the lines holds something else than the wave")
    return Paired(
        probe_s=probe_s,
        ni_s=ni_s,
        n_unpaired_probe=len(probe) - len(probe_s),
        n_unpaired_ni=len(ni) - len(ni_s),
        unpaired_share=max(unpaired),
        longest_gap_s=float(np.max(np.diff(ni_s, prepend=0.0))),
    )


def _unpaired_shares(probe: Edges, ni: Edges, probe_s: np.ndarray, ni_s: np.ndarray,
                     period_s: float) -> tuple[float, float]:
    """The part of the probe's edges, and of the NI card's, that have no partner, of those where both files have edges.

    A wave that starts late in one file, stops early or goes away leaves the other's edges there without a partner, and
    says nothing against the pairs. So an edge counts only if the other file has one, of either kind, no further off
    than its next edge can be: half a period, and `MAX_OFF_PERIODS` of play."""
    every_probe_s = np.sort(np.concatenate((probe.rising_s, probe.falling_s)))
    every_ni_s = np.sort(np.concatenate((ni.rising_s, ni.falling_s)))
    # The probe's edges on the NI card's clock, by the pairs around each.
    placed_s = every_probe_s - np.interp(every_probe_s, probe_s, probe_s - ni_s)
    reach_s = (0.5 + MAX_OFF_PERIODS) * period_s

    def share(times_s: np.ndarray, others_s: np.ndarray) -> float:
        near = np.abs(others_s[_nearest(others_s, times_s)] - times_s) <= reach_s
        return 1.0 - len(probe_s) / int(np.sum(near))

    return share(placed_s, every_ni_s), share(every_ni_s, placed_s)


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


#: How far apart the map's knots are, and how far around each one its line reaches.
KNOT_S = 10.0

# Before the first pair and after the last the map goes on at the rate of this much of the wave beside it. The rate
# between two knots is good to about 1 ppm, which over 20 minutes without the wave would be 1 ms.
_END_RATE_S = 300.0


@dataclass(frozen=True, slots=True, eq=False)
class ClockMap:
    """What the NI card's clock read when the probe's read something else: a line from each knot to the next, and
    outside them the nearest line, continued. Both in seconds of their own file."""

    probe_s: np.ndarray
    ni_s: np.ndarray

    def __post_init__(self) -> None:
        rising = all(np.all(np.diff(knots) > 0) for knots in (self.probe_s, self.ni_s))
        if len(self.probe_s) != len(self.ni_s) or len(self.probe_s) < 2 or not rising:
            raise ValueError(f"a clock's map needs two knots or more, each later than the one before on both clocks: "
                             f"got {len(self.probe_s)} on the probe and {len(self.ni_s)} on the NI card")

    def to_ni(self, probe_s: np.ndarray) -> np.ndarray:
        """The NI file's seconds at the probe file's."""
        return _along(self.probe_s, self.ni_s, probe_s)

    def to_probe(self, ni_s: np.ndarray) -> np.ndarray:
        """The probe file's seconds at the NI file's."""
        return _along(self.ni_s, self.probe_s, ni_s)


def _along(knots: np.ndarray, values: np.ndarray, wanted: np.ndarray) -> np.ndarray:
    wanted = np.asarray(wanted, dtype=float)
    line = np.clip(np.searchsorted(knots, wanted, side="right") - 1, 0, len(knots) - 2)
    rates = np.diff(values) / np.diff(knots)
    return values[line] + (wanted - knots[line]) * rates[line]


def from_headers(duration_s: float) -> ClockMap:
    """The map of a probe without the wave: its file and the NI card's start together and both keep the rate that
    their headers give. Nothing says how wrong that is."""
    ends = np.array([0.0, duration_s if duration_s > 0 else 1.0])
    return ClockMap(ends, ends.copy())


def build(paired: Paired, duration_s: float, period_s: float = 1.0) -> tuple[ClockMap, float, float]:
    """The map from `paired`, for a probe file of `duration_s`; the probe's mean rate against the NI card's, in ppm,
    positive where the probe counts more seconds; and the largest distance of an edge from the map, in microseconds.

    An edge is known only to a sample, so a knot is not an edge but the value there of a line through the edges within
    `KNOT_S` of it. Across a gap in the wave the map is one straight line. The file's own ends are knots as well,
    placed by the rate of the wave next to them.

    Raises `NoWave` where the map puts the start of the probe's file more than `MAX_OFF_PERIODS` from the NI file's.
    The two files start together, and nothing else tells a wave paired a whole period off from one paired rightly: a
    wave that first comes after 83 minutes, on a clock 200 ppm fast, is paired with its neighbour throughout, and the
    pairs agree with one another to a sample."""
    # Lines are fitted to the offset, which is small, and not to the times, whose squares would cost digits.
    probe_s, offset_s = paired.probe_s, paired.probe_s - paired.ni_s
    knots = []
    for start, stop in _stretches(probe_s):
        first_s, last_s = probe_s[start], probe_s[stop - 1]
        if last_s - first_s < KNOT_S and stop - start < len(probe_s):
            # Too short for a rate of its own. The mean is on the line whatever the rate is.
            knots.append((np.mean(probe_s[start:stop]), np.mean(offset_s[start:stop])))
            continue
        for at_s in np.linspace(first_s, last_s, max(2, int(np.ceil((last_s - first_s) / KNOT_S)) + 1)):
            near = slice(np.searchsorted(probe_s, at_s - KNOT_S), np.searchsorted(probe_s, at_s + KNOT_S, "right"))
            knots.append((at_s, _line(probe_s[near], offset_s[near], at_s)[0]))
    at, offsets = np.array(knots).T
    mean_rate = (at[-1] - at[0]) / ((at[-1] - offsets[-1]) - (at[0] - offsets[0]))

    if at[0] > 0.0:
        near = probe_s <= probe_s[0] + _END_RATE_S
        _, rate = _line(probe_s[near], offset_s[near], at[0])
        at, offsets = np.insert(at, 0, 0.0), np.insert(offsets, 0, offsets[0] - rate * at[0])
    if at[-1] < duration_s:
        near = probe_s >= probe_s[-1] - _END_RATE_S
        _, rate = _line(probe_s[near], offset_s[near], at[-1])
        at, offsets = np.append(at, duration_s), np.append(offsets, offsets[-1] + rate * (duration_s - at[-1]))

    found = ClockMap(at, at - offsets)
    start_s = float(found.to_ni(0.0))
    if abs(start_s) > MAX_OFF_PERIODS * period_s:
        raise NoWave(f"the wave could not be placed against the files' start: by its edges the probe's file starts "
                     f"{abs(start_s):.3f} s {'after' if start_s > 0 else 'before'} the NI card's, and the two start "
                     "together")
    residual_s = np.max(np.abs(found.to_ni(probe_s) - paired.ni_s))
    return found, float((mean_rate - 1.0) * 1e6), float(residual_s * 1e6)


def longest_gap_s(paired: Paired, found: ClockMap, probe_duration_s: float, ni_duration_s: float) -> float:
    """The longest stretch without a pair, in the NI card's seconds, up to where the shorter of the two files ends:
    `paired.longest_gap_s`, or what follows the last pair, so that a wave that stopped early is seen."""
    end_s = min(float(found.to_ni(probe_duration_s)), ni_duration_s)
    return max(paired.longest_gap_s, end_s - float(paired.ni_s[-1]))


def end_difference_s(found: ClockMap, probe_duration_s: float, ni_duration_s: float) -> float:
    """How far after the NI file's end the map puts the end of the probe's, in the NI card's seconds.

    `build` holds the map against the files' start, which finds only what is wrong from the first sample on. Where one
    file loses about a whole period of samples partway, every later edge is paired with its neighbour, and only this
    end says so."""
    return float(found.to_ni(probe_duration_s)) - ni_duration_s


def _stretches(times_s: np.ndarray) -> list[tuple[int, int]]:
    """`(start, stop)` of each run of `times_s` without a gap longer than `KNOT_S`."""
    ends = [0, *(np.flatnonzero(np.diff(times_s) > KNOT_S) + 1).tolist(), len(times_s)]
    return list(zip(ends[:-1], ends[1:], strict=True))


def _line(x: np.ndarray, y: np.ndarray, at: float) -> tuple[float, float]:
    """The least-squares line through `(x, y)`: its value at `at`, and its slope."""
    middle = np.mean(x)
    slope = np.sum((x - middle) * (y - np.mean(y))) / np.sum((x - middle) ** 2)
    return float(np.mean(y) + slope * (at - middle)), float(slope)
