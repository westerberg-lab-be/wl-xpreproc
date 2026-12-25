"""`processing/behavior`: the eye as recorded and as the mask judged it
(design spec `2026-09-28-nwb-builder-design.md` section 3)."""

from __future__ import annotations

import numpy as np
from pynwb import NWBFile
from pynwb.base import TimeSeries
from pynwb.behavior import EyeTracking, PupilTracking, SpatialSeries
from pynwb.core import DynamicTable
from pynwb.epoch import TimeIntervals

from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM
from wl_xsavefile.eye.detect.geometry import eccentricity_polar_deg
from wl_xsavefile.nwb.columns import column, continuous

EYES = ("left", "right")
PUPIL_COLUMNS = ("PupilX", "PupilY", "PupilWidth", "PupilHeight", "PupilAngle")
CALIBRATION_FIELDS = (
    "calibration_source", "calibration_model",
    "gx_const", "gx_dx", "gx_dy", "gx_dx2", "gx_dy2", "gx_dxdy",
    "gy_const", "gy_dx", "gy_dy", "gy_dx2", "gy_dy2", "gy_dxdy",
    "validation_error_deg", "n_points", "residual_deg_rms", "residual_deg_max", "reason",
)


# Each tracker's pupil series, as it states the pupil: its description and
# its unit. OpenIris's words are those every file has carried.
PUPIL_SERIES = {
    OPENIRIS_SYSTEM: ("OpenIris's " + ", ".join(PUPIL_COLUMNS) + " columns: pixels, and degrees for the angle; "
                      "uncalibrated.", "pixels"),
    XEYES_SYSTEM: ("wl-xeyes' pupil_mm column: the pupil's long axis in millimetres, wl-xeyes' own measure, not "
                   "checked here; NaN where no image came.", "mm"),
}

#: wl-xeyes' marks (its contract's "How to read a row"), each signal's, as the columns of `eye_marks_{eye}` give them.
MARK_TABLE = "0 good, 1 blink, 2 P1 lost, 3 P4 lost, 4 pupil lost, 5 late, 6 not believable, 7 no image"
#: Each column of `eye_marks_{eye}` after `timestamp`, in `XeyesPiece.marks`' order, and what it is.
MARK_COLUMNS = (
    ("live_fine", "The fine (P1 - P4) mark wl-xeyes sent live"),
    ("judged_fine", "The fine (P1 - P4) mark the image itself gave, also where it came too late to send"),
    ("live_coarse", "The coarse (pupil - P1) mark wl-xeyes sent live"),
    ("judged_coarse", "The coarse (pupil - P1) mark the image itself gave, also where it came too late to send"),
)


def behavior_module(nwb: NWBFile):
    if "behavior" not in nwb.processing:
        nwb.create_processing_module(name="behavior", description="The eye, as recorded and as the validity mask judged it.")
    return nwb.processing["behavior"]


