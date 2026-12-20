"""Emit wl-xeyes' folder (`<session>/xeyes/`), in wl-xeyes' own format, at 500 or 1000 images a second.

wl-xeyes' format document (`docs/contracts/xeyes-files.md` in wl-xeyes, at 176af7c, cited `X:<line>`) is the
authority on every column; `eye/xeyes.py` is this repository's reader of it. The row's columns are not restated
here: they come from `xeyes_live.json`, a byte-for-byte copy of the 500 a second golden's `live.json`
(`tests/fixtures/xeyes/v0/files/500/xeyes/1/live.json`), so this writer writes the layout wl-xeyes wrote.

**What this writer never writes.** One recording, `restarts` 0, pulses rising by 1, no `absent`, no header
barcode of 2, no `session_over`. Those are what wl-xeyes' own goldens prove the reader reads; a synthetic stand-in
for a golden that does not exist yet would prove only that two pieces of this repository agree with each other.

**Every column is stated**, so wl-xeyes' rules hold on every row and the reader notes and refuses nothing. With
row `i`, `t_i` the true time in session seconds of its exposure's middle and `pc_ns = t_i * 1e9 + 5e9`:

- the camera's own clock is the drifting one: `camera_ns = i * period`, exactly, and the barcode line is read at
  that clock's `i / rate` (`camera_read.time_stamp` and `barcode.read_at` say the start of the exposure, read
  at 0 ns);
- `mid_ns`, `mid_pc_ns` and `lab_ns` date the exposure's middle, `camera_ns + exposure_ns / 2` on the camera's
  clock (X:166-170, X:262), never its start. The rig's clock (`mid_ns`, `sent_ns`) is that middle's true time
  offset by 1 s, with the drift; this PC's (`mid_pc_ns`, `sent_pc_ns`, `arrived_ns`) and the lab's (`lab_ns`)
  are its true time, offset, and every image arrives after its middle (P46);
- `fine` is the gaze truth OpenIris's writer draws (`synth/ohdpi.py::eye_traces`), each eye's P1 - P4, on this
  rate's grid, its motion and noise drawn in wl-xeyes' pixels (`PIXEL_SCALE`); `coarse` is the same gaze through a second fixed linear map (`COARSE_SCALE`,
  `COARSE_OFFSET_PX`), so the two calibrate to the same degrees.

`recipe.xeyes_edits` are written into the rows after they are built, and before `closed`'s sums and
`recordings.json`'s are taken; `generate_session` writes `DONE` after this returns. So every sum covers the
edited bytes.
"""

from __future__ import annotations

import json
import zlib
from functools import cache
from pathlib import Path

import numpy as np
from wl_sync.barcode import encode

from wl_xpreproc.contracts.done import blake3_file
from wl_xpreproc.eye.xeyes import CLOCK_TRUSTED, EYES, FORMAT, RECORDINGS_FORMAT, dtype_of
from wl_xpreproc.synth.ohdpi import OHDPI_PRE_ROLL_S, eye_traces
from wl_xpreproc.synth.recipe import SYNTH_EPOCH, SessionRecipe
from wl_xpreproc.synth.timeline import apply_drift
from wl_xpreproc.synth.truth import GroundTruth

TEMPLATE_PATH = Path(__file__).with_name("xeyes_live.json")

# The same pre-roll as OpenIris's writer: the gaze truth (`eye_traces`) places a session time at this device
# time, and the first barcode needs more than `wl_sync.barcode.IDLE_MIN_US` of idle before it.
PRE_ROLL_S = OHDPI_PRE_ROLL_S

# The clocks, as offsets from the pulse's true time (module docstring).
RIG_OFFSET_S = 1.0
PC_OFFSET_NS = 5_000_000_000
SENT_AFTER_NS = 2_000_000
ARRIVED_AFTER_NS = 3_000_000
EXPOSURE_NS = 1_000_000
MID_ERROR_NS = 300_000
LAB_ERROR_NS = 1_000_000
# The lab clock's largest error, the `lab_clock` event's `most_ns`: `lab_error_ns` less `mid_pc_error_ns` (X:271-273).
LAB_CLOCK_MOST_NS = LAB_ERROR_NS - MID_ERROR_NS

# `sample_flags` (X:181): both eyes in step, and the clock trusted. Never bit 2, the arrival.
BOTH_EYES_IN_STEP = 1
SAMPLE_FLAGS = BOTH_EYES_IN_STEP | CLOCK_TRUSTED
RUN = 1

