"""Eye calibration and eye quality read the session's own tracker (design spec 2026-12-19-xeyes-reader-design.md
sections 5 and 8).

A session's tracker is whichever eye folder holds data (`schema.eye.eye_system`), never which
`core.AcquisitionSystem` rows it has. An xeyes session is calibrated from its dots by the same fit as OpenIris's,
takes no online map from wl-xcon until wl-xcon states what its map is fitted to, and never borrows a map from a
session of the other tracker. Every session here is generated with its fixation codes in its recording, landed,
and taken through the daemon.
"""

from __future__ import annotations

import datetime
import json
import shutil

import numpy as np
import pytest

from tests.identities import new_animal
from tests.xeyes_goldens import GOLDEN
from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM

TRIAL_S = 3.0
N_TRIALS = 4
EYES = ("left", "right")
# Raw P1 - P4 positions the gaze is held at, one per trial, and the known map from them to the targets: each
# component (constant, dx, dy).
HOLDS_PX = ((-30.0, -20.0), (30.0, -20.0), (-30.0, 20.0), (25.0, 25.0))
TRUE_X = (1.0, 0.25, 0.02)
TRUE_Y = (-0.5, -0.01, 0.3)
# Blinks written into the left eye's rows of the `blinks` session, at 500 a second: three, each 50 rows, far more
# than `schema.eye.BLINK_MERGE_S` apart.
BLINK_ROWS = ((1000, 1050), (2000, 2050), (3000, 3050))


def _true(raw) -> tuple[float, float]:
    dx, dy = raw
    return (TRUE_X[0] + TRUE_X[1] * dx + TRUE_X[2] * dy, TRUE_Y[0] + TRUE_Y[1] * dx + TRUE_Y[2] * dy)


def _with_dots(recipe, targets, holds=()):
    """`recipe` with its gaze held at `holds` over each trial's window, and the code words that name `targets` as
    that window's fixation point: the recipe, and the words its recording carries."""
    from tests.schema.test_eye_populate import _fixation_words
    from wl_xsavefile.synth.recipe import EyeFixationSpec
    from wl_xsavefile.synth.timeline import build_timeline

    (block,) = recipe.blocks
    assert (block.n_trials, block.trial_duration_s) == (N_TRIALS, TRIAL_S)
    recipe = recipe.model_copy(update={"eye_fixations": tuple(
        EyeFixationSpec(start_s=k * TRIAL_S + 1.15, end_s=k * TRIAL_S + 1.85, x_px=x, y_px=y)
        for k, (x, y) in enumerate(holds))})
    extra = [word for k, target in enumerate(targets) for word in _fixation_words(k * TRIAL_S + 1.0, target)]
    return recipe, tuple(sorted((*build_timeline(recipe).code_words, *extra), key=lambda pair: pair[0]))


def _write_recordings_json(xeyes) -> None:
    """An `xeyes/` folder holding no recording: number 1 missing, number 2 an empty folder."""
    (xeyes / "2").mkdir(parents=True)
    (xeyes / "recordings.json").write_text(json.dumps({
        "format": "xeyes-recordings", "version": 0, "session": None,
        "recordings": [
            {"number": 1, "state": "missing", "why": "no folder of that number"},
            {"number": 2, "state": "empty", "why": "its program stopped before the recording began"},
        ],
    }), encoding="utf-8")


class _Sessions(dict):
    report: dict
    second_report: dict

    def key(self, name):
        return self[name][0]

    def session_dir(self, name):
        return self[name][1]


