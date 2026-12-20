"""Synthetic sessions with wl-xeyes' folder (`synth/xeyes.py`), at 500 and 1000 a second.

The writer's session must read back through the reader (`eye/xeyes.py`), the barcode extractor and the landing
check with no note, no hole and no refusal. It writes one recording, `restarts` 0, no `absent`, and pulses rising
by 1: it never stands in for a golden that does not exist yet.
"""

from __future__ import annotations

import json
import zlib

import numpy as np
import pytest
from wl_sync.barcode import decode_edges

from tests.xeyes_goldens import GOLDEN
from wl_xpreproc.contracts.done import DoneMarker
from wl_xpreproc.contracts.paths import DONE_MARKER_FILENAME, OPENIRIS_SYSTEM, XEYES_SYSTEM
from wl_xpreproc.eye.xeyes import CLOCK_TRUSTED, LAB_IS_ARRIVAL, EYES, open_recording, read_xeyes
from wl_xpreproc.ingest.verify import _check_files
from wl_xpreproc.ingest.xeyes import check_xeyes
from wl_xpreproc.synth.ohdpi import eye_traces
from wl_xpreproc.synth.recipe import RECIPES, SessionRecipe
from wl_xpreproc.synth.session import generate_session
from wl_xpreproc.synth.xeyes import COARSE_OFFSET_PX, COARSE_SCALE, PIXEL_SCALE, PRE_ROLL_S, dtype_of_template
from wl_xpreproc.timebase.extract import extract_xeyes


def _xeyes_dir(root, recipe):
    return root / recipe.session_id / XEYES_SYSTEM


@pytest.mark.parametrize("profile", ["xeyes", "xeyes-1000"])
def test_the_reader_reads_the_writers_session_back(tmp_path, profile):
    recipe = RECIPES[profile]
    truth = generate_session(tmp_path, recipe)
    xeyes = _xeyes_dir(tmp_path, recipe)

    (recording,) = read_xeyes(xeyes)
    (piece,) = recording.pieces()
    assert piece.fs_hz == recipe.xeyes_rate_hz and piece.frame_gaps() == ()
    assert recording.notes() == []
    stream = extract_xeyes(xeyes / "1" / "0")
    assert {b.value for b in decode_edges(list(stream.edges))} == {v for v, _ in truth.barcodes}
    assert stream.gaps == () and stream.unknown_spans == () and stream.n_frames_missing == 0
    assert check_xeyes(xeyes, recipe.session_id) == (None, [])


def test_the_two_rates_are_two_profiles_of_one_session():
    eye, fast = RECIPES["xeyes"], RECIPES["xeyes-1000"]
    assert (eye.xeyes_rate_hz, fast.xeyes_rate_hz) == (500, 1000)
    assert XEYES_SYSTEM in eye.systems and OPENIRIS_SYSTEM not in eye.systems
    assert eye.systems == fast.systems
    assert eye.session_id != fast.session_id != RECIPES["eye"].session_id


def test_the_writers_columns_are_the_goldens():
    assert dtype_of_template() == open_recording(GOLDEN["500"] / "1").rows.dtype


@pytest.mark.parametrize("profile", ["xeyes", "xeyes-1000"])
def test_the_writer_states_every_column(tmp_path, profile):
    recipe = RECIPES[profile]
    generate_session(tmp_path, recipe)
    recording = open_recording(_xeyes_dir(tmp_path, recipe) / "1")
    rows = recording.rows
    n = len(rows)
    period_ns = 1_000_000_000 // recipe.xeyes_rate_hz

    assert recording.rate_hz == recipe.xeyes_rate_hz and recording.session == recipe.session_id
    assert recording.closed and recording.cut_bytes == 0
    # The header.
    assert np.array_equal(rows["pulse"], np.arange(n)) and np.array_equal(rows["box_pulse"], np.arange(n))
    for name in ("restarts", "settings", "gap", "box_apart_100ns", "reserved"):
        assert not np.asarray(rows[name]).any(), name
    assert set(np.unique(rows["run"])) == {1} and set(np.unique(rows["sent"])) == {1}
    assert set(np.unique(rows["sample_flags"])) == {1 | CLOCK_TRUSTED}
    assert not (rows["sample_flags"] & LAB_IS_ARRIVAL).any()
    assert set(np.unique(rows["barcode"])) == {0, 1}
    assert (np.diff(rows["sent_pc_ns"].astype(np.int64)) > 0).all()
    assert np.array_equal(rows["sent_ns"].astype(np.int64) - rows["mid_ns"].astype(np.int64), np.full(n, 2_000_000))
    assert np.array_equal(rows["sent_pc_ns"].astype(np.int64) - rows["mid_pc_ns"].astype(np.int64),
                          np.full(n, 2_000_000))
    assert set(np.unique(rows["mid_error_ns"])) == set(np.unique(rows["mid_pc_error_ns"])) == {300_000}
    assert set(np.unique(rows["lab_error_ns"])) == {1_000_000}
    assert recording.promised.all()
    # Each eye.
    for eye in EYES:
        assert np.array_equal(rows[f"{eye}_frame"], np.arange(n))
        assert (np.diff(rows[f"{eye}_camera_ns"].astype(np.int64)) == period_ns).all()
        assert (rows[f"{eye}_arrived_ns"].astype(np.int64) - rows["mid_pc_ns"].astype(np.int64) == 3_000_000).all()
        assert set(np.unique(rows[f"{eye}_came"])) == {1}
        for mark in ("fine_mark", "coarse_mark", "judged_fine_mark", "judged_coarse_mark"):
            assert not rows[f"{eye}_{mark}"].any(), mark
        for signal in ("fine", "coarse"):
            assert np.isfinite(rows[f"{eye}_{signal}_x"]).all() and np.isfinite(rows[f"{eye}_{signal}_y"]).all()
            assert np.isnan(rows[f"{eye}_refused_{signal}_x"]).all() and np.isnan(rows[f"{eye}_refused_{signal}_y"]).all()
        for k, axis in enumerate("xy"):
            expected = COARSE_SCALE * rows[f"{eye}_fine_{axis}"].astype(np.float64) + COARSE_OFFSET_PX[k]
            np.testing.assert_allclose(rows[f"{eye}_coarse_{axis}"], expected, atol=1e-4)
        found = [name for name in rows.dtype.names if name.startswith(f"{eye}_found_") and name != f"{eye}_found_rays"]
        assert found and all(np.isnan(rows[name]).all() for name in found)
        assert np.array_equal(rows[f"{eye}_barcode"], rows["barcode"])
    # wl-xeyes' own rules hold: no mark and its number disagree, no P46 row, nothing noted.
    (piece,) = recording.pieces()
    assert np.isfinite(piece.fine("left")).all() and np.isfinite(piece.coarse("right")).all()
    assert recording._exposures_after_arrival() is None
    assert recording.notes() == []


