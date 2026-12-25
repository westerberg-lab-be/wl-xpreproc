"""A kiosk animal's lab day built from the shared sync-box stream cut to that
day (design spec `2026-12-13-kiosk-intake-design.md` sections 6.5 and 6.7):
its `Event`, `Trial`, `Block` and `Run` rows hold nothing of another animal's
or day's, `events.KioskCut` counts what the cut dropped, and a trial number
past what `trial_id` holds refuses the day rather than leave the trial out.
A rig session is built exactly as before."""

from __future__ import annotations

import dataclasses
import datetime
import itertools

import pytest

from wl_xsavefile.schema import events

DAY1, DAY2 = datetime.date(2027, 3, 14), datetime.date(2027, 3, 15)

_minutes = itertools.count()


@pytest.fixture(scope="module")
def events_activated(dj_conn, prefix):
    events.activate(prefix=prefix)
    return events


def _session(subject: str) -> dict:
    """`subject` in Lab/Subject, and a new Session of it, its key returned."""
    from wl_xsavefile.schema import pipeline

    pipeline.lab.Lab.insert1({"lab": "wl", "lab_name": "Westerberg", "address": "y", "time_zone": "UTC"},
                             skip_duplicates=True)
    pipeline.subject.Subject.insert1({"subject": subject, "sex": "M", "subject_birth_date": datetime.date(2020, 1, 1),
                                      "subject_description": ""}, skip_duplicates=True)
    key = {"subject": subject,
           "session_datetime": datetime.datetime(2027, 4, 1, 9, 0) + datetime.timedelta(minutes=next(_minutes))}
    pipeline.Session.insert1(key, skip_duplicates=True)
    return key


def _day_copy(tmp_path, animal: str, day: datetime.date, spec=None):
    """`animal`'s copy of lab day `day` of the synthetic kiosk session, and a
    Session for it keyed by its manifest's subject."""
    from wl_xsavefile.ingest.kiosk import build_day_copy, check_animal
    from wl_xsavefile.synth.kiosk import KIOSK_SPEC, write_kiosk_session

    spec = spec or KIOSK_SPEC
    kiosk = tmp_path / "in" / spec.session_id
    if not kiosk.exists():
        kiosk = write_kiosk_session(tmp_path / "in", spec)
    state, manifest = check_animal(kiosk, kiosk / animal, verify=True)
    assert state == "ready", state
    copy = build_day_copy(kiosk, kiosk / animal, manifest, day, tmp_path / "out")
    return _session(manifest.subject), copy


def test_a_rig_session_populates_exactly_as_before(events_activated, tmp_path):
    """The CI recipe, a rig session with no day file: the counts measured at
    the branch head before the cut existed (749dd2a8), and no `KioskCut` row."""
    from wl_xsavefile.schema import core, pipeline
    from wl_xsavefile.synth.recipe import RECIPES
    from wl_xsavefile.synth.session import generate_session

    recipe = RECIPES["ci"]
    generate_session(tmp_path, recipe)
    key = _session(recipe.subject)

    events.populate_session(key, tmp_path / recipe.session_id)

    assert len(pipeline.event.Event & key) == 22
    assert len(pipeline.event.Event.Attribute & key) == 8
    assert sorted((pipeline.trial.Trial & key).to_arrays("trial_id")) == [1, 2, 3, 4]
    assert sorted((pipeline.trial.Block & key).to_arrays("block_id")) == [1, 2]
    assert len(pipeline.trial.BlockTrial & key) == 4
    assert len(core.Run & key) == 0
    assert len(events.KioskCut & key) == 0


