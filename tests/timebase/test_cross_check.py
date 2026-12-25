"""wl-xeyes' promised times against where the barcode placed each row (design spec
2026-12-19-xeyes-reader-design.md section 7.4): a fit of one offset and one rate, and a bound of one image."""

from __future__ import annotations

import numpy as np
import pytest

from tests.xeyes_goldens import GOLDEN
from wl_xsavefile.eye.xeyes import open_recording
from wl_xsavefile.timebase.cross_check import CrossCheck, cross_check


def _piece(rate: str):
    return open_recording(GOLDEN[rate] / "1").pieces()[0]


def _run(piece, mid=None):
    session_s = piece.offsets() / piece.fs_hz  # any affine placement: the fit absorbs it
    mid = piece.mid_ns() if mid is None else mid
    return cross_check(session_s, mid, piece.mid_error_ns(), piece.promised(), 1 / piece.fs_hz)


@pytest.mark.parametrize(("rate", "n"), [("1000", 300), ("500", 150)])
def test_the_goldens_pass(rate, n):
    result = _run(_piece(rate))
    assert isinstance(result, CrossCheck)
    assert (result.n_rows, result.within) == (n, True)
    assert result.max_residual_s is not None and result.max_residual_s <= 1 / float(rate)


def test_moving_the_later_promised_rows_beyond_the_bound_is_outside():
    piece = _piece("1000")
    period_ns = round(1e9 / piece.fs_hz)
    mid = piece.mid_ns().copy()
    rows = np.flatnonzero(piece.promised())
    mid[rows[len(rows) // 2:]] += 5 * period_ns  # a constant shift of all rows would be absorbed
    result = _run(piece, mid)
    assert result.within is False and result.max_residual_s > 1 / piece.fs_hz


def test_a_row_that_is_not_promised_is_not_checked():
    piece = _piece("1000")
    mid = piece.mid_ns().copy()
    unpromised = ~piece.promised()
    assert unpromised.any()
    mid[unpromised] += 10**12
    assert _run(piece, mid).within is True


def test_the_rows_own_error_widens_its_bound():
    session_s = np.arange(10) * 0.002
    mid = (session_s * 1e9).astype(np.int64)
    mid[9] += 5_000_000  # 5 ms: outside one 2 ms image
    promised = np.ones(10, dtype=bool)
    assert cross_check(session_s, mid, np.zeros(10, np.int64), promised, 0.002).within is False
    assert cross_check(session_s, mid, np.full(10, 20_000_000, np.int64), promised, 0.002).within is True


@pytest.mark.parametrize("n_promised", [0, 1])
def test_fewer_than_two_promised_rows_is_no_check(n_promised):
    session_s = np.arange(5) * 0.002
    promised = np.zeros(5, dtype=bool)
    promised[:n_promised] = True
    result = cross_check(session_s, (session_s * 1e9).astype(np.int64), np.zeros(5, np.int64), promised, 0.002)
    assert result == (n_promised, None, None)


def _polyfit_cross_check(session_s, mid_ns, mid_error_ns, promised, period_s) -> CrossCheck:
    """The check as first written, by `np.polyfit`: what the closed form must give."""
    promised = np.asarray(promised, dtype=bool)
    n_rows = int(promised.sum())
    if n_rows < 2:
        return CrossCheck(n_rows, None, None)
    x = np.asarray(session_s, dtype=np.float64)[promised]
    mid = np.asarray(mid_ns, dtype=np.int64)[promised]
    y = (mid - mid[0]).astype(np.float64) * 1e-9
    x = x - x[0]
    slope, offset = np.polyfit(x, y, 1)
    residual = np.abs(y - (offset + slope * x))
    bound = np.maximum(period_s, np.asarray(mid_error_ns, dtype=np.int64)[promised].astype(np.float64) * 1e-9)
    return CrossCheck(n_rows, float(residual.max()), bool((residual <= bound).all()))


def _rig_clock_case(seed: int, n: int = 200_000):
    """A rig clock's nanoseconds near 1.8e18, drifting 40 ppm against session time, with jitter of a tenth of
    an image and a few rows moved by 3 images; a fifth of the rows not promised."""
    rng = np.random.default_rng(seed)
    session_s = 12.5 + np.arange(n) / 1000.0
    mid = (1_800_000_000_000_000_000 + np.round(session_s * (1 + 40e-6) * 1e9)).astype(np.int64)
    mid += np.round(rng.normal(0, 100_000, n)).astype(np.int64)
    mid[rng.choice(n, size=5, replace=False)] += 3_000_000
    promised = rng.random(n) > 0.2
    error = rng.integers(0, 2_000_000, n).astype(np.int64)
    return session_s, mid, error, promised, 0.001


def _cases():
    for rate in ("1000", "500"):
        piece = _piece(rate)
        yield piece.offsets() / piece.fs_hz, piece.mid_ns(), piece.mid_error_ns(), piece.promised(), 1 / piece.fs_hz
    piece = _piece("1000")
    mid = piece.mid_ns().copy()
    rows = np.flatnonzero(piece.promised())
    mid[rows[len(rows) // 2:]] += 5 * round(1e9 / piece.fs_hz)
    yield piece.offsets() / piece.fs_hz, mid, piece.mid_error_ns(), piece.promised(), 1 / piece.fs_hz
    session_s = np.arange(10) * 0.002
    mid = (session_s * 1e9).astype(np.int64)
    mid[9] += 5_000_000
    yield session_s, mid, np.zeros(10, np.int64), np.ones(10, dtype=bool), 0.002
    for seed in range(3):
        yield _rig_clock_case(seed)


def test_the_closed_form_is_polyfits_fit():
    """The final review's M3: the slope and offset in closed form give `np.polyfit`'s residuals to 1e-9."""
    for case in _cases():
        expected, found = _polyfit_cross_check(*case), cross_check(*case)
        assert (found.n_rows, found.within) == (expected.n_rows, expected.within)
        assert found.max_residual_s == pytest.approx(expected.max_residual_s, rel=1e-9)


def test_the_fit_holds_no_more_than_a_few_copies_of_the_rows(monkeypatch):
    """The final review's M3: `np.polyfit` over 43 million rows peaked at 2 to 4 GB (its Vandermonde matrix and
    least-squares copies). The closed form holds a few arrays of the promised rows at once, and no polyfit."""
    import tracemalloc

    def no_polyfit(*args, **kwargs):
        raise AssertionError("np.polyfit")

    monkeypatch.setattr(np, "polyfit", no_polyfit)
    session_s, mid, error, promised, period_s = _rig_clock_case(0, n=2_000_000)
    promised[:] = True
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        cross_check(session_s, mid, error, promised, period_s)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak <= 4 * 8 * len(mid), peak
