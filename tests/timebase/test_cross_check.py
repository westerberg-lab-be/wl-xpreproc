"""wl-xeyes' promised times against where the barcode placed each row (design spec
2026-12-19-xeyes-reader-design.md section 7.4): a fit of one offset and one rate, and a bound of one image."""

from __future__ import annotations

import numpy as np
import pytest

from tests.xeyes_goldens import GOLDEN
from wl_xpreproc.eye.xeyes import open_recording
from wl_xpreproc.timebase.cross_check import CrossCheck, cross_check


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
