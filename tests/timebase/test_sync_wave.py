"""Pairing the edges of the wave that a probe and the NI card share, and the map made from them
(`wl_xsavefile/timebase/sync_wave.py`; design spec `2026-12-25-neural-signals-design.md` sections 1 and 7).

Every wave here is made from a truth the test holds: edge k is at `phase_s + k / 2` on the NI card, and the probe's
clock is a function of that time. Both sides know an edge only to a sample."""

from __future__ import annotations

import time

import numpy as np
import pytest

from wl_xsavefile.timebase.ni_checks import Problem, probe_clock_problems
from wl_xsavefile.timebase.sync_wave import (
    KNOT_S,
    ClockMap,
    Edges,
    NoWave,
    Paired,
    build,
    edges_of,
    end_difference_s,
    from_headers,
    longest_gap_s,
    pair,
)

HZ = 30_000.0
SAMPLE_S = 1 / HZ
HOURS_8 = 8 * 3600.0


def _sampled(times_s: np.ndarray) -> np.ndarray:
    """The first sample at or after each time."""
    return np.ceil(times_s * HZ) / HZ


def _wave(duration_s: float, probe=lambda ni_s: ni_s, phase_s: float = 0.35) -> tuple[Edges, Edges]:
    """The probe's edges and the NI card's, `probe` giving the probe's time for an NI time."""
    rising, falling = np.arange(phase_s, duration_s, 1.0), np.arange(phase_s + 0.5, duration_s, 1.0)
    return (Edges(_sampled(probe(rising)), _sampled(probe(falling))), Edges(_sampled(rising), _sampled(falling)))


def _fast(ppm: float):
    return lambda ni_s: ni_s * (1 + ppm * 1e-6)


def _without(edges: Edges, start_s: float, stop_s: float) -> Edges:
    def outside(times: np.ndarray) -> np.ndarray:
        return times[(times < start_s) | (times >= stop_s)]

    return Edges(outside(edges.rising_s), outside(edges.falling_s))


def _lost(by_s: float, at_s: float, ppm: float = 0.0):
    """A probe that loses `by_s` of samples at `at_s`, or gains them if negative: every later time is that much less."""
    return lambda ni_s: _fast(ppm)(ni_s) - np.where(ni_s > at_s, by_s, 0.0)


def _lossy(duration_s: float, by_s: float, at_s: float, ppm: float = 0.0) -> tuple[Edges, Edges]:
    """`_wave` of such a probe: the edges in the stretch it lost are not in its file."""
    _, ni = _wave(duration_s)
    seen = _without(ni, at_s, at_s + by_s)
    probe = _lost(by_s, at_s, ppm)
    return Edges(_sampled(probe(seen.rising_s)), _sampled(probe(seen.falling_s))), ni


def _problems(probe: Edges, ni: Edges, probe_duration_s: float, ni_duration_s: float) -> list[Problem]:
    """What a person is told of the map from these edges."""
    paired = pair(probe, ni)
    found, _, residual_us = build(paired, probe_duration_s)
    return probe_clock_problems({
        "method": "wave", "reason": "", "residual_us_max": residual_us,
        "unpaired_share": paired.unpaired_share,
        "longest_gap_s": longest_gap_s(paired, found, probe_duration_s, ni_duration_s),
        "end_difference_s": end_difference_s(found, probe_duration_s, ni_duration_s)})


def _codes(*args) -> list[str]:
    return [problem.code for problem in _problems(*args)]


def _n(edges: Edges) -> int:
    return len(edges.rising_s) + len(edges.falling_s)


def _assert_right(paired: Paired, probe, tolerance_s: float = 1.01 * SAMPLE_S) -> None:
    """Every pair is one edge of the wave: the probe's time is the truth's for the NI's."""
    assert np.max(np.abs(paired.probe_s - probe(paired.ni_s))) <= tolerance_s
    assert np.all(np.diff(paired.ni_s) > 0) and np.all(np.diff(paired.probe_s) > 0)


@pytest.mark.parametrize("ppm", [10.0, -10.0, 200.0, -200.0])
def test_every_edge_of_eight_hours_is_paired(ppm):
    """200 ppm is 5.8 s after 8 hours, many times the quarter period: the offset is followed."""
    probe, ni = _wave(HOURS_8, _fast(ppm))
    started = time.perf_counter()
    paired = pair(probe, ni)
    assert time.perf_counter() - started < 1.0
    assert len(paired.probe_s) == len(paired.ni_s) == _n(ni) == 57_600
    assert (paired.n_unpaired_probe, paired.n_unpaired_ni) == (0, 0)
    assert paired.longest_gap_s == pytest.approx(0.5, abs=2 * SAMPLE_S)
    _assert_right(paired, _fast(ppm))


