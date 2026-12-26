"""A wl-xeyes session end to end, at 500 and at 1000 a second (design spec
`2026-12-19-xeyes-reader-design.md`): the synthetic writer's session
(`synth/recipe.py`'s `xeyes` and `xeyes-1000`), its gaze held on four dots its
record names so it can be calibrated, landed by the watcher (`scan_once`) as
any session is, taken through the daemon, accepted as a canonical and built.

It is a test of the whole chain, as a demo is (the requester's ruling of
2026-11-14): a failure here is a finding about the code, never a reason to
change the fixture. Each session is the recipe's, with its trials in runs (a
canonical names runs) and its subject one no other test names; the watcher
dates every synthetic session at `SYNTH_EPOCH`."""

from __future__ import annotations

import pytest

from tests.identities import new_animal
from wl_xsavefile.contracts.paths import XEYES_SYSTEM

PROFILES = ("xeyes", "xeyes-1000")
EYES = ("left", "right")


@pytest.fixture(scope="module")
def daemon_module(dj_conn, prefix):
    from wl_xsavefile import daemon

    daemon.activate_all(prefix=prefix)
    return daemon


@pytest.fixture(scope="module")
def built(daemon_module, prefix, tmp_path_factory):
    """Each profile: `(recipe, outcome, key, build result)`, the sessions landed together and passed once, then
    each positioned, accepted and built. Deleted when the module ends."""
    from tests.schema.test_nwb_probes import _canonical, _position_each_probe
    from tests.schema.test_xeyes_calibration import HOLDS_PX, _true, _with_dots
    from wl_xsavefile.contracts.paths import SessionLayout
    from wl_xsavefile.ingest import watcher
    from wl_xsavefile.ingest.watcher import scan_once
    from wl_xsavefile.nwb.build import build
    from wl_xsavefile.schema import ingest, pipeline
    from wl_xsavefile.synth.recipe import RECIPES, SessionRecipe
    from wl_xsavefile.synth.session import generate_session

    targets = [_true(hold) for hold in HOLDS_PX]
    landed = {}
    for profile in PROFILES:
        base = SessionRecipe.model_validate(
            {**RECIPES[profile].model_dump(), "runs": True, "subject": new_animal().subject})
        recipe, code_words = _with_dots(base, targets, HOLDS_PX)
        root = tmp_path_factory.mktemp(f"xeyes-demo-{profile}")
        generate_session(root, recipe, code_words=code_words)
        layout = SessionLayout(root, recipe.session_id)
        # This machine's real free space, as `tests/conftest.py`'s per-test
        # `_healthy_scratch_by_default` sets it, which a module fixture runs before.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(watcher, "scratch_headroom", lambda path: (4000, True))
            outcome = scan_once(root, prefix=prefix).outcomes[str(layout.dir)]
        row = (ingest.Ingestion & {"session_dir": str(layout.dir)}).fetch1()
        landed[profile] = (recipe, outcome, {name: row[name] for name in pipeline.Session.primary_key})
    report = daemon_module.run_once(prefix=prefix)
    out = {}
    for profile, (recipe, outcome, key) in landed.items():
        _position_each_probe(daemon_module, prefix, key)
        activation = _canonical(daemon_module, prefix, key, f"{key['subject']}-xeyes-demo", [])
        out[profile] = (recipe, outcome, key, build(activation, tmp_path_factory.mktemp(f"xeyes-demo-nwb-{profile}")))
    yield out, report
    for _recipe, _outcome, key, _result in out.values():
        (pipeline.Session & key).delete(prompt=False)


def _one(built, profile):
    sessions, _report = built
    return sessions[profile]


@pytest.mark.parametrize("profile", PROFILES)
def test_it_lands_through_the_watcher(built, profile):
    from wl_xsavefile.ingest.watcher import Outcome
    from wl_xsavefile.schema import core

    _recipe, outcome, key, _result = _one(built, profile)
    assert outcome is Outcome.INGESTED
    assert XEYES_SYSTEM in (core.AcquisitionSystem & key).to_arrays("system").tolist()


def test_the_pass_reports_no_error_for_either_session(built):
    sessions, report = built
    subjects = [key["subject"] for _recipe, _outcome, key, _result in sessions.values()]
    assert [error for error in report["errors"] if any(subject in error for subject in subjects)] == []


