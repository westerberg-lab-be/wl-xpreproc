# wl_xsavefile/schema/eye.py
"""How each session's eye calibration was obtained, and its quality.

Design spec `docs/superpowers/specs/2026-08-30-eye-ohdpi-calibration-and-gaze-
design.md` section 6. Calibration is fitted from this session's own targets,
borrowed from the map in use online during acquisition, carried forward from
another session the same day,
or refused (section 3.5's chain, `wl_xsavefile.eye.calibration.
CalibrationSource`). A refused calibration is a first-class outcome with a
stated reason -- not an error, and never a fabricated map -- which is why the
six affine parameters below are nullable rather than the row simply not
existing: "we could not calibrate this session, and here is why" has to be
expressible, the same discipline `schema/archive.py`'s own "not checked" vs.
"checked, nothing found" distinction protects.

**Task 10: both tables now define `make()`, and a real `key_source`.** Task 9
left both empty on purpose -- a `dj.Computed` table with no `make()` yet
would otherwise raise on every session already landed the moment it joined
`daemon._computed_tables()`, and an empty `key_source` is what kept that
harmless in the meantime (that reasoning is preserved in this file's git
history, on each class's own former `key_source`). This module is what
replaces both. `EyeCalibration.make()` re-decodes
the session's own sync-box code stream to recover the `TARGET_POSITION`
payloads and the `FIXATION_ACQUIRED`/`FIXATION_END` window they bound (design
spec section 4.3), samples the raw ohDPI Purkinje signal over that same
window via `core.Segment`'s own session-time alignment, and runs the result
through `wl_xsavefile.eye.calibration.resolve_calibration`. `EyeQuality.make()`
reads tracking loss and blink rate straight off the raw file, by
`ohdpi.TrackerLoss`'s rule (design spec `2026-10-11-eye-loss-design.md`).

**Each reads the session's own eye tracker** (design spec
`2026-12-19-xeyes-reader-design.md` sections 5 and 8): `eye_system` says which,
by which eye folder holds data, and `eye.piece.eye_piece` opens each of its
`core.Segment` pieces, OpenIris's or wl-xeyes', as one `EyePiece`.
"""

from __future__ import annotations

import collections
import dataclasses
import datetime
from dataclasses import dataclass
from pathlib import Path

import datajoint as dj
import numpy as np

from wl_xsavefile.contracts.events import (
    Escape,
    PayloadEvent,
    SimpleEvent,
    TargetRole,
    TaskEvent,
    decode_dva,
)
from wl_xsavefile.eye.calibration import (
    Calibration,
    CalibrationMap,
    CalibrationModel,
    CalibrationSource,
    _conditioning,
    apply_map,
    borrow,
    fit_own,
    n_terms,
    read_online_map,
    resolve_calibration,
    validate_map,
)
from wl_xsavefile.eye.gaze import Signal, hold_inputs, hold_point
from wl_xsavefile.eye.piece import EyePiece, eye_piece
from wl_xsavefile.eye.span import Span, clip_to_span, eye_span, inside_span, rows_inside
from wl_xsavefile.eye.stretches import Stretch, TrialAt, find_stretches, stretch_of
from wl_xsavefile.contracts.paths import (
    EYE_SYSTEMS,
    OPENIRIS_SYSTEM,
    XCON_DIRNAME,
    XCON_MAP_FILENAME,
    XEYES_SYSTEM,
)
from wl_xsavefile.schema import DEFAULT_PREFIX, core, pipeline, with_comment

schema = dj.Schema()

# Blinks less than this apart are one: a lid that reopens for less has not
# finished blinking (design spec `2026-10-11-eye-loss-design.md` section 4).
# On the reference recording 8 of the 262 gaps between the left eye's
# lost-pupil runs are shorter, and none of the rest is under 150 ms.
BLINK_MERGE_S = 0.1

# `EyeCalibration.reason` is `varchar(255)` (that class's own `definition`,
# below). Named against the column's own declared width, the same pattern
# `ingest/landing.py`'s `INGESTION_SESSION_DIR_MAX_LEN`/
# `QUARANTINE_SESSION_DIR_MAX_LEN` use for `Ingestion`/`Quarantine.
# session_dir` -- a magic `255` repeated at every call site is exactly the
# kind of number free to drift from the column it is supposed to describe.
#
# This is not a defensive margin against a hypothetical: a combined reason
# CAN exceed it for real. `calibration.py::fit_map`'s own
# collinear/coincident-target message is 221 characters on its own;
# `resolve_calibration`'s "; no fallback map validated" suffix makes 248;
# and `EyeCalibration.make()`'s own coverage-drop note (below) adds another
# ~45-50 -- 295+ characters against this 255-character column, for an
# entirely ordinary combination (a low-variety fixation task plus a
# recording coverage gap), not a contrived edge case. This project's own
# MySQL 8 test container runs in strict mode (`tests/schema/test_core.py::
# test_only_known_systems_are_accepted` already pins this for an
# out-of-range enum; the identical strictness applies to an over-length
# varchar), so an unbounded write here does not silently truncate --
# it raises `pymysql.err.DataError`, which `daemon.run_once()`'s
# `suppress_errors=True` turns into a daemon error instead of the graceful
# `refused`-with-a-reason row this module's own docstring calls a
# first-class outcome.
_REASON_MAX_LEN = 255

# Appended to a `reason` that had to be cut, so a reader can tell a
# truncated reason from a complete one rather than silently receiving a
# shorter string indistinguishable from the truth.
_REASON_TRUNCATED_SUFFIX = " [reason truncated]"


def _bounded_reason(text: str, max_len: int = _REASON_MAX_LEN) -> str:
    """`text`, shortened to fit `max_len` if it does not already, cutting
    from the END and marking the cut with `_REASON_TRUNCATED_SUFFIX`.

    Deliberately NOT `landing._clamp_key`'s digest-suffix scheme: that
    function's content digest exists so two DIFFERENT overlong values
    cannot truncate to the IDENTICAL string when the result is also a
    PRIMARY KEY written with `replace=True` -- there, a collision silently
    OVERWRITES and loses an entire row. `reason` is an ordinary column
    here, never a key, never looked up by value, and never written with
    `replace=True`; two rows sharing an identical truncated `reason` loses
    nothing a database operation could silently destroy. Only a marker
    that the stored text is incomplete is needed, and this is that marker.
    """
    if len(text) <= max_len:
        return text
    keep = max(max_len - len(_REASON_TRUNCATED_SUFFIX), 0)
    return text[:keep] + _REASON_TRUNCATED_SUFFIX


def _blink_pad_rows(segment: dict) -> tuple[int, int]:
    """The validity mask's blink pads (`DEFAULT_VALIDITY_PARAMS`), in rows
    at `segment`'s own rate, rounded as `validity.py` rounds them."""
    from wl_xsavefile.eye.detect.validity import DEFAULT_VALIDITY_PARAMS

    fs_hz = segment["n_samples"] / (segment["end_s"] - segment["start_s"])
    return (round(DEFAULT_VALIDITY_PARAMS.blink_pad_before_ms * fs_hz / 1000.0),
            round(DEFAULT_VALIDITY_PARAMS.blink_pad_after_ms * fs_hz / 1000.0))


# How a stored reason names each eye tracker. OpenIris's is the word every
# reason has always used.
_TRACKER_WORDS = {OPENIRIS_SYSTEM: "ohDPI", XEYES_SYSTEM: "wl-xeyes"}


def _dropped_note(
    n_uncovered: int, n_found: int, n_lost: int, n_sampled: int, system: str = OPENIRIS_SYSTEM
) -> str:
    """What `EyeCalibration.make()` dropped before fitting: windows no
    segment of the session's tracker (`system`) covered, then holds that lost
    more than half their frames (design spec
    `2026-12-08-calibration-valid-frames-design.md` section 3), each named
    only when it happened."""
    parts = []
    if n_uncovered:
        parts.append(f"{n_uncovered} of {n_found} fixation windows had no {_TRACKER_WORDS[system]} coverage")
    if n_lost:
        parts.append(f"{n_lost} of {n_sampled} fixation windows lost more than half their frames "
                     "to tracking loss or blinks")
    return "; ".join(parts)


def _every_hold_lost_reason(
    n_lost: int, n_uncovered: int, n_found: int, system: str = OPENIRIS_SYSTEM
) -> str:
    """Why an eye whose every sampled hold lost more than half its frames is
    refused, with the coverage drop beside it, if any."""
    held = (f"{n_lost} fixation window named a target, but it" if n_lost == 1
            else f"{n_lost} fixation windows named a target, but each")
    return _combine_reason(f"{held} lost more than half its frames to tracking loss or blinks",
                           _dropped_note(n_uncovered, n_found, 0, 0, system))


def _combine_reason(primary: str, note: str) -> str:
    """Combine `resolve_calibration`'s own `primary` reason (or `""`) with
    this method's own drop `note` (`_dropped_note`, or `""`) into one string
    guaranteed to fit `_REASON_MAX_LEN`.

    **`primary` is truncated FIRST, from its own end -- not the already-
    joined string, from ITS end.** `note` is short: at most its two parts,
    the coverage drop and the loss drop, about 150 characters with both
    (`test_the_loss_note_joins_the_coverage_note_within_the_column`), so
    reserving its own room and truncating `primary` to
    whatever remains is what keeps BOTH causes visible in the stored text:
    `primary`'s own beginning -- its most load-bearing text -- survives,
    and `note` is never silently dropped entirely the way slicing the
    combined string from the end would drop it (`note` is always the LAST
    thing appended, and `primary` alone already reaches 248 characters in
    a real refusal -- see `_REASON_MAX_LEN`'s own comment -- so a plain
    `combined[:255]` would cut `note` in full, every time, precisely when
    there are two distinct causes worth a reader seeing both of).
    """
    if not primary:
        return note
    if not note:
        return _bounded_reason(primary)
    joiner = "; "
    budget = max(_REASON_MAX_LEN - len(joiner) - len(note), 0)
    return f"{_bounded_reason(primary, budget)}{joiner}{note}"


# `basis(_, SECOND_ORDER)`'s own column order, which the affine basis is the
# first three of. One tuple, used to build BOTH the column names and the
# read-back, so a column can never be named for one basis term and filled from
# another.
_COEFF_SUFFIXES = ("const", "dx", "dy", "dx2", "dy2", "dxdy")