@pytest.fixture(scope="module")
def sessions(dj_conn, prefix, tmp_path_factory):
    """Each session by name, `(key, session_dir)`:

    - `xeyes`, `xeyes-1000`: the recipes, the gaze held at `HOLDS_PX`, the dots at their known map;
    - `online_xeyes`, `online_openiris`: one central dot each trial, so the fit is refused, and wl-xcon's
      per-eye map in `xcon/`, a constant one that validates whatever the gaze;
    - `blinks`: the xeyes recipe with `BLINK_ROWS` marked as blinks in the left eye;
    - `carry_source`: an OpenIris session, fitted, that day; `carry_dest`: an xeyes session of the same animal,
      later that day, with one dot (its own fit refused), landed and populated after the first pass;
    - `empty_xeyes`: OpenIris's session, under the sync box alone with its trials in one run, beside an `xeyes/`
      folder whose recordings are missing or empty, landed by the watcher;
    - `declared_empty_xeyes`: a wl-xeyes session, no OpenIris folder, whose `xeyes/` folder is that one: landed
      with its `AcquisitionSystem` row, as a declared device that recorded nothing;
    - `vanishing`: an OpenIris session, fitted, whose folder a test then moves away;
    - `reclaimed_source`: an OpenIris session, fitted, whose folder is moved away after the first pass, as a
      reclaim leaves it; `reclaimed_dest`: an OpenIris session of the same animal, later that day, with one dot,
      landed and populated after the first pass. The folder is put back after the second.

    Deleted afterwards."""
    from wl_xsavefile import daemon
    from wl_xsavefile.ingest import watcher
    from wl_xsavefile.ingest.watcher import Outcome, scan_once
    from wl_xsavefile.schema import ingest, pipeline
    from wl_xsavefile.synth.recipe import RECIPES
    from wl_xsavefile.synth.session import generate_session

    from tests.schema.test_eye_populate import _land, _write_per_eye_xcon_log

    daemon.activate_all(prefix=prefix)
    landed = _Sessions()

    def land(name, recipe, code_words=None, session=None, after=None):
        session = session or new_animal().session()
        recipe = recipe.model_copy(update={"subject": session.subject, "session_id": session.session_id})
        root = tmp_path_factory.mktemp(name.replace("-", "_"))
        generate_session(root, recipe, code_words=code_words)
        session_dir = root / recipe.session_id
        if after is not None:
            after(session_dir)
        key = _land(root, recipe, session.session_datetime, acquisition_systems=recipe.systems)
        landed[name] = (key, session_dir)

    targets = [_true(hold) for hold in HOLDS_PX]
    for profile in ("xeyes", "xeyes-1000"):
        land(profile, *_with_dots(RECIPES[profile], targets, HOLDS_PX))
    central = [(0.0, 0.0)] * N_TRIALS

    def xcon_map(session_dir):
        _write_per_eye_xcon_log(session_dir, left=True, right=True)

    land("online_xeyes", *_with_dots(RECIPES["xeyes"], central), after=xcon_map)
    land("online_openiris", *_with_dots(RECIPES["eye"], central), after=xcon_map)
    edits = tuple((f"left_{column}", start, stop, value) for start, stop in BLINK_ROWS
                  for column, value in (("fine_mark", 1), ("judged_fine_mark", 1),
                                        ("fine_x", np.nan), ("fine_y", np.nan)))
    land("blinks", RECIPES["xeyes"].model_copy(update={"xeyes_edits": edits}))
    animal = new_animal()
    first = animal.session()
    land("carry_source", *_with_dots(RECIPES["eye"], targets, HOLDS_PX), session=first)

    # Through the watcher: an `xeyes/` folder written before the session lands, holding no recording.
    # Under the sync box alone, its trials in one run, so it can be published (`frozen_cases.xeyes_session`).
    base = RECIPES["eye"].model_copy(update={"systems": ("syncbox", OPENIRIS_SYSTEM), "runs": True})
    recipe, code_words = _with_dots(base, targets, HOLDS_PX)
    recipe = recipe.model_copy(update={"subject": new_animal().subject})
    root = tmp_path_factory.mktemp("empty_xeyes")
    generate_session(root, recipe, code_words=code_words)
    session_dir = root / recipe.session_id
    _write_recordings_json(session_dir / XEYES_SYSTEM)
    with pytest.MonkeyPatch.context() as patch:
        # `tests/conftest.py`'s `_healthy_scratch_by_default`, which is per test and so not yet in force here.
        patch.setattr(watcher, "scratch_headroom", lambda path: (4000, True))
        assert scan_once(root, prefix=prefix).outcomes[str(session_dir)] is Outcome.INGESTED
    row = (ingest.Ingestion & {"session_dir": str(session_dir)}).fetch1()
    landed["empty_xeyes"] = ({name: row[name] for name in pipeline.Session.primary_key}, session_dir)

    def emptied(session_dir):
        shutil.rmtree(session_dir / XEYES_SYSTEM / "1")
        _write_recordings_json(session_dir / XEYES_SYSTEM)

    land("declared_empty_xeyes", RECIPES["xeyes"].model_copy(update={"systems": ("syncbox", XEYES_SYSTEM)}),
         after=emptied)
    land("vanishing", *_with_dots(RECIPES["eye"], targets, HOLDS_PX))
    reclaimed = new_animal()
    reclaimed_first = reclaimed.session()
    land("reclaimed_source", *_with_dots(RECIPES["eye"], targets, HOLDS_PX), session=reclaimed_first)

    landed.report = daemon.run_once(prefix=prefix)

    hold = (10.0, -5.0)
    land("carry_dest", *_with_dots(RECIPES["xeyes"], [_true(hold)], [hold]),
         session=animal.session(on=first.date))
    land("reclaimed_dest", *_with_dots(RECIPES["eye"], [_true(hold)], [hold]),
         session=reclaimed.session(on=reclaimed_first.date))
    source_dir = landed.session_dir("reclaimed_source")
    source_dir.rename(source_dir.with_name(source_dir.name + ".gone"))
    try:
        landed.second_report = daemon.run_once(prefix=prefix)
    finally:
        source_dir.with_name(source_dir.name + ".gone").rename(source_dir)
    yield landed
    for key, _session_dir in landed.values():
        (pipeline.Session & key).delete(prompt=False)


