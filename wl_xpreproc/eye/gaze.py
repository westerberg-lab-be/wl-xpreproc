"""Canonical gaze, exposed as a computation and never as a stored array.

Gaze is a pure function of two durable things: the tracker's raw recording
(OpenIris's `.txt`, or a wl-xeyes piece) and a calibration map (design spec
section 5). `gaze_trace`, `tracking_loss_fraction` and `hold_inputs` read an
`eye.piece.EyePiece`, whichever tracker it is; given a path, they read it as
an OpenIris recording, as they did before the interface existed. Only
`purkinje_vector` is OpenIris's own. Caching ~38 MB per session of
derived arrays would bloat the nightly MySQL dump that the parent spec makes
a first-class component, add a second storage path beside the archival one,
and -- worst -- create the possibility of a stored trace disagreeing with the
calibration it came from. So this module has no writer and no cache: every
function here re-reads the file it is given. Cost is dominated by that read
(~2.5 s on a real 1.18M-row recording); the basis product over those
points is milliseconds.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from wl_xpreproc.eye.calibration import CalibrationMap, apply_map
from wl_xpreproc.eye.ohdpi import TrackerLoss, read_columns

if TYPE_CHECKING:
    from wl_xpreproc.eye.piece import EyePiece

# Where the tracker lost the eye is `ohdpi.TrackerLoss`'s rule (design spec
# `2026-10-11-eye-loss-design.md`): a pupil not found, `DataQuality` below
# 100, or P1 or P4 at 0. *Until 2026-10-11 this read `DataQuality` alone,
# which OpenIrisDPI writes as 100 on every frame, blinks included; true when
# written.*
#
# **Necessary, not sufficient.** An earlier version of this comment stopped at
# "stated, not inferred", which overclaims: OpenIrisDPI's own tutorial
# notebook is explicit that "OpenIrisDPI does not determine when the image
# processing algorithm has failed, so the user must find ways to be sure they
# only analyse epochs when the corneal reflection and P4 are tracked
# correctly." `DataQuality` reports that detection SUCCEEDED, not that it was
# CORRECT: P4 can be mis-detected from an aberrant glint or an occluding iris
# and still report a confident position at 100, and no 0 marks that either.
#
# The validity mask that closes the gap -- eye open, gaze in region, plausible
# speed, no frame discontinuity, invalid regions expanded and short epochs
# dropped -- belongs with saccade detection, which is what consumes it and
# which must run per valid epoch, since a velocity computed across a gap is a
# spurious saccade. It is deliberately not built here.


def _purkinje_columns(eye: str) -> list[str]:
    return [f"{eye}CR1X", f"{eye}CR1Y", f"{eye}CR4X", f"{eye}CR4Y"]


def purkinje_vector(path: Path, eye: str) -> np.ndarray:
    """P1 - P4 for one eye, shape (n_frames, 2).

    P1 lives in `CR1`, P4 in `CR4`; `CR2`, `CR3` and `CR5` are unused
    (identically zero in real recordings -- design spec section 1.1). Both
    Purkinje images move together under translation of the eye or camera, so
    their difference cancels that shared component and isolates rotation
    (design spec section 3.2).
    """
    cols = read_columns(path, _purkinje_columns(eye))
    return np.column_stack([
        cols[f"{eye}CR1X"] - cols[f"{eye}CR4X"],
        cols[f"{eye}CR1Y"] - cols[f"{eye}CR4Y"],
    ])


def _as_piece(source: EyePiece | Path | str, eye: str) -> tuple[EyePiece, str]:
    """`source` as an `EyePiece`, and `eye` as the interface spells it.

    A path is an OpenIris recording, and its eye may be spelt as its columns
    spell it (`Left`, `Right`): the form every caller used before the
    interface existed."""
    if isinstance(source, (str, os.PathLike)):
        # Imported here: `eye.piece` imports this module.
        from wl_xpreproc.eye.piece import OhdpiPiece

        return OhdpiPiece(Path(source)), eye.lower()
    return source, eye


def gaze_trace(piece: EyePiece | Path, eye: str, map_: CalibrationMap) -> np.ndarray:
    """Degrees of visual angle for one eye: `map_` applied to the piece's
    `fine` (P1 - P4)."""
    piece, eye = _as_piece(piece, eye)
    return apply_map(map_, piece.fine(eye))


def tracking_loss_fraction(piece: EyePiece | Path, eye: str) -> float:
    """Fraction of samples the tracker lost or that cannot be read, by the
    piece's `loss`: `ohdpi.TrackerLoss`'s rule for OpenIris, wl-xeyes' judged
    marks for wl-xeyes."""
    piece, eye = _as_piece(piece, eye)
    loss = piece.loss(eye)
    return float(np.mean(loss.lost | loss.unreadable))


# A calibration hold keeps its point only where at least this share of its
# rows were measured (design spec `2026-12-08-calibration-valid-frames-
# design.md` section 2, the requester's choice of 2026-12-08).
MIN_MEASURED_FRACTION = 0.5


def measured_rows(loss: TrackerLoss, pad_before: int, pad_after: int) -> np.ndarray:
    """Per row, whether the tracker measured the eye there: not lost, not
    unreadable, and not within `pad_before` rows ahead of a blink or
    `pad_after` rows behind one (the validity mask's blink pads, taken over
    the whole file so a blink just outside a hold still pads into it).
    Calibration runs before there is gaze, so the mask's gaze-based tests
    cannot apply here."""
    from wl_xpreproc.eye.detect.validity import blink_pads

    unmeasured = loss.lost | loss.unreadable | blink_pads(loss.blink, pad_before, pad_after)
    return ~unmeasured


def hold_inputs(
    piece: EyePiece | Path, eye: str, pad_before: int, pad_after: int
) -> tuple[np.ndarray, np.ndarray]:
    """One eye's `fine` and its measured rows (`measured_rows`). For OpenIris,
    from one parse of the file: the loss rule's columns are read first, and
    hold the four the vector needs, which `ohdpi.read_columns` then serves
    without parsing again."""
    piece, eye = _as_piece(piece, eye)
    measured = measured_rows(piece.loss(eye), pad_before, pad_after)
    return piece.fine(eye), measured


def hold_point(trace: np.ndarray, measured: np.ndarray, lo: int, hi: int) -> np.ndarray | None:
    """The mean of `trace[lo:hi + 1]` over its measured rows, or None when
    fewer than `MIN_MEASURED_FRACTION` of those rows were measured."""
    rows = trace[lo : hi + 1]
    keep = measured[lo : hi + 1]
    if rows.shape[0] == 0 or keep.sum() < MIN_MEASURED_FRACTION * rows.shape[0]:
        return None
    return rows[keep].mean(axis=0)