def _coefficient_columns(map_: CalibrationMap | None) -> dict[str, float | None]:
    """The twelve `gx_`/`gy_` columns for `map_`, or all NULL for no map.

    `n_terms(map_.model)` decides how many are filled; the rest stay NULL.
    Nothing here counts, slices or reshapes by a literal -- an affine map
    simply has three coefficients per axis and runs out, which is the same
    fact `CalibrationMap.__post_init__` already enforces.
    """
    columns: dict[str, float | None] = {
        f"g{axis}_{suffix}": None for axis in ("x", "y") for suffix in _COEFF_SUFFIXES
    }
    if map_ is None:
        return columns
    suffixes = _COEFF_SUFFIXES[: n_terms(map_.model)]
    for axis, coefficients in (("x", map_.x), ("y", map_.y)):
        # `strict=True` against the model's OWN term count, not against the
        # full six: it checks the map, and a map whose tuples disagree with
        # its model raises here rather than writing a short row.
        for suffix, value in zip(suffixes, coefficients, strict=True):
            columns[f"g{axis}_{suffix}"] = float(value)
    return columns


def _map_from_row(row: dict) -> CalibrationMap | None:
    """A stored row back into a `CalibrationMap`, branching on
    `calibration_model` and never on which columns happen to be NULL.

    A refused row has no model and no map. Anything else reads exactly
    `n_terms(model)` coefficients per axis, in `_COEFF_SUFFIXES` order.
    """
    if row["calibration_model"] is None:
        return None
    model = CalibrationModel(row["calibration_model"])
    suffixes = _COEFF_SUFFIXES[: n_terms(model)]
    return CalibrationMap(
        model=model,
        x=tuple(row[f"gx_{suffix}"] for suffix in suffixes),
        y=tuple(row[f"gy_{suffix}"] for suffix in suffixes),
        n_points=row["n_points"],
        conditioning=row["conditioning"] if row["conditioning"] is not None else float("nan"),
    )


def eye_system(session_key: dict) -> str | None:
    """The session's eye tracker: `XEYES_SYSTEM` if its wl-xeyes folder holds
    data, else `OPENIRIS_SYSTEM` if its OpenIris folder does, else `None`
    (design spec `2026-12-19-xeyes-reader-design.md` section 5).

    **Decided by the files, never by `core.AcquisitionSystem`**, with
    landing's own rule, `ingest/xeyes.py::has_eye_data`: an `xeyes/` folder
    holding only `recordings.json` beside OpenIris's data gets an
    `AcquisitionSystem` row at landing, and the session is OpenIris's.

    **A system the session was landed without is no data** (`ingest.
    LandedWithout`), as landing does not judge it either
    (`ingest/watcher.py`): its files are the partial ones a transfer that
    never finished left behind. **So is a wl-xeyes folder a person waived**
    because it cannot be read (`eye/waiver.py::folder_refusal`).

    **Both, after landing, is a fault, raised and never chosen between.**
    Landing refuses a session with data from both (`two_eye_trackers`), so a
    landed one that answers both here has changed on disk, or the disk could
    not say (`has_eye_data` answers True for a fault it cannot see past).
    Every row written from the answer is kept for good, so a guess would be
    too. A raise from `make()` is recorded once by the daemon, which parks
    the job in the jobs table until a person clears it: it is not retried on
    the next pass, and nothing is written meanwhile.

    `None` for a session that never landed (no `ingest.Ingestion` row)."""
    from wl_xsavefile.eye.waiver import folder_refusal
    from wl_xsavefile.ingest.xeyes import has_eye_data
    from wl_xsavefile.schema import ingest

    key = {k: session_key[k] for k in pipeline.Session.primary_key}
    landed = (ingest.Ingestion & key).to_arrays("session_dir")
    if not len(landed):
        return None
    session_dir = Path(landed[0])
    waived = set((ingest.LandedWithout & key).to_arrays("system").tolist())
    if folder_refusal(key, session_dir) is not None:
        waived.add(XEYES_SYSTEM)
    found = [system for system in (XEYES_SYSTEM, OPENIRIS_SYSTEM)
             if system not in waived and has_eye_data(session_dir, system)]
    if len(found) > 1:
        raise ValueError(
            f"{session_dir}: both eye trackers' folders hold data, which landing refuses: "
            "changed on disk since, or the disk could not say"
        )
    return found[0] if found else None


@dataclass(frozen=True)
class PlacedPiece:
    """One eye piece of a session: its `core.Segment` row, the piece
    `eye_piece` opens from it, and `rows`, its rows within the session's
    concatenation, the pieces' rows end to end in `start_s` order (design spec
    `2026-12-19-xeyes-reader-design.md` section 9). Every row number the eye
    tables after calibration store indexes that concatenation."""

    segment: dict
    piece: EyePiece
    rows: slice


class PiecesRefused(ValueError):
    """A session whose eye pieces cannot be read as one: every stage from
    calibration on refuses it in these words, and the file does too."""


class PiecesAtDifferentRates(PiecesRefused):
    """A session whose eye pieces were taken at different rates: every stage
    after calibration counts its durations at one rate, so each refuses it in
    these words, which name each piece's rate."""


class PiecesOverlap(PiecesRefused):
    """A session one of whose eye pieces starts before the one before it has
    ended: its rows are concatenated in `start_s` order, and one sample would
    then stand at two session times. Refused in these words, which name both
    pieces and the times."""


#: How far a piece's rate may lie from its session's first piece's and still be
#: read at that one: the rig clock's own limit, 1000 ppm (`events/rigtiming.py`),
#: as U'n'Eye reads a stated rate (`eye/detect/uneye.py`). An OpenIris file's
#: rate is measured off its own `Seconds` column, so two files of one tracker
#: setting differ in their last digits.
PIECE_RATE_TOLERANCE = 1e-3


def session_pieces(session_key: dict, session_dir: Path) -> list[PlacedPiece]:
    """The session's eye pieces in `start_s` order, of the tracker
    `eye_system` names, each with its rows in their concatenation. Empty
    where `core.Segment` has no piece of any eye tracker, read before the
    disk is.

    - **Raises `PiecesOverlap`** where a piece starts more than half a sample
      of the piece before it before that piece ends (`core.Segment.end_s`,
      one sample past its last), read from the database before the disk.
    - **Raises `PiecesAtDifferentRates`** where a piece's rate lies further
      than `PIECE_RATE_TOLERANCE` from the first's. Within it, every stage
      reads the first piece's rate as every piece's.
    - Both are `PiecesRefused`, in words each stage stores as its refusal.
    - **Raises `ValueError`** where no folder holds data, or another tracker's
      folder does, though `core.Segment` has pieces, or a piece it names
      cannot be opened: the folder has changed since they were made (an
      unmounted share, a moved scratch root), as `EyeCalibration.make()`
      rules. Nothing is written from it, and nothing is refused for good."""
    eye_segments = core.Segment & session_key & [{"system": system} for system in EYE_SYSTEMS]
    if not eye_segments:
        return []
    system = eye_system(session_key)
    if system is None:
        raise ValueError(f"{session_dir}: no eye tracker's folder holds data, though core.Segment has its pieces")
    segments = (eye_segments & {"system": system}).to_dicts(order_by=("start_s", "segment_id"))
    if not segments:
        raise ValueError(f"{session_dir}: core.Segment's eye pieces are not of {system}, the tracker whose folder "
                         "holds data")
    for before, after in zip(segments, segments[1:]):
        half_sample = 0.5 * (before["end_s"] - before["start_s"]) / max(before["n_samples"], 1)
        if after["start_s"] < before["end_s"] - half_sample:
            raise PiecesOverlap(f"eye pieces overlap: {after['segment_id']} starts at {after['start_s']:.6f} s, "
                                f"before {before['segment_id']} ends at {before['end_s']:.6f} s")
    placed, start = [], 0
    for segment in segments:
        piece = eye_piece(session_dir, system, segment["segment_id"])
        placed.append(PlacedPiece(segment, piece, slice(start, start + piece.n_rows)))
        start += piece.n_rows
    first = placed[0].piece.fs_hz
    if any(abs(one.piece.fs_hz - first) > PIECE_RATE_TOLERANCE * first for one in placed):
        raise PiecesAtDifferentRates("eye pieces at different rates: " + ", ".join(
            f"{one.piece.segment_id} at {one.piece.fs_hz:g} Hz" for one in placed))
    return placed


def session_row_times(pieces: list[PlacedPiece]) -> np.ndarray:
    """Every row's session time, the pieces' end to end (`row_session_times`
    of each, so a piece's times are its own `core.Segment`'s, never shifted
    by the rows before it). One piece's are returned as they are."""
    times = [row_session_times(one.segment, one.piece.offsets()) for one in pieces]
    return times[0] if len(times) == 1 else np.concatenate(times)


# What `EyeCalibration.make()` says where its tracker has no `core.Segment`.
# OpenIris's words are those it always wrote.
_NO_SEGMENT_REASONS = {
    OPENIRIS_SYSTEM: (
        "no ohDPI recording could be aligned to session time "
        "(AcquisitionSystem recorded this system as present, but no "
        "file under it survived Segment's own alignment scan)"
    ),
    XEYES_SYSTEM: (
        "no wl-xeyes recording could be aligned to session time "
        "(AcquisitionSystem recorded this system as present, but no "
        "piece of it survived Segment's own alignment scan)"
    ),
}


def is_calibration_block(task_code: int | None) -> bool:
    """Whether a block whose `BLOCK_START` carries `task_code` is a whole
    calibration block: only by the gaze-calibration task's code, read at call
    time (codes 1-7, 7 having been `CALIBRATION`, were retired 2026-12-03)."""
    from wl_xsavefile.contracts import events

    code = events.GAZE_CALIBRATION_TASK_CODE
    return code is not None and task_code is not None and int(task_code) == code


