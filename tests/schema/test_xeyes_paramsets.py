"""wl-xeyes' durations in ms, in paramsets of its own; OpenIris's unchanged (design spec
`2026-12-19-xeyes-reader-design.md` section 8, amendment 15.3).

A stage pairs a session only with the paramsets of its own eye system, read from `core.Segment`, and counts each
duration in samples at the piece's rate (`durations.at_rate`). OpenIris's defaults keep today's dicts, so their
hashes, pinned here as `main` computed them, do not change and nothing OpenIris produced is recomputed. Every
session here is generated with its fixation codes and dots in its recording, landed, and taken through the daemon.
"""

from __future__ import annotations

from dataclasses import asdict

import pytest

from tests.schema.test_xeyes_calibration import HOLDS_PX, _true, _with_dots
from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM

EYES = ("left", "right")
TRACES = ("left", "right", "conjunction")

#: `content_hash` of each OpenIris default paramset, computed at this branch's merge base with `main` (321ade0f):
#: `asdict(DEFAULT_VALIDITY_PARAMS)` and each `_eye_detection_params(detector)`.
MAINS_HASHES = {
    "eye_validity": "c0265a7700cff9643951917d95a4e9ae",
    "engbert_kliegl": "40a436ddbb196ea724c7a3c6134513b3",
    "otero_millan": "b2c35ff2304084dd61386dc1fa56b2fb",
    "nystrom_holmqvist": "bcffb56e8cf60f2fbb5c5cd4a9e87a81",
    "remodnav": "54a8406266b9a5d0a791b3fb50ad5e9c",
    "nslr": "27c9d9211500bd73d229543228316fb7",
    "bmd": "65e39af347568ff949f89cc831d773e2",
    "uneye": "dc82cdb9f1641239c4a1d684676ff9f6",
}


def ohdpi_defaults() -> dict[str, dict]:
    """OpenIris's default paramset dicts by name, as this branch builds them."""
    from wl_xsavefile.eye.detect.registry import DETECTORS
    from wl_xsavefile.eye.detect.validity import DEFAULT_VALIDITY_PARAMS
    from wl_xsavefile.schema.detect import _eye_detection_params, default_detection_params, default_validity_params

    assert default_validity_params() == default_validity_params(OPENIRIS_SYSTEM) == asdict(DEFAULT_VALIDITY_PARAMS)
    for detector in DETECTORS.values():
        assert default_detection_params(detector) == _eye_detection_params(detector)
    return {"eye_validity": default_validity_params(OPENIRIS_SYSTEM),
            **{name: default_detection_params(detector, OPENIRIS_SYSTEM) for name, detector in DETECTORS.items()}}


def test_openiris_default_paramset_hashes_are_unchanged():
    from wl_xsavefile.schema.paramset import content_hash

    assert {name: content_hash(params) for name, params in ohdpi_defaults().items()} == MAINS_HASHES


def test_wl_xeyes_defaults_are_openiris_in_ms():
    from wl_xsavefile.eye.detect.durations import for_xeyes
    from wl_xsavefile.eye.detect.registry import DETECTORS
    from wl_xsavefile.schema.detect import default_detection_params, default_validity_params

    assert default_validity_params(XEYES_SYSTEM) == for_xeyes(default_validity_params(OPENIRIS_SYSTEM))
    for detector in DETECTORS.values():
        assert default_detection_params(detector, XEYES_SYSTEM) == for_xeyes(default_detection_params(detector))