def _eye_errors(report: dict) -> list[str]:
    return [error for error in report["errors"] if "EyeCalibration" in error or "EyeQuality" in error]


def _calibration(key) -> dict[str, dict]:
    from wl_xsavefile.schema import eye

    return {row["eye"]: row for row in (eye.EyeCalibration & key).to_dicts()}


@pytest.mark.parametrize("profile", ["xeyes", "xeyes-1000"])
def test_an_xeyes_session_calibrates_from_its_dots(sessions, profile):
    """Section 8: `fine` is calibrated by the existing fit from the dots, and the map found is the one the dots
    were placed by (the left eye's: the right eye's gaze is the left's, offset)."""
    from wl_xsavefile.schema import eye

    key = sessions.key(profile)
    assert not _eye_errors(sessions.report)
    assert eye.eye_system(key) == XEYES_SYSTEM
    rows = _calibration(key)
    assert set(rows) == set(EYES)
    for row in rows.values():
        assert row["calibration_source"] == "fitted", row["reason"]
        assert row["n_points"] == N_TRIALS
        assert row["reason"] == ""
    left = rows["left"]
    assert (left["gx_const"], left["gx_dx"], left["gx_dy"]) == pytest.approx(TRUE_X, abs=0.02)
    assert (left["gy_const"], left["gy_dx"], left["gy_dy"]) == pytest.approx(TRUE_Y, abs=0.02)
    # The same gaze truth (the recipes share a seed) and the same dots, through OpenIris: a fit at least as good.
    # wl-xeyes' noise is drawn at its own pixel (`synth/xeyes.py::PIXEL_SCALE`), a fiftieth of OpenIris's under
    # this map, so its error is a few thousandths of a degree.
    openiris = _calibration(sessions.key("empty_xeyes"))["left"]
    assert left["validation_error_deg"] <= openiris["validation_error_deg"]
    assert left["validation_error_deg"] < 0.01


def test_an_xeyes_session_never_takes_wl_xcons_online_map(sessions):
    """Section 8: wl-xcon's map is used for an xeyes session only once wl-xcon states that it is fitted to `fine`
    in camera pixels, per eye. The same dots and the same map give an OpenIris session `online`."""
    assert not _eye_errors(sessions.report)
    for row in _calibration(sessions.key("online_openiris")).values():
        assert row["calibration_source"] == "online"
    rows = _calibration(sessions.key("online_xeyes"))
    assert set(rows) == set(EYES)
    for row in rows.values():
        assert row["calibration_source"] == "refused"
        assert "no fallback map validated" in row["reason"]


def test_a_map_is_never_carried_across_trackers(sessions):
    """Section 8: the carry-forward also requires the same eye system. The OpenIris session's fitted map would
    carry to the xeyes session's one dot, and is not taken."""
    from wl_xsavefile.eye.calibration import CalibrationSource, resolve_calibration
    from wl_xsavefile.schema import eye

    source, dest = sessions.key("carry_source"), sessions.key("carry_dest")
    assert not _eye_errors(sessions.second_report)
    assert eye.eye_system(source) == OPENIRIS_SYSTEM and eye.eye_system(dest) == XEYES_SYSTEM
    assert _calibration(source)["left"]["calibration_source"] == "fitted"
    row = _calibration(dest)["left"]
    assert row["calibration_source"] == "refused" and row["carried_from_session_datetime"] is None
    assert row["n_points"] == 1

    # Only the tracker keeps it out: among OpenIris sessions the map is the candidate, and it validates.
    assert eye._best_carry_forward_candidate("left", dest, XEYES_SYSTEM) is None
    when, borrowed = eye._best_carry_forward_candidate("left", dest, OPENIRIS_SYSTEM)
    assert when == source["session_datetime"]
    hold = (10.0, -5.0)
    chosen = resolve_calibration(np.array([hold]), np.array([_true(hold)]), None, (borrowed, when.isoformat()))
    assert chosen.source is CalibrationSource.CARRIED_FORWARD