@pytest.mark.parametrize("side", ["probe", "ni"])
@pytest.mark.parametrize("kind", ["rising_s", "falling_s"])
def test_an_edge_missing_on_one_side_leaves_its_neighbours_paired(side, kind):
    edges = dict(zip(("probe", "ni"), _wave(600.0, _fast(50.0)), strict=True))
    whole = _n(edges["ni"])
    lacking = {name: getattr(edges[side], name) for name in ("rising_s", "falling_s")}
    lacking[kind] = np.delete(lacking[kind], 200)
    edges[side] = Edges(**lacking)
    paired = pair(edges["probe"], edges["ni"])
    assert len(paired.ni_s) == whole - 1
    unpaired = {"probe": paired.n_unpaired_probe, "ni": paired.n_unpaired_ni}
    assert unpaired.pop(side) == 0 and list(unpaired.values()) == [1]
    assert paired.longest_gap_s == pytest.approx(1.0, abs=1e-3)
    _assert_right(paired, _fast(50.0))


@pytest.mark.parametrize("ppm", [10.0, 200.0, -200.0])
@pytest.mark.parametrize("side", ["probe", "ni"])
@pytest.mark.parametrize("by_s", [-0.005, 0.005])
@pytest.mark.parametrize("edge", [0, 9, 40, 200, 599])
def test_a_doubled_edge_is_paired_once(ppm, side, by_s, edge):
    """The one on the wave is taken, whichever of the two came first, and the other is counted."""
    edges = dict(zip(("probe", "ni"), _wave(600.0, _fast(ppm)), strict=True))
    rising = edges[side].rising_s
    edges[side] = Edges(np.sort(np.append(rising, rising[edge] + by_s)), edges[side].falling_s)
    paired = pair(edges["probe"], edges["ni"])
    assert len(paired.ni_s) == 1200
    assert (paired.n_unpaired_probe, paired.n_unpaired_ni) == ((1, 0) if side == "probe" else (0, 1))
    _assert_right(paired, _fast(ppm))


@pytest.mark.parametrize("side", ["probe", "ni"])
@pytest.mark.parametrize("ppm", [10.0, 200.0])
@pytest.mark.parametrize("gap_s", [600.0, 7200.0])
def test_a_gap_on_one_side_is_counted_and_paired_again_after(side, ppm, gap_s):
    """Two hours at 200 ppm are 1.4 s: carrying the last offset across would pair with the wrong second."""
    edges = dict(zip(("probe", "ni"), _wave(3 * 3600.0, _fast(ppm)), strict=True))
    edges[side] = _without(edges[side], 1800.0, 1800.0 + gap_s)
    paired = pair(edges["probe"], edges["ni"])
    assert paired.longest_gap_s == pytest.approx(gap_s, abs=3.0)
    assert len(paired.ni_s) == min(_n(edges["probe"]), _n(edges["ni"]))
    assert max(paired.n_unpaired_probe, paired.n_unpaired_ni) == pytest.approx(2 * gap_s, abs=6)
    assert min(paired.n_unpaired_probe, paired.n_unpaired_ni) == 0
    _assert_right(paired, _fast(ppm))


@pytest.mark.parametrize("cut_s", [1800.55, 1800.7, 1800.8, 1800.84])
@pytest.mark.parametrize("back_s", [2400.36, 2400.4, 2400.5, 2400.6])
def test_a_line_that_goes_while_it_is_high_makes_no_pair_of_that_edge(cut_s, back_s):
    """A line that drops to low inside a pulse makes an edge that is not the wave's, and another when it comes back
    inside one. Each is within a quarter period of the other side's true edge, so the quarter alone would pair them."""
    probe, ni = _wave(3600.0, _fast(20.0))
    lost = _without(ni, cut_s, back_s)
    ni = Edges(np.sort(np.append(lost.rising_s, back_s)), np.sort(np.append(lost.falling_s, cut_s)))
    paired = pair(probe, ni)
    assert paired.n_unpaired_ni == 2
    _assert_right(paired, _fast(20.0))