def add_eye_series(nwb: NWBFile, times: np.ndarray, gaze: dict, pupil: dict, system: str,
                   coarse: dict | None = None) -> None:
    """Gaze and pupil for each eye, on one shared `timestamps` dataset.

    `times` is session seconds per kept sample (section 4.3: explicit, never
    a nominal rate, since the ohDPI rate is measured and nothing is
    resampled). `gaze[eye]` is `(n, 2)` degrees in the calibrated frame, the
    glitch-repaired gaze every stored detection was made from, or None for
    an eye with no calibration (section 10). `pupil[eye]` is the pupil as
    the tracker `system` states it: `(n, 5)`, OpenIris's `PUPIL_COLUMNS` in
    the camera's pixels, or `(n, 1)`, wl-xeyes' `pupil_mm` in millimetres;
    its series names the tracker and the unit (`PUPIL_SERIES`). Each gazed eye also gets
    `gaze_polar_{eye}`, the same gaze's true eccentricity and polar angle
    (design spec `2026-10-30-true-angle-saccades-design.md` section 8).

    `coarse`, for a wl-xeyes session only, is `{"raw": {eye: (n, 2) pixels},
    "gaze": {eye: (n, 2) degrees or None}}`: wl-xeyes' coarse (pupil - P1) as
    it wrote it, and through its own map (design spec
    `2026-12-19-xeyes-reader-design.md` section 9), `coarse_raw_{eye}` and
    `gaze_coarse_{eye}` beside the gaze, on the same timestamps."""
    pupil_description, pupil_unit = PUPIL_SERIES[system]
    module = behavior_module(nwb)
    shared = None
    gaze_series, pupil_series = [], []
    for eye in EYES:
        if gaze.get(eye) is None:
            continue
        series = SpatialSeries(
            name=f"gaze_{eye}",
            description=("Glitch-repaired gaze (eye/detect/glitch.py), the gaze every stored detection was made "
                         "from; NaN where the recording has no finite value."),
            data=continuous(np.asarray(gaze[eye], dtype=np.float32)),
            timestamps=shared if shared is not None else continuous(np.asarray(times, dtype=np.float64)),
            reference_frame=("Degrees of visual angle per axis in the calibrated frame, x rightward and y upward: a "
                             "point (X, Y) from straight ahead at distance D is (atan(X/D), atan(Y/D)). Its true "
                             f"eccentricity and polar angle are gaze_polar_{eye}."),
            unit="degrees",
        )
        if shared is None:
            shared = series
        gaze_series.append(series)
        eccentricity, polar = eccentricity_polar_deg(np.asarray(gaze[eye], dtype=float))
        angles = np.column_stack([eccentricity, polar]).astype(np.float32)
        # A polar angle just below 360 rounds up to 360 in float32; the
        # series holds [0, 360), as `geometry.wrap_360_deg` does.
        angles[angles[:, 1] >= 360.0, 1] = 0.0
        gaze_series.append(SpatialSeries(
            name=f"gaze_polar_{eye}",
            description=("The same gaze's true eccentricity, degrees of visual angle from straight ahead, and its polar "
                         "angle, degrees counterclockwise from rightward in [0, 360); NaN where the gaze is, and the "
                         "polar angle NaN at zero eccentricity."),
            data=continuous(angles),
            timestamps=shared,
            reference_frame="Eccentricity from straight ahead, then polar angle counterclockwise from rightward.",
            unit="degrees",
        ))
    for name, values, unit, frame, description in _coarse_series(coarse or {}):
        series = SpatialSeries(
            name=name, description=description, data=continuous(np.asarray(values, dtype=np.float32)),
            timestamps=shared if shared is not None else continuous(np.asarray(times, dtype=np.float64)),
            reference_frame=frame, unit=unit)
        if shared is None:
            shared = series
        gaze_series.append(series)
    for eye in EYES:
        if pupil.get(eye) is None:
            continue
        series = TimeSeries(
            name=f"pupil_{eye}",
            description=pupil_description,
            data=continuous(np.asarray(pupil[eye], dtype=np.float32)),
            timestamps=shared if shared is not None else continuous(np.asarray(times, dtype=np.float64)),
            unit=pupil_unit,
        )
        if shared is None:
            shared = series
        pupil_series.append(series)
    if gaze_series:
        module.add(EyeTracking(spatial_series=gaze_series))
    if pupil_series:
        module.add(PupilTracking(time_series=pupil_series))


def map_notes(calibration: list[dict]) -> list[str]:
    """One note per later map, for a session calibrated again partway, and one
    where the rig's maps could not be followed, so there may have been more
    than the one here."""
    from wl_xsavefile.eye.stretches import UNFOLLOWED

    later = sorted({row["map_number"]: row["start_s"] for row in calibration if row["map_number"] > 1}.items())
    notes = []
    if any(UNFOLLOWED in (row["reason"] or "") for row in calibration):
        notes.append(f"{UNFOLLOWED} a trial ran on, so the session has one eye map though the eyes may have been "
                     "calibrated again partway (eye_calibration's reason says which)")
    for number, start_s in later:
        how = ", ".join(f"{row['eye']} {row['calibration_source'].replace('_', ' ')}"
                        + (", so it has no gaze there" if row["calibration_source"] == "refused" else "")
                        for row in sorted(calibration, key=lambda row: row["eye"]) if row["map_number"] == number)
        notes.append(f"the session has {later[-1][0]} eye maps: the eyes were calibrated again, and gaze from "
                     f"{start_s:.3f} s on is under map {number} ({how}; eye_calibration)")
    return notes


