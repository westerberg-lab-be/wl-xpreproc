"""wl-xcon's calibration sample, end to end (design spec
`2026-12-13-eye-maps-per-rerun-design.md`, amendment 3's proof): its
calibration block, a task run, two drifts of the signal, a shift by hand and a
rerun of the dots whose new map is put in use, on its simulated eye, whose true
gaze is known. The record is wl-xcon's, byte for byte; the eye recording is
written here in OpenIris's format from the simulated eye's own raw signal
(`tests/fixtures/xcon/PROVENANCE.md`)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from tests.identities import new_animal

SAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "xcon" / "calibration-sample"
# The sample's raw signal is in arbitrary units (`optics.json`), about 0.0025 a
# degree; OpenIris's file holds pixels to four decimals, so it is scaled to
# about 20 a degree.
PX = 8000.0
# The first task trial on the rerun's map, version 6 (`trials.jsonl`).
NEW_MAP_TRIAL = 108


@pytest.fixture(scope="module")
def truth():
    with np.load(SAMPLE / "samples-60hz.npz") as held:
        return {name: held[name] for name in held.files}


@pytest.fixture(scope="module")
def landed(dj_conn, prefix, tmp_path_factory, truth):
    """The session landed and taken through the daemon; its key and folder."""
    from tests.schema.test_eye_populate import _land
    from wl_xsavefile import daemon
    from wl_xsavefile.synth import ohdpi
    from wl_xsavefile.synth.graft import GRAFT_RECIPE, graft, subject_of
    from wl_xsavefile.synth.recipe import SessionRecipe

    daemon.activate_all(prefix=prefix)
    session = new_animal().session()
    recipe = SessionRecipe.model_validate({
        **GRAFT_RECIPE.model_dump(), "systems": ("syncbox", "ohdpi"), "drift_ppm": 0.0,
        "system_drift_ppm": (), "subject": subject_of(SAMPLE / "xcon"), "session_id": session.session_id})

    def traces(recipe, drift_ppm=0.0, pixel_scale=1.0):
        t = np.arange(ohdpi.frame_count(recipe)) / ohdpi.OHDPI_FPS
        still = np.zeros(len(t))
        raw = {}
        for eye in ("left", "right"):
            for axis in (0, 1):
                values = truth[eye][:, axis]
                seen = np.isfinite(values)  # the rows the simulated tracker lost are bridged
                raw[eye, axis] = PX * np.interp(t - ohdpi.OHDPI_PRE_ROLL_S, (truth["at"] - _t0())[seen], values[seen])
        return ohdpi.EyeTraces(
            t=t, common_x=still + 500.0, common_y=still + 500.0,
            p1x_jitter_left=raw["left", 0], p1y_jitter_left=raw["left", 1],
            p1x_jitter_right=raw["right", 0], p1y_jitter_right=raw["right", 1],
            rot_x_left=still, rot_y_left=still, rot_x_right=still, rot_y_right=still)

    root = tmp_path_factory.mktemp("calibration-sample")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ohdpi, "eye_traces", traces)
        graft(SAMPLE / "xcon", root, recipe)
    key = _land(root, recipe, session.session_datetime, acquisition_systems=recipe.systems)
    daemon.run_once(prefix=prefix)
    return key, root / recipe.session_id


def _t0() -> float:
    """The rig's clock at the recording's zero: the record's first word."""
    with (SAMPLE / "xcon" / "words.jsonl").open(encoding="utf-8") as handle:
        return json.loads(handle.readline())["at"]


def _trial_start(words: list[dict], trial_number: int) -> float:
    """When the record's `TRIAL_START` with that number was strobed."""
    from wl_xsavefile.contracts.events import decode_stream
    from wl_xsavefile.events.assemble import assemble

    trials = assemble(decode_stream([(row["at"], row["word"]) for row in words])).trials
    (start_s,) = [trial.start_s for trial in trials if trial.trial_id == trial_number]
    return start_s - _t0()