@pytest.mark.parametrize(("animal", "day", "trials", "runs", "blocks"), [
    ("monkA", DAY1, [1, 3], [1], [1]),
    ("monkA", DAY2, [5, 8, 9], [4], [4]),
    ("monkB", DAY1, [2, 4], [2], [2]),
    ("monkB", DAY2, [6, 7], [5], [5]),
])
def test_a_kiosk_day_populates_only_its_animals_trials(events_activated, tmp_path, animal, day, trials, runs,
                                                         blocks):
    """Each animal-day's `Trial` ids are its day's wire numbers from its own
    trial lines, its runs and blocks are its own open at them, no other
    trial's number is in its `Event` attributes, and `KioskCut` counts the
    other animal's and day's trials."""
    from wl_xsavefile.events.kiosk import day_trial_numbers
    from wl_xsavefile.schema import core, pipeline
    from wl_xsavefile.synth.kiosk import KIOSK_SPEC

    key, copy = _day_copy(tmp_path, animal, day)
    assert sorted(day_trial_numbers(copy, key["subject"])) == trials

    events.populate_session(key, copy)

    assert sorted((pipeline.trial.Trial & key).to_arrays("trial_id")) == trials
    numbers = (pipeline.event.Event.Attribute & key & {"attribute_name": "trial_id"}).to_arrays("attribute_value")
    assert sorted(int(n) for n in numbers) == trials
    assert sorted((core.Run & key).to_arrays("run_number")) == runs
    assert sorted((pipeline.trial.Block & key).to_arrays("block_id")) == blocks
    cut = (events.KioskCut & key).fetch1()
    assert cut["other_trials"] == len(KIOSK_SPEC.trials) - len(trials)
    assert cut["kept"] > 0 and cut["unattributed"] > 0
    assert cut["behind"] == ""


def test_a_kiosk_day_left_short_names_its_files(events_activated, tmp_path, prefix):
    """A shortfall the End declared final (design section 5.7) is on the
    day's `KioskCut` row, by file, and the daily report names the day."""
    from tests.cli.test_report import _declared_count, _line_for, _section
    from wl_xsavefile.cli.report import build_report
    from wl_xsavefile.schema import ingest
    from wl_xsavefile.synth.kiosk import KIOSK_SPEC

    spec = dataclasses.replace(KIOSK_SPEC, behind=(("monkA", "trials.jsonl", 1),))
    key, copy = _day_copy(tmp_path, "monkA", DAY2, spec)
    ingested_at = key["session_datetime"] + datetime.timedelta(hours=1)
    ingest.Ingestion.insert1({**key, "ingested_at": ingested_at, "session_dir": str(copy), "integrity": "verified",
                              "topology": {"syncbox": "present"}, "manifest_hash": "0" * 64})

    events.populate_session(key, copy)

    assert (events.KioskCut & key).fetch1("behind") == "trials.jsonl"
    body = build_report(tmp_path / "out", prefix=prefix,
                        now=(ingested_at + datetime.timedelta(hours=1)).replace(tzinfo=datetime.UTC))
    section = _section(body, "Kiosk days left short (24 h)")
    line = _line_for(section, f"@ {key['session_datetime']:%Y-%m-%d %H:%M}")
    assert f"`{copy.name}`" in line and line.endswith("declared final: trials.jsonl")
    assert _declared_count(section) == len([line for line in section.splitlines() if line.startswith("- ")])


def test_a_trial_number_over_the_cap_refuses_the_day(events_activated, tmp_path):
    """`trial_id` is a smallint: a kept trial numbered past 32767 refuses the
    whole day with that reason, before any row is written, rather than leave
    the trial out as a rig session's build does."""
    from wl_xsavefile.schema import pipeline
    from wl_xsavefile.synth.kiosk import KIOSK_SPEC

    spec = dataclasses.replace(
        KIOSK_SPEC, trials=(("monkA", 1, "2027-03-14", "correct"), ("monkB", 2, "2027-03-14", "correct"),
                            ("monkA", 40000, "2027-03-14", "correct")),
        restart_after_trial=None, staff_stop=None)
    key, copy = _day_copy(tmp_path, "monkA", DAY1, spec)

    with pytest.raises(ValueError, match=r"kiosk day: trial number 40000 is above 32767"):
        events.populate_session(key, copy)

    assert len(pipeline.trial.Trial & key) == 0
    assert len(pipeline.event.Event & key) == 0
    assert len(pipeline.event.BehaviorRecording & key) == 0
    assert len(events.KioskCut & key) == 0