class _Spies:
    """What the daemon's pass handed three functions: the rate each U'n'Eye network was built at; each mask's
    rate and the two durations it counted in samples; and each eye system and rate the event tolerance was asked
    at, with its answer."""

    def __init__(self):
        self.network_rates, self.masks, self.tolerances = [], [], []

    def install(self, patch):
        from wl_xsavefile.eye.detect import uneye, validity
        from wl_xsavefile.schema import consensus

        network, labels, tolerance = uneye._network, validity.validity_labels, consensus.event_f1_tolerance_samples

        def spied_network(params, fs_hz):
            self.network_rates.append(fs_hz)
            return network(params, fs_hz)

        def spied_labels(*args, **kwargs):
            params = args[4] if len(args) > 4 else kwargs["params"]
            self.masks.append((kwargs["fs_hz"], params.dilate_samples, params.min_epoch_samples))
            return labels(*args, **kwargs)

        def spied_tolerance(eye_system, fs_hz):
            answer = tolerance(eye_system, fs_hz)
            self.tolerances.append((eye_system, fs_hz, answer))
            return answer

        patch.setattr(uneye, "_network", spied_network)
        patch.setattr(validity, "validity_labels", spied_labels)
        patch.setattr(consensus, "event_f1_tolerance_samples", spied_tolerance)


@pytest.fixture(scope="module")
def sessions(dj_conn, prefix, tmp_path_factory):
    """Each session's key by name, all through one daemon pass, with the pass's report under `"report"` and
    `_Spies` under `"spies"`:

    - `xeyes`: wl-xeyes at 500 a second, with its dots;
    - `xeyes-1000`: the same at 1000 a second;
    - `openiris`: OpenIris's recipe with the same seed, gaze and dots."""
    from tests.identities import new_animal
    from tests.schema.test_eye_populate import _land
    from wl_xsavefile import daemon
    from wl_xsavefile.schema import pipeline
    from wl_xsavefile.synth.recipe import RECIPES
    from wl_xsavefile.synth.session import generate_session

    daemon.activate_all(prefix=prefix)
    targets = [_true(hold) for hold in HOLDS_PX]
    landed = {}
    for name, profile in (("xeyes", "xeyes"), ("xeyes-1000", "xeyes-1000"), ("openiris", "eye")):
        session = new_animal().session()
        recipe, code_words = _with_dots(RECIPES[profile], targets, HOLDS_PX)
        recipe = recipe.model_copy(update={"subject": session.subject, "session_id": session.session_id})
        root = tmp_path_factory.mktemp(name)
        generate_session(root, recipe, code_words=code_words)
        landed[name] = _land(root, recipe, session.session_datetime, acquisition_systems=recipe.systems)
    spies = _Spies()
    with pytest.MonkeyPatch.context() as patch:
        spies.install(patch)
        landed["report"] = daemon.run_once(prefix=prefix)
    landed["spies"] = spies
    yield landed
    for name in ("xeyes", "xeyes-1000", "openiris"):
        (pipeline.Session & landed[name]).delete(prompt=False)


def _eye_errors(report: dict) -> list[str]:
    stages = ("Validity", "EyeDetection", "EyeQuality", "SaccadeMainSequence", "Calibration", "Agreement",
              "DetectionQuality")
    return [error for error in report["errors"] if any(stage in error for stage in stages)]


def _params(paramset_type: str, idx: int) -> dict:
    from wl_xsavefile.schema import paramset

    return (paramset.ParamSet & {"paramset_type": paramset_type, "paramset_idx": idx}).fetch1("params")


def test_the_pass_has_no_eye_error(sessions):
    assert not _eye_errors(sessions["report"]), _eye_errors(sessions["report"])


def test_the_daemon_registers_both_systems_defaults(sessions):
    from wl_xsavefile.eye.detect.durations import paramset_eye_system
    from wl_xsavefile.eye.detect.registry import running_detectors
    from wl_xsavefile.schema import paramset

    for paramset_type, count in (("eye_validity", 1), ("eye_detection", len(running_detectors()))):
        systems = [paramset_eye_system(params) for params in
                   (paramset.ParamSet & {"paramset_type": paramset_type}).to_arrays("params")]
        assert systems.count(XEYES_SYSTEM) >= count, paramset_type
        assert systems.count(OPENIRIS_SYSTEM) >= count, paramset_type


