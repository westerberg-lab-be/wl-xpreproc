"""A kiosk animal's lab day in the rig's own records (design spec
`2026-12-13-kiosk-intake-design.md` sections 2, 5.7 and 6.5-6.6; wl-xcon's
`docs/pending-wl-preproc-amendments.md`, "What a kiosk's record adds, beside
a rig's", at `3cbac978`).

Every kiosk case reads a real day copy (`ingest.kiosk.build_day_copy`) of the
synthetic kiosk session (`synth/kiosk.py`): two animals interleaved over lab
days 2027-03-14 and 2027-03-15, a restart between them, a trial ended `left`,
one ended `animal_changed`, and monkB's lane stopped by staff."""

from __future__ import annotations

import dataclasses
import datetime
import hashlib
import json
from pathlib import Path

from wl_xsavefile.contracts.events import Marker
from wl_xsavefile.contracts.kiosk import LAB_ZONE
from wl_xsavefile.ingest.kiosk import build_day_copy, check_animal, lab_days
from wl_xsavefile.synth.kiosk import KIOSK_SPEC, OUTCOME_CODES, STAFF, write_kiosk_session

DAY1, DAY2 = datetime.date(2027, 3, 14), datetime.date(2027, 3, 15)
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "xcon"


def _copy(tmp_path, animal, day, spec=KIOSK_SPEC):
    """`animal`'s copy of lab day `day`, and its subject as the pipeline keys
    it (its manifest's)."""
    kiosk = tmp_path / "in" / spec.session_id
    if not kiosk.exists():
        kiosk = write_kiosk_session(tmp_path / "in", spec)
    state, manifest = check_animal(kiosk, kiosk / animal, verify=True)
    assert state == "ready", state
    return build_day_copy(kiosk, kiosk / animal, manifest, day, tmp_path / "out"), manifest.subject


def test_gap_rows_are_breaks_not_problems(tmp_path):
    """wl-xcon writes a `gap` row into `trials.jsonl` before the trial that
    ends a break; it carries no `index`, `run` or `trial_number`, and a rig
    reader would report it. Here it is a break: no trial, no problem."""
    from wl_xsavefile.events.rigtrials import read_rig_trials

    copy, subject = _copy(tmp_path, "monkA", DAY1)
    lines = [json.loads(line) for line in (copy / "xcon" / "trials.jsonl").read_text("utf-8").splitlines()]
    assert any(line.get("kind") == "gap" for line in lines)
    record = read_rig_trials(copy, subject)
    assert record.problems == ()
    assert [trial.number for trial in record.trials] == [1, 3]


def test_only_the_copys_day_is_read(tmp_path):
    from wl_xsavefile.events.kiosk import day_trial_numbers
    from wl_xsavefile.events.rigtrials import read_rig_trials

    one, subject = _copy(tmp_path, "monkA", DAY1)
    two, _ = _copy(tmp_path, "monkA", DAY2)
    assert [trial.number for trial in read_rig_trials(two, subject).trials] == [5, 8, 9]
    assert {trial.lab_day for trial in read_rig_trials(two, subject).trials} == {DAY2}
    assert day_trial_numbers(one, subject) == frozenset({1, 3})
    assert day_trial_numbers(two, subject) == frozenset({5, 8, 9})
    b_two, b_subject = _copy(tmp_path, "monkB", DAY2)
    assert day_trial_numbers(b_two, b_subject) == frozenset({6, 7})
    # A rig session is no kiosk day.
    assert day_trial_numbers(FIXTURES / "demo-testmonk", "testmonk") is None