@pytest.mark.parametrize("first_s", [5.65, 1800.65])
def test_a_false_edge_beside_a_gap_does_not_lead_the_walk_astray(first_s):
    """Wherever the line goes. In some of these the false edge is the only pair of its stretch of the walk. Early in
    the file, where little is known of the rate yet, a rate taken from it leads ever further off."""
    for second in range(70):
        probe, ni = _wave(3600.0, _fast(100.0))
        cut_s = first_s + second
        lost = _without(ni, cut_s, cut_s + 600.0)
        falling = np.sort(np.append(lost.falling_s, cut_s))
        # It comes back while it is high, as well.
        rising = np.sort(np.append(lost.rising_s, cut_s + 600.0))
        paired = pair(probe, Edges(rising, falling))
        assert paired.n_unpaired_ni == 2, cut_s
        _assert_right(paired, _fast(100.0))


@pytest.mark.parametrize("apart_s", [0.2, -0.2])
def test_files_that_start_apart_are_paired(apart_s):
    def probe_time(ni_s):
        return ni_s + apart_s

    probe, ni = _wave(600.0, probe_time)
    paired = pair(probe, ni)
    assert (paired.n_unpaired_probe, paired.n_unpaired_ni) == (0, 0)
    _assert_right(paired, probe_time)


@pytest.mark.parametrize("apart_s", [0.3, -0.3])
def test_an_edge_more_than_a_quarter_period_off_is_not_paired(apart_s):
    """Which edge it is can't be told from its place alone. Said, and not guessed."""
    probe, ni = _wave(600.0, lambda ni_s: ni_s + apart_s)
    with pytest.raises(NoWave, match="both"):
        pair(probe, ni)


@pytest.mark.parametrize("side", ["probe", "ni"])
def test_a_bounce_within_a_few_samples_is_paired_once(side):
    """Both of its edges agree with their neighbours, so nothing but the pairing itself takes only one."""
    edges = dict(zip(("probe", "ni"), _wave(600.0), strict=True))
    rising = edges[side].rising_s
    edges[side] = Edges(np.sort(np.append(rising, rising[200] + 3 * SAMPLE_S)), edges[side].falling_s)
    paired = pair(edges["probe"], edges["ni"])
    assert len(paired.ni_s) == 1200
    _assert_right(paired, _fast(0.0))


def test_a_probe_that_loses_samples_is_paired_on_both_sides_of_the_loss():
    """A step in the offset is the probe's, not a fault of the pairing: the edges after it pair where they are."""
    def probe_time(ni_s):
        return ni_s - np.where(ni_s > 300.0, 0.04, 0.0)

    probe, ni = _wave(600.0, probe_time)
    paired = pair(probe, ni)
    assert (paired.n_unpaired_probe, paired.n_unpaired_ni) == (0, 0)
    _assert_right(paired, probe_time)
    # The pairs are right, and the map between the two on either side of the step is up to 20 ms off.
    (problem,) = _problems(probe, ni, 599.96, 600.0)
    assert problem.code == "probe_clock_doubtful" and "ms" in problem.words


@pytest.mark.parametrize("off_s", [1e-3, -1e-3, 0.4e-3])
def test_an_edge_that_is_not_where_its_neighbours_say_is_no_pair(off_s):
    """Under half a millisecond is still over ten samples, and clocks do not jump. Paired, it would bend the map."""
    probe, ni = _wave(600.0, _fast(20.0))
    moved = ni.rising_s.copy()
    moved[200] += off_s
    paired = pair(probe, Edges(moved, ni.falling_s))
    assert (paired.n_unpaired_probe, paired.n_unpaired_ni) == (1, 1)
    _assert_right(paired, _fast(20.0))


@pytest.mark.parametrize("by_s", [0.24, -0.24])
def test_a_large_step_is_not_taken_for_a_rate(by_s):
    """The stretches on either side of it give 4000 ppm, and at that rate the next one's edges are out of reach."""
    probe, ni = _lossy(3600.0, by_s, 1800.1, ppm=10.0)
    paired = pair(probe, ni)
    assert paired.n_unpaired_probe == 0 and paired.n_unpaired_ni <= 1
    _assert_right(paired, _lost(by_s, 1800.1, ppm=10.0))


