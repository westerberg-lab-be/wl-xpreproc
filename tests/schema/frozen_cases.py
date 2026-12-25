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
    "eye-maps": {"kind": "eye-maps", "subject": "frzmaps1", "session_id": "2024-02-04_01", "layout": 6},
    "xeyes": {"kind": "xeyes", "subject": "frzxey01", "session_id": "2024-02-04_01", "layout": 3},
    # The same session's file as `xeyes`, as layout 4 writes it: beside layout 3's, the two show all that moved.
    "xeyes-relabelled": {"kind": "relabelled", "of": "xeyes", "layout": 4},
    "rewards": {"kind": "rewards", "subject": "frzrew01", "session_id": "2024-02-07_01", "layout": 5},
    "popout": {"kind": "graft", "source": "popout-sample/2026-12-25_00", "session_id": "2026-12-17_01", "layout": 7},
}


def cases_of(layout: int) -> list[str]:
    """The cases frozen under `layout`: each is frozen once, under the
    layout that first had something to show by it, and rebuilt by every later
    writer (`test_nwb_frozen_rebuild.py`)."""
    return [case for case, spec in CASES.items() if spec.get("layout", 1) == layout]

#: What each kind is, for `inputs.json`.
KINDS = {
    "graft": "a wl-xcon session folder grafted onto a synthetic sync-box session (wl_xsavefile/synth/graft.py, "
             "GRAFT_RECIPE), landed and built canonical over montage 1",
    "replacement": "a second canonical over the same session and montage, superseding the first",
    "eye": "a synthetic eye session with every detector: tests/schema/test_detect_populate.py's stepped session, "
           "two runs of 3 and 2 trials (guard test 1's eye case), canonical over montage 0",
    "demo": "a synthetic session the rig marked a demo (rig_record {'demo': true}), canonical over montage 1",
    "montages": "a synthetic session whose SpikeGLX restarts at 4 s inside run 1 with bank 1: two montages, "
                "canonical over each (tests/schema/test_nwb_probes.py's bank change)",
    "eye-maps": "a synthetic session whose eye-calibration dots were run again partway and the new map put in use, "
                "with the rig's eye_maps.jsonl (tests/schema/eye_maps_session.py's rerun): two eye maps, canonical "
                "over montage 0",
    "kiosk": "one animal's lab day of a synthetic group-cage kiosk session (wl_xsavefile/synth/kiosk.py's "
             "KIOSK_SPEC for these animals, by kiosk_spec here): a trial staff asserted, one ended animal_changed "
             "and a control staff made on the lane. Landed by the scan as written, with no task file: its sync "
             "box is its one full-code record, cross-checked against the animal's trial lines for the day (tier "
             "C); built canonical over montage 0",
    "xeyes": "a synthetic wl-xeyes session at 500 images a second (wl_xsavefile/synth/xeyes.py; synth/recipe.py's "
             "XEYES_RECIPE under the sync box alone, its trials in one run), its gaze held on four dots its record "
             "names (tests/schema/test_xeyes_calibration.py's), so fine and coarse are both calibrated; landed and "
             "built canonical over montage 0",
    "relabelled": "the same activation as the case it is of, built again: what the package's rename (2026-12-24) "
                  "moved in a file, and nothing else",
    "rewards": "a synthetic session whose rig record is of wl-xcon's reward structure and token economy "
               "(wl_xsavefile/synth/peripherals.py's REWARD_TRIALS), two runs of 3 and 2 trials: a capped reward, a "
               "trial paying its own reward and an exchange, a pay-out by a person, and a run in debt at -1, stopped by "
               "that person, who is in no text of the file; canonical over montage 1",
}