@schema
class EyeCalibration(dj.Computed):
    definition = """
    # Raw Purkinje geometry to degrees, per eye. Design spec section 6.
    # The session's FIRST map. One calibrated again partway has its later maps
    # in LaterMap: read both through `session_maps`, never this row alone.
    # Key: (subject, session_datetime, eye).
    -> pipeline.Session
    eye : enum('left','right')
    ---
    # Which step of section 3.5's chain produced this map. A borrowed map must
    # never be mistaken for a fitted one.
    calibration_source : enum('fitted','online','carried_forward','refused')
    # WHAT SHAPE the map is, a different question from whose it is. NULL only
    # when refused. **Read this before any coefficient column below** --
    # `SystemTimebase.fit_status`'s own phrasing, and the same relationship:
    # the coefficients are this column's payload.
    #
    # This column is the AUTHORITY, never a derivation. Null quadratic columns
    # would IMPLY affine, but deriving the model from the nulls would put one
    # fact in two places -- the defect this repository names most often -- and
    # would silently misread a second-order fit whose `gx_dx2` happened to
    # come back exactly zero.
    calibration_model=null : enum('affine','second_order')
    # The coefficients, one column per basis term it multiplies, NULL when
    # refused. `gx_` is the gaze-x axis, `gy_` the gaze-y; the suffixes are
    # `basis(_, SECOND_ORDER)`'s own column order, and the affine basis is
    # that basis's first three columns -- so on an affine-tier fit the six
    # quadratic columns are NULL and the first three carry the whole map.
    #
    # Named columns rather than a blob because this is what makes the
    # nonlinearity queryable: "which sessions have a large dx^2 term" is the
    # question to ask when deciding whether it is real on this lab's own rig,
    # and it is a WHERE clause here and a full-table scan plus a decode
    # otherwise.
    #
    # A refused calibration is a first-class outcome with a stated reason --
    # not an error, and never a fabricated map.
    gx_const=null : double
    gx_dx=null    : double
    gx_dy=null    : double
    gx_dx2=null   : double
    gx_dy2=null   : double
    gx_dxdy=null  : double
    gy_const=null : double
    gy_dx=null    : double
    gy_dy=null    : double
    gy_dx2=null   : double
    gy_dy2=null   : double
    gy_dxdy=null  : double
    # Where this session's own fixation lands under the accepted map. Populated
    # for EVERY source including 'fitted', because it is the one number
    # comparable across all four.
    validation_error_deg=null : double
    n_points                    : int unsigned
    # A block is a calibration block by the gaze-calibration task's code
    # (`is_calibration_block`).
    n_from_calibration_block    : int unsigned
    n_from_task_fixation        : int unsigned
    # `wl_xsavefile.eye.calibration._conditioning` of this session's own target
    # constellation, on the AFFINE basis -- how well the geometry constrains a
    # calibration at all, which is the question a refused or borrowed row
    # raises. One definition, every row, never branching on source or model.
    conditioning=null           : double
    # The SAME measure at the quadratic basis: what the second-order rung was
    # judged on. `calibration_model` records the verdict; this records the
    # margin, which is the difference between "nudge the target grid" and
    # "redesign the task" when a run of sessions lands on affine.
    #
    # NULL below `n_terms(SECOND_ORDER)` points, deliberately, and not because
    # it cannot be computed there -- it can, and the number is a trap. A 4x6
    # design yields only four singular values and their ratio is structurally
    # blind to the two missing dimensions: four spread targets read a healthy
    # 0.2787 while being underdetermined outright (second-order design spec
    # section 2.3). Storing that would invite reading a point-count failure as
    # a geometry success. `n_points` is what says which one happened.
    conditioning_second_order=null : double
    # A fitted map only: how well it explains the points it was fitted from.
    residual_deg_rms=null       : double
    residual_deg_max=null       : double
    carried_from_session_datetime=null : datetime
    reason=''                   : varchar(255)
    """

    class BlockResidual(dj.Part):
        definition = """
        # Per-block residual. Section 3.6 measures drift here rather than
        # correcting it: over a ~40 minute session, drift appears as a residual
        # that grows, at no additional cost and without pre-empting the
        # decision to correct it.
        #
        # MUST be measured on the RAW channel, never a corrected one --
        # load-bearing now that wl-xcon corrects drift ONLINE, during
        # the session (design spec section 3.6's 2026-08-31 addition,
        # HANDOVER-wl-expcontroller.md): a residual computed on their
        # corrected trace would measure the correction rather than the
        # animal's own drift, understating it down to zero -- "would look
        # like unusually good tracking" in their own words. True here only
        # because `eye.gaze.purkinje_vector` reads CR1/CR4 straight off the
        # ohDPI recording, columns wl-xcon's own controller does not
        # write -- not because this table checks for a corrected trace and
        # refuses it.
        # Key: (subject, session_datetime, eye, block_id).
        -> master
        -> pipeline.trial.Block
        ---
        n_points         : int unsigned
        residual_deg_rms : double
        """

    class LaterMap(dj.Part):
        definition = """
        # Each map after the first: a person ran the eye-calibration dots
        # again and put the new map in use (design spec
        # 2026-12-13-eye-maps-per-rerun-design.md). map_number counts from 2.
        # The map holds from start_s, the start of first_trial_id, the first
        # task trial the rig ran on it (the rig's map version rig_version), to
        # the next map's. Every column from calibration_source on is the
        # master's, of this map.
        # Key: (subject, session_datetime, eye, map_number).
        -> master
        map_number : tinyint unsigned
        ---
        start_s        : double
        first_trial_id : int unsigned
        rig_version    : int unsigned
        calibration_source : enum('fitted','online','carried_forward','refused')
        calibration_model=null : enum('affine','second_order')
        gx_const=null : double
        gx_dx=null    : double
        gx_dy=null    : double
        gx_dx2=null   : double
        gx_dy2=null   : double
        gx_dxdy=null  : double
        gy_const=null : double
        gy_dx=null    : double
        gy_dy=null    : double
        gy_dx2=null   : double
        gy_dy2=null   : double
        gy_dxdy=null  : double
        validation_error_deg=null : double
        n_points                    : int unsigned
        n_from_calibration_block    : int unsigned
        n_from_task_fixation        : int unsigned
        conditioning=null           : double
        conditioning_second_order=null : double
        residual_deg_rms=null       : double
        residual_deg_max=null       : double
        carried_from_session_datetime=null : datetime
        reason=''                   : varchar(255)
        """

    @property
    def key_source(self):
        """Landed sessions with some ohDPI recording on record, and a
        completed event decode. Design spec section 6: "the session
        restricted to those with an ohDPI recording and assembled events,
        since calibration needs target positions from the decoded code
        stream."

        **"An ohDPI recording" is deliberately the COARSE, table-level
        signal -- `core.AcquisitionSystem`, exactly what `SystemTimebase.
        key_source` (this repo's own house style for this decision) joins
        against -- not a finer filesystem check.** A session can clear this
        and still have nothing `make()` can use: `AcquisitionSystem` records
        ANY non-marker file under `ohdpi/` (`ingest/discover.py`'s
        `_has_content`), satisfied by a stray `<session>-events.txt` alone
        even when the genuine per-frame recording `wl_xsavefile.timebase.
        extract.find_recordings` would need is entirely absent. `make()`
        below is what turns that gap into an explicit `refused` row with its
        own reason, via `core.Segment` -- which already resolves the
        fine-grained question of whether a usable, aligned recording exists
        -- rather than `key_source` silently absorbing it and leaving the
        session with no row and no explanation at all (Controller ruling D:
        "no ohDPI file" needs a reason distinguishable from a degenerate fit,
        and that is only possible if such a session still reaches `make()`).

        **"Assembled events" is `pipeline.event.BehaviorRecording`** -- the
        exact done-marker `daemon._event_stage_keys()` already uses for the
        identical fact, written only once `events.populate_session` commits
        its whole transaction (`schema/events.py`'s own "one per session
        (its primary key IS the session's)"). A session whose events failed
        to assemble has no such row, so it stays outside this key_source
        until a later pass fixes the underlying fault -- and that failure is
        already reported, through `_populate_event_stage`'s own error list,
        not fabricated here as a row for a session this table cannot yet
        read at all. Design spec section 6's "must report that reason rather
        than appearing uncalibrated for an unrelated one" is satisfied
        THERE.

        `ingest` is reached without a module-level import for the reason
        `SystemTimebase.key_source` gives: peer schema modules must not
        acquire an import-time ordering. `core` is imported at module level
        instead, matching `timebase.py`/`coverage.py`'s own precedent -- it
        sits structurally below every other schema module here, so no such
        hazard exists for it.

        **Cost, named rather than left implicit (fix round, reviewer
        finding 3): this coarse gate forfeits `core.Segment`'s own
        self-healing property.** That table's own `key_source` docstring
        states it as deliberate: a session whose files are ALL rejected
        stays outstanding on purpose, "what lets a corrected or
        re-transferred file be picked up with no manual step". Because
        `core.Segment` and this table populate inside the SAME
        `run_once()` pass, and this `key_source` needs only the coarse
        `AcquisitionSystem` signal, a session whose ohDPI file is rejected
        on pass 1 (`too_short`, `no_barcode`) gets `make()`'s own "no
        segments" refusal that SAME pass -- and once written, that row is
        PERMANENT: DataJoint never recomputes an already-populated key. If
        the file is later corrected or re-transferred, `core.Segment`
        would pick it up on a later pass (it keeps retrying until
        something is accepted); this table never will, short of someone
        deleting the row by hand. `EyeQuality`, keyed on `core.Segment`
        directly (see its own `key_source`), does not have this problem --
        it simply stays outstanding for as long as `core.Segment` does.

        Kept anyway, deliberately: gating THIS table on `core.Segment` too
        would swap this cost for the opposite one -- a session with a
        GENUINELY missing or permanently unusable ohDPI file would get no
        row here at all, ever, which is precisely the outcome this task's
        own brief and design spec section 6 refuse ("a session with no
        ohDPI file gets refused with that specific reason" is only
        reachable if the file's ABSENCE itself still produces a row). Both
        costs are real; this file accepts the one the brief states
        explicitly over the one it does not.
        """
        from wl_xsavefile.schema import ingest

        # Either eye tracker's row admits the session; which one it HAS is
        # `make()`'s question, answered by `eye_system` from the files (design
        # spec `2026-12-19-xeyes-reader-design.md` section 5). Restricted by a
        # list of dicts, which DataJoint quotes itself: `system` is a reserved
        # word in MySQL 8, so a hand-written condition on it needs backticks.
        return (
            pipeline.Session
            & ingest.Ingestion
            & (core.AcquisitionSystem & [{"system": system} for system in EYE_SYSTEMS])
            & pipeline.event.BehaviorRecording
        )

    def make(self, key: dict) -> None:
        """Both eyes' calibration for one session, through design spec
        section 3.5's fallback chain in full: fit our own, try the online
        candidate (MonkeyLogic's `.bhv2` or wl-xcon's own format,
        `eye/calibration.py::read_online_map`'s own two branches), try the
        best same-day carried-forward map, or refuse and say why.

        **Ruling A: `eye` is native to this table's own primary key, not
        inherited through a foreign key.** `key_source` yields one key per
        SESSION; this single `make()` call computes and inserts BOTH eyes'
        rows for it, each key extended with `eye="left"`/`eye="right"` --
        the standard DataJoint shape for a native (non-inherited) primary
        key attribute.

        **Target positions are read from the DECODED CODE STREAM, re-derived
        here rather than from `pipeline.event.Event`.** `schema/events.py::
        populate_session` stores no attribute row for a `TARGET_POSITION`
        payload's own words -- only `TRIAL_NUMBER`, `BLOCK_START` and
        `CONDITION` get one (see that function's own body) -- so the
        `(role, x, y)` triple this table needs survives only in the raw
        stream. `schema/events.py::populate_session` reads the same decode
        for the trials, and `TimingProvenance.make()` for its decode errors;
        each reads it through the session's clock
        (`timebase/clock.py::Clock.decoded`), which is what makes this a second
        CALLER of one decode rather than a second, independently drifting
        implementation of it.
        """
        rows, later_rows, block_rows = _calibrate(key, "fine")
        self.insert(rows)
        if later_rows:
            self.LaterMap.insert(later_rows)
        if block_rows:
            self.BlockResidual.insert(block_rows)