def test_a_wave_that_starts_late_is_paired_and_the_wait_counted():
    probe, ni = _wave(900.0, _fast(200.0), phase_s=300.35)
    paired = pair(probe, ni)
    assert (paired.n_unpaired_probe, paired.n_unpaired_ni) == (0, 0)
    assert paired.longest_gap_s == pytest.approx(300.35, abs=1e-3)
    _assert_right(paired, _fast(200.0))


def test_an_edge_halfway_between_two_is_paired_with_neither():
    probe, ni = _wave(600.0)
    extra = probe.falling_s[100]  # half a second from the rising edges on either side
    paired = pair(Edges(np.sort(np.append(probe.rising_s, extra)), probe.falling_s), ni)
    assert (len(paired.ni_s), paired.n_unpaired_probe, paired.n_unpaired_ni) == (1200, 1, 0)
    _assert_right(paired, _fast(0.0))


def test_an_edge_is_never_paired_with_one_of_the_other_kind():
    probe, ni = _wave(600.0)
    with pytest.raises(NoWave, match="both"):
        pair(Edges(probe.falling_s, probe.rising_s), ni)


@pytest.mark.parametrize("dead, named, other", [
    (("probe",), "the probe", "the NI card"), (("ni",), "the NI card", "the probe"), (("probe", "ni"), "both", None),
])
def test_a_dead_side_is_named(dead, named, other):
    edges = dict(zip(("probe", "ni"), _wave(600.0), strict=True))
    for side in dead:
        edges[side] = Edges(np.array([]), np.array([]))
    with pytest.raises(NoWave, match=named) as refused:
        pair(edges["probe"], edges["ni"])
    assert other is None or other not in str(refused.value)
    assert isinstance(refused.value, ValueError)


def test_ten_pairs_are_enough_and_nine_are_not():
    probe, ni = _wave(5.1)
    assert _n(ni) == 10 and len(pair(probe, ni).ni_s) == 10
    probe, ni = _wave(4.8)
    assert _n(ni) == 9
    with pytest.raises(NoWave, match="both"):
        pair(probe, ni)


def test_the_period_is_the_callers():
    probe, ni = _wave(1200.0, _fast(30.0))
    paired = pair(Edges(probe.rising_s / 2, probe.falling_s / 2), Edges(ni.rising_s / 2, ni.falling_s / 2), 0.5)
    assert paired.n_unpaired_probe == paired.n_unpaired_ni == 0 and len(paired.ni_s) == _n(ni)


def _worst_s(found: ClockMap, probe, duration_s: float) -> float:
    """The largest error of the map over the whole file, start and end included, at times that are no knot's."""
    ni_s = np.linspace(0.0, duration_s, 100_003)
    return float(np.max(np.abs(found.to_ni(probe(ni_s)) - ni_s)))


def _swinging(ni_s):
    """A clock whose rate swings by 2 ppm either way over 4 hours, as temperature does, about 10 ppm."""
    turn = 2 * np.pi / (4 * 3600.0)
    return ni_s * (1 + 10e-6) + 2e-6 * (1 - np.cos(turn * ni_s)) / turn


@pytest.mark.parametrize("ppm", [10.0, -10.0, 200.0])
def test_eight_hours_are_placed_to_fifty_microseconds(ppm):
    """The design's own number is 0.1 ms. With the wave ignored the same times are a third of a second out."""
    probe = _fast(ppm)
    found, drift_ppm, residual_us = build(pair(*_wave(HOURS_8, probe)), HOURS_8 * (1 + ppm * 1e-6))
    assert _worst_s(found, probe, HOURS_8) <= 50e-6
    assert drift_ppm == pytest.approx(ppm, abs=0.01)
    assert 10.0 < residual_us <= 60.0
    assert _worst_s(from_headers(HOURS_8), probe, HOURS_8) > 0.25


def test_a_rate_that_swings_is_followed_and_a_straight_line_is_not_enough():
    paired = pair(*_wave(HOURS_8, _swinging))
    found, drift_ppm, _ = build(paired, float(_swinging(HOURS_8)))
    assert _worst_s(found, _swinging, HOURS_8) <= 50e-6
    assert drift_ppm == pytest.approx(10.0, abs=0.01)  # two whole swings
    ends = np.array([0.0, float(_swinging(HOURS_8))])
    slope, offset = np.polyfit(paired.probe_s, paired.ni_s, 1)
    assert _worst_s(ClockMap(ends, slope * ends + offset), _swinging, HOURS_8) > 1e-3


