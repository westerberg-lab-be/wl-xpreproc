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

    values = np.arange(40.0).reshape(20, 2)
    out = _over(values, [Piece(slice(2, 8), "a", False), Piece(slice(8, 14), "b", True),
                         Piece(slice(14, 20), None, True)], lambda inside: inside + 100.0)
    made = [*range(2, 8), *range(9, 14)]
    assert out[made].tolist() == (values[made] + 100.0).tolist()
    assert not out[[0, 1, 8, *range(14, 20)]].any()
    assert _over(values, [Piece(slice(0, 20), "a", False)], lambda whole: whole * 2).tolist() == (values * 2).tolist()
    short = [Piece(slice(0, 6), "a", False), Piece(slice(6, 9), "b", True)]  # two rows read
    assert _over(np.ones((9, 2)), short, lambda inside: inside)[6:].tolist() == [[0.0, 0.0]] * 3


def test_a_detector_reads_each_readable_piece_and_never_a_short_one():
    """`schema/detect.py::_detected`: each piece's runs are found on its rows
    alone and placed back among the recording's; a piece too short to read is
    not handed to a detector at all (Nystrom-Holmqvist raises on one row)."""
    from wl_xpreproc.eye.detect.registry import DETECTORS
    from wl_xpreproc.eye.pieces import Piece
    from wl_xpreproc.schema.detect import _detected

    detector = DETECTORS["nystrom_holmqvist"]
    rng = np.random.default_rng(0)
    gaze = np.cumsum(rng.normal(0, 0.01, (1002, 2)), axis=0)
    gaze[500:] += 8.0  # a saccade-sized step inside the first piece
    velocity = np.vstack([np.zeros((1, 2)), np.diff(gaze, axis=0) * 500.0])
    offered = np.full(len(gaze), None, dtype=object)
    pieces = [Piece(slice(0, 1000), "a", False), Piece(slice(1000, 1002), "b", True)]

    runs = _detected(detector, gaze, velocity, offered, pieces, 500.0, detector.defaults)
    assert runs and all(run.stop <= 1000 for run in runs)
    alone = detector.detect(gaze[:1000], velocity[:1000], offered[:1000], 500.0, detector.defaults)
    assert [(run.start, run.stop, run.label) for run in runs] == [(run.start, run.stop, run.label) for run in alone]
