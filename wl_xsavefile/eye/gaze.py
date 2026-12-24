"""Canonical gaze, exposed as a computation and never as a stored array.

Gaze is a pure function of two durable things: the tracker's raw recording
(OpenIris's `.txt`, or a wl-xeyes piece) and a calibration map (design spec
section 5). `gaze_trace`, `tracking_loss_fraction` and `hold_inputs` read an
`eye.piece.EyePiece`, whichever tracker it is, and nothing else: an OpenIris
file is read as `eye.piece.OhdpiPiece(path)`. Only `purkinje_vector` is
OpenIris's own. Caching ~38 MB per session of
derived arrays would bloat the nightly MySQL dump that the parent spec makes
a first-class component, add a second storage path beside the archival one,
and -- worst -- create the possibility of a stored trace disagreeing with the
calibration it came from. So this module has no writer and no cache: every
function here re-reads the file it is given. Cost is dominated by that read
(~2.5 s on a real 1.18M-row recording); the basis product over those
points is milliseconds.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Literal

import numpy as np

from wl_xsavefile.eye.calibration import CalibrationMap, apply_map
from wl_xsavefile.eye.ohdpi import TrackerLoss, read_columns

if TYPE_CHECKING:
    from wl_xsavefile.eye.piece import EyePiece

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


# The two signals a wl-xeyes piece calibrates (design spec
# `2026-12-19-xeyes-reader-design.md` section 8): `fine`, P1 - P4, the one
# every tracker has and the one detection reads; and `coarse`, pupil - P1,
# wl-xeyes' alone, with its own map and mask.
Signal = Literal["fine", "coarse"]
SIGNALS: tuple[Signal, ...] = ("fine", "coarse")


def signal_of(piece: EyePiece, eye: str, signal: Signal = "fine") -> np.ndarray:
    """One eye's `signal` from `piece`, in its pixels, shape (n_rows, 2).
    `coarse` is a wl-xeyes piece's alone."""
    if signal == "fine":
        return piece.fine(eye)
    if signal == "coarse":
        return piece.coarse(eye)
    raise ValueError(f"no signal {signal!r}: one of {SIGNALS}")


def loss_of(piece: EyePiece, eye: str, signal: Signal = "fine") -> TrackerLoss:
    """Where `signal` is unusable, by the piece's own table: `loss` for
    `fine`, `coarse_loss` for `coarse` (wl-xeyes' judged coarse mark)."""
    if signal == "fine":
        return piece.loss(eye)
    if signal == "coarse":
        return piece.coarse_loss(eye)
    raise ValueError(f"no signal {signal!r}: one of {SIGNALS}")


def gaze_trace(piece: EyePiece, eye: str, map_: CalibrationMap, signal: Signal = "fine") -> np.ndarray:
    """Degrees of visual angle for one eye: `map_` applied to the piece's
    `signal`, `fine` (P1 - P4) unless named."""
    return apply_map(map_, signal_of(piece, eye, signal))


def tracking_loss_fraction(piece: EyePiece, eye: str) -> float:
    """Fraction of samples the tracker lost or that cannot be read, by the
    piece's `loss`: `ohdpi.TrackerLoss`'s rule for OpenIris, wl-xeyes' judged
    marks for wl-xeyes."""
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
    from wl_xsavefile.eye.detect.validity import blink_pads

    unmeasured = loss.lost | loss.unreadable | blink_pads(loss.blink, pad_before, pad_after)
    return ~unmeasured


def hold_inputs(
    piece: EyePiece, eye: str, pad_before: int, pad_after: int, signal: Signal = "fine"
) -> tuple[np.ndarray, np.ndarray]:
    """One eye's `signal` and its measured rows (`measured_rows`). For
    OpenIris, from one parse of the file: the loss rule's columns are read
    first, and hold the four the vector needs, which `ohdpi.read_columns`
    then serves without parsing again.

    **`coarse` is measured only where both of its marks, live and judged, are
    0** (design spec `2026-12-19-xeyes-reader-design.md` section 8): its dots
    take no late image, which its mask, by `fine`'s table, does use."""
    measured = measured_rows(loss_of(piece, eye, signal), pad_before, pad_after)
    if signal == "coarse":
        from wl_xsavefile.eye.xeyes import Mark

        marks = piece.marks(eye)  # live fine, judged fine, live coarse, judged coarse
        measured &= (marks[:, 2] == Mark.GOOD) & (marks[:, 3] == Mark.GOOD)
    return signal_of(piece, eye, signal), measured


def hold_point(trace: np.ndarray, measured: np.ndarray, lo: int, hi: int) -> np.ndarray | None:
    """The mean of `trace[lo:hi + 1]` over its measured rows, or None when
    fewer than `MIN_MEASURED_FRACTION` of those rows were measured."""
    rows = trace[lo : hi + 1]
    keep = measured[lo : hi + 1]
    if rows.shape[0] == 0 or keep.sum() < MIN_MEASURED_FRACTION * rows.shape[0]:
        return None
    return rows[keep].mean(axis=0)