def test_a_trial_across_midnight_is_in_its_lines_day_only(tmp_path):
    """A trial that starts a second before Brussels midnight ends after it;
    its line's `lab_day` is the day it started on, and that is the one day it
    is read on."""
    from wl_xsavefile.events.kiosk import day_trial_numbers
    from wl_xsavefile.events.rigtrials import read_rig_trials

    spec = dataclasses.replace(
        KIOSK_SPEC, started_at=datetime.datetime(2027, 3, 14, 23, 59, 57, tzinfo=LAB_ZONE),
        trials=(("monkA", 1, "2027-03-14", "correct"), ("monkA", 2, "2027-03-15", "correct"),
                ("monkB", 3, "2027-03-15", "correct")),
        restart_after_trial=None, staff_stop=None)
    kiosk = write_kiosk_session(tmp_path / "in", spec)
    words = [json.loads(line) for line in (kiosk / "kiosk" / "words.jsonl").read_text("utf-8").splitlines()]
    # Trial 1 started before midnight and its outcome and TRIAL_END were sent
    # after it, before trial 2's TRIAL_START: it crossed.
    midnight = datetime.datetime(2027, 3, 15, tzinfo=LAB_ZONE).timestamp()
    codes = [word["word"] for word in words]
    first_after = next(i for i, word in enumerate(words) if word["at"] >= midnight)
    assert codes.index(Marker.TRIAL_START.value) < first_after
    assert codes[first_after:first_after + 2] == [OUTCOME_CODES["correct"], Marker.TRIAL_END.value]
    assert lab_days(kiosk / "monkA", "monka") == [DAY1, DAY2]
    one, subject = _copy(tmp_path, "monkA", DAY1, spec)
    two, _ = _copy(tmp_path, "monkA", DAY2, spec)
    assert day_trial_numbers(one, subject) == frozenset({1})
    assert day_trial_numbers(two, subject) == frozenset({2})
    assert [trial.number for trial in read_rig_trials(one, subject).trials] == [1]


def test_staff_assertion_is_a_flag_and_no_name(tmp_path):
    """`asserted_by` names a staff member; the repository and its files are
    public, so it is read nowhere and stored nowhere. `staff_asserted` is the
    only trace that staff confirmed the animal."""
    from wl_xsavefile.events.rigtrials import RigTrial, read_rig_trials

    copy, subject = _copy(tmp_path, "monkA", DAY2)
    raw = (copy / "xcon" / "trials.jsonl").read_text("utf-8")
    assert STAFF["name"] in raw  # the line does name them
    trials = read_rig_trials(copy, subject).trials
    assert [(trial.number, trial.identity_source, trial.staff_asserted) for trial in trials] == [
        (5, "staff_asserted", True), (8, "camera", False), (9, "camera", False)]
    assert "asserted_by" not in {field.name for field in dataclasses.fields(RigTrial)}
    for trial in trials:
        for field in dataclasses.fields(trial):
            value = getattr(trial, field.name)
            assert STAFF["name"] not in repr(value), (trial.number, field.name)
            assert value != STAFF


def test_left_and_animal_changed_are_kept_as_rig_outcomes(tmp_path):
    """Both are strobed as `TRIAL_ABORT`; the record's word is kept as the
    rig's outcome. A trial ended `animal_changed` is no trial of the animal's
    own count (`trial_in_animal` null)."""
    from wl_xsavefile.events.rigtrials import read_rig_trials

    a_one, a_subject = _copy(tmp_path, "monkA", DAY1)
    b_two, b_subject = _copy(tmp_path, "monkB", DAY2)
    a = {trial.number: trial for trial in read_rig_trials(a_one, a_subject).trials}
    b = {trial.number: trial for trial in read_rig_trials(b_two, b_subject).trials}
    assert (a[3].outcome, a[3].trial_in_animal, a[3].lab_day) == ("left", 2, DAY1)
    assert (b[6].outcome, b[6].trial_in_animal, b[6].lab_day) == ("animal_changed", None, DAY2)
    assert (b[7].outcome, b[7].trial_in_animal) == ("correct", 3)
    assert {"trial_in_animal", "identity_source", "lab_day"} <= a[3].carries


