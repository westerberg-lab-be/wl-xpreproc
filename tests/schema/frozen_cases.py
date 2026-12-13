"""The frozen files' cases (design spec `2026-12-08-nwb-reader-design.md`
section 7), and how each is built on a test database. The freeze
(`tests/schema/test_nwb_freeze.py`, run by `tools/freeze_nwb_fixtures.py`)
and guard test 4 (`test_nwb_frozen_rebuild.py`) both build through
`build_cases`, the freeze from `tests/fixtures/xcon/`, the rebuild from each
case's own `inputs/`, so a rebuild is built exactly as its file was.

Each case's identity is fixed here, so no other test lands its animal on its
day: wl-xcon's own animals for a graft (`A`, `testmonk`), and animals of the
frozen set's own for the synthetic sessions. Every day is in the past:
nwbinspector refuses a session that starts in the future, and a graft's day
is ours to choose (nothing reads the record's own)."""

from __future__ import annotations

import dataclasses
import datetime
from pathlib import Path

XCON_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "xcon"

#: Each case, in build order: a case another depends on comes first.
CASES: dict[str, dict] = {
    "fuzz-blfo8er8": {"kind": "graft", "source": "fuzz-blfo8er8", "session_id": "2026-11-14_01"},
    "fuzz-dmpt52j8": {"kind": "graft", "source": "fuzz-dmpt52j8", "session_id": "2026-11-15_01"},
    "fuzz-mqar0dl2": {"kind": "graft", "source": "fuzz-mqar0dl2", "session_id": "2026-11-16_01"},
    "reference": {"kind": "graft", "source": "reference", "session_id": "2026-12-07_01"},
    "reference-replaced": {"kind": "replacement", "of": "reference"},
    "eye": {"kind": "eye", "subject": "frzeye01", "session_id": "2024-02-01_01", "seed": 1208},
    "demo": {"kind": "demo", "subject": "frzdemo1", "session_id": "2024-02-02_01"},
    "two-montages-m1": {"kind": "montages", "subject": "frzmont1", "session_id": "2024-02-03_01", "montage_id": 1},
    "two-montages-m2": {"kind": "montages", "subject": "frzmont1", "session_id": "2024-02-03_01", "montage_id": 2},
    "kiosk-day": {"kind": "kiosk", "animals": ["frzkioa", "frzkiob"], "drinker": "frzkioc", "first_day": "2024-02-05",
                  "animal": "frzkiob", "lab_day": "2024-02-06", "staff_control": True, "layout": 2},
}


def cases_of(layout: int) -> list[str]:
    """The cases frozen under `layout`: each is frozen once, under the
    layout that first had something to show by it, and rebuilt by every later
    writer (`test_nwb_frozen_rebuild.py`)."""
    return [case for case, spec in CASES.items() if spec.get("layout", 1) == layout]

#: What each kind is, for `inputs.json`.
KINDS = {
    "graft": "a wl-xcon session folder grafted onto a synthetic sync-box session (wl_xpreproc/synth/graft.py, "
             "GRAFT_RECIPE), landed and built canonical over montage 1",
    "replacement": "a second canonical over the same session and montage, superseding the first",
    "eye": "a synthetic eye session with every detector: tests/schema/test_detect_populate.py's stepped session, "
           "two runs of 3 and 2 trials (guard test 1's eye case), canonical over montage 0",
    "demo": "a synthetic session the rig marked a demo (rig_record {'demo': true}), canonical over montage 1",
    "montages": "a synthetic session whose SpikeGLX restarts at 4 s inside run 1 with bank 1: two montages, "
                "canonical over each (tests/schema/test_nwb_probes.py's bank change)",
    "kiosk": "one animal's lab day of a synthetic group-cage kiosk session (wl_xpreproc/synth/kiosk.py's "
             "KIOSK_SPEC for these animals, by kiosk_spec here): a trial staff asserted, one ended animal_changed "
             "and a control staff made on the lane, landed by the scan and built canonical over montage 0",
}