def _coarse_series(coarse: dict):
    """`(name, values, unit, reference_frame, description)` of each of
    wl-xeyes' coarse series, raw then calibrated, left then right."""
    for eye in EYES:
        if coarse.get("raw", {}).get(eye) is not None:
            yield (f"coarse_raw_{eye}", coarse["raw"][eye], "pixels",
                   "The camera's pixels, x to the image's right and y down, as wl-xeyes wrote them.",
                   f"wl-xeyes' coarse signal for the {eye} eye, pupil - P1, in camera pixels: its live number where "
                   "its live mark is good, else the late one where its judged mark is, else NaN (eye_marks_"
                   f"{eye}); uncalibrated.")
    for eye in EYES:
        if coarse.get("gaze", {}).get(eye) is not None:
            yield (f"gaze_coarse_{eye}", coarse["gaze"][eye], "degrees",
                   "Degrees of visual angle per axis in the calibrated frame, x rightward and y upward, as gaze_"
                   f"{eye}'s.",
                   f"coarse_raw_{eye} through its own map (calibration_coarse), fitted from the same dots as the "
                   f"fine map: degrees, not glitch-repaired; validity_coarse_{eye} marks what its mask withheld. "
                   "Detection and the consensus read fine alone.")


def add_eye_tables(nwb: NWBFile, calibration: list[dict], validity: dict, repairs: dict) -> None:
    """`eye_calibration` (one row per calibrated eye and map; the map's
    number and start only where a session has more than one, design spec
    `2026-12-13-eye-maps-per-rerun-design.md`), and per eye the
    stretches the mask withheld (`eye_validity_{eye}`, with their label) and
    the stretches `glitch.py` repaired (`eye_glitch_repairs_{eye}`), each
    `(start_s, stop_s[, label])`."""
    module = behavior_module(nwb)
    if calibration:
        module.add(_calibration_table(
            "eye_calibration", "EyeCalibration: each eye's calibration map and its quality (NaN where not applicable).",
            calibration))
    for eye in EYES:
        if eye in validity:
            runs = sorted(validity[eye])
            module.add(TimeIntervals(
                name=f"eye_validity_{eye}",
                description=(f"Stretches of the {eye} eye the validity mask marked, with the mask's label: a blink or "
                             "an invalid stretch is withheld, a lost one is carried, not withheld."),
                columns=[column("start_time", "Start, session seconds.", [r[0] for r in runs]),
                         column("stop_time", "Stop, session seconds.", [r[1] for r in runs]),
                         column("label", "blink, invalid or lost.", [r[2] for r in runs])],
            ))
        if eye in repairs:
            runs = sorted(repairs[eye])
            module.add(TimeIntervals(
                name=f"eye_glitch_repairs_{eye}",
                description=(f"Stretches of the {eye} eye's gaze that were a tracker glitch -- out and back faster "
                             "than an eye moves -- and were replaced by the straight line across them."),
                columns=[column("start_time", "Start, session seconds.", [r[0] for r in runs]),
                         column("stop_time", "Stop, session seconds.", [r[1] for r in runs])],
            ))


def _calibration_table(name: str, description: str, calibration: list[dict]) -> DynamicTable:
    """One row per eye and map of `calibration`, each `CALIBRATION_FIELDS`;
    the map's number and start only where a session has more than one (design
    spec `2026-12-13-eye-maps-per-rerun-design.md`)."""
    rows = sorted(calibration, key=lambda row: (row["eye"], row.get("map_number", 1)))
    numbered = [] if all(row.get("map_number", 1) == 1 for row in rows) else [
        column("map_number", "Which of the eye's maps, counted from 1: the eye was calibrated again during the "
                             "session, and each stretch's gaze is under its own.", [r["map_number"] for r in rows]),
        column("start_time", "When the map starts to hold, session seconds, to the eye's next map (NaN for the "
                             "first, which holds from the session's start).",
               [np.nan if r["start_s"] is None else r["start_s"] for r in rows])]
    return DynamicTable(
        name=name,
        description=description,
        columns=[column("eye", "left or right.", [r["eye"] for r in rows]), *numbered,
                 *[column(field, field.replace("_", " ") + ".",
                          [(np.nan if r.get(field) is None else r[field]) if field not in ("calibration_source", "calibration_model", "reason")
                           else (r.get(field) or "") for r in rows])
                   for field in CALIBRATION_FIELDS]],
    )