def test_runs_join_by_their_wire_number(tmp_path):
    """Each lane numbers its runs from 1; the wire's are the session's, with
    one skipped at the restart. monkA's second run is wire 4: after its own 1,
    monkB's 2 and the restart's skipped 3."""
    from wl_xsavefile.events.kiosk import read_numbered
    from wl_xsavefile.events.rigruns import read_rig_runs

    a_one, a_subject = _copy(tmp_path, "monkA", DAY1)
    a_two, _ = _copy(tmp_path, "monkA", DAY2)
    b_one, b_subject = _copy(tmp_path, "monkB", DAY1)
    assert read_numbered(a_two, "monkA") == {("run", 1): 1, ("block", 1): 1, ("run", 2): 4, ("block", 2): 4}
    assert read_numbered(a_two, a_subject) == read_numbered(a_two, "monkA")
    assert read_numbered(b_one, b_subject) == {("run", 1): 2, ("block", 1): 2, ("run", 2): 5, ("block", 2): 5}
    one, two, b = read_rig_runs(a_one, a_subject), read_rig_runs(a_two, a_subject), read_rig_runs(b_one, b_subject)
    assert [(run.number, run.own_number) for run in one.runs] == [(1, 1)]
    assert [(run.number, run.own_number) for run in two.runs] == [(4, 2)]
    assert [(run.number, run.own_number) for run in b.runs] == [(2, 1)]
    assert two.runs[0].stopped_because == "the kiosk session ended"
    assert two.run_numbers == {1: 4}
    assert (one.problems, two.problems, b.problems) == ((), (), ())


def test_a_record_left_behind_names_its_files(tmp_path):
    """A shortfall declared final (design section 5.7): the session log's
    `closed` row names, by animal, the files the End left short."""
    from wl_xsavefile.events.kiosk import behind_files

    spec = dataclasses.replace(KIOSK_SPEC, behind=(("monkA", "trials.jsonl", 1),))
    a_two, a_subject = _copy(tmp_path, "monkA", DAY2, spec)
    b_two, b_subject = _copy(tmp_path, "monkB", DAY2, spec)
    assert behind_files(a_two, a_subject) == ("trials.jsonl",)
    assert behind_files(b_two, b_subject) == ()
    whole, subject = _copy(tmp_path / "whole", "monkA", DAY2)
    assert behind_files(whole, subject) == ()


def test_a_row_its_file_refused_is_read_back_from_the_session_log(tmp_path):
    """wl-xcon carries a row an animal's own file refused on the session
    log, as a `lane_row`; the reader's rule (`record.whole_lines`) puts it
    after the file's own rows."""
    from wl_xsavefile.events.kiosk import day_trial_numbers
    from wl_xsavefile.events.rigtrials import read_rig_trials

    spec = dataclasses.replace(KIOSK_SPEC, carried=(("monkA", 9),), behind=(("monkA", "trials.jsonl", 1),))
    copy, subject = _copy(tmp_path, "monkA", DAY2, spec)
    held = [json.loads(line) for line in (copy / "xcon" / "trials.jsonl").read_text("utf-8").splitlines()]
    assert 9 not in {line.get("trial_number") for line in held}
    log = [json.loads(line) for line in (copy / "kiosk" / "session.jsonl").read_text("utf-8").splitlines()]
    (carried,) = [row for row in log if row["kind"] == "lane_row"]
    assert (carried["animal"], carried["file"], carried["row"]["trial_number"]) == ("monkA", "trials.jsonl", 9)
    record = read_rig_trials(copy, subject)
    assert [trial.number for trial in record.trials] == [5, 8, 9] and record.problems == ()
    assert day_trial_numbers(copy, subject) == frozenset({5, 8, 9})



def test_a_torn_line_is_said_not_passed_over(tmp_path):
    """wl-xcon's rule passes over a line that is not a row; this reader, as a
    rig's, says so by its line number."""
    from wl_xsavefile.events.rigtrials import read_rig_trials

    copy, subject = _copy(tmp_path, "monkA", DAY2)
    path = copy / "xcon" / "trials.jsonl"
    lines = path.read_text("utf-8").splitlines()
    path.write_text("\n".join(lines) + "\n" + '{"torn', encoding="utf-8")
    record = read_rig_trials(copy, subject)
    assert [trial.number for trial in record.trials] == [5, 8, 9]
    assert record.problems == (f"line {len(lines) + 1}: not JSON",)

def _rows(*rows):
    return "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)