def _day(session_id: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(session_id[:10]).replace(hour=9)


def _graft(daemon_module, prefix, tmp_path_factory, case, spec, source: Path):
    from tests.schema.test_eye_populate import _land
    from tests.schema.test_nwb_probes import _canonical, _position_each_probe
    from wl_xpreproc.synth.graft import GRAFT_RECIPE, graft, subject_of
    from wl_xpreproc.synth.recipe import SessionRecipe

    recipe = SessionRecipe.model_validate(
        {**GRAFT_RECIPE.model_dump(), "subject": subject_of(source), "session_id": spec["session_id"]})
    root = tmp_path_factory.mktemp(f"frozen-{case}")
    graft(source, root, recipe)
    key = _land(root, recipe, _day(spec["session_id"]), acquisition_systems=recipe.systems)
    daemon_module.run_once(prefix=prefix)
    _position_each_probe(daemon_module, prefix, key)
    return key, _canonical(daemon_module, prefix, key, f"frozen-{case}", [])


def _eye(daemon_module, prefix, tmp_path_factory, case, spec):
    from tests.schema.test_detect_populate import TRIAL_DURATION_S, _build_stepped_session
    from tests.schema.test_nwb_build import _montage, _request
    from wl_xpreproc.responder.jobs import accept
    from wl_xpreproc.schema import core
    from wl_xpreproc.synth.recipe import SyntheticTask

    split = [{"task_type": SyntheticTask.RF_MAP, "n_trials": n, "trial_duration_s": TRIAL_DURATION_S} for n in (3, 2)]
    key, _segment, _onsets = _build_stepped_session(
        tmp_path_factory, dirname=f"frozen-{case}", session_id=spec["session_id"], subject=spec["subject"],
        session_datetime=_day(spec["session_id"]), seed=spec["seed"], recipe_update={"runs": True, "blocks": split})
    daemon_module.run_once(prefix=prefix)
    runs = [{"run_number": row["run_number"], "start_s": row["run_start_time"], "end_s": row["run_stop_time"],
             "works_run_id": f"wr-{row['run_number']}"}
            for row in (core.Run & key).to_dicts(order_by="run_number")]
    activation = accept(_request(key, f"frozen-{case}", _montage(runs), runs), prefix=prefix)
    daemon_module.run_once(prefix=prefix)
    return key, activation


#: A control a staff member made on a kiosk lane, in `controls.jsonl`'s shape
#: (`events/rigrecords.py`), its actor named at the top and inside its own
#: detail: what `kiosk_day_file(..., staff_control=True)` adds to the
#: animal's record, so a file can be searched for the name.
def _staff_control(at: float, run: int) -> dict:
    from wl_xpreproc.synth.kiosk import STAFF

    return {"kind": "pause", "by": STAFF, "at": at, "at_local": None, "trial_index": 0, "event_code": None,
            "run": run, "asked": {"by": STAFF, "why": "a staff member paused the lane"}}


def kiosk_spec(first: str, second: str, drinker: str, day: datetime.date):
    """`synth/kiosk.py`'s `KIOSK_SPEC` for these animals, its first lab day
    `day`: two animals over two lab days, a drinker, a restart between the
    days, a trial ended `left`, and staff stopping the second animal's lane.
    Its fifth trial is the second animal's, so that animal's second day holds
    a trial staff asserted, one ended `animal_changed` and one counted: the
    whole of what a kiosk day adds to a file, in one file."""
    from wl_xpreproc.contracts.kiosk import LAB_ZONE
    from wl_xpreproc.synth.kiosk import KIOSK_SPEC

    names = {"monkA": first, "monkB": second}
    days = {"2027-03-14": day.isoformat(), "2027-03-15": (day + datetime.timedelta(days=1)).isoformat()}
    trials = tuple((second if number == 5 else names[animal], number, days[lab_day], outcome)
                   for animal, number, lab_day, outcome in KIOSK_SPEC.trials)
    stopped, after = KIOSK_SPEC.staff_stop
    return dataclasses.replace(
        KIOSK_SPEC, session_id=f"{day.isoformat()}_07",
        started_at=datetime.datetime.combine(day, datetime.time(23, 58), tzinfo=LAB_ZONE),
        animals=(first, second), drinker=drinker, trials=trials, staff_stop=(names[stopped], after))


def kiosk_day_file(daemon_module, prefix, tmp_path_factory, key_prefix, spec, animal, lab_day,
                   staff_control: bool = False):
    """`animal`'s lab day `lab_day` of the synthetic kiosk session `spec`,
    landed by the scan, processed, and accepted as a canonical over montage 0.
    With `staff_control`, `animal`'s record gains a control a staff member
    made in its day's run (`_staff_control`), its marker written again.
    Returns its key, its activation and its landed folder.

    **A task file stands in for a second record.** A session whose sync box
    is its only full-code record, with no strobe witness and no task file to
    cross-check, is timing tier D, which the builder refuses
    (`events/agreement.py::resolve_tier`), and a kiosk records nothing else.
    So the kiosk's `syncbox/task.json` (`synth/peripherals.py`'s synthetic
    format) is written for this animal-day's trials, its marker written
    again: tier C for this day alone. What a real kiosk day's tier rests on
    is the kiosk intake's open question (Task 8's report)."""
    import json

    from tests.schema.test_nwb_build import _montage, _request
    from wl_xpreproc.contracts.animals import animal_id
    from wl_xpreproc.contracts.paths import DONE_MARKER_FILENAME, XCON_DIRNAME
    from wl_xpreproc.ingest.sentinel import read_marker_at
    from unittest import mock

    from wl_xpreproc.ingest import watcher
    from wl_xpreproc.ingest.watcher import Outcome, scan_once
    from wl_xpreproc.responder.jobs import accept
    from wl_xpreproc.schema import core, ingest
    from wl_xpreproc.synth.kiosk import write_kiosk_session
    from wl_xpreproc.synth.session import write_done_marker

    root = tmp_path_factory.mktemp(key_prefix).resolve()
    kiosk = write_kiosk_session(root, spec)
    day_trials = [number for name, number, day, _outcome in spec.trials
                  if name == animal and day == lab_day.isoformat()]
    syncbox = kiosk / "syncbox"
    (syncbox / "task.json").write_text(json.dumps({"format": "synthetic-task-file", "version": 1, "trials": [
        {"trial_id": number, "block_id": 0, "condition": 1, "outcome": "correct"} for number in day_trials]}) + "\n")
    _state, marker = read_marker_at(syncbox / DONE_MARKER_FILENAME)
    write_done_marker(syncbox, "syncbox", marker.transfer_finished_at)
    if staff_control:
        xcon = kiosk / animal / XCON_DIRNAME
        starts = [json.loads(line) for line in (xcon / "trial_starts.jsonl").read_text().splitlines()]
        start = next(row for row in starts if row["lab_day"] == lab_day.isoformat())
        (xcon / "controls.jsonl").write_text(json.dumps(_staff_control(start["at"] + 0.5, start["run"])) + "\n")
        _state, marker = read_marker_at(xcon / DONE_MARKER_FILENAME)
        write_done_marker(xcon, XCON_DIRNAME, marker.transfer_finished_at)
    # The suite's healthy-scratch fixture is a test's, and this runs in a
    # module's fixture before it: the scan must not read this machine's disk.
    with mock.patch.object(watcher, "scratch_headroom", lambda path: (4000, True)):
        scanned = scan_once(root, prefix=prefix)
    assert scanned.root_error is None and set(scanned.outcomes.values()) == {Outcome.INGESTED}, scanned
    (copied,) = (ingest.KioskCopy & {"subject": animal_id(animal), "lab_day": lab_day}).to_dicts()
    key = {"subject": copied["subject"], "session_datetime": copied["session_datetime"]}
    daemon_module.run_once(prefix=prefix)
    runs = [{"run_number": row["run_number"], "start_s": row["run_start_time"], "end_s": row["run_stop_time"],
             "works_run_id": f"wr-{row['run_number']}"}
            for row in (core.Run & key).to_dicts(order_by="run_number")]
    activation = accept(_request(key, key_prefix, _montage(runs), runs), prefix=prefix)
    daemon_module.run_once(prefix=prefix)
    return key, activation, Path((ingest.Ingestion & key).fetch1("session_dir"))


def _demo(daemon_module, prefix, tmp_path_factory, case, spec):
    from tests.schema.test_nwb_probes import _canonical, _position_each_probe
    from tests.schema.test_spikeglx_restart import _session

    _recipe, key = _session(tmp_path_factory, None, runs=True, subject=spec["subject"],
                            session_id=spec["session_id"], session_datetime=_day(spec["session_id"]),
                            rig_record={"demo": True})
    daemon_module.run_once(prefix=prefix)
    _position_each_probe(daemon_module, prefix, key)
    return key, _canonical(daemon_module, prefix, key, f"frozen-{case}", [])


def _montages(daemon_module, prefix, tmp_path_factory, spec):
    from tests.identities import new_serial
    from tests.positions import before_t0
    from tests.schema.test_nwb_probes import _position, _positioned
    from tests.schema.test_nwb_probes import _session as _probe_session
    from tests.schema.test_spikeglx_restart import RESTART

    serial = new_serial()
    _recipe, key = _probe_session(tmp_path_factory, None, subject=spec["subject"], session_id=spec["session_id"],
                                  session_datetime=_day(spec["session_id"]), probe_serial=serial,
                                  spikeglx_restart={**RESTART, "at_s": 4.0, "probe_bank": 1})
    daemon_module.run_once(prefix=prefix)
    _positioned(daemon_module, prefix, key, [_position(serial, 1, before_t0(key))])
    return key


def build_cases(daemon_module, prefix, tmp_path_factory, names, source_of) -> dict:
    """Each case in `names` (in `CASES`' order, with what it depends on),
    built: case -> (BuildResult, the activation it was built for).
    `source_of(case)` is a graft's `xcon/` folder."""
    from tests.schema.test_nwb_probes import _canonical
    from wl_xpreproc.nwb.build import build

    wanted = set(names) | {CASES[name]["of"] for name in names if "of" in CASES[name]}
    sessions, activations, out = {}, {}, {}
    for case, spec in CASES.items():
        if case not in wanted:
            continue
        kind = spec["kind"]
        if kind == "graft":
            key, activation = _graft(daemon_module, prefix, tmp_path_factory, case, spec, source_of(case))
        elif kind == "replacement":
            key = sessions[spec["of"]]
            activation = _canonical(daemon_module, prefix, key, f"frozen-{case}", [],
                                    selection_extra={"role": "canonical",
                                                     "supersedes_activation_id": activations[spec["of"]]["activation_id"]})
        elif kind == "eye":
            key, activation = _eye(daemon_module, prefix, tmp_path_factory, case, spec)
        elif kind == "demo":
            key, activation = _demo(daemon_module, prefix, tmp_path_factory, case, spec)
        elif kind == "kiosk":
            first, second = spec["animals"]
            kiosk = kiosk_spec(first, second, spec["drinker"], datetime.date.fromisoformat(spec["first_day"]))
            key, activation, _dir = kiosk_day_file(
                daemon_module, prefix, tmp_path_factory, f"frozen-{case}", kiosk, spec["animal"],
                datetime.date.fromisoformat(spec["lab_day"]), staff_control=spec["staff_control"])
        else:
            shared = (spec["subject"], spec["session_id"])
            key = sessions.get(shared) or _montages(daemon_module, prefix, tmp_path_factory, spec)
            sessions[shared] = key
            activation = _canonical(daemon_module, prefix, key, f"frozen-{case}", [], montage_id=spec["montage_id"])
        sessions[case], activations[case] = key, activation
        out[case] = (build(activation, tmp_path_factory.mktemp(f"frozen-nwb-{case}")), activation)
    return {case: out[case] for case in names}