def test_there_and_back_is_the_same_time():
    found, _, _ = build(pair(*_wave(HOURS_8, _swinging)), HOURS_8 + 0.3)
    times = np.linspace(-20.0, HOURS_8 + 20.0, 50_001)
    assert np.max(np.abs(found.to_probe(found.to_ni(times)) - times)) <= 1e-9
    assert np.max(np.abs(found.to_ni(found.to_probe(times)) - times)) <= 1e-9


def test_a_knot_is_no_more_than_ten_seconds_from_the_next():
    found, _, _ = build(pair(*_wave(600.0, _fast(10.0))), 600.0)
    assert KNOT_S == 10.0
    assert np.max(np.diff(found.probe_s)) <= KNOT_S * 1.05 and len(found.probe_s) < 70


def test_outside_the_knots_the_nearest_stretchs_rate_goes_on():
    found = ClockMap(np.array([10.0, 20.0, 30.0]), np.array([10.0, 22.0, 30.0]))
    np.testing.assert_allclose(found.to_ni(np.array([0.0, 10.0, 15.0, 25.0, 30.0, 40.0])),
                               [-2.0, 10.0, 16.0, 26.0, 30.0, 38.0])
    np.testing.assert_allclose(found.to_probe(np.array([-2.0, 16.0, 26.0, 38.0])), [0.0, 15.0, 25.0, 40.0])


def test_a_wave_that_starts_late_and_ends_early_places_the_rest_by_its_rate():
    """Twenty minutes without it at either end: the rate is measured over more than one knot's 10 s, whose own error
    (about 1 ppm) would be 1 ms by the file's start."""
    probe = _fast(80.0)
    edges = tuple(_without(side, 2400.0, 1e9) for side in _wave(3600.0, probe, phase_s=1200.35))
    found, drift_ppm, _ = build(pair(*edges), 3600.0 * (1 + 80e-6))
    assert _worst_s(found, probe, 3600.0) <= 0.1e-3
    assert drift_ppm == pytest.approx(80.0, abs=0.1)


@pytest.mark.parametrize("ppm", [10.0, 200.0])
def test_a_gap_is_crossed_in_a_straight_line(ppm):
    probe, ni = _wave(3600.0, _fast(ppm))
    found, _, residual_us = build(pair(probe, _without(ni, 1000.2, 1600.2)), 3600.0 * (1 + ppm * 1e-6))
    assert _worst_s(found, _fast(ppm), 3600.0) <= 50e-6
    assert residual_us <= 60.0
    assert not np.any((found.ni_s > 1000.5) & (found.ni_s < 1600.0))


def test_a_few_edges_between_two_gaps_are_one_knot():
    probe, ni = _wave(900.0, _fast(50.0))
    broken = _without(_without(ni, 300.1, 400.1), 402.1, 500.1)  # four edges are left between them
    found, _, _ = build(pair(probe, broken), 900.0)
    assert np.sum((found.ni_s > 301.0) & (found.ni_s < 499.0)) == 1
    assert _worst_s(found, _fast(50.0), 900.0) <= 50e-6


def test_a_recording_of_a_few_seconds_has_a_map():
    found, drift_ppm, _ = build(pair(*_wave(6.0, _fast(100.0))), 6.0006)
    assert len(found.probe_s) >= 2
    assert _worst_s(found, _fast(100.0), 6.0) <= 60e-6
    assert drift_ppm == pytest.approx(100.0, abs=30.0)


def test_the_residual_is_the_worst_edges():
    """A probe that loses 2 ms of samples: the map crosses the step in a line, and the residual says so."""
    def probe_time(ni_s):
        return ni_s - np.where(ni_s > 300.0, 2e-3, 0.0)

    edges = _wave(600.0, probe_time)
    _, _, residual_us = build(pair(*edges), 600.0)
    assert 500.0 < residual_us <= 2100.0
    assert _codes(*edges, 599.998, 600.0) == ["probe_clock_doubtful"]


@pytest.mark.parametrize("duration_s", [0.0, 30.0, HOURS_8])
def test_the_headers_alone_say_the_two_clocks_are_one(duration_s):
    found = from_headers(duration_s)
    times = np.array([-1.0, 0.0, 12.5, HOURS_8])
    assert len(found.probe_s) == len(found.ni_s) == 2
    assert np.array_equal(found.to_ni(times), times) and np.array_equal(found.to_probe(times), times)


