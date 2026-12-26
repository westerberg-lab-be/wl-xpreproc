"""Pairing the edges of the wave that a probe and the NI card share, and the map made from them
(`wl_xsavefile/timebase/sync_wave.py`; design spec `2026-12-25-neural-signals-design.md` sections 1 and 7).

Every wave here is made from a truth the test holds: edge k is at `phase_s + k / 2` on the NI card, and the probe's
clock is a function of that time. Both sides know an edge only to a sample."""

from __future__ import annotations

import time

import numpy as np
import pytest

from wl_xsavefile.timebase.sync_wave import Edges, NoWave, Paired, pair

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