def _off(landed, truth, side):
    """The gaze as every detector reads it less where the simulated eye
    looked, and when, over the rows it was still."""
    from wl_xsavefile.eye.detect.validity import DEFAULT_VALIDITY_PARAMS
    from wl_xsavefile.eye.span import eye_span
    from wl_xsavefile.schema import detect, eye

    key, session_dir = landed
    pieces = detect.eye_pieces(key, session_dir)
    parts = detect.mapped(pieces, detect.covered(pieces, eye_span(key, session_dir)),
                          eye.session_maps(key, side))
    gaze, _repaired = detect.session_gaze(pieces, parts, side, 500.0, DEFAULT_VALIDITY_PARAMS)
    times = eye.row_session_times(pieces[0].segment, pieces[0].piece.offsets())
    at = truth["at"] - _t0()
    looked = np.stack([np.interp(times, at, truth["looked"][:, axis]) for axis in (0, 1)], axis=1)
    moved = np.hypot(*np.gradient(looked, axis=0).T) * 500.0
    still = (moved < 1.0) & (times > at[0]) & (times < at[-1])
    return times[still], (gaze - looked)[still]


def test_the_block_and_the_rerun_are_two_maps_and_the_shift_is_none(landed):
    from wl_xsavefile.schema import eye

    key, _dir = landed
    at = [json.loads(line) for line in (SAMPLE / "xcon" / "words.jsonl").read_text(encoding="utf-8").splitlines()]
    log = [json.loads(line) for line in (SAMPLE / "xcon" / "eye_maps.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [row["row"] for row in log] == ["map", "map", "map", "map", "shift", "choice", "map"]
    for side in ("left", "right"):
        first, second = eye.session_maps(key, side)
        assert [entry.row["calibration_source"] for entry in (first, second)] == ["fitted", "fitted"]
        assert first.map_ != second.map_
        assert first.start_s is None and second.start_s == pytest.approx(_trial_start(at, NEW_MAP_TRIAL), abs=0.05)


def test_each_map_gives_the_simulated_eyes_true_gaze(landed, truth):
    """Before the signal first drifts and after the rerun, the median error is
    under 0.2 degrees. After the rerun the first map's would be 0.34, so the
    limit tells the two apart there; before the drift it would not (0.17
    against 0.18). Between, the gaze is off by the drift: the rig's
    shift is recorded and not applied (the requester's ruling of 2026-12-13)."""
    from wl_xsavefile.schema import eye

    first_drift, second_drift = json.loads((SAMPLE / "optics.json").read_text(encoding="utf-8"))["drift"]
    drifted_s, moved_s = (drift["at"] - _t0() for drift in (first_drift, second_drift))
    for side in ("left", "right"):
        new_s = eye.session_maps(landed[0], side)[1].start_s
        assert drifted_s < moved_s < new_s
        times, off = _off(landed, truth, side)
        for chosen in (times < drifted_s, times > new_s):
            assert np.median(np.hypot(*off[chosen].T)) < 0.2, side
        between = (times > drifted_s) & (times < moved_s)
        assert np.abs(np.median(off[between], axis=0) - first_drift["total_deg"]).max() < 0.35, side


def test_the_reruns_trials_are_of_no_condition(landed):
    """Its lines name no block and no condition, and nothing here is called
    by the word `None`."""
    from wl_xsavefile.events.rigtrials import read_rig_trials
    from wl_xsavefile.nwb.conditions import join, trial_columns
    from wl_xsavefile.schema import pipeline

    key, session_dir = landed
    named = (pipeline.trial.Block.Attribute & key & {"attribute_name": "block_type"}).to_arrays("attribute_value")
    assert len(named) and set(named) == {"session"}
    record = read_rig_trials(session_dir, key["subject"])
    trials = [{"trial_id": trial.number} for trial in record.trials]
    conditions, _settings = trial_columns(trials, join(trials, record)[0], {})
    assert {name for name, trial in zip(conditions, record.trials, strict=True) if trial.interlude} == {""}
    assert set(conditions) == {"", "session"}