@pytest.mark.parametrize("name", ["xeyes", "xeyes-1000"])
def test_an_xeyes_session_gets_the_ms_paramsets(sessions, name):
    from wl_xsavefile.eye.detect.registry import running_detectors
    from wl_xsavefile.schema import detect

    key = sessions[name]
    rows = (detect.EyeValidity & key).to_dicts()
    assert sorted(row["eye"] for row in rows) == ["left", "right"]  # one row per eye
    assert {row["status"] for row in rows} == {"computed"}
    for params in (_params(row["paramset_type"], row["validity_paramset_idx"]) for row in rows):
        assert params["eye_system"] == XEYES_SYSTEM and params["dilate_ms"] == 10 and "dilate_samples" not in params
    detections = (detect.EyeDetection & key).to_dicts()
    assert len(detections) == len(TRACES) * len(running_detectors())
    assert {row["status"] for row in detections} == {"computed"}
    for row in detections:
        assert _params(row["paramset_type"], row["paramset_idx"])["eye_system"] == XEYES_SYSTEM
        assert _params(row["validity_paramset_type"], row["validity_paramset_idx"])["eye_system"] == XEYES_SYSTEM


def test_coarse_validity_gets_the_ms_paramsets_at_rate(sessions):
    """`CoarseValidity` pairs an xeyes session with wl-xeyes' paramsets alone, never OpenIris's in samples, and
    every mask the pass made counted the durations at the piece's own rate: 10 and 20 ms are 5 and 10 samples at
    500 a second, and 10 and 20 at 1000."""
    from wl_xsavefile.schema import detect

    for name in ("xeyes", "xeyes-1000"):
        rows = (detect.CoarseValidity & sessions[name]).to_dicts()
        assert sorted(row["eye"] for row in rows) == ["left", "right"], name
        assert {row["status"] for row in rows} == {"computed"}, name
        for row in rows:
            params = _params(row["paramset_type"], row["validity_paramset_idx"])
            assert params["eye_system"] == XEYES_SYSTEM and params["min_epoch_ms"] == 20, name
    assert not detect.CoarseValidity & sessions["openiris"]
    masks = set(sessions["spies"].masks)
    assert {(fs, dilate, epoch) for fs, dilate, epoch in masks if fs == 1000.0} == {(1000.0, 10, 20)}
    assert {(fs, dilate, epoch) for fs, dilate, epoch in masks if fs == 500.0} == {(500.0, 5, 10)}


def test_an_openiris_session_gets_only_its_own_paramsets(sessions):
    """OpenIris's rows are paired with the paramsets `main` registered, by hash, and with no paramset of
    wl-xeyes'."""
    from wl_xsavefile.schema import detect, paramset

    key = sessions["openiris"]
    main = set(MAINS_HASHES.values())
    rows = (detect.EyeValidity & key).to_dicts()
    assert sorted(row["eye"] for row in rows) == ["left", "right"]
    for row in rows:
        stored = (paramset.ParamSet & {"paramset_type": row["paramset_type"],
                                       "paramset_idx": row["validity_paramset_idx"]}).fetch1("param_hash")
        assert stored in main
    for row in (detect.EyeDetection & key).to_dicts():
        for kind, idx in ((row["paramset_type"], row["paramset_idx"]),
                          (row["validity_paramset_type"], row["validity_paramset_idx"])):
            assert (paramset.ParamSet & {"paramset_type": kind, "paramset_idx": idx}).fetch1("param_hash") in main


def test_uneye_never_sees_1000_and_runs_on_both_rates(sessions):
    """The pass built U'n'Eye's network at 500 a second and at the synthetic OpenIris recipe's rate, never at
    1000, and the 1000 a second session's U'n'Eye traces were computed."""
    from wl_xsavefile.schema import detect

    rates = sessions["spies"].network_rates
    assert rates and not [rate for rate in rates if abs(rate - 1000.0) < 1.0]
    uneye = detect.register_default_paramsets(XEYES_SYSTEM)["uneye"]
    rows = (detect.EyeDetection & sessions["xeyes-1000"] & {"paramset_idx": uneye}).to_dicts()
    assert sorted(row["trace"] for row in rows) == sorted(TRACES)
    assert {row["status"] for row in rows} == {"computed"}