# OpenIris's synthetic pixel in wl-xeyes' (`eye_traces`' `pixel_scale`). OpenIris's synthetic eye is calibrated at
# 0.005 deg a pixel (`tests/schema/test_detect_populate.py`'s `CAL_SCALE`), where its 6 px of P1 jitter is 0.03 deg,
# a dual-Purkinje tracker's few hundredths, and its free motion a fraction of a degree. wl-xeyes' sessions are
# calibrated at about 0.25 deg a pixel (`tests/schema/test_xeyes_calibration.py`'s `TRUE_X`), 50 times coarser:
# drawn unscaled, the same 6 px was 1.5 deg, every image a saccade, and the free motion a 10 deg sweep. At 0.02 the
# same eye moves the same degrees under either map.
PIXEL_SCALE = 0.02

# Coarse (pupil - P1) is fine (P1 - P4) through this map, per axis: x, then y, in pixels.
COARSE_SCALE = 0.5
COARSE_OFFSET_PX = (3.0, -2.0)

# The constant numbers of each eye (X:197-237).
CONFIDENCE = 1.0
PUPIL_MM = 4.0
P1_PX = (80.0, 60.0)
SAID_BY_MEASURED = 1  # X:233: 1 measured, 2 inferred
LAMP = 0

# `exchanges.bin` (X:283-296): ten a second, each with the rig's answer this long after the question left.
EXCHANGE_EVERY_S = 0.1
EXCHANGE_RECEIVED_S = 100e-6
EXCHANGE_ANSWERED_S = 150e-6
EXCHANGE_CAME_S = 250e-6

FILES = ("live.bin", "events.jsonl", "settings.jsonl", "exchanges.bin")
RECORDING = 1


@cache
def _template_text() -> str:
    return TEMPLATE_PATH.read_text(encoding="utf-8")


def template() -> dict:
    """A fresh copy of the template `live.json`."""
    return json.loads(_template_text())


def dtype_of_template() -> np.dtype:
    """`live.bin`'s row, as the template `live.json` describes it."""
    return dtype_of(template()["rows"])


def row_count(recipe: SessionRecipe) -> int:
    """Rows written for a recipe, pre-roll included."""
    return int((recipe.duration_s + PRE_ROLL_S) * recipe.xeyes_rate_hz)


def _barcode_line(recipe: SessionRecipe, truth: GroundTruth, drift_ppm: float, n: int) -> np.ndarray:
    """The barcode line at each pulse, 0 or 1: high where the pulse's camera time falls in a high stretch.

    Rendered through `wl_sync.barcode.encode`, as OpenIris's writer renders it, so the codec owns the frame."""
    rate = recipe.xeyes_rate_hz
    line = np.zeros(n, dtype=np.uint8)
    for value, start_s in truth.barcodes:
        cursor_s = apply_drift(start_s, drift_ppm) + PRE_ROLL_S
        for level, duration_us in encode(value):
            begin_s, cursor_s = cursor_s, cursor_s + duration_us * 1e-6
            if level:
                # The pulses whose time `k / rate` lies in [begin, end); the nanosecond guards a float's last digit.
                first, stop = (int(np.ceil(s * rate - 1e-6)) for s in (begin_s, cursor_s))
                line[max(first, 0):max(min(stop, n), 0)] = 1
    return line


