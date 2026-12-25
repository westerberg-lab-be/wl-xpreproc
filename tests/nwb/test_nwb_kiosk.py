"""A kiosk animal's lab day, published (design spec
`2026-12-13-kiosk-intake-design.md` section 6.9): its trials carry
`trial_in_animal`, `identity_source` and `lab_day`, `rig_outcome` names the
kiosk's two outcomes, a trial ended `animal_changed` is in no condition's
count, the file names its kiosk session and lab day in its identity table,
and no staff member's name is anywhere in it. A rig session's file gains
none of the kiosk's columns: the layout number moved, its meaning did not
(the frozen files' rebuild, `tests/schema/test_nwb_frozen_rebuild.py`, holds
that table by table)."""

from __future__ import annotations

import datetime

import h5py
import numpy as np
import pytest

from tests.identities import new_animal
from wl_xsavefile.nwb.layout import LAYOUT

#: The synthetic kiosk's first lab day; the file is its second animal's second.
DAY = datetime.date(2024, 3, 9)
LAB_DAY = DAY + datetime.timedelta(days=1)
KIOSK_COLUMNS = ("trial_in_animal", "identity_source", "lab_day")


@pytest.fixture(scope="module")
def daemon_module(dj_conn, prefix):
    from wl_xsavefile import daemon

    daemon.activate_all(prefix=prefix)
    return daemon


@pytest.fixture(scope="module")
def kiosk_file(daemon_module, prefix, tmp_path_factory):
    """The second animal's second lab day, with a control staff made on its
    lane: its built file, the spec and the animal."""
    from tests.schema.frozen_cases import kiosk_day_file, kiosk_spec
    from wl_xsavefile.nwb.build import build

    first, second, drinker = (new_animal().subject for _ in range(3))
    spec = kiosk_spec(first, second, drinker, DAY)
    key, activation, landed = kiosk_day_file(daemon_module, prefix, tmp_path_factory, f"{second}-kiosk", spec,
                                             second, LAB_DAY, staff_control=True)
    result = build(activation, tmp_path_factory.mktemp("kiosk-nwb"))
    assert result.status == "written", (result.reason, result.findings)
    return result, spec, key, landed


def _identity(path) -> dict:
    with h5py.File(path, "r") as handle:
        table = handle["/processing/wl_xsavefile/file_identity"]
        return {name: (table[name][0].decode() if isinstance(table[name][0], bytes) else table[name][0])
                for name in table if name != "id"}


def _text(value) -> list[str]:
    """Every string in an HDF5 value: text, an array of it, or a compound's
    fields."""
    if isinstance(value, bytes):
        return [value.decode("utf-8", errors="replace")]
    if isinstance(value, str):
        return [value]
    if isinstance(value, np.ndarray):
        if value.dtype.names:
            return [text for row in value.ravel() for field in row for text in _text(field)]
        if value.dtype.kind in "OSU":
            return [text for item in value.ravel() for text in _text(item)]
    if isinstance(value, np.void) and value.dtype.names:
        return [text for field in value for text in _text(field)]
    return []


def _every_string(path) -> list[str]:
    """Every string the file holds: every object's name, every attribute and
    every text dataset's values, in every group."""
    out: list[str] = []
    with h5py.File(path, "r") as handle:
        def visit(name, item):
            out.append(name)
            for value in item.attrs.values():
                out.extend(_text(value))
            if isinstance(item, h5py.Dataset) and (h5py.check_string_dtype(item.dtype) is not None
                                                   or item.dtype.kind in "OSU" or item.dtype.names):
                out.extend(_text(item[()]))

        for value in handle.attrs.values():
            out.extend(_text(value))
        handle.visititems(visit)
    return out


def test_a_kiosk_day_file_has_its_columns_and_names(kiosk_file):
    from wl_xsavefile.nwb.read import layout_of, read_session
    from wl_xsavefile.nwb.read_layouts.declared import findings, load

    result, spec, _key, _landed = kiosk_file
    trials = read_session(result.path).trials

    assert layout_of(result.path) == LAYOUT
    assert findings(result.path, load(LAYOUT)) == []
    assert list(trials["trial_id"]) == [5, 6, 7]
    assert list(trials["trial_in_animal"]) == [3, -1, 4]
    assert list(trials["identity_source"]) == ["staff_asserted", "camera", "camera"]
    assert list(trials["lab_day"]) == [LAB_DAY.isoformat()] * 3
    assert list(trials["rig_outcome"]) == ["correct", "animal_changed", "correct"]
    assert list(trials["outcome"]) == ["correct", "abort", "correct"]
    identity = _identity(result.path)
    assert (identity["kiosk_session"], identity["lab_day"]) == (spec.session_id, LAB_DAY.isoformat())
    with h5py.File(result.path, "r") as handle:
        said = handle["/intervals/trials/rig_outcome"].attrs["description"]
    assert "left" in said and "animal_changed" in said