def _day(session_id: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(session_id[:10]).replace(hour=9)


def _graft(daemon_module, prefix, tmp_path_factory, case, spec, source: Path):
    from tests.schema.test_eye_populate import _land
    from tests.schema.test_nwb_probes import _canonical, _position_each_probe
    from wl_xsavefile.synth.graft import GRAFT_RECIPE, graft, subject_of
    from wl_xsavefile.synth.recipe import SessionRecipe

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
    from wl_xsavefile.responder.jobs import accept
    from wl_xsavefile.schema import core
    from wl_xsavefile.synth.recipe import SyntheticTask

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


def eye_maps_file(daemon_module, prefix, tmp_path_factory, key_prefix, session, recipe_update=None):
    """The rerun session in one run, accepted as a canonical. Returns its
    key, its activation and its landed folder. `recipe_update` changes the
    recording it is made on."""
    from tests.schema.eye_maps_session import land, rerun
    from tests.schema.test_nwb_build import _montage, _request
    from wl_xsavefile.responder.jobs import accept
    from wl_xsavefile.schema import core

    key, session_dir, _segment = land(tmp_path_factory, *rerun(), session=session, recipe_update={"runs": True, **(recipe_update or {})})
    daemon_module.run_once(prefix=prefix)
    runs = [{"run_number": row["run_number"], "start_s": row["run_start_time"], "end_s": row["run_stop_time"],
             "works_run_id": f"wr-{row['run_number']}"}
            for row in (core.Run & key).to_dicts(order_by="run_number")]
    activation = accept(_request(key, key_prefix, _montage(runs), runs), prefix=prefix)
    daemon_module.run_once(prefix=prefix)
    return key, activation, session_dir


#: A control a staff member made on a kiosk lane, in `controls.jsonl`'s shape
#: (`events/rigrecords.py`), its actor named at the top and inside its own
#: detail: what `kiosk_day_file(..., staff_control=True)` adds to the
#: animal's record, so a file can be searched for the name.
def _staff_control(at: float, run: int) -> dict:
    from wl_xsavefile.synth.kiosk import STAFF

    return {"kind": "pause", "by": STAFF, "at": at, "at_local": None, "trial_index": 0, "event_code": None,
            "run": run, "asked": {"by": STAFF, "why": "a staff member paused the lane"}}


def kiosk_spec(first: str, second: str, drinker: str, day: datetime.date, restart: bool = True):
    """`synth/kiosk.py`'s `KIOSK_SPEC` for these animals, its first lab day
    `day`: two animals over two lab days, a drinker, a restart between the
    days (unless `restart` is False: then each lane's run is open on both
    days), a trial ended `left`, and staff stopping the second animal's lane.
    Its fifth trial is the second animal's, so that animal's second day holds
    a trial staff asserted (with the restart), one ended `animal_changed` and
    one counted: the whole of what a kiosk day adds to a file, in one file."""
    from wl_xsavefile.contracts.kiosk import LAB_ZONE
    from wl_xsavefile.synth.kiosk import KIOSK_SPEC

    names = {"monkA": first, "monkB": second}
    days = {"2027-03-14": day.isoformat(), "2027-03-15": (day + datetime.timedelta(days=1)).isoformat()}
    trials = tuple((second if number == 5 else names[animal], number, days[lab_day], outcome)
                   for animal, number, lab_day, outcome in KIOSK_SPEC.trials)
    stopped, after = KIOSK_SPEC.staff_stop
    return dataclasses.replace(
        KIOSK_SPEC, session_id=f"{day.isoformat()}_07",
        started_at=datetime.datetime.combine(day, datetime.time(23, 58), tzinfo=LAB_ZONE),
        animals=(first, second), drinker=drinker, trials=trials, staff_stop=(names[stopped], after),
        restart_after_trial=KIOSK_SPEC.restart_after_trial if restart else None)


def append_lane_rows(kiosk: Path, animal: str, name: str, rows: list[dict]) -> None:
    """`rows` appended to `animal`'s `xcon/<name>` in the kiosk folder, and
    its marker written again over the folder as it now is."""
    import json

    from wl_xsavefile.contracts.paths import DONE_MARKER_FILENAME, XCON_DIRNAME
    from wl_xsavefile.ingest.sentinel import read_marker_at
    from wl_xsavefile.synth.session import write_done_marker

    xcon = kiosk / animal / XCON_DIRNAME
    with (xcon / name).open("a", encoding="utf-8") as handle:
        handle.writelines(json.dumps(row) + "\n" for row in rows)
    _state, marker = read_marker_at(xcon / DONE_MARKER_FILENAME)
    write_done_marker(xcon, XCON_DIRNAME, marker.transfer_finished_at)


def lane_starts(kiosk: Path, animal: str, lab_day: datetime.date) -> list[dict]:
    """`animal`'s trial starts on `lab_day`, as its lane wrote them: each has
    the lane's `run` and its wall-clock `at`."""
    import json

    from wl_xsavefile.contracts.paths import XCON_DIRNAME

    rows = [json.loads(line) for line in (kiosk / animal / XCON_DIRNAME / "trial_starts.jsonl").read_text().splitlines()]
    return [row for row in rows if row.get("lab_day") == lab_day.isoformat()]


def land_kiosk(daemon_module, prefix, tmp_path_factory, key_prefix, spec, alter=None) -> dict:
    """The synthetic kiosk session `spec`, written, changed by `alter(kiosk
    folder)` where given, landed by the scan one animal-day at a time, and
    processed: `{(animal id, lab_day): key}`. Nothing stands in for a second
    record: a kiosk day's trial count is cross-checked against its animal's
    trial lines for the day (`schema/timebase.py`), as wl-xcon writes them."""
    from unittest import mock

    from wl_xsavefile.ingest import watcher
    from wl_xsavefile.ingest.watcher import Outcome, scan_once
    from wl_xsavefile.schema import ingest
    from wl_xsavefile.synth.kiosk import write_kiosk_session

    root = tmp_path_factory.mktemp(key_prefix).resolve()
    kiosk = write_kiosk_session(root, spec)
    if alter is not None:
        alter(kiosk)
    # The suite's healthy-scratch fixture is a test's, and this runs in a
    # module's fixture before it: the scan must not read this machine's disk.
    with mock.patch.object(watcher, "scratch_headroom", lambda path: (4000, True)):
        scanned = scan_once(root, prefix=prefix)
    assert scanned.root_error is None and set(scanned.outcomes.values()) == {Outcome.INGESTED}, scanned
    daemon_module.run_once(prefix=prefix)
    return {(row["subject"], row["lab_day"]): {"subject": row["subject"], "session_datetime": row["session_datetime"]}
            for row in (ingest.KioskCopy & {"kiosk_dir": str(kiosk)}).to_dicts()}


def kiosk_canonical(daemon_module, prefix, key, idempotency_key):
    """A canonical over montage 0 of a landed kiosk day's measured runs, then
    a pass: its activation."""
    from tests.schema.test_nwb_build import _montage, _request
    from wl_xsavefile.responder.jobs import accept
    from wl_xsavefile.schema import core

    runs = [{"run_number": row["run_number"], "start_s": row["run_start_time"], "end_s": row["run_stop_time"],
             "works_run_id": f"wr-{row['run_number']}"}
            for row in (core.Run & key).to_dicts(order_by="run_number")]
    activation = accept(_request(key, idempotency_key, _montage(runs), runs), prefix=prefix)
    daemon_module.run_once(prefix=prefix)
    return activation


def kiosk_day_file(daemon_module, prefix, tmp_path_factory, key_prefix, spec, animal, lab_day,
                   staff_control: bool = False):
    """`animal`'s lab day `lab_day` of the synthetic kiosk session `spec`,
    landed by the scan, processed, and accepted as a canonical over montage 0.
    With `staff_control`, `animal`'s record gains a control a staff member
    made in its day's run (`_staff_control`). Returns its key, its activation
    and its landed folder."""
    from wl_xsavefile.contracts.animals import animal_id
    from wl_xsavefile.schema import ingest

    def control(kiosk: Path) -> None:
        start = lane_starts(kiosk, animal, lab_day)[0]
        append_lane_rows(kiosk, animal, "controls.jsonl", [_staff_control(start["at"] + 0.5, start["run"])])

    keys = land_kiosk(daemon_module, prefix, tmp_path_factory, key_prefix, spec,
                      control if staff_control else None)
    key = keys[(animal_id(animal), lab_day)]
    activation = kiosk_canonical(daemon_module, prefix, key, key_prefix)
    return key, activation, Path((ingest.Ingestion & key).fetch1("session_dir"))


def xeyes_session(daemon_module, prefix, tmp_path_factory, key_prefix, subject, session_id, session_datetime,
                  xeyes_edits=()):
    """A synthetic wl-xeyes session (`synth/recipe.py`'s `XEYES_RECIPE`, under
    the sync box alone, its trials in one run), its gaze held on four dots its
    record names, so both fine and coarse are calibrated
    (`tests/schema/test_xeyes_calibration.py`): landed, processed, and
    accepted as a canonical over montage 0, then a pass. Returns its key and
    its activation. `xeyes_edits`, where given, are the recipe's
    (`synth/recipe.py`); the frozen case has none."""
    from tests.schema.test_eye_populate import _land
    from tests.schema.test_nwb_build import _montage, _request
    from tests.schema.test_xeyes_calibration import HOLDS_PX, _true, _with_dots
    from wl_xsavefile.contracts.paths import XEYES_SYSTEM
    from wl_xsavefile.responder.jobs import accept
    from wl_xsavefile.schema import core
    from wl_xsavefile.synth.recipe import RECIPES, SessionRecipe
    from wl_xsavefile.synth.session import generate_session

    base = RECIPES["xeyes"].model_copy(update={"systems": ("syncbox", XEYES_SYSTEM), "runs": True,
                                               **({"xeyes_edits": xeyes_edits} if xeyes_edits else {})})
    recipe, code_words = _with_dots(base, [_true(hold) for hold in HOLDS_PX], HOLDS_PX)
    recipe = SessionRecipe.model_validate({**recipe.model_dump(), "subject": subject, "session_id": session_id})
    root = tmp_path_factory.mktemp(key_prefix)
    generate_session(root, recipe, code_words=code_words)
    key = _land(root, recipe, session_datetime, acquisition_systems=recipe.systems)
    daemon_module.run_once(prefix=prefix)
    runs = [{"run_number": row["run_number"], "start_s": row["run_start_time"], "end_s": row["run_stop_time"],
             "works_run_id": f"wr-{row['run_number']}"}
            for row in (core.Run & key).to_dicts(order_by="run_number")]
    activation = accept(_request(key, key_prefix, _montage(runs), runs), prefix=prefix)
    daemon_module.run_once(prefix=prefix)
    return key, activation


def _demo(daemon_module, prefix, tmp_path_factory, case, spec):
    from tests.schema.test_nwb_probes import _canonical, _position_each_probe
    from tests.schema.test_spikeglx_restart import _session

    _recipe, key = _session(tmp_path_factory, None, runs=True, subject=spec["subject"],
                            session_id=spec["session_id"], session_datetime=_day(spec["session_id"]),
                            rig_record={"demo": True})
    daemon_module.run_once(prefix=prefix)
    _position_each_probe(daemon_module, prefix, key)
    return key, _canonical(daemon_module, prefix, key, f"frozen-{case}", [])


#: Who pays out, writes a note and stops the last run of the `rewards` case: in no text of its file.
REWARDS_MEMBER = {"kind": "member", "name": "Example Person", "account": "acct-frz-example",
                  "issuer": "https://wl.works", "token_id": "tok-frz-example"}


def rewards_session(tmp_path_factory, subject, session_id, session_datetime):
    """A landed synthetic session whose rig paid rewards and tokens: its
    recipe and its key."""
    from tests.schema.test_spikeglx_restart import _session
    from wl_xsavefile.synth.recipe import SyntheticTask, reward_controls

    blocks = [{"task_type": SyntheticTask.RF_MAP, "n_trials": n, "trial_duration_s": 3.0} for n in (3, 2)]
    note = {"trial": 4, "kind": "note", "event_code": None, "by": REWARDS_MEMBER,
            "detail": {"note": "Example Person saw it drink"}}
    return _session(tmp_path_factory, None, runs=True, subject=subject, session_id=session_id,
                    session_datetime=session_datetime, blocks=blocks,
                    rig_record={"fields": True, "rewards": True, "stopped_by": REWARDS_MEMBER,
                                "controls": [*reward_controls(REWARDS_MEMBER), note]})


def _rewards(daemon_module, prefix, tmp_path_factory, case, spec):
    from tests.schema.test_nwb_probes import _canonical, _position_each_probe

    _recipe, key = rewards_session(tmp_path_factory, spec["subject"], spec["session_id"], _day(spec["session_id"]))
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
    from wl_xsavefile.nwb.build import build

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
        elif kind == "relabelled":
            key, activation = sessions[spec["of"]], activations[spec["of"]]
        elif kind == "eye":
            key, activation = _eye(daemon_module, prefix, tmp_path_factory, case, spec)
        elif kind == "eye-maps":
            from types import SimpleNamespace

            key, activation, _dir = eye_maps_file(
                daemon_module, prefix, tmp_path_factory, f"frozen-{case}",
                SimpleNamespace(subject=spec["subject"], session_id=spec["session_id"],
                                session_datetime=_day(spec["session_id"])))
        elif kind == "demo":
            key, activation = _demo(daemon_module, prefix, tmp_path_factory, case, spec)
        elif kind == "rewards":
            key, activation = _rewards(daemon_module, prefix, tmp_path_factory, case, spec)
        elif kind == "xeyes":
            key, activation = xeyes_session(daemon_module, prefix, tmp_path_factory, f"frozen-{case}",
                                            spec["subject"], spec["session_id"], _day(spec["session_id"]))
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