@schema
class CoarseCalibration(dj.Computed):
    # wl-xeyes' `coarse` (pupil - P1) to degrees, per eye, beside `fine`'s map
    # in `EyeCalibration` (design spec `2026-12-19-xeyes-reader-design.md`
    # section 8, the requester's decision of 2026-12-19). The same columns,
    # declared by the same text, so the two maps are read by one reader
    # (`_map_from_row`) and compared column for column, but for its first
    # line: that is the MySQL table comment, fixed when the table is first
    # declared, and fine's says Purkinje geometry, which pupil - P1 is not.
    definition = with_comment(
        EyeCalibration.definition,
        "# Raw Purkinje geometry to degrees, per eye. Design spec section 6.",
        "# wl-xeyes' coarse (pupil - P1) to degrees, per eye. xeyes reader spec section 8.",
    )

    class BlockResidual(dj.Part):
        definition = EyeCalibration.BlockResidual.definition

    class LaterMap(dj.Part):
        definition = EyeCalibration.LaterMap.definition

    @property
    def key_source(self):
        """Landed wl-xeyes sessions with a completed event decode: those whose
        `core.Segment` has a wl-xeyes piece. Coarse is wl-xeyes' alone, so an
        OpenIris session has no row here, refused or otherwise.

        **Gated on `core.Segment`, not `core.AcquisitionSystem`** as
        `EyeCalibration` is. Landing records an `xeyes/` folder holding only
        `recordings.json` beside OpenIris's data (`eye_system`), and that
        session is OpenIris's: under the coarse gate it would reach `make()`
        with no coarse to calibrate and no honest row to write. A wl-xeyes
        session whose pieces all failed alignment has `EyeCalibration`'s
        refusal, with its reason, and no row here: there is no coarse signal
        placed in session time to refuse a map of."""
        from wl_xsavefile.schema import ingest

        return (
            pipeline.Session
            & ingest.Ingestion
            & (core.Segment & {"system": XEYES_SYSTEM})
            & pipeline.event.BehaviorRecording
        )

    def make(self, key: dict) -> None:
        """Both eyes' coarse map for one session, by `EyeCalibration.make()`'s
        chain from the same dots, less the online map, carrying forward only
        a coarse map (`_calibrate`)."""
        rows, later_rows, block_rows = _calibrate(key, "coarse")
        self.insert(rows)
        if later_rows:
            self.LaterMap.insert(later_rows)
        if block_rows:
            self.BlockResidual.insert(block_rows)


def _refused_rows(session_key: dict, reason: str) -> list[dict]:
    """Both eyes' refused calibration rows, with `reason`: no map, no
    points."""
    return [
        {
            **session_key,
            "eye": eye_value,
            "calibration_source": "refused",
            "calibration_model": None,
            **_coefficient_columns(None),
            "validation_error_deg": None,
            "n_points": 0,
            "n_from_calibration_block": 0,
            "n_from_task_fixation": 0,
            "conditioning": None,
            "conditioning_second_order": None,
            "residual_deg_rms": None,
            "residual_deg_max": None,
            "carried_from_session_datetime": None,
            "reason": _bounded_reason(reason),
        }
        for eye_value in ("left", "right")
    ]