@pytest.mark.parametrize("probe_s, ni_s", [
    ([0.0, 1.0, 1.0], [0.0, 1.0, 2.0]), ([0.0, 1.0, 2.0], [0.0, 1.0, 0.5]), ([0.0], [0.0]), ([0.0, 1.0], [0.0]),
    ([0.0, np.nan], [0.0, 1.0]),
])
def test_knots_that_do_not_go_forward_are_no_map(probe_s, ni_s):
    with pytest.raises(ValueError, match="knots"):
        ClockMap(np.array(probe_s), np.array(ni_s))


# --- Placed against the files' start ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("ppm", "off_s"), [(200.0, 1.0), (-200.0, -1.0)])
@pytest.mark.parametrize("first_s", [5000.35, 5600.35])
def test_a_late_wave_paired_a_second_off_is_refused(ppm, off_s, first_s):
    """At 200 ppm the clocks are a second apart after 83 minutes, so a wave that starts then is paired with its
    neighbour, and every pair agrees with every other. Only the files' common start says that it is wrong."""
    probe, ni = _wave(HOURS_8, _fast(ppm), phase_s=first_s)
    paired = pair(probe, ni)
    # Without the check nothing shows it: as many pairs, as close to one another, and a second off.
    assert len(paired.ni_s) >= _n(ni) - 2
    assert np.median(_fast(ppm)(paired.ni_s) - paired.probe_s) == pytest.approx(off_s, abs=1e-3)
    with pytest.raises(NoWave, match="files' start"):
        build(paired, HOURS_8 * (1 + ppm * 1e-6))


@pytest.mark.parametrize("ppm", [5.0, -5.0])
def test_a_late_wave_within_a_quarter_second_is_kept(ppm):
    probe, ni = _wave(HOURS_8, _fast(ppm), phase_s=5000.35)
    paired = pair(probe, ni)
    found, drift_ppm, _ = build(paired, HOURS_8 * (1 + ppm * 1e-6))
    assert drift_ppm == pytest.approx(ppm, abs=0.01)
    assert abs(found.to_ni(_fast(ppm)(5000.35)) - 5000.35) < 1e-3
    assert abs(found.to_ni(0.0)) < 5e-3


def test_the_start_is_held_to_a_quarter_of_the_waves_own_period():
    """Of a 10 s wave a map 1 s off at the start is within a quarter, and of a 1 s wave it is not."""
    ni_s = np.arange(0.35, 600.0, 0.5)
    shifted = Paired(ni_s + 1.0, ni_s, 0, 0, 0.0, 0.5)
    assert build(shifted, 601.0, period_s=10.0)[0].to_ni(1.0) == pytest.approx(0.0, abs=1e-6)
    with pytest.raises(NoWave, match="files' start"):
        build(shifted, 601.0)


# --- A few accidental pairs are no wave -------------------------------------------------------------------------------


def _levels(times_s: np.ndarray) -> Edges:
    """The edges of a line that changes at each of `times_s`, up first."""
    return Edges(_sampled(times_s[::2]), _sampled(times_s[1::2]))


@pytest.mark.parametrize("a_second", [20, 200, 2000])
def test_random_edges_are_no_wave(a_second):
    """Enough of them lie near the wave's to be paired, and agree well enough with one another."""
    probe, _ = _wave(600.0, _fast(10.0))
    noise = _levels(np.sort(np.random.default_rng(a_second).uniform(0.0, 600.0, 600 * a_second)))
    with pytest.raises(NoWave, match="fewer than half of .*the NI card's"):
        pair(probe, noise)
    with pytest.raises(NoWave, match="fewer than half of the probe's"):
        pair(noise, probe)


def test_a_square_of_another_rate_is_no_wave():
    """Of a 1 kHz square on a crystal 5 ppm from the card's, one edge or another is always within a millisecond."""
    probe, _ = _wave(3600.0, _fast(10.0))
    with pytest.raises(NoWave, match="fewer than half"):
        pair(probe, _levels((np.arange(7_199_999) / 2 + 0.3) / (1000.0 * (1 + 5e-6))))