def test_fine_is_the_truths_p1_minus_p4(tmp_path):
    recipe = RECIPES["xeyes"]
    generate_session(tmp_path, recipe)
    rows = open_recording(_xeyes_dir(tmp_path, recipe) / "1").rows
    x, y = eye_traces(recipe, recipe.drift_ppm, pixel_scale=PIXEL_SCALE).left_p1_minus_p4()

    assert len(rows) == len(x)
    np.testing.assert_allclose(rows["left_fine_x"], x, rtol=0, atol=1e-4)
    np.testing.assert_allclose(rows["left_fine_y"], y, rtol=0, atol=1e-4)
    assert not np.allclose(rows["left_fine_x"], rows["right_fine_x"]), "the two eyes are two eyes"


@pytest.mark.parametrize("profile", ["xeyes", "xeyes-1000"])
def test_a_held_fixation_is_as_quiet_as_a_dual_purkinje_trackers(tmp_path, profile):
    """The review of task 14 (I2): a still eye's P1 - P4, per axis, moves about 0.1 px from one image to the next,
    a few hundredths of a degree at the 0.25 deg a pixel wl-xeyes' sessions are calibrated at
    (`tests/schema/test_xeyes_calibration.py`'s `TRUE_X`), as OpenIris's synthetic eye does at its own scale.
    OpenIris's 6 px of P1 jitter there was 1.5 deg, every image a saccade: noise, not an eye. And the free eye
    sweeps no more than a degree or so, as OpenIris's does in degrees, not 10."""
    from wl_xpreproc.synth.recipe import EyeFixationSpec

    start_s, end_s = 2.0, 3.0
    recipe = RECIPES[profile].model_copy(update={"eye_fixations": (
        EyeFixationSpec(start_s=start_s, end_s=end_s, x_px=10.0, y_px=-5.0),)})
    generate_session(tmp_path, recipe)
    rows = open_recording(_xeyes_dir(tmp_path, recipe) / "1").rows
    rate = recipe.xeyes_rate_hz
    held = slice(int((start_s + 0.1 + PRE_ROLL_S) * rate), int((end_s - 0.1 + PRE_ROLL_S) * rate))

    for eye in EYES:
        for axis in "xy":
            step = np.diff(rows[f"{eye}_fine_{axis}"][held].astype(float))
            noise_px = float(np.std(step) / np.sqrt(2))
            # At 1000 a second each image is half interpolated from the truth's 500, so its steps are smaller.
            assert 0.04 < noise_px < 0.2, (eye, axis, noise_px)
            assert noise_px * 0.25 < 0.05, "a few hundredths of a degree"
    free = slice(int((0.2 + PRE_ROLL_S) * rate), int((start_s - 0.2 + PRE_ROLL_S) * rate))
    assert np.ptp(rows["left_fine_x"][free]) * 0.25 < 1.0, "the free eye sweeps no more than a degree"


