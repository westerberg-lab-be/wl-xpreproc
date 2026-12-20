"""One eye interface for both trackers: `EyePiece` (design spec 2026-12-19-xeyes-reader-design.md section 5).

The stages that read the eye -- calibration, quality, and through them gaze -- ask a piece for what they need and
never name the tracker. Each tracker gives one shape:

- **OpenIris** (`OhdpiPiece`): one recording file, adapted from `eye/ohdpi.py` and `eye/gaze.py` without changing
  what they read. Its `segment_id` is the file's name.
- **wl-xeyes** (`eye/xeyes.py::XeyesPiece`): one recording's rows with one value of `restarts`. Its `segment_id`
  is `"<recording>/<restarts>"`.

`eye` is `"left"` or `"right"` throughout. `pupil(eye)` is keyed by exactly `pupil_columns(eye)`, unprefixed.
`core.Segment` keeps one row per piece, under the same `segment_id`, so `eye_piece` opens a segment's piece.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

import numpy as np

from wl_xpreproc.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM
from wl_xpreproc.eye.gaze import purkinje_vector
from wl_xpreproc.eye.ohdpi import FrameGap, TrackerLoss, read_columns, read_ohdpi, read_tracker_loss


@runtime_checkable
class EyePiece(Protocol):
    """One stretch of one tracker's samples, counted by the pulses that took them."""

    system: str
    segment_id: str
    fs_hz: float
    n_rows: int

    def offsets(self) -> np.ndarray:
        """Each row's sample index from the piece's first, with any holes."""

    def frame_gaps(self) -> tuple[FrameGap, ...]:
        """Each hole, after the row before it."""

    def fine(self, eye: str) -> np.ndarray:
        """P1 - P4 in the tracker's pixels, shape (n_rows, 2): the signal calibrated to gaze."""

    def loss(self, eye: str) -> TrackerLoss:
        """Per row, where the tracker lost the eye: blink, feature lost, unreadable."""

    def pupil(self, eye: str) -> dict[str, np.ndarray]:
        """The pupil as the tracker states it, keyed by `pupil_columns(eye)`."""

    def pupil_columns(self, eye: str) -> tuple[str, ...]:
        """The names `pupil(eye)` is keyed by, unprefixed."""


# How a stored reason counts a tracker's pieces. OpenIris's is the wording every
# reason has always used.
SEGMENT_WORDS = {OPENIRIS_SYSTEM: "ohDPI segments", XEYES_SYSTEM: "wl-xeyes pieces"}


_FILE_EYE = {"left": "Left", "right": "Right"}


def _file_eye(eye: str) -> str:
    """OpenIris's spelling of `eye` in its column names."""
    try:
        return _FILE_EYE[eye]
    except KeyError:
        raise ValueError(f"eye is 'left' or 'right', not {eye!r}") from None


@dataclass(frozen=True)
class OhdpiPiece:
    """One OpenIris recording, read through `eye/ohdpi.py` and `eye/gaze.py` as they read it.

    Nothing is read until asked, and every read goes through `ohdpi.read_columns`, which parses each column once
    per file: asking a piece for its loss and then its `fine` parses the file once, as `gaze.hold_inputs` always
    did."""

    path: Path
    system = OPENIRIS_SYSTEM

    @property
    def segment_id(self) -> str:
        return self.path.name

    @property
    def fs_hz(self) -> float:
        return read_ohdpi(self.path).fs_hz

    @property
    def n_rows(self) -> int:
        return read_ohdpi(self.path).n_frames

    def offsets(self) -> np.ndarray:
        """`frame_numbers - frame_numbers[0]`, straight off the file's frame counter."""
        numbers = read_ohdpi(self.path).frame_numbers
        return numbers - numbers[0]

    def frame_gaps(self) -> tuple[FrameGap, ...]:
        return read_ohdpi(self.path).frame_gaps

    def fine(self, eye: str) -> np.ndarray:
        return purkinje_vector(self.path, _file_eye(eye))

    def loss(self, eye: str) -> TrackerLoss:
        return read_tracker_loss(self.path, _file_eye(eye))

    def pupil_columns(self, eye: str) -> tuple[str, ...]:
        # Imported here: `nwb.eye` brings pynwb, which nothing reading the eye needs until it writes.
        from wl_xpreproc.nwb.eye import PUPIL_COLUMNS

        _file_eye(eye)
        return PUPIL_COLUMNS

    def pupil(self, eye: str) -> dict[str, np.ndarray]:
        file_eye = _file_eye(eye)
        names = self.pupil_columns(eye)
        columns = read_columns(self.path, [f"{file_eye}{name}" for name in names])
        return {name: columns[f"{file_eye}{name}"] for name in names}


def eye_piece(session_dir: Path, system: str, segment_id: str) -> EyePiece:
    """The piece `core.Segment` names `segment_id` under `system`, in the session at `session_dir`.

    - OpenIris: the file `<session>/<OPENIRIS_SYSTEM>/<segment_id>`.
    - wl-xeyes: `segment_id` is `"<n>/<r>"`, the piece with `restarts` `r` of recording `<session>/xeyes/<n>`."""
    session_dir = Path(session_dir)
    if system == OPENIRIS_SYSTEM:
        return OhdpiPiece(session_dir / OPENIRIS_SYSTEM / segment_id)
    if system == XEYES_SYSTEM:
        from wl_xpreproc.eye.xeyes import open_recording

        number, _, restarts = segment_id.partition("/")
        if not (number.isdigit() and restarts.isdigit()):
            raise ValueError(f"a wl-xeyes piece is named '<recording>/<restarts>', not {segment_id!r}")
        recording = open_recording(session_dir / XEYES_SYSTEM / number)
        for piece in recording.pieces():
            if piece.restarts == int(restarts):
                return piece
        raise ValueError(f"{session_dir / XEYES_SYSTEM}: recording {number} has no piece {segment_id}")
    raise ValueError(f"not an eye tracker: {system!r}")