def test_a_fitted_map_is_carried_from_a_session_whose_folder_is_gone(sessions):
    """The carry-forward decides a candidate's tracker from its `core.Segment` pieces, never its folder: an
    OpenIris session whose scratch copy is gone (as a reclaim leaves it) still lends its fitted map to a later
    OpenIris session of that day that needs one, as it always did."""
    source, dest = sessions.key("reclaimed_source"), sessions.key("reclaimed_dest")
    assert not _eye_errors(sessions.second_report)
    assert _calibration(source)["left"]["calibration_source"] == "fitted"
    row = _calibration(dest)["left"]
    assert row["calibration_source"] == "carried_forward", row["reason"]
    assert row["carried_from_session_datetime"] == source["session_datetime"]


def test_a_gone_folder_with_segments_raises_and_writes_no_calibration(sessions):
    """With its folder moved away (an unmounted share, a moved scratch root), a session whose `core.Segment` has
    its pieces is never refused as having no recording: that would be false, and kept for good. `make()` raises,
    as `EyeQuality.make()` does, and writes nothing."""
    from wl_xsavefile.schema import core, eye

    key, session_dir = sessions.key("vanishing"), sessions.session_dir("vanishing")
    assert len(core.Segment & key & {"system": OPENIRIS_SYSTEM}) == 1
    (eye.EyeCalibration & key).delete(prompt=False)
    gone = session_dir.with_name(session_dir.name + ".gone")
    session_dir.rename(gone)
    try:
        assert eye.eye_system(key) is None
        with pytest.raises(ValueError, match="core.Segment has its pieces"):
            eye.EyeCalibration.populate(key)
        assert len(eye.EyeCalibration & key) == 0
    finally:
        gone.rename(session_dir)


def test_an_empty_xeyes_folder_beside_openiris_data_is_openiris(sessions):
    """Review Focus 2: landing gives the empty `xeyes/` an `AcquisitionSystem` row, and the session's tracker is
    still OpenIris, whose data it has. It calibrates, and its quality is OpenIris's."""
    from wl_xsavefile.schema import core, eye

    key = sessions.key("empty_xeyes")
    assert not _eye_errors(sessions.report)
    assert len(core.AcquisitionSystem & key & {"system": XEYES_SYSTEM}) == 1
    assert eye.eye_system(key) == OPENIRIS_SYSTEM
    rows = _calibration(key)
    assert set(rows) == set(EYES)
    for row in rows.values():
        assert row["calibration_source"] == "fitted", row["reason"]
    assert len(eye.EyeQuality & key) == 2


def test_an_empty_xeyes_folder_beside_openiris_data_holds_no_session_back(sessions, prefix, tmp_path_factory):
    """The final review's I1: the empty `xeyes/` has an `AcquisitionSystem` row and no recording, but it is no
    failure: the session's tracker is OpenIris, so wl-xeyes is left out, its tier comes from the other systems,
    and its file builds. Its one blocking finding is its start date, as in `test_nwb_xeyes_demo.py`: the watcher
    dates every synthetic session at `SYNTH_EPOCH`, in the future, and nwbinspector calls that critical."""
    from tests.schema.test_nwb_build import _montage, _request
    from wl_xsavefile import daemon
    from wl_xsavefile.nwb.build import build
    from wl_xsavefile.nwb.validate import blocks
    from wl_xsavefile.responder.jobs import accept
    from wl_xsavefile.schema import core, timebase

    key = sessions.key("empty_xeyes")
    assert (timebase.SystemTimebase & key & {"system": XEYES_SYSTEM}).fetch1("fit_status") == "no_recording"
    assert (timebase.TimingProvenance & key).fetch1("tier") != "D"
    runs = [{"run_number": row["run_number"], "start_s": row["run_start_time"], "end_s": row["run_stop_time"],
             "works_run_id": f"wr-{row['run_number']}"}
            for row in (core.Run & key).to_dicts(order_by="run_number")]
    assert runs
    activation = accept(_request(key, f"{key['subject']}-empty-xeyes", _montage(runs), runs), prefix=prefix)
    daemon.run_once(prefix=prefix)
    result = build(activation, tmp_path_factory.mktemp("empty-xeyes-nwb"))
    assert result.status in ("written", "invalid"), result.reason
    assert result.path.is_file()
    assert [finding["check"] for finding in result.findings if blocks(finding)] in (
        [], ["check_session_start_time_future_date"])