def _calibrate(key: dict, signal: Signal) -> tuple[list[dict], list[dict], list[dict]]:
    """One session's calibration of `signal`, both eyes: its rows, its
    `LaterMap` rows, and its `BlockResidual` rows. The body of
    `EyeCalibration.make()` (`fine`) and
    `CoarseCalibration.make()` (`coarse`), whose docstrings say what it does
    and why; each inserts what this returns.

    `coarse` (design spec `2026-12-19-xeyes-reader-design.md` section 8) is
    `fine`'s chain, model and dots' windows, with three differences: a dot
    takes only rows where both coarse marks are 0 (`gaze.hold_inputs`), no
    online map is tried, and the carry-forward takes only a `CoarseCalibration`
    map. It raises where the folder holding data is not wl-xeyes'.

    Raises, and so writes nothing, where no eye tracker's folder holds data
    while `core.Segment` has its pieces: a gone folder is never refused.
    """
    from wl_xsavefile.schema import ingest
    from wl_xsavefile.timebase.clock import clock_for

    session_key = {k: key[k] for k in pipeline.Session.primary_key}
    session_dir = Path((ingest.Ingestion & session_key).fetch1("session_dir"))

    # The session's own tracker, from its files (`eye_system`).
    system = eye_system(session_key)
    if signal == "coarse" and system is not None and system != XEYES_SYSTEM:
        # `CoarseCalibration.key_source` found wl-xeyes pieces in `core.Segment`,
        # and another tracker's folder holds data: the folder has changed since
        # they were made. Raised, as `session_pieces` rules, so nothing is written.
        raise ValueError(f"{session_dir}: core.Segment's eye pieces are not of {system}, the tracker whose folder "
                         "holds data")
    # The dots' holds are read from the pieces the later stages read
    # (`session_pieces`, design spec `2026-12-19-xeyes-reader-design.md`
    # section 9). Pieces it refuses (two rates, an overlap) are refused in its
    # words, as every stage after this refuses them; a folder changed since `core.Segment`
    # was made is raised there, so nothing is written.
    try:
        placed = session_pieces(session_key, session_dir)
    except PiecesRefused as refused:
        return _refused_rows(session_key, str(refused)), [], []
    segments = [one.segment for one in placed]

    if not segments:
        # `key_source` only proves `core.AcquisitionSystem` saw SOME file
        # under an eye tracker's folder -- see that property's own
        # docstring. `core.Segment` is the fine-grained answer: no row
        # here means nothing under that directory survived alignment,
        # whether because the genuine recording was never written at all
        # or because every file that was there got rejected. Both
        # collapse to the same outcome for calibration's purposes --
        # there is no session-time-mapped raw signal to sample -- so
        # both get the SAME reason, distinct from every reason
        # `resolve_calibration` itself can produce (Controller ruling D).
        #
        # With no folder holding data (`system` None), the words are
        # those of the tracker `AcquisitionSystem` recorded, OpenIris's
        # first: they choose the words alone, never the tracker, and an
        # OpenIris session keeps the reason it always got.
        if system is None:
            # No folder holds data, and `core.Segment` has no eye piece:
            # a folder gone or moved since pieces were made (an unmounted
            # share, a moved scratch root) was raised by `session_pieces`
            # above, never refused here, since a refusal would say no
            # recording survived alignment, which is false, and would be
            # kept for good (`archive/scratch.py`: a folder missing without
            # a reclaim is treated as it always was).
            recorded = core.AcquisitionSystem & session_key & {"system": OPENIRIS_SYSTEM}
            system = OPENIRIS_SYSTEM if recorded else XEYES_SYSTEM
        reason = _NO_SEGMENT_REASONS[system]
        return _refused_rows(session_key, reason), [], []

    # -- Re-decode the sync box's own code stream (see `EyeCalibration.make()`'s
    # docstring for why this cannot instead read `pipeline.event.Event`).
    decoded = clock_for(session_key, session_dir).decoded()

    # -- One pass over the stream: track the most recently announced
    # target per role and the most recently opened block, and close a
    # usable window whenever a FIXATION_END arrives with a
    # FIXATION_POINT target on offer. Design spec section 4.3: "The
    # calibration window is [FIXATION_ACQUIRED, FIXATION_END], paired
    # with the most recent TARGET_POSITION of the relevant role" -- the
    # relevant role being FIXATION_POINT, since a fixation HOLD is, by
    # construction, held on the fixation point rather than on whatever
    # secondary/saccade target a task also has on screen at once.
    # A window carries `is_calibration` rather than its raw task type: the
    # ONLY thing the task type was ever read for downstream is that
    # distinction, and deciding it here is what lets both of the
    # protocol's two mechanisms feed one flag (below).
    windows: list[tuple[float, float, tuple[float, float], int | None, bool]] = []
    current_targets: dict[int, tuple[float, float]] = {}
    current_block_id: int | None = None
    current_task_type: int | None = None
    in_calibration_epoch = False
    open_start: float | None = None
    open_target: tuple[float, float] | None = None
    open_block_id: int | None = None
    open_is_calibration = False

    for event in decoded:
        if isinstance(event, PayloadEvent):
            if event.escape is Escape.TARGET_POSITION:
                role, x_word, y_word = event.words
                current_targets[role] = (decode_dva(x_word), decode_dva(y_word))
            elif event.escape is Escape.BLOCK_START:
                current_block_id, current_task_type = event.words
                # A new block ends any epoch left open by the last one: an
                # unclosed CALIBRATION_START must not silently reclassify
                # every fixation in every block that follows it.
                in_calibration_epoch = False
            continue
        if isinstance(event, SimpleEvent):
            if event.code == TaskEvent.CALIBRATION_START:
                in_calibration_epoch = True
            elif event.code == TaskEvent.CALIBRATION_END:
                in_calibration_epoch = False
            elif event.code == TaskEvent.FIXATION_ACQUIRED:
                open_start = event.time_s
                open_target = current_targets.get(TargetRole.FIXATION_POINT)
                open_block_id = current_block_id
                # **Either mechanism counts** (contracts/events.py, ruled
                # 2026-08-31): a whole block declaring itself by the
                # gaze-calibration task's code in its own `BLOCK_START`
                # (`is_calibration_block`; since the paradigms piece), or
                # a `CALIBRATION_START`/`END` epoch inside any other task.
                # The distinction this flag draws is "a point gathered
                # deliberately for calibration" against "an incidental
                # task fixation", and both mechanisms produce the former.
                #
                # This replaces a PROVISIONAL reading of
                # `MEMORY_GUIDED_SACCADE` as a calibration block -- a task
                # the design spec motivates the `role` word with and never
                # characterises as one. That placeholder, and the note
                # recording that it was a guess, are both gone.
                open_is_calibration = (
                    is_calibration_block(current_task_type)
                    or in_calibration_epoch
                )
            elif event.code == TaskEvent.FIXATION_END and open_start is not None:
                if open_target is not None:
                    windows.append(
                        (open_start, event.time_s, open_target, open_block_id,
                         open_is_calibration)
                    )
                open_start = open_target = None
                open_block_id = None
                open_is_calibration = False
            continue
        # DecodeError: a corrupt payload elsewhere in the stream must not
        # cost this session its calibration -- ignored here exactly as
        # `events/assemble.py::assemble` ignores one for trial assembly.

    # -- Only the windows inside the covered span (amendment 58). Under the
    # NI with a sync box that stopped partway, the eye tracker's samples
    # outside it are placed by extrapolating its barcode fit, which
    # nothing verified, so a window there is no calibration window: it is
    # not counted among those found, and no note says it lacked coverage.
    # `None` under the sync box, and for an eye file placed by its analog
    # copy (amendment 81), which places every frame: every window is kept.
    #
    # **Where windows existed and none is inside, the refusal says so**
    # (ruling R10, part 3b-3's fix round 1), as the coverage-gap refusal
    # below does and for its reason: `resolve_calibration`'s own "no
    # fixation epoch named a target position" would be FALSE, pointing a
    # reader at the task code for a fault that is the sync box's.
    span = eye_span(session_key, session_dir)
    n_named = len(windows)
    windows = [window for window in windows if inside_span(np.array(window[:2]), span).all()]
    if n_named and not windows:
        reason = (
            f"{n_named} fixation epoch(s) named a target, but the sync box's "
            "coverage ended before any calibration window: none lies inside "
            f"the covered span its barcodes place ({span[0]:.3f} to {span[1]:.3f} s)"
        )
        return _refused_rows(session_key, reason), [], []

    # -- Resolve each window to a row range of its piece, once: identical
    # for both eyes (same piece, same segment timing -- only the PURKINJE
    # VALUES sampled from it differ per eye, applied below).
    #
    # A window that named a real target but falls OUTSIDE every aligned
    # segment (ohDPI started late, a restart split the window, or
    # `core.Segment` simply never aligned that stretch) is dropped here
    # -- silently, at this point -- rather than guessed at. Fix round
    # (reviewer finding 2): dropping it with NO RECORD meant a session
    # where EVERY window dropped this way fell through to
    # `resolve_calibration`'s own "no fixation epoch named a target
    # position" -- which is FALSE. Epochs existed and named real
    # targets; the fault is recording coverage, not the task code, and
    # a `n_windows_found`/`len(row_ranges)` gap below is what makes that
    # distinction visible instead of silently absorbed.
    row_ranges: list[
        tuple[float, int, int, tuple[float, float], int | None, bool, dict]
    ] = []
    # One read of each piece's offsets, shared by every window that lands
    # in it and by BOTH eyes -- see `_piece_offsets`. It belongs here
    # rather than in the per-eye loop below for the same reason this
    # whole loop does: which rows a window resolves to is a property of
    # the piece and the segment's timing, and only the values sampled
    # from those rows differ per eye.
    pieces = {one.segment["segment_id"]: one.piece for one in placed}
    frame_offsets: dict[str, np.ndarray] = {}
    for t_start, t_end, target_xy, block_id, is_calibration in windows:
        segment = _containing_segment(segments, t_start, t_end)
        if segment is None:
            continue
        offsets = _piece_offsets(pieces[segment["segment_id"]], frame_offsets)
        row_start = _session_time_to_row(segment, t_start, offsets)
        row_end = _session_time_to_row(segment, t_end, offsets)
        if row_start is None or row_end is None:
            continue
        lo, hi = sorted((row_start, row_end))
        row_ranges.append((t_start, lo, hi, target_xy, block_id, is_calibration, segment))

    n_windows_found = len(windows)
    # Where the rig put a new map in use, each fixation is a point of the
    # map it was made on, or whose dots it was one of: the same stretches for
    # both eyes, every piece and both signals.
    stretches, stretches_note = _stretches_of(session_key, session_dir, decoded)
    found_in = collections.Counter(stretch_of(stretches, window[0], window[4]).number for window in windows)
    kept_in = collections.Counter(stretch_of(stretches, start, is_calibration).number
                                  for start, _lo, _hi, _target, _block, is_calibration, _segment in row_ranges)

    if windows and not row_ranges:
        # Every fixation epoch that named a target still had nowhere to
        # be sampled from. Bypassing `resolve_calibration` here matters:
        # its own "no fixation epoch named a target position" would be
        # ACTIVELY WRONG in this case and would point a design spec
        # section 8 report reader at the task code for a fault that is
        # actually the recording's own coverage.
        tracker = _TRACKER_WORDS[system]
        reason = (
            f"{n_windows_found} fixation epoch(s) named a target, but "
            f"none fell within an aligned {tracker} segment (recording "
            f"coverage gap: {tracker} starting late, a restart splitting the "
            "window, or a stretch core.Segment never aligned)"
        )
        return _refused_rows(session_key, reason), [], []

    # -- The online candidate. `.bhv2` genuinely has no per-eye split
    # (MonkeyLogic's own Origin & Gain calibration is one map, read_
    # online_map's own bhv2 branch wraps it into the same OnlineCalibration
    # for both eyes); wl-xcon's own format is genuinely per eye
    # (eye/xcon.py's own module docstring), so this ONE call
    # resolves the file once and `.for_eye(eye_value)` picks the right
    # side inside the loop below -- review round 1's correction to an
    # earlier version of this line, which passed one shared candidate to
    # `resolve_calibration` for both eyes regardless of which reader
    # produced it.
    #
    # **OpenIris sessions only** (design spec `2026-12-19-xeyes-reader-
    # design.md` section 8). wl-xcon's map is fitted to OpenIris's raw
    # signal; until wl-xcon states that its map is fitted to wl-xeyes'
    # `fine` in camera pixels, per eye, no map of its is applied to a
    # wl-xeyes session, whose chain goes from its own fit straight to the
    # carry-forward.
    # `coarse` never takes one: wl-xcon's map is of OpenIris's P1 - P4.
    online = (read_online_map(_find_xcon_log(session_dir))
              if _takes_rig_map(system, signal) else None)

    rows, later_rows, block_rows = [], [], []
    for eye_value in ("left", "right"):
        points = {stretch.number: _Points() for stretch in stretches}
        cache: dict[str, tuple[np.ndarray, np.ndarray]] = {}

        for start_s, lo, hi, target_xy, block_id, is_calibration, segment in row_ranges:
            segment_id = segment["segment_id"]
            if segment_id not in cache:
                cache[segment_id] = hold_inputs(
                    pieces[segment_id], eye_value, *_blink_pad_rows(segment), signal=signal
                )
            trace, measured = cache[segment_id]
            own = points[stretch_of(stretches, start_s, is_calibration).number]
            own.n_windows += 1
            # Design spec `2026-12-08-calibration-valid-frames-design.md`:
            # only the rows the tracker measured, and no point from a hold
            # that lost more than half of them.
            point = hold_point(trace, measured, lo, hi)
            if point is None:
                own.n_lost += 1
                continue
            own.raw.append(point)
            own.target.append(target_xy)
            own.block.append(block_id)
            own.calibration.append(is_calibration)

        online_for_eye = online.for_eye(eye_value) if online is not None else None
        # Only a map of this signal: `coarse` carries a coarse map, never fine's.
        candidate = _best_carry_forward_candidate(
            eye_value, session_key, system, CoarseCalibration if signal == "coarse" else EyeCalibration)
        results = _resolve_stretches(stretches, points, online_for_eye, candidate, eye_value, session_key,
                                     rig_maps=_takes_rig_map(system, signal))
        for stretch in stretches:
            own, (result, used) = points[stretch.number], results[stretch.number]
            dropped = found_in[stretch.number] - kept_in[stretch.number]
            # A PARTIAL drop -- some windows sampled fine, at least one did
            # not -- must still be visible even when calibration otherwise
            # SUCCEEDS from what remained: a coverage gap that happens not
            # to change the verdict this time is still worth knowing about
            # before it grows into one that does. Combined via
            # `_combine_reason` rather than a bare f-string concatenation,
            # deliberately: `result.reason` alone already reaches 248
            # characters for a real refusal (a collinear/coincident-target
            # message from `calibration.py::fit_map`, plus
            # `resolve_calibration`'s own "; no fallback map validated"),
            # and this column is `varchar(255)` -- a bare concatenation
            # would either overflow the column outright (raising inside
            # `make()`, surfacing as a daemon error rather than the
            # graceful refused-with-a-reason row this module calls a
            # first-class outcome) or, naively sliced from the end, would
            # silently drop this function's OWN coverage note in full every
            # time, the one case where a reader most needs to see both
            # causes at once. See `_combine_reason`'s own docstring.
            note = _dropped_note(dropped, found_in[stretch.number], own.n_lost, own.n_windows, system)
            if not own.raw and own.n_lost:
                # `resolve_calibration`'s own "no fixation epoch named a target
                # position" would be false here, as for the coverage refusal.
                reason = _every_hold_lost_reason(own.n_lost, dropped, found_in[stretch.number], system)
            else:
                reason = _combine_reason(result.reason, note)
            if stretch.number == 1:
                reason = _combine_reason(reason, stretches_note)
            row = {**session_key, "eye": eye_value,
                   **_map_columns(result, *own.arrays(used), sum(own.calibration[index] for index in used), reason)}
            if stretch.number == 1:
                rows.append(row)
            else:
                later_rows.append({**row, "map_number": stretch.number, "start_s": stretch.start_s,
                                   "first_trial_id": stretch.trial_id, "rig_version": stretch.version})
        # Design spec section 3.6: residual recorded PER BLOCK, so drift
        # over a long session shows as a residual that grows -- measured
        # here, never corrected.
        block_rows += [{**session_key, "eye": eye_value, **row} for row in _block_residuals(
            [(results[stretch.number][0].map_, points[stretch.number]) for stretch in stretches])]
    return rows, later_rows, block_rows


def _takes_rig_map(system: str | None, signal: Signal) -> bool:
    """Whether the rig's own map is of this signal: OpenIris's P1 - P4 alone
    (`_calibrate`'s note on the online candidate)."""
    return system == OPENIRIS_SYSTEM and signal == "fine"


