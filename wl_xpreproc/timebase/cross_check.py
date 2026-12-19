"""wl-xeyes' own promised times, checked against where the barcode placed each row (design spec
`2026-12-19-xeyes-reader-design.md` section 7.4).

A row's `mid_ns` is the middle of its exposure on the rig's clock, and wl-xeyes promises it right within
`mid_error_ns` for some rows (`XeyesPiece.promised`). The barcode places a row's start, so the two differ by
a constant half exposure, which the fit's offset absorbs. What is left is the one thing this checks: that
the promised times, however the rig clock sits against session time, keep to one affine line through the
placed times, within one image period or the row's own stated error, whichever is larger.

Arrays throughout: a piece can be 43 million rows."""

from __future__ import annotations

from typing import NamedTuple

import numpy as np


class CrossCheck(NamedTuple):
    n_rows: int
    max_residual_s: float | None
    within: bool | None


def cross_check(session_s: np.ndarray, mid_ns: np.ndarray, mid_error_ns: np.ndarray, promised: np.ndarray,
                period_s: float) -> CrossCheck:
    """Fit `mid_ns * 1e-9 = a + b * session_s` by least squares over the promised rows, and test each
    promised row's `|residual| <= max(period_s, mid_error_ns * 1e-9)`. With fewer than 2 promised rows there
    is nothing to fit: `(n, None, None)`."""
    promised = np.asarray(promised, dtype=bool)
    n_rows = int(promised.sum())
    if n_rows < 2:
        return CrossCheck(n_rows, None, None)
    x = np.asarray(session_s, dtype=np.float64)[promised]
    mid = np.asarray(mid_ns, dtype=np.int64)[promised]
    # Centred in integers first: a rig clock's nanoseconds are 1e18, past what a double holds to a microsecond.
    y = (mid - mid[0]).astype(np.float64) * 1e-9
    x = x - x[0]
    slope, offset = np.polyfit(x, y, 1)
    residual = np.abs(y - (offset + slope * x))
    bound = np.maximum(period_s, np.asarray(mid_error_ns, dtype=np.int64)[promised].astype(np.float64) * 1e-9)
    return CrossCheck(n_rows, float(residual.max()), bool((residual <= bound).all()))