def test_a_declared_xeyes_that_recorded_nothing_holds_the_session_at_tier_d(sessions):
    """The final review's I1, the other side: with no other eye tracker, a declared wl-xeyes that recorded
    nothing is a failure, as any declared device that recorded nothing is, until a person waives it."""
    from wl_xsavefile.schema import eye, timebase

    key = sessions.key("declared_empty_xeyes")
    assert eye.eye_system(key) is None
    assert (timebase.SystemTimebase & key & {"system": XEYES_SYSTEM}).fetch1("fit_status") == "no_recording"
    assert (timebase.TimingProvenance & key).fetch1("tier") == "D"


def test_eye_quality_counts_an_xeyes_sessions_blinks(sessions):
    """`EyeQuality` reads the piece's `loss`: wl-xeyes' judged marks. Three blinks in the left eye, none in the
    right."""
    from wl_xsavefile.schema import core, eye

    key = sessions.key("blinks")
    assert not _eye_errors(sessions.report)
    segment = (core.Segment & key & {"system": XEYES_SYSTEM}).fetch1()
    rows = {row["eye"]: row for row in (eye.EyeQuality & key).to_dicts()}
    blinked = sum(stop - start for start, stop in BLINK_ROWS)
    duration_s = segment["end_s"] - segment["start_s"]
    assert rows["left"]["blink_rate_hz"] == pytest.approx(len(BLINK_ROWS) / duration_s)
    assert rows["left"]["tracking_loss_fraction"] == pytest.approx(blinked / segment["n_samples"])
    assert (rows["right"]["blink_rate_hz"], rows["right"]["tracking_loss_fraction"]) == (0.0, 0.0)


# --- Which tracker, without the daemon ------------------------------------------------------------------------------


@pytest.fixture
def both_folders(dj_conn, prefix, tmp_path):
    """A hand-landed session whose folder holds OpenIris's recording and a wl-xeyes recording: what landing refuses
    unless a person landed it without one of them. Its key."""
    from wl_xsavefile import daemon
    from wl_xsavefile.schema import ingest, pipeline
    from wl_xsavefile.synth.ohdpi import write_ohdpi
    from wl_xsavefile.synth.recipe import RECIPES
    from wl_xsavefile.synth.timeline import build_timeline

    from tests.schema.test_eye_populate import _land

    daemon.activate_all(prefix=prefix)
    session = new_animal().session()
    recipe = RECIPES["eye"].model_copy(update={"subject": session.subject, "session_id": session.session_id})
    session_dir = tmp_path / recipe.session_id
    (session_dir / OPENIRIS_SYSTEM).mkdir(parents=True)
    write_ohdpi(session_dir / OPENIRIS_SYSTEM, recipe, build_timeline(recipe))
    shutil.copytree(GOLDEN["500"] / "1", session_dir / XEYES_SYSTEM / "1")
    key = _land(tmp_path, recipe, session.session_datetime, acquisition_systems=(OPENIRIS_SYSTEM,))
    yield key
    (ingest.LandedWithout & key).delete(prompt=False)
    (pipeline.Session & key).delete(prompt=False)


def _waive(key: dict, system: str) -> None:
    from wl_xsavefile.schema import ingest

    ingest.LandedWithout.insert1({**key, "system": system, "actor": "test", "reason": "its transfer never finished",
                                  "recorded_at": datetime.datetime(2026, 1, 1), "session_dir": ""})


def test_a_system_landed_without_is_no_data(both_folders):
    """The controller's ruling, and landing's own rule (`ingest/watcher.py`): an xeyes folder a person landed the
    session without holds partial files, and is no xeyes data. Neither is a waived OpenIris folder."""
    from wl_xsavefile.schema import eye

    _waive(both_folders, XEYES_SYSTEM)
    assert eye.eye_system(both_folders) == OPENIRIS_SYSTEM
    _waive(both_folders, OPENIRIS_SYSTEM)
    assert eye.eye_system(both_folders) is None


def test_both_folders_with_data_are_never_chosen_between(both_folders):
    """Landing refuses such a session, so a landed one is a fault (the disk could not say, for one): never a
    guess, which would be stored for good."""
    from wl_xsavefile.schema import eye

    with pytest.raises(ValueError, match="both eye trackers"):
        eye.eye_system(both_folders)


def test_a_session_that_never_landed_has_no_tracker(dj_conn, prefix):
    from wl_xsavefile import daemon
    from wl_xsavefile.schema import eye

    daemon.activate_all(prefix=prefix)
    assert eye.eye_system({"subject": new_animal().subject, "session_datetime": datetime.datetime(2025, 1, 1)}) is None