@dataclasses.dataclass(slots=True)
class _Points:
    """One eye's fixations in one stretch, each field a list in time order
    but the counts of the windows that reached the recording and of those
    whose frames were mostly lost."""

    raw: list = dataclasses.field(default_factory=list)
    target: list = dataclasses.field(default_factory=list)
    block: list = dataclasses.field(default_factory=list)
    calibration: list = dataclasses.field(default_factory=list)
    n_windows: int = 0
    n_lost: int = 0

    def arrays(self, used: list[int]) -> tuple[np.ndarray, np.ndarray]:
        if not used:
            return np.empty((0, 2)), np.empty((0, 2))
        return (np.array([self.raw[index] for index in used], dtype=float),
                np.array([self.target[index] for index in used], dtype=float))


def _stretches_of(session_key: dict, session_dir: Path, decoded: list) -> tuple[tuple[Stretch, ...], str]:
    """Where this session's eye map changes, from the rig's record and the
    recording's own trials (`eye/stretches.py`)."""
    from wl_xsavefile.events.assemble import assemble
    from wl_xsavefile.events.eyemaps import read_eye_maps
    from wl_xsavefile.events.rigtrials import read_rig_trials

    log = read_eye_maps(session_dir)
    record = None if log is None else read_rig_trials(session_dir, session_key["subject"])
    if record is None:
        return find_stretches([], {}, None)
    assembly = assemble(decoded)
    dots = [(block.start_s, block.last_s if block.end_s is None else block.end_s)
            for block in assembly.blocks if is_calibration_block(block.task_type)]
    numbers = collections.Counter(trial.trial_id for trial in assembly.trials)
    trials = [TrialAt(trial_id=trial.trial_id, start_s=trial.start_s,
                      stop_s=trial.start_s if trial.end_s is None else trial.end_s,
                      calibration=any(start <= trial.start_s <= stop for start, stop in dots))
              for trial in assembly.trials if numbers[trial.trial_id] == 1]
    named = collections.Counter(line.number for line in record.trials)
    return find_stretches(trials, {line.number: line for line in record.trials if named[line.number] == 1}, log)


def _resolve_stretches(stretches: tuple[Stretch, ...], points: dict[int, _Points], online: CalibrationMap | None,
                       candidate: tuple[datetime.datetime, CalibrationMap] | None, eye_value: str, session_key: dict,
                       *, rig_maps: bool) -> dict[int, tuple[Calibration, list[int]]]:
    """Each stretch's calibration and which of its points it rests on.

    A session of one stretch is resolved as it always was
    (`resolve_calibration`). Of several, the first is fitted from all its
    points and a later one from its calibration dots alone, else from all its
    points; one that cannot be fitted borrows, in order, the rig's own map as
    its first task trial ran on it (`rig_maps`: only of the signal the rig
    maps), the map fitted to the nearest other stretch, and another session's
    of the same signal."""
    carry_datetime, carried_map = candidate if candidate is not None else (None, None)
    carried_from = None if carry_datetime is None else carry_datetime.isoformat()
    every = {number: list(range(len(own.raw))) for number, own in points.items()}
    if len(stretches) == 1:
        raw, target = points[1].arrays(every[1])
        carried = None if carried_map is None else (carried_map, carried_from)
        return {1: (resolve_calibration(raw, target, online, carried), every[1])}

    results: dict[int, tuple[Calibration, list[int]]] = {}
    why: dict[int, str] = {}
    for stretch in stretches:
        own, number = points[stretch.number], stretch.number
        dots = [index for index in every[number] if own.calibration[index]]
        for used in ([dots] if number > 1 else []) + [every[number]]:
            fitted = fit_own(*own.arrays(used))
            if isinstance(fitted, Calibration):
                results[number] = fitted, used
                break
            why[number] = fitted
    fitted_maps = {number: result.map_ for number, (result, _used) in results.items()}
    for stretch in stretches:
        number = stretch.number
        if number in results:
            continue
        # A tie goes to the stretch before, as between two sessions.
        nearest = sorted(fitted_maps, key=lambda other: (abs(other - number), other))
        result = borrow(*points[number].arrays(every[number]), [
            (CalibrationSource.ONLINE, stretch.rig[eye_value] if rig_maps else None, None),
            *((CalibrationSource.CARRIED_FORWARD, fitted_maps[other], str(other)) for other in nearest),
            (CalibrationSource.CARRIED_FORWARD, carried_map, carried_from),
        ], why[number])
        if result.carried_from is not None and result.carried_from != carried_from:
            result = dataclasses.replace(result, reason=f"eye map {result.carried_from} of this session",
                                         carried_from=session_key["session_datetime"].isoformat())
        results[number] = result, every[number]
    return results


def _map_columns(result: Calibration, raw_xy: np.ndarray, target_xy: np.ndarray, n_calibration: int,
                 reason: str) -> dict:
    """One map's columns, from `calibration_source` on, over the points it
    rests on (`EyeCalibration`'s and `LaterMap`'s alike)."""
    # **The AFFINE basis, for every row, whatever model was used.**
    # One definition of one column: how well this session's own target
    # constellation constrains a calibration at all -- the question a
    # refused or borrowed row raises. The second-order verdict needs no
    # column of its own because `calibration_model` already IS that
    # verdict, thresholded. Measured on the targets rather than on the
    # raw design matrix for the reason `_conditioning`'s own docstring
    # gives: a well-spread raw cloud from one target location scores
    # 0.857 and means nothing.
    conditioning = (
        float(_conditioning(target_xy, CalibrationModel.AFFINE))
        if target_xy.shape[0]
        else None
    )
    # Only where the count guard would not have refused it first --
    # see the column's own comment for why the number is misleading
    # below that, rather than merely unavailable.
    conditioning_second_order = (
        float(_conditioning(target_xy, CalibrationModel.SECOND_ORDER))
        if target_xy.shape[0] >= n_terms(CalibrationModel.SECOND_ORDER)
        else None
    )

    residual_rms = None
    residual_max = None
    if result.source == CalibrationSource.FITTED and result.map_ is not None:
        # The fitted map's own residual over the SAME points it was
        # fit from -- numerically identical to `validation_error_deg`
        # here, since a fitted calibration has only one point set
        # (unlike a borrowed map, validated against a session it did
        # not come from). The RMS is therefore not recomputed; the
        # MAX is, since `validate_map` reports only the RMS.
        residual_rms = result.validation_error_deg
        predicted = apply_map(result.map_, raw_xy)
        residual_max = float(
            np.sqrt(np.max(np.sum((predicted - target_xy) ** 2, axis=1)))
        )

    carried_from = None
    if result.source == CalibrationSource.CARRIED_FORWARD:
        # This session's own, for a map borrowed from another of its
        # stretches; else the session `_best_carry_forward_candidate` named.
        carried_from = datetime.datetime.fromisoformat(result.carried_from)
    return {
        "calibration_source": result.source.value,
        # The map's own model, whichever rung produced it -- and
        # for a borrowed map, the shape it arrived in. Written
        # from the map rather than inferred from the source, so
        # a carried-forward second-order map is not silently
        # recorded as affine.
        "calibration_model": result.map_.model.value if result.map_ is not None else None,
        **_coefficient_columns(result.map_),
        "validation_error_deg": result.validation_error_deg,
        "n_points": len(raw_xy),
        "n_from_calibration_block": n_calibration,
        "n_from_task_fixation": len(raw_xy) - n_calibration,
        "conditioning": conditioning,
        "conditioning_second_order": conditioning_second_order,
        "residual_deg_rms": residual_rms,
        "residual_deg_max": residual_max,
        "carried_from_session_datetime": carried_from,
        "reason": reason,
    }


def _block_residuals(stretches: list[tuple[CalibrationMap | None, _Points]]) -> list[dict]:
    """Each block's fixations under the map each was made on, one row per
    block with any. A block a rerun interrupted has fixations under two."""
    by_block: dict[int, list[tuple[CalibrationMap, np.ndarray, np.ndarray]]] = {}
    for map_, points in stretches:
        if map_ is None:
            continue
        indices: dict[int, list[int]] = {}
        for index, block_id in enumerate(points.block):
            if block_id is not None:
                indices.setdefault(block_id, []).append(index)
        for block_id, used in indices.items():
            by_block.setdefault(block_id, []).append((map_, *points.arrays(used)))
    out = []
    for block_id, parts in by_block.items():
        counts = [len(raw) for _map, raw, _target in parts]
        errors = [validate_map(*part) for part in parts]
        rms = errors[0] if len(parts) == 1 else float(np.sqrt(np.average(np.square(errors), weights=counts)))
        out.append({"block_id": block_id, "n_points": sum(counts), "residual_deg_rms": rms})
    return out


@dataclasses.dataclass(frozen=True, slots=True)
class SessionMap:
    """One of a session's eye maps for one eye. `start_s` is None for the
    first, which holds from the session's start; each holds until the next.
    `map_` is None where none could be had. `row` is its stored row."""

    number: int
    start_s: float | None
    map_: CalibrationMap | None
    row: dict


def session_maps(session_key: dict, eye: str, signal: Signal = "fine") -> list[SessionMap]:
    """This eye's maps of `signal` in time order, or none when its calibration
    table has not run for the session. **The one way to read a session's
    calibration**: the master row alone is only the first map's."""
    table = CoarseCalibration if signal == "coarse" else EyeCalibration
    where = {**session_key, "eye": eye}
    first = (table & where).to_dicts()
    if not first:
        return []
    later = (table.LaterMap & where).to_dicts(order_by="map_number")
    return [SessionMap(1, None, _map_from_row(first[0]), first[0]),
            *(SessionMap(int(row["map_number"]), float(row["start_s"]), _map_from_row(row), row) for row in later)]


def _containing_segment(segments: list[dict], t_start: float, t_end: float) -> dict | None:
    """The ohDPI segment whose own session-time extent covers this whole
    window, or `None` if no single segment does (a restart split it, or it
    falls in a gap `core.Segment` never aligned). Skipped rather than
    guessed: interpolating a window across two different files' own clocks
    would invent a sample that was never actually measured."""
    for segment in segments:
        if segment["start_s"] <= t_start and t_end <= segment["end_s"]:
            return segment
    return None


class _Pieces(dict):
    """The session's pieces of one eye tracker, by `segment_id`, each opened
    once (`eye.piece.eye_piece`) when first asked for."""

    def __init__(self, session_dir: Path, system: str):
        super().__init__()
        self.session_dir = session_dir
        self.system = system

    def __missing__(self, segment_id: str) -> EyePiece:
        piece = self[segment_id] = eye_piece(self.session_dir, self.system, segment_id)
        return piece