def test_the_event_tolerance_is_20_ms_at_each_sessions_rate(sessions):
    """`DetectorAgreement` matched events within 10 samples on OpenIris, as today, and within 20 ms on wl-xeyes:
    10 samples at 500 a second and 20 at 1000."""
    from wl_xsavefile.schema import consensus

    asked = {(system, round(fs_hz) if system == XEYES_SYSTEM else None, answer)
             for system, fs_hz, answer in sessions["spies"].tolerances}
    assert (XEYES_SYSTEM, 1000, 20) in asked and (XEYES_SYSTEM, 500, 10) in asked
    assert {answer for system, _rate, answer in asked if system == OPENIRIS_SYSTEM} == {10}
    for name in ("xeyes", "xeyes-1000", "openiris"):
        assert consensus.DetectorAgreement & sessions[name], name


def test_an_xeyes_session_is_scored_by_every_detector(sessions):
    """`DetectionQuality` blends the detectors of each session's own eye system's defaults."""
    from wl_xsavefile.schema import consensus

    for name in ("xeyes", "xeyes-1000", "openiris"):
        assert consensus.DetectionQuality & sessions[name], name
    assert set(consensus._live_detectors(XEYES_SYSTEM).values()) == set(consensus._live_detectors().values())
    assert not set(consensus._live_detectors(XEYES_SYSTEM)) & set(consensus._live_detectors(OPENIRIS_SYSTEM))


def test_the_nwb_file_reads_each_sessions_own_paramsets(sessions):
    """`nwb/gather.py::_paramsets` picks a session's paramsets as the stages do."""
    from wl_xsavefile.nwb import gather
    from wl_xsavefile.schema import detect

    for name, system in (("xeyes", XEYES_SYSTEM), ("xeyes-1000", XEYES_SYSTEM), ("openiris", OPENIRIS_SYSTEM)):
        assert detect.segment_eye_system(sessions[name]) == system
        validity_idx, detection_idx = gather._paramsets(system)
        key = sessions[name]
        assert set((detect.EyeValidity & key).to_arrays("validity_paramset_idx").tolist()) == {validity_idx}, name
        assert set((detect.EyeDetection & key).to_arrays("paramset_idx").tolist()) == set(detection_idx.values())


def test_uneye_at_750_is_refused_with_its_reason(sessions, monkeypatch):
    """Last here: it recomputes U'n'Eye's rows of `xeyes` as though its piece were at 750 a second. Each trace is
    refused, with the reason, and nothing is run."""
    from wl_xsavefile.eye.detect import uneye as uneye_module
    from wl_xsavefile.eye.xeyes import XeyesPiece
    from wl_xsavefile.schema import detect

    key = sessions["xeyes"]
    uneye = {"paramset_idx": detect.register_default_paramsets(XEYES_SYSTEM)["uneye"]}
    (detect.EyeDetection & key & uneye).delete(prompt=False, part_integrity="cascade")
    monkeypatch.setattr(XeyesPiece, "fs_hz", property(lambda self: 750.0))
    monkeypatch.setattr(uneye_module, "_network", lambda params, fs_hz: pytest.fail("U'n'Eye ran"))
    detect.EyeDetection.populate(key, uneye)
    rows = (detect.EyeDetection & key & uneye).to_dicts()
    assert sorted(row["trace"] for row in rows) == sorted(TRACES)
    assert {(row["status"], row["reason"]) for row in rows} == {
        ("refused", "U'n'Eye's network was trained at 500 Hz; this recording is 750 Hz")}
