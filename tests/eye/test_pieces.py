"""`eye/pieces.py`: one file's rows, cut where the session's eye map changes
(design spec `2026-12-13-eye-maps-per-rerun-design.md`, "What happens" 5 and
amendment 3)."""

from __future__ import annotations

import numpy as np
import pytest

from wl_xsavefile.eye.pieces import MIN_READ_ROWS, cuts

TIMES = 10.0 + np.arange(100) / 10.0  # rows 0..99 at 10.0 .. 19.9 s


def _cuts(starts, placed=None):
    """Each cut's rows, its map and the rows of the file it is read over."""
    out = []
    for cut in cuts(starts, TIMES, placed):
        read = cut.rows if cut.placed is None else slice(cut.rows.start + cut.placed.start,
                                                         cut.rows.start + cut.placed.stop)
        out.append((cut.rows.start, cut.rows.stop, cut.number, (read.start, read.stop) if read.stop > read.start
                    else None))
    return out


def test_one_map_leaves_the_file_as_it_is():
    """Its covered rows too, `None` staying `None`: every stage then runs as
    it does for a session calibrated once."""
    for placed in (None, slice(20, 80), slice(0, 3), slice(0, 0)):
        (cut,) = cuts([], TIMES, placed)
        assert (cut.rows, cut.number, cut.placed) == (slice(0, 100), 0, placed)


def test_each_map_holds_from_its_start_and_the_first_row_after_a_change_is_not_read():
    assert _cuts([12.0, 15.05]) == [(0, 20, 0, (0, 20)), (20, 51, 1, (21, 51)), (51, 100, 2, (52, 100))]


def test_the_cuts_tile_the_file_whatever_the_covered_span():
    assert _cuts([12.0, 15.0], slice(10, 40)) == [
        (0, 20, 0, (10, 20)), (20, 50, 1, (21, 40)), (50, 100, 2, None)]


def test_a_change_before_the_covered_span_withholds_nothing_inside_it():
    """No row before it is read, so no event could span it."""
    assert _cuts([12.0], slice(30, 80)) == [(0, 20, 0, None), (20, 100, 1, (30, 80))]


@pytest.mark.parametrize("start, number", [
    (5.0, 1),  # before the file began: it starts under the new map
    (10.0, 1),
    (25.0, 0),  # after it ended
])
def test_a_map_changed_outside_the_file_cuts_nothing(start, number):
    (cut,) = cuts([start], TIMES, None)
    assert (cut.rows, cut.number, cut.placed) == (slice(0, 100), number, None)


def test_a_map_with_fewer_rows_than_a_velocity_window_is_not_read():
    """Fewer give no velocity, and a detector may refuse them
    (Nystrom-Holmqvist's `np.gradient` raises on one row). Its rows are still
    in the tiling."""
    assert MIN_READ_ROWS == 5
    assert _cuts([12.0, 12.45]) == [(0, 20, 0, (0, 20)), (20, 25, 1, None), (25, 100, 2, (26, 100))]
    assert _cuts([12.0, 12.55])[1] == (20, 26, 1, (21, 26))
    assert _cuts([12.0, 12.05]) == [(0, 20, 0, (0, 20)), (20, 21, 1, None), (21, 100, 2, (22, 100))]


def test_a_file_with_no_row_has_no_cut():
    assert cuts([12.0], TIMES[:0], None) == []