def _piece_offsets(piece: EyePiece, cache: dict[str, np.ndarray]) -> np.ndarray:
    """Each surviving row's own TRUE SAMPLE INDEX within its piece
    (`EyePiece.offsets`: for OpenIris, `frame_numbers - frame_numbers[0]`,
    straight off the file's own frame counter) -- which is what
    `_session_time_to_row` needs to turn a sample index into a row.

    **Cached per PIECE, and read once for both eyes.** Every fixation window
    in a session usually falls in the same recording and needs this for both
    of its bounds, so a read per window would re-read the largest file in
    the pipeline (~2.5 s on a real 1.18M-row OpenIris recording --
    `eye/gaze.py`'s own module docstring) once per window instead of once per
    session. The same shape of cache as `make()`'s own `hold_inputs`
    one, and a SEPARATE one deliberately: the trace is per eye and is read
    inside the per-eye loop, while the row resolution is identical for both
    eyes and is settled before that loop begins.

    A second read of the same file rather than an extension of the hold
    cache, because the two want different columns: `hold_inputs` reads the
    seven tracker-loss columns and the offsets the frame counter, the
    timestamp and the sync word. Widening either read to serve both would
    put the eye module's column list in the format reader, or the reader's
    in the eye module, to save one pass per file per session.
    """
    offsets = cache.get(piece.segment_id)
    if offsets is None:
        offsets = cache[piece.segment_id] = piece.offsets()
    return offsets


def _session_time_to_row(
    segment: dict, session_s: float, offsets: np.ndarray
) -> int | None:
    """The ohDPI file row (0-based) that carries `session_s`.

    **Two steps, because a row index and a sample index are not the same
    number on a recording whose camera dropped frames.**

    Step one -- session time to TRUE SAMPLE INDEX -- is the same linear map
    `core.Segment.make()` fit (`session_s = native_s/scale + offset_s`),
    here inverted and expressed directly through the segment's own stored
    extent (`start_s` at sample 0, `end_s` at sample `n_samples`, one past
    the last, which is how `core.Segment.make()` computes it) rather than
    re-deriving `scale`/`offset_s` separately. The two are equivalent by
    construction, and this needs no rate or barcode reference of its own.
    It is the exact inverse of `row_session_times`.

    *Until 2026-09-28 this placed `end_s` at sample `n_samples - 1`, off by
    up to one sample (2 ms) at the end of the file (design spec
    `2026-09-28-nwb-builder-design.md` section 4.3); true when written.*

    Step two -- true sample index to ROW -- exists because `Segment.
    n_samples` is the recording's TRUE FRAME SPAN, rows PLUS the frames the
    camera dropped (the gap-aware barcode extraction design spec's section 5,
    "`Segment.n_samples` changes meaning on a gapped file, and this is
    deliberate"), while the file -- and so `gaze.purkinje_vector`'s array,
    which is what the caller indexes with this answer -- has one entry per
    row it actually kept. Until this step existed, step one's answer was
    handed straight to that array and a gapped recording paid for it twice:
    a window late in the file indexed PAST ITS END, numpy returned an empty
    slice and `.mean(axis=0)` gave `[nan, nan]` with two RuntimeWarnings,
    and nothing in `resolve_calibration` guards NaN -- a NaN calibration map
    was stored; a window merely after a gap sampled rows late by the missing
    frames.

    **Scaling by the ROW COUNT instead -- "subtract the missing frames" --
    does not fix it, and that was checked rather than assumed.** Session
    time is linear in the TRUE sample index, while the row index SKIPS at
    each gap, so the map is piecewise and no single denominator is right
    everywhere. Modelling one 3-frame gap after row 99 in a 200-frame span:
    true sample 50 belongs to row 50 and that scaling answers 49, true
    sample 150 belongs to row 147 and it answers 148, true sample 199
    belongs to row 196 and it answers 196. The error is systematic, changes
    sign across the gap, and grows with the number and size of the gaps.

    `offsets[row]` is that row's own true sample index, so the row carrying
    sample `i` -- or, when `i` fell inside a hole, the last real row before
    it -- is the rightmost offset at or below `i`, which is exactly
    `searchsorted(..., side="right") - 1`. Resolving BACKWARD is the point:
    a sample inside a gap lands on a frame that was really measured, never
    on one from the far side of the hole. `offsets[0]` is 0 and step one
    clamps to `[0, n_samples - 1]`, so the result is always a real row --
    and `n_samples - 1` IS `offsets[-1]`, since `timebase/extract.py::
    extract_ohdpi` builds `n_samples` from this same counter.
    """
    n_samples = segment["n_samples"]
    if n_samples <= 0:
        return None
    span = segment["end_s"] - segment["start_s"]
    frac = 0.0 if span <= 0 else (session_s - segment["start_s"]) / span
    sample = int(round(frac * n_samples))
    sample = min(max(sample, 0), n_samples - 1)
    return int(np.searchsorted(offsets, sample, side="right")) - 1


def row_session_times(segment: dict, offsets: np.ndarray) -> np.ndarray:
    """Every ohDPI file row's session time, in seconds.

    `offsets[row]` is the row's own true sample index (`_piece_offsets`), and
    sample `k` is at `start_s + k * (end_s - start_s) / n_samples`:
    `core.Segment.end_s` is the time of sample `n_samples`, one past the last.
    A dropped frame leaves a gap in the times rather than shifting the rows
    after it. `_session_time_to_row` is the exact inverse (design spec
    `2026-09-28-nwb-builder-design.md` section 4.3)."""
    span = segment["end_s"] - segment["start_s"]
    return segment["start_s"] + np.asarray(offsets, dtype=float) * (span / segment["n_samples"])


def placed_rows(span: Span | None, segment: dict, offsets: np.ndarray) -> slice | None:
    """The rows of one ohDPI recording whose session time lies inside the
    covered span (amendment 58; `eye/span.py`), or `None` where the span is
    the whole session. Every stage that reads the eye tracker's samples takes
    only these: outside them a row is placed by extrapolating the barcode fit,
    which nothing verified. `offsets` as `row_session_times` takes them."""
    return rows_inside(row_session_times(segment, offsets), span) if span is not None else None


def _find_xcon_log(session_dir: Path) -> Path | None:
    """The session's own experiment-controller log, if one exists.

    **A convention now exists, and this reads it**: `contracts.paths.
    XCON_DIRNAME` -- `<session>/xcon/`. This function used
    to `rglob("*.bhv2")` over the whole session tree and take the first match,
    which was the least-assuming choice available when nothing said where such
    a file sits; that gap was recorded as needing a human decision through two
    handoffs, and it is settled.

    Reading ONLY that directory, with no whole-tree fallback, is the point. A
    fallback would keep the ambiguity the convention exists to remove: a file
    found somewhere unexpected would be used silently, and "no log" would stay
    indistinguishable from "log in the wrong place". A log the transfer put
    elsewhere is now a visibly absent one.

    Two readers exist, and each file is found its own way:
    - **wl-xcon's map is one file by its name**, `contracts.paths.
      XCON_MAP_FILENAME` (`eye_calibration.yaml`), read by `eye/xcon.py`.
      wl-xcon fixed the name on 2026-12-08 (design spec
      `2026-12-08-calibration-valid-frames-design.md` section 4). Until
      then this took the first of `*.bhv2` and `*.yaml` sorted together, so
      any stray `.yaml` there would silently have been read as the map. Any
      other `.yaml` is now ignored. Where the pinned file is present, it is
      the one read: MonkeyLogic is undeployed (ADR-0005).
    - **MonkeyLogic's `.bhv2` keeps its glob**, the first by name
      (`test_the_first_log_by_name_is_taken_when_a_session_has_several`),
      read by `eye/bhv2.py`.

    `read_online_map` picks the reader by extension, so this function still
    returns a bare `Path | None`.

    A session with no such directory -- every session this project's synthetic
    generator produces, since `synth/peripherals.py::write_task_file` "stands
    in for MonkeyLogic's .bhv2 until the task stack is chosen" and writes
    `task.json` -- finds nothing, which `read_online_map(None)` already treats
    as an ordinary skip (design spec section 4.5: "a missing or unreadable
    .bhv2 is not an error").
    """
    directory = session_dir / XCON_DIRNAME
    if not directory.is_dir():
        return None
    pinned = directory / XCON_MAP_FILENAME
    if pinned.is_file():
        return pinned
    matches = sorted(directory.glob("*.bhv2"))
    return matches[0] if matches else None


def _best_carry_forward_candidate(
    eye_value: str, session_key: dict, system: str | None = None, table=None
) -> tuple[datetime.datetime, CalibrationMap] | None:
    """Design spec section 3.5 step 3, and a real ambiguity in it, resolved
    rather than hidden (fix round, reviewer finding 6).

    **Section 3.5 states two different selection rules and I picked one.**
    Its summary table says step 3 offers "the best-conditioned map from the
    same subject and date"; its own "Carry-forward scope" paragraph says
    "the same `(subject, date)`, nearest in time, preferring a preceding
    session." These do not agree in general -- given an 08:30 candidate at
    `conditioning=0.06` and an 06:00 candidate at `0.95`, "best-conditioned"
    picks 06:00 and "nearest in time" picks 08:30. **This function sorts by
    nearest in time, preferring a preceding session on a tie**, and does
    NOT compare candidates by conditioning at all. Chosen over
    "best-conditioned" because the scope paragraph is the more specific of
    the two -- it names an actual total order (time delta, tie-break), where
    "best-conditioned" alone is silent on what breaks a tie in conditioning
    -- and because a calibration drifts with time (section 3.6), so the
    nearer session is the more defensible default borrow regardless of
    which one happened to fit slightly better.

    Separately, and not as a resolution of the disagreement above:
    candidates are restricted to `calibration_source='fitted'` rows, the
    only source with a real, non-NaN `conditioning` of its own
    (`CalibrationMap`'s own docstring: a borrowed map "was never fit by `fit_map` here and
    has no such history to report"). This filter stands on its own
    reasoning -- carrying forward a map that was ITSELF already borrowed
    would compound provenance across an unbounded chain, precisely what
    section 3.4's "recorded, not averaged away" (of which source contributed
    a point) argues against -- not because it makes "best-conditioned" and
    "nearest in time" agree; restricting to `fitted` candidates does not
    change which of the two rules above is being applied, only which rows
    are eligible for either.

    **The same eye tracker** (design spec `2026-12-19-xeyes-reader-design.md`
    section 8): a map is fitted to one tracker's raw signal, and is never
    carried to a session of the other. A candidate is kept only where it has
    `core.Segment` pieces of `system`, this session's tracker. Decided from
    the database, never the candidate's folder: a fitted map was fitted from
    those pieces, and a candidate whose scratch copy was reclaimed since still
    has them, so it is carried as it always was, and nothing about another
    session's disk can make this one's `make()` raise. `None` restricts
    nothing, for a caller that names no tracker.

    **The same signal**: candidates are `table`'s rows, `EyeCalibration`
    (`fine`) unless named. `CoarseCalibration` passes itself, so a coarse map
    is carried only from a coarse map, never from `fine`'s.
    """
    table = EyeCalibration if table is None else table
    fitted = {
        "subject": session_key["subject"],
        "eye": eye_value,
        "calibration_source": "fitted",
    }
    # A session calibrated again partway has a map per calibration: an earlier
    # session's last is the nearest to this one in time, a later one's first.
    candidates = [{"map_number": 1, **row} for row in (table & fitted).to_dicts()]
    candidates += (table.LaterMap & fitted).to_dicts()

    this_datetime = session_key["session_datetime"]
    same_day = [
        row
        for row in candidates
        if row["session_datetime"] != this_datetime
        and row["session_datetime"].date() == this_datetime.date()
    ]
    if system is not None:
        same_day = [
            row for row in same_day
            if core.Segment
            & {"subject": row["subject"], "session_datetime": row["session_datetime"], "system": system}
        ]
    if not same_day:
        return None

    def sort_key(row: dict) -> tuple[float, int, int]:
        delta = (row["session_datetime"] - this_datetime).total_seconds()
        # Nearest absolute delta first; an exact tie prefers the session that
        # PRECEDES this one (delta < 0), per section 3.5's own stated
        # preference.
        return (abs(delta), 0 if delta < 0 else 1, -row["map_number"] if delta < 0 else row["map_number"])

    best = min(same_day, key=sort_key)
    # `_map_from_row` branches on `calibration_model`, so a carried-forward
    # candidate keeps whichever shape it was fitted at rather than being
    # flattened to affine on the way out.
    #
    # It can return `None` in general -- a refused row has no model -- but not
    # here: the restriction above is `calibration_source='fitted'`, and every
    # fitted row was written from a real map (`make()` sets the model from
    # `result.map_`, which `CalibrationSource.FITTED` guarantees is not None).
    # Asserted rather than assumed, because "a source implies a model" is
    # exactly the kind of cross-column invariant nothing in the schema
    # enforces.
    borrowed = _map_from_row(best)
    if borrowed is None:  # pragma: no cover -- see above
        raise ValueError(
            f"fitted calibration at {best['session_datetime']} has no "
            "calibration_model; a fitted row is always written from a real map"
        )
    return best["session_datetime"], borrowed