def test_a_kiosk_day_file_has_none_of_the_eye_maps_additions(kiosk_file):
    """Layout 6 adds a session's eye maps to layout 5 (design spec
    `2026-12-13-eye-maps-per-rerun-design.md`). A kiosk has no eye tracker and
    writes no eye_maps.jsonl, so its day's file has none of them: no trial
    column of a map's version or a rerun's mark, no rig eye-map log, and no
    eye calibration at all."""
    from wl_xsavefile.nwb.read import read_session

    result, _spec, _key, _landed = kiosk_file
    assert not {"mapping_version", "interlude"} & set(read_session(result.path).trials)
    with h5py.File(result.path, "r") as handle:
        assert "/processing/rig_record/eye_map_log" not in handle
        assert "/processing/behavior/eye_calibration" not in handle


def test_animal_changed_is_in_no_condition_count(kiosk_file):
    """Trial 6 ended `animal_changed`, so it is no trial of its condition's:
    the file's conditions and its runs' count trials 5 and 7 alone."""
    from wl_xsavefile.nwb.read import read_session

    result, _spec, _key, _landed = kiosk_file
    conditions = read_session(result.path).conditions

    assert list(conditions["condition"]) == ["touch"]
    assert list(conditions["n_trials"]) == [2]
    (run,) = result.description["runs"]
    assert [(entry["name"], entry["trials"]["total"]) for entry in run["conditions"]] == [("touch", 2)]
    assert run["conditions"][0]["trials"]["by_outcome"] == {"correct": 2}


def test_no_staff_name_in_the_file(kiosk_file):
    """Neither the name a staff member asserted an animal by (`asserted_by`)
    nor one a staff control was made by (`by`) is anywhere in the file: not
    in a table, a column, an attribute or a description. The control itself
    is there, by kind."""
    from wl_xsavefile.nwb.read import read_session
    from wl_xsavefile.synth.kiosk import STAFF

    result, _spec, _key, _landed = kiosk_file
    strings = _every_string(result.path)

    assert strings
    assert not [text for text in strings if STAFF["name"] in text]
    controls = read_session(result.path).controls
    assert controls is not None and list(controls["by_kind"]) == ["person"]


def test_a_rig_session_file_gains_no_kiosk_column_or_name(daemon_module, prefix, tmp_path_factory):
    """A rig session's file gains no kiosk column and names no kiosk: its
    identity's two kiosk fields are empty, and its trials have none of the
    three. The name its record gives who accepted a warning is in no string
    of it, as before (`nwb/rig_record.py`: by kind only). That the rest of
    a rig's file is unchanged but for its layout number is guard test 4's
    (`tests/schema/test_nwb_frozen_rebuild.py`)."""
    from tests.schema.test_nwb_layout import _rig_file
    from wl_xsavefile.nwb.read import read_session
    from wl_xsavefile.nwb.read_layouts.declared import findings, load

    (result,) = _rig_file(daemon_module, prefix, tmp_path_factory)
    assert result.status == "written", (result.reason, result.findings)

    assert findings(result.path, load(LAYOUT)) == []
    identity = _identity(result.path)
    assert (identity["layout"], identity["kiosk_session"], identity["lab_day"]) == (LAYOUT, "", "")
    assert not set(KIOSK_COLUMNS) & set(read_session(result.path).trials)
    assert not [text for text in _every_string(result.path) if "Typed Name" in text]