@pytest.mark.parametrize("profile", PROFILES)
def test_it_is_timed_by_its_barcodes(built, profile):
    from wl_xsavefile.schema import core, timebase

    recipe, _outcome, key, _result = _one(built, profile)
    fit = (timebase.SystemTimebase & key & {"system": XEYES_SYSTEM}).fetch1()
    assert (fit["fit_status"], fit["time_source"]) == ("fitted", "barcode")
    assert fit["nominal_rate_hz"] == pytest.approx(recipe.xeyes_rate_hz)
    assert [row["segment_id"] for row in (core.Segment & key & {"system": XEYES_SYSTEM}).to_dicts()] == ["1/0"]


@pytest.mark.parametrize("profile", PROFILES)
def test_its_cross_check_is_within_the_bound(built, profile):
    from wl_xsavefile.schema import timebase

    recipe, _outcome, key, _result = _one(built, profile)
    (row,) = (timebase.XeyesCrossCheck & key).to_dicts()
    assert row["n_rows"] > 1 and row["within"] == 1
    assert row["bound_us"] == pytest.approx(1e6 / recipe.xeyes_rate_hz)
    assert 0 <= row["max_residual_us"] <= row["bound_us"]


@pytest.mark.parametrize("profile", PROFILES)
def test_it_is_calibrated_from_its_dots(built, profile):
    from wl_xsavefile.schema import eye

    _recipe, _outcome, key, _result = _one(built, profile)
    assert eye.eye_system(key) == XEYES_SYSTEM
    rows = {row["eye"]: row for row in (eye.EyeCalibration & key).to_dicts()}
    assert set(rows) == set(EYES)
    for row in rows.values():
        assert row["calibration_source"] == "fitted", row["reason"]
    coarse = {row["eye"]: row for row in (eye.CoarseCalibration & key).to_dicts()}
    assert set(coarse) == set(EYES)


@pytest.mark.parametrize("profile", PROFILES)
def test_it_is_masked_and_detected(built, profile):
    """Every mask and every detection of the session is computed, none refused: at 1000 a second too, where
    U'n'Eye reads each piece halved to the 500 a second it was trained at."""
    from wl_xsavefile.schema import detect

    _recipe, _outcome, key, _result = _one(built, profile)
    masks = (detect.EyeValidity & key).to_dicts()
    assert {row["eye"] for row in masks} == set(EYES)
    assert [(row["eye"], row["status"]) for row in masks if row["status"] != "computed"] == []
    coarse = (detect.CoarseValidity & key).to_dicts()
    assert {row["eye"] for row in coarse} == set(EYES)
    assert [(row["eye"], row["status"]) for row in coarse if row["status"] != "computed"] == []
    detections = (detect.EyeDetection & key).to_dicts()
    assert {row["trace"] for row in detections} == {*EYES, "conjunction"}
    assert [(row["trace"], row["paramset_type"], row["status"]) for row in detections
            if row["status"] != "computed"] == []


@pytest.mark.parametrize("profile", PROFILES)
def test_its_file_is_built_at_the_newest_layout(built, profile):
    """The file is written and matches its layout's declaration. Its one blocking finding is its start date: the
    watcher dates every synthetic session at `SYNTH_EPOCH`, which is in the future, and nwbinspector calls a future
    `session_start_time` critical (`synth/recipe.py`'s `rig_clock_shift_s` note), so the build marks it `invalid`.
    Anything else that blocks is a finding."""
    from wl_xsavefile.nwb.layout import LAYOUT
    from wl_xsavefile.nwb.read import layout_of
    from wl_xsavefile.nwb.read_layouts.declared import findings, load
    from wl_xsavefile.nwb.validate import blocks

    _recipe, _outcome, _key, result = _one(built, profile)
    assert result.status in ("written", "invalid"), result.reason
    assert result.path.is_file()
    assert [finding["check"] for finding in result.findings if blocks(finding)] in (
        [], ["check_session_start_time_future_date"])
    assert layout_of(result.path) == LAYOUT == 7
    assert findings(result.path, load(LAYOUT)) == []


@pytest.mark.parametrize("profile", PROFILES)
def test_it_is_listed_with_its_tracker(built, profile):
    from wl_xsavefile.listing.entry import session_entry

    _recipe, _outcome, key, _result = _one(built, profile)
    assert session_entry(key)["eye_system"] == XEYES_SYSTEM