@pytest.mark.parametrize("side", ["probe", "ni"])
def test_a_line_that_bounces_at_every_edge_is_no_wave(side):
    """Each edge comes three times within 3 ms, and which of them the other file has can't be told: the map would be
    late by the whole bounce."""
    edges = dict(zip(("probe", "ni"), _wave(600.0, _fast(10.0)), strict=True))
    rising, falling = edges[side].rising_s, edges[side].falling_s
    edges[side] = Edges(np.sort(np.concatenate((rising, rising + 3e-3, falling + 1.5e-3))),
                        np.sort(np.concatenate((falling, falling + 3e-3, rising + 1.5e-3))))
    with pytest.raises(NoWave, match="fewer than half"):
        pair(edges["probe"], edges["ni"])


def test_edges_lost_on_both_sides_leave_a_wave_that_is_doubted():
    rng = np.random.default_rng(1)
    sides = [Edges(edges.rising_s[rng.random(len(edges.rising_s)) > 0.2],
                   edges.falling_s[rng.random(len(edges.falling_s)) > 0.2]) for edges in _wave(3600.0, _fast(30.0))]
    paired = pair(*sides)
    assert paired.unpaired_share == pytest.approx(0.2, abs=0.02)
    _assert_right(paired, _fast(30.0))
    (problem,) = _problems(*sides, 3600.108, 3600.0)
    assert problem.code == "probe_clock_doubtful" and "% of the wave's edges" in problem.words


@pytest.mark.parametrize("side", ["probe", "ni"])
def test_the_share_is_that_of_the_worse_file(side):
    """False edges in one file alone leave every edge of the other with its partner."""
    edges = dict(zip(("probe", "ni"), _wave(600.0), strict=True))
    extra = np.sort(np.append(edges[side].rising_s, edges[side].falling_s[:120]))
    edges[side] = Edges(extra, edges[side].falling_s)
    assert pair(edges["probe"], edges["ni"]).unpaired_share == pytest.approx(120 / 1320)


@pytest.mark.parametrize("side", ["probe", "ni"])
@pytest.mark.parametrize(("start_s", "stop_s"), [(100.0, 3600.0), (0.0, 3500.0), (100.0, 3500.0)])
def test_a_wave_that_one_side_had_for_a_part_only_is_a_wave(side, start_s, stop_s):
    """It stopped early, came late, or was away between: the other side's edges have no partner there, and rightly.
    Only what both files had counts, whatever the share of the whole is."""
    edges = dict(zip(("probe", "ni"), _wave(3600.0, _fast(20.0)), strict=True))
    edges[side] = _without(edges[side], start_s, stop_s)
    paired = pair(edges["probe"], edges["ni"])
    assert max(paired.n_unpaired_probe, paired.n_unpaired_ni) > 6000
    assert paired.unpaired_share < 0.02
    _assert_right(paired, _fast(20.0))


# --- Held against the files' ends as well -----------------------------------------------------------------------------


@pytest.mark.parametrize("by_s", [0.8, 0.95, 1.0, 1.003, 2.0, -0.8, -1.0, -2.0])
def test_a_loss_near_a_whole_period_is_told_by_the_files_ends(by_s):
    """Every later edge is paired with a neighbour a whole period off. With 1.0 s nothing else shows it: the pairs
    agree with one another to a sample, on both sides of the loss."""
    probe, ni = _lossy(HOURS_8, by_s, 4000.1, ppm=10.0)
    truth = _lost(by_s, 4000.1, ppm=10.0)
    end_s = float(truth(HOURS_8))
    found, _, _ = build(pair(probe, ni), end_s)
    periods = np.sign(by_s) * round(abs(by_s))
    assert end_difference_s(found, end_s, HOURS_8) == pytest.approx(-periods, abs=1e-3)
    (problem,) = _problems(probe, ni, end_s, HOURS_8)
    assert problem.code == "probe_clock_doubtful" and f"{abs(periods):.3f} s" in problem.words


@pytest.mark.parametrize("by_s", [0.001, 0.01, 0.1, -0.001, -0.01, -0.1])
def test_a_smaller_loss_is_told_by_the_edges_beside_it(by_s):
    probe, ni = _lossy(HOURS_8, by_s, 4000.1, ppm=10.0)
    end_s = float(_lost(by_s, 4000.1, ppm=10.0)(HOURS_8))
    found, _, _ = build(pair(probe, ni), end_s)
    assert abs(end_difference_s(found, end_s, HOURS_8)) < 1e-3
    assert _codes(probe, ni, end_s, HOURS_8) == ["probe_clock_doubtful"]