def test_the_file_notes_say_what_the_cut_left_out(kiosk_file):
    """The design's "counted in the session's notes" (sections 5.7 and 6.5;
    the final review's I3): the file's notes give the cut's counts in one
    plain sentence, as `events.KioskCut` stores them."""
    from wl_xsavefile.schema import events

    result, _spec, key, _landed = kiosk_file
    cut = (events.KioskCut & key).fetch1()

    notes = [note for note in result.description["notes"] if note.startswith("this kiosk lab day")]
    assert notes == [
        f"this kiosk lab day was cut from its kiosk session's shared sync-box stream: {cut['kept']} event(s) kept; "
        f"left out, {cut['other_trials']} trial(s) of another animal or another lab day, {cut['own_unlined']} "
        f"trial(s) of this animal's own on this day with a start and no trial line, and {cut['unattributed']} "
        "code(s) given to no animal"]


def test_the_notes_name_a_shortfall_declared_final_and_what_no_day_holds():
    """A record the kiosk's End declared left short names its files; decode
    errors no day holds and words the box never recorded are named too."""
    from wl_xsavefile.nwb.gather import kiosk_notes

    notes = kiosk_notes({"kept": 9, "other_trials": 2, "own_unlined": 1, "unattributed": 3,
                         "stray_decode_errors": 2, "unrecorded_words": 5,
                         "behind": "trials.jsonl, controls.jsonl"})

    assert notes[1:] == [
        "2 decode error(s) of the kiosk session's stream fall in no trial, so no animal's day holds them",
        "5 word(s) the kiosk logged were never recorded by the sync box (before its first word, after its "
        "last, or while it was down), so they are in no day's stream",
        "the kiosk's End declared this animal's record left short, final: trials.jsonl, controls.jsonl lack "
        "rows it wrote"]
    assert kiosk_notes({"kept": 9, "other_trials": 0, "own_unlined": 0, "unattributed": 0,
                        "stray_decode_errors": 0, "unrecorded_words": 0, "behind": ""})[1:] == []


def test_the_reader_names_the_kiosk_day(kiosk_file):
    """`nwb.read.read_identity` gives a kiosk file's two names (the Task 8
    review's Minor 2); a rig's file has neither (`test_identity_row` and the
    frozen v1 files)."""
    from wl_xsavefile.nwb.read import read_identity

    result, spec, _key, _landed = kiosk_file
    identity = read_identity(result.path)
    assert (identity.kiosk_session, identity.lab_day) == (spec.session_id, LAB_DAY)


# --- the trial-count cross-check on a kiosk day ------------------------------


def _tier(key) -> str:
    from wl_xsavefile.schema import timebase

    return (timebase.TimingProvenance & key).fetch1("tier")


def test_a_kiosk_day_with_no_task_file_reaches_tier_c(kiosk_file):
    """A kiosk's sync box is its one full-code record and it writes no task
    file: the codes' trial count, cross-checked against the animal's trial
    lines for the day, earns C (the controller's ruling, Task 8 fix round 1).
    The file above was built from exactly this."""
    _result, _spec, key, landed = kiosk_file

    assert not (landed / "syncbox" / "task.json").exists()
    assert _tier(key) == "C"


def test_a_kiosk_day_whose_lines_disagree_with_its_codes_is_tier_d(daemon_module, prefix, tmp_path_factory):
    """A trial line for the day that the stream never framed: its lines count
    four, its codes three, so the cross-check fails and the day is D; the
    animal's other day, whose lines agree, is C."""
    import json

    from tests.schema.frozen_cases import append_lane_rows, kiosk_spec, land_kiosk
    from wl_xsavefile.contracts.animals import animal_id

    first, second, drinker = (new_animal().subject for _ in range(3))
    spec = kiosk_spec(first, second, drinker, DAY)

    def stray(kiosk) -> None:
        lines = [json.loads(line) for line in (kiosk / second / "xcon" / "trials.jsonl").read_text().splitlines()]
        last = [line for line in lines if line.get("lab_day") == LAB_DAY.isoformat() and "trial_number" in line][-1]
        append_lane_rows(kiosk, second, "trials.jsonl", [{**last, "trial_number": 99, "index": last["index"] + 1}])

    keys = land_kiosk(daemon_module, prefix, tmp_path_factory, f"{second}-stray", spec, stray)

    assert _tier(keys[(animal_id(second), LAB_DAY)]) == "D"
    assert _tier(keys[(animal_id(second), DAY)]) == "C"