def add_xeyes_tables(nwb: NWBFile, times: np.ndarray, marks: dict, calibration: list[dict] | None,
                     validity: dict, pieces: list[tuple]) -> None:
    """What a wl-xeyes session's file adds to the eye's tables (design spec
    `2026-12-19-xeyes-reader-design.md` section 9), in `behavior`:

    - `eye_marks_{eye}`, beside `eye_validity_{eye}`: one row per gaze sample,
      its session seconds (`times`, the gaze's own) and `marks[eye]`, `(n, 4)`
      uint8, `XeyesPiece.marks`' four columns (`MARK_COLUMNS`);
    - `calibration_coarse`, coarse's maps per eye as `eye_calibration`'s, where
      `calibration` is not None;
    - `validity_coarse_{eye}`, the stretches coarse's mask withheld, each
      `(start_s, stop_s, label)`;
    - `eye_pieces`, each piece and each gap between two, each
      `(start_s, stop_s, kind, segment_id)` (`gather.eye_piece_rows`)."""
    from hdmf.common import ElementIdentifiers

    from wl_xsavefile.nwb.columns import compressed

    module = behavior_module(nwb)
    stamps = np.asarray(times, dtype=np.float64)
    for eye in EYES:
        if marks.get(eye) is None:
            continue
        values = np.asarray(marks[eye], dtype=np.uint8)
        module.add(DynamicTable(
            name=f"eye_marks_{eye}",
            description=(f"wl-xeyes' marks of the {eye} eye, live and judged, one row per gaze sample, beside "
                         f"eye_validity_{eye}: what each sample's image said, as wl-xeyes wrote it. Fine (P1 - P4) "
                         "is the gaze; coarse (pupil - P1) is coarse_raw. A row whose image never came is 7."),
            id=ElementIdentifiers(name="id", data=compressed(np.arange(len(stamps), dtype=np.int64))),
            columns=[column("timestamp", f"The sample's session seconds: gaze_{eye}'s and pupil_{eye}'s timestamps, "
                                         "row for row.", stamps),
                     *[column(name, f"{what}: {MARK_TABLE}.", values[:, k])
                       for k, (name, what) in enumerate(MARK_COLUMNS)]],
        ))
    if calibration is not None:
        module.add(_calibration_table(
            "calibration_coarse",
            ("CoarseCalibration: each eye's map of wl-xeyes' coarse signal (pupil - P1) to degrees, fitted from the "
             "same dots as eye_calibration's, and its quality (NaN where not applicable)."),
            calibration))
    for eye in EYES:
        if eye in validity:
            runs = sorted(validity[eye])
            module.add(TimeIntervals(
                name=f"validity_coarse_{eye}",
                description=(f"Stretches of the {eye} eye's coarse signal (pupil - P1) its own mask marked, with the "
                             "mask's label: a blink or an invalid stretch is withheld, a lost one is carried, not "
                             "withheld. Read by nothing downstream: detection reads fine alone."),
                columns=[column("start_time", "Start, session seconds.", [r[0] for r in runs]),
                         column("stop_time", "Stop, session seconds.", [r[1] for r in runs]),
                         column("label", "blink, invalid or lost.", [r[2] for r in runs])],
            ))
    if pieces:
        module.add(TimeIntervals(
            name="eye_pieces",
            description=("wl-xeyes' pieces of the session, each a recording's rows with one count of restarts, and "
                         "each gap between two, in session seconds, from each piece's own placement (core.Segment). "
                         "Every eye series holds the pieces' samples end to end; a gap has none."),
            columns=[column("start_time", "Start, session seconds: a piece's first sample.", [r[0] for r in pieces]),
                     column("stop_time", "Stop, session seconds: one sample past a piece's last.",
                            [r[1] for r in pieces]),
                     column("kind", "piece or gap.", [r[2] for r in pieces]),
                     column("segment_id", "A piece's <recording>/<restarts>, as core.Segment names it; '' for a gap.",
                            [r[3] for r in pieces])],
        ))