def _published_events(key: dict, copy) -> list[dict]:
    """The task event rows `nwb/gather.py` would publish for `key`'s runs,
    built by its own `_events` over the runs the event stage measured."""
    from wl_xsavefile.nwb import gather
    from wl_xsavefile.schema import core
    from wl_xsavefile.timebase.clock import clock_for

    run_rows = [{"run_number": row["run_number"], "start_s": float(row["run_start_time"]),
                 "end_s": float(row["run_stop_time"])} for row in (core.Run & key).to_dicts()]
    assert run_rows
    return gather._events(run_rows, key, clock_for(key, copy))


@pytest.mark.parametrize(("animal", "day"), [("monkA", DAY1), ("monkA", DAY2), ("monkB", DAY1), ("monkB", DAY2)])
def test_a_kiosk_days_published_events_hold_no_other_animals_code(events_activated, tmp_path, animal, day):
    """The NWB file's events table is read from the stream, not from `Event`
    (`nwb/event_rows.py`), so it must read the same cut stream: on a kiosk
    the animals' trials interleave inside each one's runs, and the uncut
    stream published the other animal's trials (Task 6 review, Critical 1).
    Every `TRIAL_NUMBER` row and every row's trial is the day's own."""
    from wl_xsavefile.events.kiosk import day_trial_numbers

    key, copy = _day_copy(tmp_path, animal, day)
    events.populate_session(key, copy)
    trials = day_trial_numbers(copy, key["subject"])

    rows = _published_events(key, copy)

    assert {row["trial_id"] for row in rows if row["event_type"] == "TRIAL_NUMBER"} == set(trials)
    assert {row["in_trial"] for row in rows} <= {*trials, -1}
    assert not {row["code"] for row in rows} & {4135, 4136, 4137}


def test_words_and_stream_disagreeing_refuse_the_day(events_activated, tmp_path):
    """A kiosk day's ends are joined to the stream through `kiosk/words.jsonl`,
    word for word (design 6.5): a word that disagrees refuses the whole day
    with the first disagreement, before any row is written, as the
    trial-number cap does (plan Task 7)."""
    import json

    from wl_xsavefile.schema import pipeline

    key, copy = _day_copy(tmp_path, "monkA", DAY1)
    path = copy / "kiosk" / "words.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    rows[3]["word"] = 9999
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")

    with pytest.raises(ValueError, match=r"kiosk day: .*kiosk/words.jsonl"):
        events.populate_session(key, copy)

    assert len(pipeline.trial.Trial & key) == 0
    assert len(pipeline.event.Event & key) == 0
    assert len(pipeline.event.BehaviorRecording & key) == 0
    assert len(events.KioskCut & key) == 0


@pytest.mark.parametrize("how", ["missing", "empty"])
def test_a_missing_or_empty_word_log_is_a_named_problem(events_activated, tmp_path, how):
    """Under a working sync box, a kiosk day with no `kiosk/words.jsonl`, or
    an empty one, joins no end to its row, so every end is counted as no
    one's. That is said, as a problem of the day's record where the other
    kiosk read problems are (`core.RunRecordProblem`), not left silent (the
    deferred minor C11, the review's M4)."""
    from wl_xsavefile.schema import core

    key, copy = _day_copy(tmp_path, "monkA", DAY1)
    path = copy / "kiosk" / "words.jsonl"
    if how == "missing":
        path.unlink()
    else:
        path.write_bytes(b"")

    events.populate_session(key, copy)

    problems = (core.RunRecordProblem & key).to_arrays("problem").tolist()
    assert [problem for problem in problems if problem.startswith("kiosk/words.jsonl")] == [
        f"kiosk/words.jsonl is {how}, so no end word of the sync box's stream is joined to the session log's "
        "row naming its animal: every end is counted as no one's"]
    assert (events.KioskCut & key).fetch1("unattributed") > 0


def test_a_word_log_present_is_no_problem(events_activated, tmp_path):
    from wl_xsavefile.schema import core

    key, copy = _day_copy(tmp_path, "monkA", DAY1)

    events.populate_session(key, copy)

    assert not [p for p in (core.RunRecordProblem & key).to_arrays("problem").tolist() if p.startswith("kiosk/")]
