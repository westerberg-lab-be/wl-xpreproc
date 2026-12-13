"""`eye/pieces.py`: the rows each of a session's eye maps holds over (design
spec `2026-12-13-eye-maps-per-rerun-design.md`, "What happens" 5)."""

from __future__ import annotations

import numpy as np
import pytest

from wl_xpreproc.eye.pieces import pieces

TIMES = 10.0 + np.arange(100) / 10.0  # rows 0..99 at 10.0 .. 19.9 s


def _rows(starts, placed=None):
    maps = [(None, "a"), *((start, name) for start, name in zip(starts, "bcd"))]
    return [(piece.rows.start, piece.rows.stop, piece.map_, piece.after_cut) for piece in pieces(maps, TIMES, placed)]


def test_one_map_holds_over_every_row():
    assert _rows([]) == [(0, 100, "a", False)]
    assert _rows([], slice(20, 80)) == [(20, 80, "a", False)]


def test_each_map_holds_from_its_start_to_the_next_ones():
    assert _rows([12.0, 15.05]) == [(0, 20, "a", False), (20, 51, "b", True), (51, 100, "c", True)]


def test_the_pieces_tile_the_covered_span():
    assert _rows([12.0, 15.0], slice(10, 40)) == [(10, 20, "a", False), (20, 40, "b", True)]


@pytest.mark.parametrize("start, expected", [
    (5.0, [(0, 100, "b", False)]),  # before the recording began
    (10.0, [(0, 100, "b", False)]),
    (25.0, [(0, 100, "a", False)]),  # after it ended
])
def test_a_map_changed_outside_the_recording_leaves_no_empty_piece(start, expected):
    """The first rows read are after no cut: nothing precedes them."""
    assert _rows([start]) == expected


def test_a_span_with_no_row_has_no_piece():
    assert _rows([12.0], slice(30, 30)) == []


def test_the_first_row_after_a_cut_is_not_read():
    first, second = pieces([(None, "a"), (12.0, "b")], TIMES, None)
    assert (first.read, second.read) == (slice(0, 20), slice(21, 100))


def test_a_map_that_held_over_one_row_after_a_cut_has_no_piece():
    """Its one row is withheld, so there is nothing to read under it."""
    assert _rows([12.0, 12.1]) == [(0, 20, "a", False), (21, 100, "c", True)]


@pytest.mark.parametrize("rows, map_, after_cut, readable", [
    (slice(0, 5), "a", False, True),     # five rows: one velocity window
    (slice(0, 4), "a", False, False),
    (slice(10, 16), "a", True, True),    # five read, the first withheld
    (slice(10, 15), "a", True, False),
    (slice(0, 50), None, False, False),  # no map
])
def test_a_piece_is_read_only_with_a_map_and_a_velocity_window_of_rows(rows, map_, after_cut, readable):
    """Fewer rows than one velocity window give no velocity, and a detector
    may refuse them (Nystrom-Holmqvist's `np.gradient` raises on one row): such
    a piece is withheld, like the row after a cut."""
    from wl_xpreproc.eye.pieces import Piece

    assert Piece(rows, map_, after_cut).readable is readable