def test_a_duplicated_trial_line_is_one_trial_to_the_cross_check(daemon_module, prefix, tmp_path_factory):
    """A trial line written twice is one trial: the cross-check compares the
    distinct trial numbers on the day's lines with the codes' trials, so the
    day keeps its C (the deferred minor B7)."""
    import json

    from tests.schema.frozen_cases import append_lane_rows, kiosk_spec, land_kiosk
    from wl_xsavefile.contracts.animals import animal_id
    from wl_xsavefile.schema import timebase

    first, second, drinker = (new_animal().subject for _ in range(3))
    spec = kiosk_spec(first, second, drinker, DAY)

    def twice(kiosk) -> None:
        lines = [json.loads(line) for line in (kiosk / second / "xcon" / "trials.jsonl").read_text().splitlines()]
        last = [line for line in lines if line.get("lab_day") == LAB_DAY.isoformat() and "trial_number" in line][-1]
        append_lane_rows(kiosk, second, "trials.jsonl", [last])

    keys = land_kiosk(daemon_module, prefix, tmp_path_factory, f"{second}-twice", spec, twice)

    row = (timebase.TimingProvenance & keys[(animal_id(second), LAB_DAY)]).fetch1()
    assert (row["trial_count_agreement"], row["tier"]) == (1, "C")


def test_the_cross_check_compares_the_trial_numbers_not_their_count(daemon_module, prefix, tmp_path_factory,
                                                                    monkeypatch):
    """The day's lines and its codes must hold the same trial numbers, not
    only as many: a line numbered where the codes have no trial, beside a
    coded trial no line names, is a disagreement, and the day is D (the
    review's M1). The cut keeps the lined trials alone, so the lines are read
    here as if one number had changed after it."""
    import dataclasses

    from tests.schema.frozen_cases import kiosk_spec, land_kiosk
    from wl_xsavefile.contracts.animals import animal_id
    from wl_xsavefile.events import rigtrials
    from wl_xsavefile.schema import timebase

    first, second, drinker = (new_animal().subject for _ in range(3))
    keys = land_kiosk(daemon_module, prefix, tmp_path_factory, f"{second}-renumbered",
                      kiosk_spec(first, second, drinker, DAY))
    key = keys[(animal_id(second), LAB_DAY)]
    assert _tier(key) == "C"
    real = rigtrials.read_rig_trials

    def renumbered(session_dir, subject):
        record = real(session_dir, subject)
        last = record.trials[-1]
        return dataclasses.replace(record, trials=(*record.trials[:-1], dataclasses.replace(last, number=30000)))

    monkeypatch.setattr(rigtrials, "read_rig_trials", renumbered)
    (timebase.TimingProvenance & key).delete(prompt=False)
    timebase.TimingProvenance.populate(key)

    row = (timebase.TimingProvenance & key).fetch1()
    assert (row["trial_count_agreement"], row["tier"]) == (0, "D")