def _fine(recipe: SessionRecipe, drift_ppm: float, camera_s: np.ndarray) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Each eye's P1 - P4, x and y in pixels, at each pulse's camera time: the gaze truth OpenIris's writer draws,
    in wl-xeyes' pixels (`PIXEL_SCALE`), interpolated onto this rate's grid (at 500 a second, its own samples exactly)."""
    traces = eye_traces(recipe, drift_ppm, pixel_scale=PIXEL_SCALE)
    left = traces.left_p1_minus_p4()
    right = (traces.p1x_jitter_right + traces.rot_x_right, traces.p1y_jitter_right + traces.rot_y_right)
    return {eye: tuple(np.interp(camera_s, traces.t, axis) for axis in xy) for eye, xy in zip(EYES, (left, right))}


def _rows(recipe: SessionRecipe, truth: GroundTruth, drift_ppm: float) -> np.ndarray:
    """Every row, every column stated (module docstring)."""
    rate = recipe.xeyes_rate_hz
    n = row_count(recipe)
    i = np.arange(n, dtype=np.int64)
    camera_s = i / rate  # the exposure's start, on the camera's clock: `camera_ns`, and the barcode's reading
    # The exposure's middle, on the camera's clock (X:262), and its true time: what `mid_ns`, `mid_pc_ns` and
    # `lab_ns` date (X:166-170).
    middle_s = camera_s + EXPOSURE_NS / 2 * 1e-9
    true_s = (middle_s - PRE_ROLL_S) / (1.0 + drift_ppm * 1e-6)
    pc_ns = np.round(true_s * 1e9).astype(np.int64) + PC_OFFSET_NS
    mid_ns = np.round((apply_drift(true_s, drift_ppm) + RIG_OFFSET_S) * 1e9).astype(np.int64)
    barcode = _barcode_line(recipe, truth, drift_ppm, n)

    rows = np.zeros(n, dtype=dtype_of_template())
    rows["pulse"] = i
    rows["box_pulse"] = i
    rows["mid_ns"] = mid_ns
    rows["sent_ns"] = mid_ns + SENT_AFTER_NS
    rows["mid_pc_ns"] = pc_ns
    rows["sent_pc_ns"] = pc_ns + SENT_AFTER_NS
    rows["lab_ns"] = _epoch_ns() + np.round(true_s * 1e9).astype(np.int64)
    rows["mid_error_ns"] = MID_ERROR_NS
    rows["mid_pc_error_ns"] = MID_ERROR_NS
    rows["lab_error_ns"] = LAB_ERROR_NS
    rows["run"] = RUN
    rows["sent"] = 1
    rows["sample_flags"] = SAMPLE_FLAGS
    rows["barcode"] = barcode
    # restarts, settings, gap, box_apart_100ns and reserved stay 0.

    period_ns = 1_000_000_000 // rate
    for eye, (fine_x, fine_y) in _fine(recipe, drift_ppm, camera_s).items():
        rows[f"{eye}_frame"] = i
        rows[f"{eye}_camera_ns"] = i * period_ns
        rows[f"{eye}_arrived_ns"] = pc_ns + ARRIVED_AFTER_NS
        rows[f"{eye}_exposure_ns"] = EXPOSURE_NS
        rows[f"{eye}_fine_x"] = fine_x
        rows[f"{eye}_fine_y"] = fine_y
        rows[f"{eye}_coarse_x"] = COARSE_SCALE * fine_x + COARSE_OFFSET_PX[0]
        rows[f"{eye}_coarse_y"] = COARSE_SCALE * fine_y + COARSE_OFFSET_PX[1]
        rows[f"{eye}_fine_confidence"] = CONFIDENCE
        rows[f"{eye}_coarse_confidence"] = CONFIDENCE
        rows[f"{eye}_pupil_mm"] = PUPIL_MM
        rows[f"{eye}_p1_x"], rows[f"{eye}_p1_y"] = P1_PX
        # lid_upper_mm and lid_lower_mm stay 0.0; torsion is not measured (X:202).
        rows[f"{eye}_torsion_deg"] = np.nan
        for name in rows.dtype.names:
            if name.startswith((f"{eye}_refused_", f"{eye}_found_")) and name != f"{eye}_found_rays":
                rows[name] = np.nan  # every mark good: nothing refused; nothing found is written
        rows[f"{eye}_came"] = 1
        rows[f"{eye}_said_by"] = SAID_BY_MEASURED
        rows[f"{eye}_lamp"] = LAMP
        rows[f"{eye}_barcode"] = barcode
        # found_rays, the four marks, blink_padded and reserved stay 0.
    return rows


def _epoch_ns() -> int:
    return round(SYNTH_EPOCH.timestamp()) * 1_000_000_000


def _edit(rows: np.ndarray, edits: tuple[tuple[str, int, int, float], ...]) -> None:
    """`recipe.xeyes_edits`, each into its rows. A column that is not there, or rows outside the file, raise."""
    for column, start, stop, value in edits:
        if column not in (rows.dtype.names or ()):
            raise ValueError(f"xeyes_edits: no column {column!r} in live.bin's rows")
        if not 0 <= start < stop <= len(rows):
            raise ValueError(f"xeyes_edits: rows [{start}, {stop}) of {column!r} lie outside the {len(rows)} rows")
        rows[column][start:stop] = value


def _exchanges(dtype: np.dtype, first_s: float, last_s: float, drift_ppm: float) -> np.ndarray:
    """Ten exchanges a second with the rig, each one it could have had (`offer` 0, used)."""
    asked_s = np.arange(first_s, last_s, EXCHANGE_EVERY_S)
    out = np.zeros(len(asked_s), dtype=dtype)

    def rig_ns(s):
        return np.round((apply_drift(s, drift_ppm) + RIG_OFFSET_S) * 1e9).astype(np.int64)

    out["asked_ns"] = np.round(asked_s * 1e9).astype(np.int64) + PC_OFFSET_NS
    out["received_ns"] = rig_ns(asked_s + EXCHANGE_RECEIVED_S)
    out["answered_ns"] = rig_ns(asked_s + EXCHANGE_ANSWERED_S)
    out["came_ns"] = np.round((asked_s + EXCHANGE_CAME_S) * 1e9).astype(np.int64) + PC_OFFSET_NS
    out["sequence"] = np.arange(len(asked_s))
    return out


def _events(first_lab_ns: int, last_lab_ns: int, last_pulse: int) -> str:
    """The recording's lines: opened, how the lab clock stood, the run, closed (X:428-437)."""
    lines = [
        {"lab_ns": first_lab_ns, "run": 0, "pulse": 0, "event": "opened", "video": "full"},
        {"lab_ns": first_lab_ns, "run": 0, "pulse": 0, "event": "lab_clock", "state": "synchronized",
         "offset_ns": 0, "error_ns": LAB_CLOCK_MOST_NS, "most_ns": LAB_CLOCK_MOST_NS},
        {"lab_ns": first_lab_ns, "run": RUN, "pulse": 0, "event": "run", "why": "the recording began"},
        {"lab_ns": last_lab_ns, "run": RUN, "pulse": last_pulse, "event": "closed"},
    ]
    return "".join(json.dumps(line, separators=(",", ":")) + "\n" for line in lines)


