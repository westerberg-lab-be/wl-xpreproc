"""One eye interface for both trackers (design spec 2026-12-19-xeyes-reader-design.md section 5).

`OhdpiPiece` adapts OpenIris's reader without changing what it reads; `XeyesPiece` is wl-xeyes' reader's own
piece. Both are read by calibration, quality and the gaze functions through `EyePiece` alone.
"""

from __future__ import annotations

import numpy as np
import pytest

from tests.xeyes_goldens import GOLDEN
from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM

EYES = ("left", "right")
FILE_EYE = {"left": "Left", "right": "Right"}
# Rows the synthetic OpenIris file leaves out, so its offsets are not its row numbers.
DROPPED = (40, 41, 42, 300)


def _openiris_file(tmp_path):
    """A synthetic eye session's OpenIris recording, with frames dropped."""
    from wl_xsavefile.synth.ohdpi import write_ohdpi
    from wl_xsavefile.synth.recipe import RECIPES
    from wl_xsavefile.synth.timeline import build_timeline

    recipe = RECIPES["eye"].model_copy(update={"ohdpi_dropped_frames": DROPPED})
    directory = tmp_path / OPENIRIS_SYSTEM
    directory.mkdir()
    return write_ohdpi(directory, recipe, build_timeline(recipe))


def test_an_openiris_piece_reads_what_the_file_reads(tmp_path):
    from wl_xsavefile.eye.gaze import purkinje_vector
    from wl_xsavefile.eye.ohdpi import read_ohdpi, read_tracker_loss
    from wl_xsavefile.eye.piece import OhdpiPiece

    path = _openiris_file(tmp_path)
    piece = OhdpiPiece(path)
    recording = read_ohdpi(path)
    assert piece.system == OPENIRIS_SYSTEM
    assert piece.segment_id == path.name
    assert piece.fs_hz == recording.fs_hz
    assert piece.n_rows == recording.n_frames
    offsets = piece.offsets()
    np.testing.assert_array_equal(offsets, recording.frame_numbers - recording.frame_numbers[0])
    assert offsets[-1] == piece.n_rows - 1 + len(DROPPED)  # the holes are in the offsets
    assert piece.frame_gaps() == recording.frame_gaps and piece.frame_gaps()
    for eye in EYES:
        np.testing.assert_array_equal(piece.fine(eye), purkinje_vector(path, FILE_EYE[eye]))
        loss, expected = piece.loss(eye), read_tracker_loss(path, FILE_EYE[eye])
        for name in ("blink", "feature_lost", "unreadable"):
            np.testing.assert_array_equal(getattr(loss, name), getattr(expected, name))
    # The two eyes are told apart: an adapter that read one file eye for both would pass the rest.
    assert not np.array_equal(piece.fine("left"), piece.fine("right"))


def test_eye_piece_opens_an_openiris_piece_by_its_file_name(tmp_path):
    from wl_xsavefile.eye.piece import OhdpiPiece, eye_piece

    path = _openiris_file(tmp_path)
    assert eye_piece(tmp_path, OPENIRIS_SYSTEM, path.name) == OhdpiPiece(path)


def test_eye_piece_opens_an_xeyes_piece_by_its_segment_id():
    from wl_xsavefile.eye.piece import eye_piece
    from wl_xsavefile.eye.xeyes import open_recording

    session_dir = GOLDEN["500"].parent
    piece = eye_piece(session_dir, XEYES_SYSTEM, "1/0")
    (expected,) = open_recording(GOLDEN["500"] / "1").pieces()
    def where(p):
        return p.recording.folder, p.restarts, p.rows.start, p.rows.stop

    assert where(piece) == where(expected)
    assert (piece.system, piece.segment_id) == (XEYES_SYSTEM, "1/0")


def test_eye_piece_refuses_a_piece_the_recording_does_not_have():
    from wl_xsavefile.eye.piece import eye_piece

    with pytest.raises(ValueError, match="1/7"):
        eye_piece(GOLDEN["500"].parent, XEYES_SYSTEM, "1/7")
    with pytest.raises(ValueError, match="not an eye tracker"):
        eye_piece(GOLDEN["500"].parent, "spikeglx", "1/0")


def test_both_adapters_key_pupil_by_pupil_columns(tmp_path):
    from wl_xsavefile.eye.ohdpi import read_columns
    from wl_xsavefile.eye.piece import EyePiece, OhdpiPiece, eye_piece
    from wl_xsavefile.nwb.eye import PUPIL_COLUMNS

    path = _openiris_file(tmp_path)
    openiris = OhdpiPiece(path)
    xeyes = eye_piece(GOLDEN["500"].parent, XEYES_SYSTEM, "1/0")
    for piece in (openiris, xeyes):
        assert isinstance(piece, EyePiece)
        for eye in EYES:
            columns = piece.pupil_columns(eye)
            pupil = piece.pupil(eye)
            assert set(pupil) == set(columns)
            assert not any(name.startswith(("Left", "Right", "left_", "right_")) for name in columns)
            assert all(values.shape == (piece.n_rows,) for values in pupil.values())
    assert openiris.pupil_columns("left") == PUPIL_COLUMNS
    for eye in EYES:
        file_columns = read_columns(path, [f"{FILE_EYE[eye]}{name}" for name in PUPIL_COLUMNS])
        for name in PUPIL_COLUMNS:
            np.testing.assert_array_equal(openiris.pupil(eye)[name], file_columns[f"{FILE_EYE[eye]}{name}"])
    assert xeyes.pupil_columns("left") == ("pupil_mm",)


def test_the_gaze_functions_read_an_xeyes_piece():
    """`gaze_trace`, `tracking_loss_fraction` and `hold_inputs` take an `EyePiece`: they read its `fine` and its
    `loss`, whichever tracker it is."""
    from wl_xsavefile.eye.calibration import CalibrationMap, CalibrationModel
    from wl_xsavefile.eye.gaze import gaze_trace, hold_inputs, measured_rows, tracking_loss_fraction
    from wl_xsavefile.eye.piece import eye_piece

    piece = eye_piece(GOLDEN["500"].parent, XEYES_SYSTEM, "1/0")
    shift = CalibrationMap(model=CalibrationModel.AFFINE, x=(1.0, 1.0, 0.0), y=(-1.0, 0.0, 1.0),
                           n_points=4, conditioning=0.9)
    for eye in EYES:
        fine = piece.fine(eye)
        np.testing.assert_array_equal(gaze_trace(piece, eye, shift), fine + np.array([1.0, -1.0]))
        loss = piece.loss(eye)
        assert tracking_loss_fraction(piece, eye) == pytest.approx(float(np.mean(loss.lost | loss.unreadable)))
        trace, measured = hold_inputs(piece, eye, 2, 3)
        np.testing.assert_array_equal(trace, fine)
        np.testing.assert_array_equal(measured, measured_rows(loss, 2, 3))
        # A measured row always has a number: the loss rule and `fine` agree.
        assert np.isfinite(trace[measured]).all()
    # The golden loses some images, so the fraction is not trivially 0.
    assert tracking_loss_fraction(piece, "left") > 0.0