def test_whole_lines_counts_a_mended_row_once(tmp_path):
    """The port of wl-xcon's `whole_lines`: the file's rows, then the rows the
    log carried for it after the last `fault_cleared` naming it, less those
    the file already ends with (a mend wrote them). Another animal's and
    another file's carried rows are not this file's."""
    from wl_xsavefile.events.kiosk import whole_lines

    a, b, c, d = ({"trial_number": n} for n in (1, 2, 3, 4))
    (tmp_path / "trials.jsonl").write_text(_rows(a, b) + "{torn", encoding="utf-8")
    log = [{"kind": "lane_row", "animal": "monkA", "file": "trials.jsonl", "row": {"trial_number": 0}},
           {"kind": "fault_cleared", "animal": "monkA", "file": "/somewhere/xcon/trials.jsonl"},
           {"kind": "lane_row", "animal": "monkA", "file": "trials.jsonl", "row": b},
           {"kind": "lane_row", "animal": "monkB", "file": "trials.jsonl", "row": d},
           {"kind": "lane_row", "animal": "monkA", "file": "runs.jsonl", "row": d},
           {"kind": "lane_row", "animal": "monkA", "file": "trials.jsonl", "row": c}]
    lines = whole_lines(tmp_path, "trials.jsonl", log, "monkA")
    assert [json.loads(line) for line in lines] == [a, b, c]
    assert whole_lines(tmp_path / "nowhere", "trials.jsonl", log, "monkA") == [
        json.dumps(b, sort_keys=True), json.dumps(c, sort_keys=True)]


# Fields the kiosk reading adds; a rig session holds None in each.
KIOSK_FIELDS = {"trial_in_animal", "identity_source", "lab_day", "own_number"}
# Fields eye maps adds to a trial line (one eye map per rerun of the dots); a
# rig session without a calibration rerun holds None in each.
EYE_MAP_FIELDS = {"mapping_version", "interlude"}
NEW_FIELDS = KIOSK_FIELDS | EYE_MAP_FIELDS
# Fields the readers gained since the digest was taken (design spec
# `2026-12-24-rewards-and-tokens-design.md`): left out of it only where they
# hold None, so a record from before them must still read None in each.
SINCE = {"reward_sizes", "task_amounts_changed", "pour_wait_s", "run_s", "rewards", "tokens", "reward_record",
         "rig_rt_s", "software"}


def _canonical(value):
    if dataclasses.is_dataclass(value):
        return {field.name: _canonical(getattr(value, field.name)) for field in dataclasses.fields(value)
                if field.name not in NEW_FIELDS
                and not (field.name in SINCE and getattr(value, field.name) is None)}
    if isinstance(value, dict):
        return {str(key): _canonical(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_canonical(item) for item in value)
    return value


def rig_digest(session_dir, subject):
    """A sha256 of everything the three readers return for a rig session,
    every field but those the kiosk reading and eye maps add."""
    from wl_xsavefile.events.rigruns import read_rig_runs
    from wl_xsavefile.events.rigtrials import read_rig_trials
    from wl_xsavefile.timebase.labtime import read_clock_rows, read_lab_timeline

    read = [read_rig_trials(session_dir, subject), read_rig_runs(session_dir, subject),
            read_lab_timeline(session_dir), read_clock_rows(session_dir)]
    return hashlib.sha256(json.dumps(_canonical(read), sort_keys=True).encode()).hexdigest()


# `rig_digest(FIXTURES / "demo-testmonk", "testmonk")` computed on this branch
# at b9ce8980, before the kiosk reading was added.
RIG_DIGEST = "647f3c17e0582502b156b85cd81f8db27275aab28461dab17ec0ce5fad02ffa7"


def test_a_rig_session_reads_exactly_as_before():
    """No `kiosk-day.json`: every reader returns what it returned before the
    kiosk day was taught, field for field, and the kiosk's fields are None."""
    from wl_xsavefile.events.rigruns import read_rig_runs
    from wl_xsavefile.events.rigtrials import read_rig_trials

    session = FIXTURES / "demo-testmonk"
    assert not (session / "kiosk-day.json").exists()
    assert rig_digest(session, "testmonk") == RIG_DIGEST
    trials = read_rig_trials(session, "testmonk").trials
    runs = read_rig_runs(session, "testmonk").runs
    assert trials and runs
    assert all((trial.trial_in_animal, trial.identity_source, trial.lab_day, trial.staff_asserted)
               == (None, None, None, False) for trial in trials)
    assert all(run.own_number is None for run in runs)
    assert all((trial.mapping_version, trial.interlude) == (None, None) for trial in trials)
