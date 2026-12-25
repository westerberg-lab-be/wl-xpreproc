"""`eye/span.py`: the covered span as a mask (amendment 58)."""

from __future__ import annotations

import numpy as np
import pytest

from wl_xpreproc.eye.span import clip_to_span, inside_span, rows_inside


def test_none_is_the_whole_recording():
    times = np.array([-1.0, 0.0, 5.0, 1e6])
    assert inside_span(times, None).all()
    assert rows_inside(times, None) is None
    assert clip_to_span(-1.0, 3.0, None) == (-1.0, 3.0)


def test_inside_includes_both_ends():
    times = np.array([0.5, 1.0, 1.5, 2.0, 2.5])
    assert inside_span(times, (1.0, 2.0)).tolist() == [False, True, True, True, False]
    assert rows_inside(times, (1.0, 2.0)) == slice(1, 4)


def test_no_row_inside_is_an_empty_slice():
    assert rows_inside(np.array([3.0, 4.0]), (1.0, 2.0)) == slice(0, 0)


def test_times_that_do_not_increase_are_refused():
    with pytest.raises(ValueError, match="not contiguous"):
        rows_inside(np.array([1.5, 3.0, 1.6]), (1.0, 2.0))


def test_an_extent_is_cut_to_the_span():
    assert clip_to_span(0.0, 10.0, (2.0, 8.0)) == (2.0, 8.0)
    assert clip_to_span(3.0, 5.0, (2.0, 8.0)) == (3.0, 5.0)
    assert clip_to_span(9.0, 12.0, (2.0, 8.0)) is None
    assert clip_to_span(0.0, 2.0, (2.0, 8.0)) is None


def test_a_gap_inside_the_span_is_counted_from_its_first_row():
    """`schema/detect.py::_gaps_inside`: a gap between two rows inside the
    slice keeps its size, its row counted from the slice's first; a gap before
    the slice, or one between its last row and the next, is no gap inside."""
    from wl_xpreproc.eye.ohdpi import FrameGap
    from wl_xpreproc.schema.detect import _gaps_inside

    gaps = (FrameGap(row=5, n_missing=2), FrameGap(row=20, n_missing=3), FrameGap(row=29, n_missing=1))
    assert _gaps_inside(gaps, slice(10, 30)) == (FrameGap(row=10, n_missing=3),)


def test_a_value_made_over_each_piece_is_zero_outside_them():
    """`schema/detect.py::_over`: computed over each piece's rows alone, the
    first after a change of map left out, as is a piece with no map or too
    short to read; zero elsewhere."""
    from wl_xpreproc.eye.pieces import Piece
    from wl_xpreproc.schema.detect import _over

    values = np.arange(10.0).reshape(5, 2)
    out = _inside(values, slice(1, 3), lambda inside: inside + 100.0)
    assert out.tolist() == [[0.0, 0.0], [102.0, 103.0], [104.0, 105.0], [0.0, 0.0], [0.0, 0.0]]
    assert _inside(values, None, lambda whole: whole * 2).tolist() == (values * 2).tolist()


def test_each_piece_is_computed_over_its_own_rows_inside_the_span():
    """`schema/detect.py::_by_piece` (xeyes reader design section 9): each piece's value from its own rows
    alone, zero outside the span, and the pieces end to end."""
    from wl_xpreproc.schema.detect import Covered, _by_piece

    values = np.arange(12.0).reshape(6, 2)
    parts = [Covered(slice(0, 3), slice(1, 3)), Covered(slice(3, 6), None)]
    out = _by_piece(values, parts, lambda inside: inside - inside[0])
    assert out.tolist() == [[0.0, 0.0], [0.0, 0.0], [2.0, 2.0], [0.0, 0.0], [2.0, 2.0], [4.0, 4.0]]
    assert [part.inside for part in parts] == [slice(1, 3), slice(3, 6)]


def test_runs_are_cut_at_each_pieces_end():
    """`schema/detect.py::_runs_by_piece`: the same label either side of a piece boundary is two runs, each
    piece's counted in the session's rows; one piece is `runs_from_labels` itself."""
    from wl_xpreproc.eye.detect.labels import Label, Run, runs_from_labels
    from wl_xpreproc.schema.detect import _runs_by_piece, _value_runs_by_piece

    labels = np.array([Label.FIXATION] * 2 + [Label.INVALID] * 4, dtype=object)
    assert _runs_by_piece(labels, [slice(0, 6)]) == runs_from_labels(labels)
    assert _runs_by_piece(labels, [slice(0, 4), slice(4, 6)]) == [
        Run(0, 2, Label.FIXATION), Run(2, 4, Label.INVALID), Run(4, 6, Label.INVALID)]
    sources = np.array(["both"] * 5 + ["left"], dtype=object)
    assert _value_runs_by_piece(sources, [slice(0, 3), slice(3, 6)]) == [
        (0, 3, "both"), (3, 5, "both"), (5, 6, "left")]


def test_a_run_ending_a_piece_stops_one_of_its_own_samples_past_its_last_row():
    """`nwb/gather.py::_edges`: a run stopping at a piece's end ends one sample of that piece past its last row,
    never at the next piece's first; one piece's stops are its times and one sample past the last."""
    import types

    from wl_xpreproc.nwb.gather import _edges

    times = np.array([0.0, 0.5, 1.0, 10.0, 10.25])
    pieces = [types.SimpleNamespace(rows=slice(0, 3), segment={"start_s": 0.0, "end_s": 1.5, "n_samples": 3}),
              types.SimpleNamespace(rows=slice(3, 5), segment={"start_s": 10.0, "end_s": 10.5, "n_samples": 2})]
    edges = _edges(times, pieces)
    assert edges.start.tolist() == times.tolist()
    assert edges.stop[1:].tolist() == [0.5, 1.0, 1.5, 10.25, 10.5]
    one = _edges(times[:3], pieces[:1])
    assert one.stop.tolist() == [0.0, 0.5, 1.0, 1.5]