def test_edits_are_written_before_done(tmp_path):
    recipe = RECIPES["xeyes"].model_copy(update={"xeyes_edits": (("left_judged_fine_mark", 100, 101, 3),)})
    generate_session(tmp_path, recipe)
    xeyes = _xeyes_dir(tmp_path, recipe)

    marker = DoneMarker.from_yaml((xeyes / DONE_MARKER_FILENAME).read_text(encoding="utf-8"))
    mismatches: list = []
    _check_files(XEYES_SYSTEM, xeyes, marker, mismatches)
    assert mismatches == []
    assert {entry.path for entry in marker.files} >= {"recordings.json", "1/live.json", "1/live.bin"}

    recording = open_recording(xeyes / "1")
    assert recording.rows["left_judged_fine_mark"][99:102].tolist() == [0, 3, 0]
    live_bin = (xeyes / "1" / "live.bin").read_bytes()
    assert recording.about["closed"]["live.bin"] == {"bytes": len(live_bin), "crc32": f"0x{zlib.crc32(live_bin):08x}"}
    listed = json.loads((xeyes / "recordings.json").read_text(encoding="utf-8"))["recordings"][0]["session_files"]
    assert listed["live.bin"]["bytes"] == len(live_bin)


def test_an_edit_needs_the_xeyes_system():
    with pytest.raises(ValueError, match="xeyes_edits"):
        SessionRecipe(**{**RECIPES["eye"].model_dump(), "xeyes_edits": (("left_fine_mark", 0, 1, 5),)})


def test_an_edit_outside_the_rows_or_of_no_column_is_refused(tmp_path):
    for edit, words in ((("left_fine_mark", 0, 10**9, 5), "rows"), (("left_nothing", 0, 1, 5), "column")):
        recipe = RECIPES["xeyes"].model_copy(update={"xeyes_edits": (edit,)})
        with pytest.raises(ValueError, match=words):
            generate_session(tmp_path / words, recipe)


def test_the_session_in_live_json_can_be_another(tmp_path):
    from wl_xpreproc.synth.timeline import build_timeline
    from wl_xpreproc.synth.xeyes import write_xeyes

    recipe = RECIPES["xeyes"]
    xeyes = tmp_path / XEYES_SYSTEM
    xeyes.mkdir()
    write_xeyes(xeyes, recipe, build_timeline(recipe), drift_ppm=recipe.drift_ppm, session_in_live="2027-01-14_02")

    assert open_recording(xeyes / "1").session == "2027-01-14_02"
    assert json.loads((xeyes / "recordings.json").read_text(encoding="utf-8"))["session"] == "2027-01-14_02"


@pytest.mark.parametrize("rate", [500, 1000])
def test_the_clocks_date_the_middle_of_the_exposure(tmp_path, rate):
    """`mid_ns`, `mid_pc_ns` and `lab_ns` are the middle of the exposure (X:166, X:168, X:170); `camera_ns` is
    its start (X:190), as is the barcode's reading (`read_at` 0). On the camera's own clock the middle is
    `camera_ns + exposure_ns / 2` (X:262), and the rig's clock is the camera's, offset."""
    from wl_xpreproc.synth.recipe import SYNTH_EPOCH
    from wl_xpreproc.synth.timeline import build_timeline
    from wl_xpreproc.synth.xeyes import PC_OFFSET_NS, PRE_ROLL_S, RIG_OFFSET_S, write_xeyes

    drift_ppm = 50.0
    recipe = RECIPES["xeyes"].model_copy(update={"xeyes_rate_hz": rate})
    xeyes = tmp_path / XEYES_SYSTEM
    xeyes.mkdir()
    write_xeyes(xeyes, recipe, build_timeline(recipe), drift_ppm=drift_ppm)
    rows = open_recording(xeyes / "1").rows
    mid, pc, lab = (rows[name].astype(np.int64) for name in ("mid_ns", "mid_pc_ns", "lab_ns"))

    for eye in EYES:
        start = rows[f"{eye}_camera_ns"].astype(np.int64)
        half = rows[f"{eye}_exposure_ns"].astype(np.int64) // 2
        assert half.min() > 0
        offset_ns = round((RIG_OFFSET_S - PRE_ROLL_S) * 1e9)
        assert np.abs(mid - start - offset_ns - half).max() <= 1
        assert (rows[f"{eye}_arrived_ns"].astype(np.int64) > pc).all()  # P46: arrived after the middle
    assert np.array_equal(lab - round(SYNTH_EPOCH.timestamp()) * 1_000_000_000, pc - PC_OFFSET_NS)
    # The rig's clock runs at (1 + drift) against true time, which this PC's clock keeps.
    rate_against_true = (mid[-1] - mid[0]) / (pc[-1] - pc[0])
    assert abs(rate_against_true - (1 + drift_ppm * 1e-6)) < 1e-9
    # The middle is not the start: true time at the middle, on this PC's clock, is half an exposure after
    # the start's.
    true_start_ns = (rows["left_camera_ns"].astype(np.int64) - round(PRE_ROLL_S * 1e9)) / (1 + drift_ppm * 1e-6)
    np.testing.assert_allclose(pc - PC_OFFSET_NS - true_start_ns, 500_000 / (1 + drift_ppm * 1e-6), atol=1.0)