def _sum(path: Path) -> dict:
    data = path.read_bytes()
    return {"bytes": len(data), "crc32": f"0x{zlib.crc32(data):08x}"}


def write_xeyes(
    directory: Path,
    recipe: SessionRecipe,
    truth: GroundTruth,
    drift_ppm: float,
    session_in_live: str | None = None,
) -> None:
    """Write `directory/1/{live.json, live.bin, events.jsonl, settings.jsonl, exchanges.bin}` and
    `directory/recordings.json`. `directory` is the session's `xeyes/`; `DONE` is the caller's (`generate_session`).

    `session` in `live.json` and `recordings.json` is `recipe.session_id`, or `session_in_live` where given: a
    folder of another session, which landing must refuse."""
    session = recipe.session_id if session_in_live is None else session_in_live
    folder = Path(directory) / str(RECORDING)
    folder.mkdir(parents=True, exist_ok=True)
    about = template()
    if about["format"] != FORMAT:
        raise ValueError(f"{TEMPLATE_PATH.name}: format {about['format']!r}, not {FORMAT}")

    rows = _rows(recipe, truth, drift_ppm)
    _edit(rows, recipe.xeyes_edits)
    rows.tofile(folder / about["rows"]["file"])

    first_lab_ns, last_lab_ns = int(rows["lab_ns"][0]), int(rows["lab_ns"][-1])
    true_s = (rows["mid_pc_ns"].astype(np.int64) - PC_OFFSET_NS) * 1e-9
    _exchanges(dtype_of(about["exchanges"]), float(true_s[0]), float(true_s[-1]), drift_ppm).tofile(
        folder / about["exchanges"]["file"])
    (folder / "events.jsonl").write_text(_events(first_lab_ns, last_lab_ns, int(rows["pulse"][-1])), encoding="utf-8")
    (folder / "settings.jsonl").write_text("", encoding="utf-8")

    rate = recipe.xeyes_rate_hz
    recording_id = f"{recipe.seed:08x}{rate:08x}"
    about.update({
        "recording": recording_id,
        "session": session,
        "animal": recipe.subject,
        "number": RECORDING,
        "opened_lab_ns": first_lab_ns,
        "rate_hz": float(rate),
        "storage": {"root": "synthetic", "path": f"{session}/{RECORDING}"},
    })
    for eye in EYES:
        camera = about["eyes"][eye]["camera"]
        camera["rate_hz"], camera["exposure_ms"] = float(rate), EXPOSURE_NS / 1e6
    condensed = about["video"]["condensed"]
    condensed["every_pulses"] = max(round(rate * condensed["every_ms"] / 1000), 1)
    condensed["audit_pulses"] = round(rate * condensed["audit_s"])
    about["closed"] = {
        "lab_ns": last_lab_ns,
        **{name: _sum(folder / name) for name in FILES},
        "rows": len(rows),
        "rows_lost": 0,
        "video_kept": "full",
    }
    (folder / "live.json").write_text(json.dumps(about, indent=1) + "\n", encoding="utf-8")

    recordings = {
        "format": RECORDINGS_FORMAT,
        "version": about["version"],
        "session": session,
        "lab_ns": last_lab_ns,
        "program": {"name": "wl-xpreproc synth", "version": None},
        "sums": "BLAKE3, its 32 bytes in hex, of each file's bytes as they lie: of video as it is stored, packed",
        "session_folder": f"synthetic/{session}/xeyes",
        "storage": {"root": "synthetic", "id": recording_id},
        "recordings": [{
            "number": RECORDING,
            "state": "whole",
            "why": None,
            "recording": recording_id,
            "closed": True,
            "session_files": {
                path.name: {"bytes": path.stat().st_size, "blake3": blake3_file(path)}
                for path in sorted(folder.iterdir()) if path.is_file()
            },
            "stored": {"path": about["storage"]["path"], "files": {}},
        }],
    }
    (Path(directory) / "recordings.json").write_text(json.dumps(recordings, indent=1) + "\n", encoding="utf-8")