@pytest.mark.parametrize("ppm", [50.0, 100.0, 200.0])
@pytest.mark.parametrize("first_s", [5.0, 6.0])
def test_a_few_seconds_of_wave_before_a_long_gap_are_told_by_the_files_ends(ppm, first_s):
    """The rate from so few edges is too poor to carry the pairing over the gap, and it goes on a period or more off."""
    probe, ni = _wave(HOURS_8, _fast(ppm))
    probe, ni = (_without(edges, first_s * scale, 20_000.0 * scale)
                 for edges, scale in ((probe, 1 + ppm * 1e-6), (ni, 1.0)))
    end_s = HOURS_8 * (1 + ppm * 1e-6)
    found, _, _ = build(pair(probe, ni), end_s)
    assert _worst_s(found, _fast(ppm), HOURS_8) > 0.9
    assert _codes(probe, ni, end_s, HOURS_8) == ["probe_clock_doubtful", "probe_wave_interrupted"]


@pytest.mark.parametrize("ppm", [-200.0, 10.0, 200.0])
def test_a_clean_recording_has_nothing_to_tell(ppm):
    assert _codes(*_wave(HOURS_8, _fast(ppm)), HOURS_8 * (1 + ppm * 1e-6), HOURS_8) == []


@pytest.mark.parametrize("apart_s", [0.26, 0.4, -0.26, -0.4])
def test_a_start_over_a_quarter_second_off_is_refused(apart_s):
    ni_s = np.arange(0.35, 600.0, 0.5)
    with pytest.raises(NoWave, match="files' start"):
        build(Paired(ni_s + apart_s, ni_s, 0, 0, 0.0, 0.5), 600.0)
    kept = np.sign(apart_s) * 0.24
    assert build(Paired(ni_s + kept, ni_s, 0, 0, 0.0, 0.5), 600.0)[0].to_ni(kept) == pytest.approx(0.0, abs=1e-6)


# --- The longest stretch without a pair -------------------------------------------------------------------------------


@pytest.mark.parametrize(("probe_s", "ni_s", "expect_s"), [
    (3600.0, 3600.0, 2600.0),  # the wave stopped at 1000 s
    (2000.0, 3600.0, 1000.0),  # and the probe's file ends first
    (3600.0, 2000.0, 1000.0),  # and the NI card's does
    (1000.4, 1000.4, 0.5)])
def test_a_wave_that_stops_early_leaves_a_gap_to_the_shorter_files_end(probe_s, ni_s, expect_s):
    paired = pair(*_wave(1000.0, _fast(50.0)))
    found, _, _ = build(paired, probe_s)
    assert longest_gap_s(paired, found, probe_s, ni_s) == pytest.approx(expect_s, abs=0.7)


def test_the_probes_end_is_taken_on_the_ni_cards_clock():
    paired = pair(*_wave(600.0, _fast(1000.0)))
    found, _, _ = build(paired, 10_010.0)
    assert longest_gap_s(paired, found, 10_010.0, 20_000.0) == pytest.approx(10_000.0 - paired.ni_s[-1], abs=0.01)


def test_a_gap_inside_that_is_longer_than_the_end_is_kept():
    probe, ni = _wave(1000.0)
    paired = pair(probe, _without(ni, 200.0, 500.0))
    found, _, _ = build(paired, 1100.0)
    assert longest_gap_s(paired, found, 1100.0, 1100.0) == paired.longest_gap_s == pytest.approx(300.0, abs=1.0)


def test_the_level_a_file_starts_with_is_no_edge():
    """`bit_edges` gives it first, as an entry of its own."""
    found = edges_of(((0, 1), (350_000, 0), (850_000, 1), (1_350_000, 0)))
    assert (found.rising_s.tolist(), found.falling_s.tolist()) == ([0.85], [0.35, 1.35])
    assert len(edges_of(())) == len(edges_of(((0, 1),))) == 0


@pytest.mark.parametrize("missing", ["longest_gap_s", "end_difference_s", "residual_us_max", "unpaired_share"])
def test_a_wave_row_without_a_figure_is_doubtful_and_stops_no_report(missing):
    # One such row must not take the daily report or the whole listing with it.
    good = {"method": "wave", "reason": "", "longest_gap_s": 1.0, "end_difference_s": 0.001, "residual_us_max": 30.0,
            "unpaired_share": 0.0}
    assert probe_clock_problems(good) == []
    (problem,) = probe_clock_problems({**good, missing: None})
    assert problem.code == "probe_clock_doubtful"
    assert missing in problem.words