def test_a_kiosk_day_with_no_trial_earns_nothing_from_the_cross_check(daemon_module, prefix, tmp_path_factory):
    """The second animal's first lab day, every trial line of it carrying a
    trial number that is not a number: no trial on its lines, none in its
    codes, and its sync box timed as on any day. There is nothing to
    cross-check, so it earns no C from it, as a session with nothing to check
    against earns none: its agreement is null and the day is D (the deferred
    minor B8). Its other day keeps its C."""
    import json

    from tests.schema.frozen_cases import kiosk_spec, land_kiosk
    from wl_xsavefile.contracts.animals import animal_id
    from wl_xsavefile.ingest.sentinel import read_marker_at
    from wl_xsavefile.schema import pipeline, timebase
    from wl_xsavefile.synth.session import write_done_marker

    first, second, drinker = (new_animal().subject for _ in range(3))
    spec = kiosk_spec(first, second, drinker, DAY)

    def unnumbered(kiosk) -> None:
        xcon = kiosk / second / "xcon"
        lines = [json.loads(line) for line in (xcon / "trials.jsonl").read_text().splitlines()]
        lines = [{**line, "trial_number": str(line["trial_number"])}
                 if line.get("lab_day") == DAY.isoformat() and "trial_number" in line else line for line in lines]
        (xcon / "trials.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
        _state, marker = read_marker_at(xcon / "DONE")
        write_done_marker(xcon, "xcon", marker.transfer_finished_at)

    keys = land_kiosk(daemon_module, prefix, tmp_path_factory, f"{second}-unnumbered", spec, unnumbered)
    key = keys[(animal_id(second), DAY)]

    assert len(pipeline.trial.Trial & key) == 0
    row = (timebase.TimingProvenance & key).fetch1()
    assert (row["n_full_code_records"], row["decode_errors"], row["n_rejected_segments"]) == (1, 0, 0)
    assert (row["trial_count_agreement"], row["tier"]) == (None, "D")
    assert _tier(keys[(animal_id(second), LAB_DAY)]) == "C"


def test_a_decode_error_inside_a_trial_puts_only_its_day_at_tier_d(daemon_module, prefix, tmp_path_factory):
    """A decode error counts against the animal-day whose kept trial holds it
    (the user's decision on the final review's I4, "Only its own day"): one
    inside the first animal's first trial puts that day alone at D, and each
    other animal-day stays C."""
    import dataclasses

    from tests.schema.frozen_cases import kiosk_spec, land_kiosk
    from wl_xsavefile.contracts.animals import animal_id
    from wl_xsavefile.schema import events

    first, second, drinker = (new_animal().subject for _ in range(3))
    spec = dataclasses.replace(kiosk_spec(first, second, drinker, DAY), garbled=((1, "in"),))

    keys = land_kiosk(daemon_module, prefix, tmp_path_factory, f"{first}-garbled-in", spec)

    tiers = {day: _tier(key) for day, key in keys.items()}
    assert tiers.pop((animal_id(first), DAY)) == "D"
    assert set(tiers.values()) == {"C"} and len(tiers) == 3
    assert {(events.KioskCut & key).fetch1("stray_decode_errors") for key in keys.values()} == {0}


def test_a_decode_error_between_trials_leaves_every_days_tier(daemon_module, prefix, tmp_path_factory):
    """A decode error in no trial is kept by no animal-day: every day is C, as
    without it, and each day's `KioskCut` counts it as the kiosk session's."""
    import dataclasses

    from tests.schema.frozen_cases import kiosk_spec, land_kiosk
    from wl_xsavefile.schema import events

    first, second, drinker = (new_animal().subject for _ in range(3))
    spec = dataclasses.replace(kiosk_spec(first, second, drinker, DAY), garbled=((2, "after"),))

    keys = land_kiosk(daemon_module, prefix, tmp_path_factory, f"{first}-garbled-after", spec)

    assert len(keys) == 4 and {_tier(key) for key in keys.values()} == {"C"}
    assert {(events.KioskCut & key).fetch1("stray_decode_errors") for key in keys.values()} == {1}


# --- a kiosk day's training records: its own day's only, by kind only --------

#: A staff member as a kiosk's records name one, with an account: neither
#: may be stored or published for a kiosk day.
ACTOR = {"kind": "person", "name": "staff-1", "account": "staff-account-1"}
FIRST_DAY = datetime.date(2024, 3, 20)
SECOND_DAY = FIRST_DAY + datetime.timedelta(days=1)


@pytest.fixture(scope="module")
def two_days(daemon_module, prefix, tmp_path_factory):
    """A kiosk with no restart, so the first animal's run is open on both
    of its lab days; that animal's record holds, on each day, a control in
    that run, a control with no run, a change in the run and a warning with
    no run, each marked with its day, each by `ACTOR`. Both days built:
    `{day: (key, built file)}`, and the run each day's starts are in."""
    from tests.schema.frozen_cases import append_lane_rows, kiosk_canonical, kiosk_spec, land_kiosk, lane_starts
    from wl_xsavefile.contracts.animals import animal_id
    from wl_xsavefile.nwb.build import build

    first, second, drinker = (new_animal().subject for _ in range(3))
    spec = kiosk_spec(first, second, drinker, FIRST_DAY, restart=False)
    runs = {}

    def records(kiosk) -> None:
        controls, changes, warnings = [], [], []
        for day in (FIRST_DAY, SECOND_DAY):
            start = lane_starts(kiosk, first, day)[0]
            runs[day] = start["run"]
            at = start["at"]
            controls += [
                {"kind": "pause", "by": ACTOR, "at": at + 0.5, "at_local": None, "trial_index": 0,
                 "event_code": None, "run": start["run"], "mark": f"in-run-{day}", "asked": {"by": ACTOR}},
                {"kind": "note", "by": ACTOR, "at": at + 0.7, "at_local": None, "trial_index": None,
                 "event_code": None, "run": None, "mark": f"no-run-{day}"}]
            changes.append({"name": f"hold_{day.day}", "was": 1, "now": 2, "run": start["run"], "sequence": day.day,
                            "kind": "set", "at": at + 0.9, "event_code": None, "by": ACTOR,
                            "staged_by": ACTOR})
            warnings.append({"code": f"warned-{day}", "run": None, "at": at + 0.3, "at_local": None,
                             "accepted_in": ["training"], "how": "start", "by": ACTOR})
        append_lane_rows(kiosk, first, "controls.jsonl", controls)
        append_lane_rows(kiosk, first, "parameter_changes.jsonl", changes)
        append_lane_rows(kiosk, first, "warnings.jsonl", warnings)

    keys = land_kiosk(daemon_module, prefix, tmp_path_factory, f"{first}-days", spec, records)
    out = {}
    for day in (FIRST_DAY, SECOND_DAY):
        key = keys[(animal_id(first), day)]
        result = build(kiosk_canonical(daemon_module, prefix, key, f"{first}-day-{day}"),
                       tmp_path_factory.mktemp(f"kiosk-day-{day}"))
        assert result.status == "written", (result.reason, result.findings)
        out[day] = (key, result)
    return out, runs


def _marks(path) -> dict[str, set[str]]:
    """What the file holds of the records: each control's mark, each
    change's setting and each warning's code."""
    import json

    from wl_xsavefile.nwb.read import read_session

    session = read_session(path)
    with h5py.File(path, "r") as handle:
        group = handle.get("/processing/rig_record/accepted_warnings")
        codes = set() if group is None else {
            value.decode() if isinstance(value, bytes) else str(value) for value in group["code"][()]}
    return {
        "controls": set() if session.controls is None else {
            json.loads(detail).get("mark") for detail in session.controls["detail"]},
        "changes": set() if session.parameter_changes is None else set(session.parameter_changes["setting"]),
        "warnings": codes,
    }


def _stored(key) -> dict[str, set[str]]:
    import json

    from wl_xsavefile.schema import core

    return {
        "controls": {json.loads(row["detail"]).get("mark") for row in (core.RigControl & key).to_dicts()},
        "changes": {row["name"] for row in (core.ParameterChange & key).to_dicts()},
        "warnings": {row["code"] for row in (core.AcceptedWarning & key).to_dicts()},
    }


def test_the_run_is_open_on_both_days(two_days):
    """The premise of the next test: both days' trials are in one run of the
    lane's, which each day's session measures."""
    from wl_xsavefile.schema import core

    built, runs = two_days
    assert runs[FIRST_DAY] == runs[SECOND_DAY]
    assert all(len(core.Run & key) for key, _result in built.values())


@pytest.mark.parametrize("day", [FIRST_DAY, SECOND_DAY])
def test_a_kiosk_days_records_are_its_own_days_only(two_days, day):
    """Each day's file, and its database rows, hold that day's control in the
    run open on both days, its control with no run, its change and its
    warning, and none of the other day's: a record is a day's by its
    wall-clock instant (design spec `2026-12-13-kiosk-intake-design.md`, the
    Task 8 review's Important 1)."""
    built, _runs = two_days
    key, result = built[day]
    own = {"controls": {f"in-run-{day}", f"no-run-{day}"}, "changes": {f"hold_{day.day}"},
           "warnings": {f"warned-{day}"}}

    assert _marks(result.path) == own
    assert _stored(key) == own


def test_no_staff_name_or_account_is_stored_for_a_kiosk_day(two_days):
    """A kiosk day's controls, changes and accepted warnings keep who acted
    by kind only: no name, account, issuer or token in any column, the
    stored line included (the intake's global constraint; the Task 8 review's fix 3)."""
    from wl_xsavefile.schema import core

    built, _runs = two_days
    for key, result in built.values():
        rows = [*(core.RigControl & key).to_dicts(), *(core.ParameterChange & key).to_dicts(),
                *(core.AcceptedWarning & key).to_dicts()]
        assert len(rows) == 4
        assert {row["by_kind"] for row in rows} == {"person"}
        assert all(row[field] is None for row in rows for field in ("by_name", "by_account", "by_issuer",
                                                                    "by_token_id"))
        text = repr(rows)
        assert ACTOR["name"] not in text and ACTOR["account"] not in text
        assert not [string for string in _every_string(result.path)
                    if ACTOR["name"] in string or ACTOR["account"] in string]