def _count_blinks(blink: np.ndarray, merge_samples: int) -> int:
    """How many blinks `blink` holds: its CONTIGUOUS `True` runs, a run that
    starts fewer than `merge_samples` after the previous one ends counted
    with it. A rising-edge count, not a sum: `[T, T, F, T]` is two runs, not
    three frames, and one blink once `merge_samples` exceeds 1.

    Counted per FILE, not stitched across a multi-segment session's
    boundary: two files from a restart mid-blink would count as two blinks
    rather than one continuation. Accepted rather than resolved -- a session
    whose ohDPI recording restarts mid-blink is rare, and stitching across
    two different files' own clocks is not otherwise needed anywhere in
    this module.
    """
    edges = np.diff(np.concatenate(([False], blink, [False])).astype(np.int8))
    starts, stops = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
    if starts.size == 0:
        return 0
    return int(1 + np.sum(starts[1:] - stops[:-1] >= merge_samples))


@schema
class EyeQuality(dj.Computed):
    definition = """
    # Tracking-loss fraction and blink rate, per eye. Design spec section 6
    # (schema) and section 8 (the daily report's "tracking-loss percentage
    # and blink rate" line -- not parent design spec section 10, which has no
    # eye-quality line of its own: its own eye-related report item is
    # "eye-detector disagreement outliers", the saccade-detector agreement
    # metric section 11 places out of THIS spec's scope entirely).
    # Key: (subject, session_datetime, eye).
    -> pipeline.Session
    eye : enum('left','right')
    ---
    # By `ohdpi.TrackerLoss`'s rule: a frame is lost where the pupil, P1 or P4
    # was not found (OpenIrisDPI writes 0) or `DataQuality` is below 100, and
    # counted as lost too where a column the rule reads is not a finite
    # number; a blink is a run of frames whose pupil was not found (design spec
    # `2026-10-11-eye-loss-design.md`). A lower bound on how much of a
    # session is unusable: the tracker can report a confident, wrong position,
    # which no 0 marks. *Until 2026-10-11 both read `DataQuality` alone, which
    # OpenIrisDPI writes as 100 through every blink; true when written.*
    tracking_loss_fraction : double
    blink_rate_hz          : double
    """

    @property
    def key_source(self):
        """Landed sessions with an ohDPI recording that `core.Segment` was
        actually able to align -- deliberately the FINE-grained check,
        unlike `EyeCalibration.key_source`'s coarser `core.AcquisitionSystem`
        gate.

        `EyeCalibration` needs the coarse gate specifically so a session
        whose `ohdpi/` directory holds nothing usable still reaches `make()`
        and gets an explicit `refused` row with its own reason (see that
        property's own docstring). This table's schema has no such outcome
        to express: `tracking_loss_fraction`/`blink_rate_hz` are plain,
        non-nullable `double`s with no `calibration_source`/`reason` pair
        beside them, so there is nothing correct this table could write for
        a session that cleared the coarse gate but has no real file behind
        it. Keying off `core.Segment` instead means such a session is simply
        not yet due here -- the same reasoning `core.Segment.key_source`
        itself gives for excluding `fit_status == 'no_recording'`: "there is
        nothing to scan... a key that can never insert a row" would
        otherwise be re-attempted forever.

        No "assembled events" restriction, unlike `EyeCalibration`: Task 9's
        own docstring already named this difference ("tracking loss and
        blink rate need only an ohDPI recording, not assembled events"), and
        tracking loss reads straight off the file, needing no decoded target
        at all.

        This is also why THIS table, unlike `EyeCalibration`, keeps
        `core.Segment`'s own self-healing property intact: a session whose
        ohDPI file is rejected on one pass simply stays outstanding here
        too, for as long as `core.Segment` itself does, and a later
        correction or re-transfer is picked up with no manual step. See
        `EyeCalibration.key_source`'s own docstring for the cost its
        coarser gate accepts in exchange for a row -- refused, with a
        reason -- that a permanently missing file still gets.
        """
        from wl_xsavefile.schema import ingest

        # Restricted by a list of dicts for the reason `EyeCalibration.
        # key_source` gives; which tracker's segments `make()` reads is
        # `eye_system`'s answer.
        return (
            pipeline.Session
            & ingest.Ingestion
            & (core.Segment & [{"system": system} for system in EYE_SYSTEMS])
        )

    def make(self, key: dict) -> None:
        """Tracking loss and blink rate, per eye, straight off the file by
        `ohdpi.TrackerLoss`'s rule (design spec `2026-10-11-eye-loss-
        design.md` section 4), the rule the validity mask reads too.

        - **Tracking loss:** the share of frames lost or unreadable. A LOWER
          BOUND on unusable frames: a frame where P4 was mis-detected from an
          aberrant glint carries a confident position, no 0, and is counted
          as tracked.
        - **Blink rate:** blinks per second of recording, a blink being a run
          of frames whose pupil was not found, with runs less than
          `BLINK_MERGE_S` apart counted as one (`_count_blinks`). The pupil
          is the signal because the eyelid columns are always 0 ("the DPI
          pipeline does not compute them", eye spec section 1.1) and
          `DataQuality` stays 100 through a blink; on the reference recording
          the pupil's height falls in the 10 ms before each lost run and
          recovers over about 40 ms after it.

        *Until 2026-10-11 both read `DataQuality` below 100, and so read zero
        on every real recording; true when written.*

        **Only inside the covered span** (amendment 58): under the NI with a
        sync box that stopped partway, both count the frames whose session
        time lies inside it (`placed_rows`), and the rate is over the seconds
        of recording inside it. Under the sync box, and for an eye file placed
        by its analog copy (amendment 81), the whole recording.
        """
        from wl_xsavefile.schema import ingest

        session_key = {k: key[k] for k in pipeline.Session.primary_key}
        session_dir = Path((ingest.Ingestion & session_key).fetch1("session_dir"))
        # The session's own tracker, from its files (`eye_system`). None,
        # where `key_source` found its segments, means the folder has changed
        # since they were made: raised, so nothing is written from it.
        system = eye_system(session_key)
        if system is None:
            raise ValueError(
                f"{session_dir}: no eye tracker's folder holds data, though core.Segment has its pieces"
            )
        segments = (core.Segment & {**session_key, "system": system}).to_dicts()
        span = eye_span(session_key, session_dir)
        pieces = _Pieces(session_dir, system)
        frame_offsets: dict[str, np.ndarray] = {}

        rows = []
        for eye_value in ("left", "right"):
            lost_frames = 0
            total_frames = 0
            blink_runs = 0
            total_duration_s = 0.0
            for segment in segments:
                piece = pieces[segment["segment_id"]]
                # Read once and derive both metrics from the same arrays,
                # rather than calling `gaze.tracking_loss_fraction` and then
                # re-reading the identical columns separately: `eye/gaze.py`'s
                # own module docstring measures a read alone at ~2.5 s on a
                # real recording, dominating everything else done with it.
                loss = piece.loss(eye_value)
                duration_s = segment["end_s"] - segment["start_s"]
                # The segment's own rate, from what it stores: no second read.
                merge_samples = round(BLINK_MERGE_S * segment["n_samples"] / duration_s) if duration_s > 0 else 0
                # The frame counter is read only where a span cuts the
                # recording; the whole of it is `slice(None)`.
                placed = slice(None) if span is None else placed_rows(
                    span, segment, _piece_offsets(piece, frame_offsets))
                extent = clip_to_span(segment["start_s"], segment["end_s"], span)
                lost_frames += int((loss.lost | loss.unreadable)[placed].sum())
                total_frames += loss.blink[placed].size
                blink_runs += _count_blinks(loss.blink[placed], merge_samples)
                total_duration_s += 0.0 if extent is None else extent[1] - extent[0]

            rows.append(
                {
                    **session_key,
                    "eye": eye_value,
                    "tracking_loss_fraction": (
                        (lost_frames / total_frames) if total_frames else 0.0
                    ),
                    "blink_rate_hz": (
                        (blink_runs / total_duration_s) if total_duration_s > 0 else 0.0
                    ),
                }
            )

        self.insert(rows)


def activate(prefix: str = DEFAULT_PREFIX) -> None:
    """Bind these tables to `{prefix}eye`. Idempotent."""
    core.activate(prefix=prefix)
    if not schema.is_activated():
        schema.activate(f"{prefix}eye", create_tables=True)
