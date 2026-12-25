"""A session's `xeyes/` folder is checked before the session lands (design spec
2026-12-19-xeyes-reader-design.md sections 5 and 6).

The checks that read files run on copies of wl-xeyes' `deeper` golden, the only
one with a `recordings.json` and a `DONE` (spec section 15.9). The golden itself
is never changed: each test copies it to `tmp_path` and edits the copy.

Three tests use the synthetic xeyes writer (`synth/xeyes.py::write_xeyes`): a
whole session of this repository's own, never in place of a golden.
"""

from __future__ import annotations

import datetime
import json
import shutil
from pathlib import Path

import pytest

from tests.xeyes_goldens import GOLDEN
from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM, SessionLayout
from wl_xsavefile.ingest import landing, watcher
from wl_xsavefile.ingest.watcher import Outcome, scan_once
from wl_xsavefile.ingest.xeyes import Refusal, check_xeyes, has_eye_data
from wl_xsavefile.schema import core, ingest, pipeline
from wl_xsavefile.synth.recipe import CI_RECIPE, EYE_RECIPE
from wl_xsavefile.synth.session import generate_session, write_done_marker

DEEPER_SESSION = "2027-01-14_01"
TWO_TRACKERS_WORDS = (
    "a session with data from both eye trackers: the pipeline cannot choose between two eye records"
)


def copy_into_session(golden: Path, root: Path, session_id: str = DEEPER_SESSION) -> Path:
    """A copy of a golden's `xeyes/`, unchanged, as `<root>/<session_id>/xeyes`. The session folder."""
    session = root / session_id
    shutil.copytree(golden, session / XEYES_SYSTEM)
    return session


def _edit_live_json(xeyes: Path, number: int, **changes) -> None:
    path = xeyes / str(number) / "live.json"
    about = json.loads(path.read_text(encoding="utf-8"))
    about.update(changes)
    path.write_text(json.dumps(about), encoding="utf-8")


def _edit_recordings_json(xeyes: Path, **changes) -> None:
    path = xeyes / "recordings.json"
    about = json.loads(path.read_text(encoding="utf-8"))
    about.update(changes)
    path.write_text(json.dumps(about), encoding="utf-8")


# --- check_xeyes, on copies of deeper ----------------------------------------------------------------------------


def test_deeper_is_taken_with_a_null_session_noted():
    refusal, notes = check_xeyes(GOLDEN["deeper"], DEEPER_SESSION)
    # One note: recordings.json's null session adds none.
    assert refusal is None and [(n.code, n.where) for n in notes] == [("session_null", "recording 1")]


def test_another_sessions_files_are_refused(tmp_path):
    # The synthetic xeyes writer, called as:
    #   write_xeyes(directory, recipe, truth, drift_ppm=recipe.drift_ppm, session_in_live="2027-01-14_02")
    # where `directory` is the session's `xeyes/` folder.
    from wl_xsavefile.synth.recipe import RECIPES
    from wl_xsavefile.synth.timeline import build_timeline
    from wl_xsavefile.synth.xeyes import write_xeyes

    recipe = RECIPES["xeyes"]
    xeyes = tmp_path / recipe.session_id / XEYES_SYSTEM
    xeyes.mkdir(parents=True)
    write_xeyes(xeyes, recipe, build_timeline(recipe), drift_ppm=recipe.drift_ppm, session_in_live="2027-01-14_02")

    refusal, _ = check_xeyes(xeyes, recipe.session_id)

    assert refusal is not None and refusal.reason == "xeyes_session_mismatch"
    assert "2027-01-14_02" in refusal.words


def test_a_live_json_naming_another_session_is_refused(tmp_path):
    xeyes = copy_into_session(GOLDEN["deeper"], tmp_path) / XEYES_SYSTEM
    _edit_live_json(xeyes, 1, session="2027-01-14_02")

    refusal, _ = check_xeyes(xeyes, DEEPER_SESSION)

    assert refusal is not None and refusal.reason == "xeyes_session_mismatch"
    assert "2027-01-14_02" in refusal.words and DEEPER_SESSION in refusal.words


def test_a_live_json_naming_this_session_is_taken_without_a_note(tmp_path):
    xeyes = copy_into_session(GOLDEN["deeper"], tmp_path) / XEYES_SYSTEM
    _edit_live_json(xeyes, 1, session=DEEPER_SESSION)

    assert check_xeyes(xeyes, DEEPER_SESSION) == (None, [])


def test_a_recordings_json_naming_another_session_is_refused(tmp_path):
    xeyes = copy_into_session(GOLDEN["deeper"], tmp_path) / XEYES_SYSTEM
    _edit_recordings_json(xeyes, session="2027-01-14_02")

    refusal, _ = check_xeyes(xeyes, DEEPER_SESSION)

    assert refusal is not None and refusal.reason == "xeyes_session_mismatch"
    assert "recordings.json" in refusal.words


def test_an_unknown_version_is_unreadable(tmp_path):
    xeyes = copy_into_session(GOLDEN["deeper"], tmp_path) / XEYES_SYSTEM
    _edit_live_json(xeyes, 1, version=99)

    refusal, notes = check_xeyes(xeyes, DEEPER_SESSION)

    assert refusal is not None and refusal.reason == "xeyes_unreadable"
    assert "99" in refusal.words and "1/live.json" in refusal.words


def test_a_whole_recording_without_live_json_is_unreadable(tmp_path):
    xeyes = copy_into_session(GOLDEN["deeper"], tmp_path) / XEYES_SYSTEM
    (xeyes / "1" / "live.json").unlink()

    refusal, _ = check_xeyes(xeyes, DEEPER_SESSION)

    assert refusal is not None and refusal.reason == "xeyes_unreadable"
    assert "recording 1" in refusal.words and "live.json" in refusal.words


def test_a_folder_without_recordings_json_is_unreadable(tmp_path):
    xeyes = copy_into_session(GOLDEN["deeper"], tmp_path) / XEYES_SYSTEM
    (xeyes / "recordings.json").unlink()

    refusal, _ = check_xeyes(xeyes, DEEPER_SESSION)

    assert refusal == Refusal("xeyes_unreadable", refusal.words) and "recordings.json" in refusal.words


@pytest.mark.parametrize("changes", [{"format": "xeyes-done"}, {"version": 99}])
def test_a_recordings_json_of_another_format_or_version_is_unreadable(tmp_path, changes):
    xeyes = copy_into_session(GOLDEN["deeper"], tmp_path) / XEYES_SYSTEM
    _edit_recordings_json(xeyes, **changes)

    refusal, _ = check_xeyes(xeyes, DEEPER_SESSION)

    assert refusal is not None and refusal.reason == "xeyes_unreadable"
    assert "recordings.json" in refusal.words and str(next(iter(changes.values()))) in refusal.words


def test_a_recordings_json_that_is_not_json_is_unreadable(tmp_path):
    xeyes = copy_into_session(GOLDEN["deeper"], tmp_path) / XEYES_SYSTEM
    (xeyes / "recordings.json").write_text("{ not json", encoding="utf-8")

    refusal, _ = check_xeyes(xeyes, DEEPER_SESSION)

    assert refusal is not None and refusal.reason == "xeyes_unreadable"


def test_a_state_none_of_the_three_is_unreadable(tmp_path):
    xeyes = copy_into_session(GOLDEN["deeper"], tmp_path) / XEYES_SYSTEM
    about = json.loads((xeyes / "recordings.json").read_text(encoding="utf-8"))
    about["recordings"][0]["state"] = "half"
    (xeyes / "recordings.json").write_text(json.dumps(about), encoding="utf-8")

    refusal, _ = check_xeyes(xeyes, DEEPER_SESSION)

    assert refusal is not None and refusal.reason == "xeyes_unreadable"
    assert "'half'" in refusal.words and "recording 1" in refusal.words


def test_missing_and_empty_recordings_are_noted_never_refused(tmp_path):
    xeyes = copy_into_session(GOLDEN["deeper"], tmp_path) / XEYES_SYSTEM
    about = json.loads((xeyes / "recordings.json").read_text(encoding="utf-8"))
    about["recordings"] += [
        {"number": 2, "state": "missing", "why": "no folder of that number"},
        {"number": 3, "state": "empty", "why": "its program stopped before the recording began"},
    ]
    (xeyes / "recordings.json").write_text(json.dumps(about), encoding="utf-8")
    (xeyes / "3").mkdir()

    refusal, notes = check_xeyes(xeyes, DEEPER_SESSION)

    assert refusal is None
    assert [(n.code, n.where) for n in notes] == [
        ("session_null", "recording 1"),
        ("recording_missing", "recording 2"),
        ("recording_empty", "recording 3"),
    ]
    assert "no folder of that number" in notes[1].text


# --- has_eye_data: the one rule for which tracker a session has (spec section 5) ----------------------------------


def test_has_eye_data_counts_rows_never_rows_of_acquisition_system(tmp_path):
    session = copy_into_session(GOLDEN["deeper"], tmp_path)
    live_bin = session / XEYES_SYSTEM / "1" / "live.bin"
    row_bytes = json.loads((live_bin.parent / "live.json").read_text(encoding="utf-8"))["rows"]["bytes"]
    whole = live_bin.read_bytes()

    assert has_eye_data(session, XEYES_SYSTEM)

    live_bin.write_bytes(b"")
    assert not has_eye_data(session, XEYES_SYSTEM)

    live_bin.write_bytes(whole[: row_bytes - 1])
    assert not has_eye_data(session, XEYES_SYSTEM), "a row cut short is no whole row"

    live_bin.write_bytes(whole[:row_bytes])
    assert has_eye_data(session, XEYES_SYSTEM)


def test_an_unreadable_recording_with_data_still_counts(tmp_path):
    session = copy_into_session(GOLDEN["deeper"], tmp_path)
    (session / XEYES_SYSTEM / "1" / "live.json").write_text("{ not json", encoding="utf-8")
    (session / XEYES_SYSTEM / "1" / "live.bin").write_bytes(b"\x00")

    assert has_eye_data(session, XEYES_SYSTEM)


def test_only_numbered_folders_hold_data(tmp_path):
    session = copy_into_session(GOLDEN["deeper"], tmp_path)
    xeyes = session / XEYES_SYSTEM
    for name in ("0", "01", "one"):
        shutil.copytree(xeyes / "1", xeyes / name)
    shutil.rmtree(xeyes / "1")

    assert not has_eye_data(session, XEYES_SYSTEM)


def test_has_eye_data_for_openiris_is_find_recordings(tmp_path):
    generate_session(tmp_path, EYE_RECIPE)
    session = tmp_path / EYE_RECIPE.session_id

    assert has_eye_data(session, OPENIRIS_SYSTEM)
    assert not has_eye_data(session, XEYES_SYSTEM)
    assert not has_eye_data(tmp_path / "nowhere", OPENIRIS_SYSTEM)
    assert not has_eye_data(tmp_path / "nowhere", XEYES_SYSTEM)


def _refusing(monkeypatch, method: str, name: str) -> None:
    """`Path.<method>` raises PermissionError for a path named `name`, as an unreadable folder or file does."""
    real = getattr(Path, method)

    def refused(self, *args, **kwargs):
        if self.name == name:
            raise PermissionError(13, "Permission denied", str(self))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, method, refused)


def test_an_xeyes_folder_that_cannot_be_listed_counts_as_data(tmp_path, monkeypatch):
    session = copy_into_session(GOLDEN["deeper"], tmp_path)
    _refusing(monkeypatch, "iterdir", XEYES_SYSTEM)

    assert has_eye_data(session, XEYES_SYSTEM) is True


def test_a_live_bin_that_cannot_be_looked_at_counts_as_data(tmp_path, monkeypatch):
    session = copy_into_session(GOLDEN["deeper"], tmp_path)
    (session / XEYES_SYSTEM / "1" / "live.bin").write_bytes(b"")  # no row: only the fault can make it count
    _refusing(monkeypatch, "stat", "live.bin")

    assert has_eye_data(session, XEYES_SYSTEM) is True


def test_an_openiris_folder_that_cannot_be_listed_counts_as_data(tmp_path, monkeypatch):
    session = tmp_path / EYE_RECIPE.session_id
    (session / OPENIRIS_SYSTEM).mkdir(parents=True)
    assert has_eye_data(session, OPENIRIS_SYSTEM) is False

    _refusing(monkeypatch, "iterdir", OPENIRIS_SYSTEM)
    assert has_eye_data(session, OPENIRIS_SYSTEM) is True


def test_a_folder_that_is_not_there_is_no_data(tmp_path):
    session = tmp_path / DEEPER_SESSION
    session.mkdir()
    (session / XEYES_SYSTEM).write_text("a file, not a folder", encoding="utf-8")

    assert has_eye_data(session, XEYES_SYSTEM) is False
    assert has_eye_data(session, OPENIRIS_SYSTEM) is False


def test_a_live_json_that_cannot_be_looked_at_is_unreadable_never_raised(tmp_path, monkeypatch):
    xeyes = copy_into_session(GOLDEN["deeper"], tmp_path) / XEYES_SYSTEM
    _refusing(monkeypatch, "is_file", "live.json")

    refusal, notes = check_xeyes(xeyes, DEEPER_SESSION)

    assert refusal is not None and refusal.reason == "xeyes_unreadable" and notes == []
    assert "Permission denied" in refusal.words


def test_a_folder_holding_data_that_recordings_json_calls_empty_is_unreadable(tmp_path):
    xeyes = copy_into_session(GOLDEN["deeper"], tmp_path) / XEYES_SYSTEM
    shutil.copytree(xeyes / "1", xeyes / "2")
    about = json.loads((xeyes / "recordings.json").read_text(encoding="utf-8"))
    about["recordings"].append({"number": 2, "state": "empty", "why": "its program stopped before it began"})
    (xeyes / "recordings.json").write_text(json.dumps(about), encoding="utf-8")

    refusal, _ = check_xeyes(xeyes, DEEPER_SESSION)

    assert refusal == Refusal(
        "xeyes_unreadable", "2/ holds a live.json, and recordings.json calls recording 2 empty")


def test_a_folder_holding_data_that_recordings_json_does_not_list_is_unreadable(tmp_path):
    xeyes = copy_into_session(GOLDEN["deeper"], tmp_path) / XEYES_SYSTEM
    shutil.copytree(xeyes / "1", xeyes / "2")
    _edit_live_json(xeyes, 2, session="2027-01-14_02")  # never read: its session goes unchecked unless refused

    refusal, _ = check_xeyes(xeyes, DEEPER_SESSION)

    assert refusal == Refusal(
        "xeyes_unreadable", "2/ holds a live.json, and recordings.json does not list recording 2")


# --- landing ------------------------------------------------------------------------------------------------------


def _use_dedicated_subject(layout: SessionLayout, subject: str, recipe_subject: str) -> None:
    """Land under a subject no other test lands under (see `tests/ingest/test_watcher.py`'s helper of the same
    name for why every landing test needs one)."""
    layout.manifest_path.write_text(
        layout.manifest_path.read_text().replace(f"subject: {recipe_subject}", f"subject: {subject}")
    )


@pytest.fixture
def landing_root(tmp_path, dj_conn, prefix):
    ingest.activate(prefix=prefix)
    core.activate(prefix=prefix)
    return tmp_path, prefix


@pytest.fixture
def checks_never_run(monkeypatch):
    """`check_xeyes`, replaced by one that records each call."""
    calls = []
    monkeypatch.setattr(watcher, "check_xeyes", lambda *args: calls.append(args) or (None, []))
    return calls


def _landed_key(session_dir: Path) -> dict:
    row = (ingest.Ingestion & {"session_dir": str(session_dir)}).fetch1()
    return {name: row[name] for name in pipeline.Session.primary_key}


def _quarantine(session_dir: Path) -> tuple[str, dict]:
    return (ingest.Quarantine & {"session_dir": str(session_dir)}).fetch1("reason", "detail")


def test_an_xeyes_folder_with_only_empty_recordings_is_not_a_second_tracker(landing_root, checks_never_run):
    root, prefix = landing_root
    generate_session(root, EYE_RECIPE)
    layout = SessionLayout(root, EYE_RECIPE.session_id)
    _use_dedicated_subject(layout, "xeyesmty", EYE_RECIPE.subject)
    xeyes = layout.dir / XEYES_SYSTEM
    xeyes.mkdir()
    (xeyes / "2").mkdir()
    (xeyes / "recordings.json").write_text(json.dumps({
        "format": "xeyes-recordings", "version": 0, "session": None,
        "recordings": [
            {"number": 1, "state": "missing", "why": "no folder of that number"},
            {"number": 2, "state": "empty", "why": "its program stopped before the recording began"},
        ],
    }), encoding="utf-8")

    result = scan_once(root, prefix=prefix)

    assert result.outcomes[str(layout.dir)] is Outcome.INGESTED
    assert checks_never_run == []
    assert len(core.EyeRecordingNote & _landed_key(layout.dir)) == 0


def test_a_session_without_xeyes_data_is_never_checked(landing_root, checks_never_run):
    root, prefix = landing_root
    generate_session(root, EYE_RECIPE)
    layout = SessionLayout(root, EYE_RECIPE.session_id)
    _use_dedicated_subject(layout, "xeyesnon", EYE_RECIPE.subject)

    result = scan_once(root, prefix=prefix)

    assert result.outcomes[str(layout.dir)] is Outcome.INGESTED
    assert checks_never_run == []
    assert len(ingest.Quarantine & {"session_dir": str(layout.dir)}) == 0


def test_openiris_beside_deepers_recordings_quarantines_the_session(landing_root):
    root, prefix = landing_root
    generate_session(root, EYE_RECIPE)
    layout = SessionLayout(root, EYE_RECIPE.session_id)
    _use_dedicated_subject(layout, "xeyestwo", EYE_RECIPE.subject)
    shutil.copytree(GOLDEN["deeper"], layout.dir / XEYES_SYSTEM)

    result = scan_once(root, prefix=prefix)

    assert result.outcomes[str(layout.dir)] is Outcome.QUARANTINED
    assert _quarantine(layout.dir) == ("two_eye_trackers", {"words": TWO_TRACKERS_WORDS})
    assert len(ingest.Ingestion & {"session_dir": str(layout.dir)}) == 0


def test_both_trackers_with_data_quarantine_the_session(landing_root):
    # The synthetic xeyes writer, through the session generator, then OpenIris's own writer beside it:
    #   generate_session(root, RECIPES["xeyes"])   # calls write_xeyes(<session>/xeyes, recipe, truth,
    #                                              #   drift_ppm=..., session_in_live=None) and writes its DONE
    #   write_ohdpi(<session>/ohdpi, recipe, truth, drift_ppm=recipe.drift_ppm)
    from wl_xsavefile.synth.ohdpi import write_ohdpi
    from wl_xsavefile.synth.recipe import RECIPES

    root, prefix = landing_root
    recipe = RECIPES["xeyes"]
    truth = generate_session(root, recipe)
    layout = SessionLayout(root, recipe.session_id)
    _use_dedicated_subject(layout, "xeyesbth", recipe.subject)
    layout.system_dir(OPENIRIS_SYSTEM).mkdir()
    write_ohdpi(layout.system_dir(OPENIRIS_SYSTEM), recipe, truth, drift_ppm=recipe.drift_ppm)

    result = scan_once(root, prefix=prefix)

    assert result.outcomes[str(layout.dir)] is Outcome.QUARANTINED
    assert _quarantine(layout.dir) == ("two_eye_trackers", {"words": TWO_TRACKERS_WORDS})


def test_a_refused_xeyes_folder_quarantines_with_its_reason_and_words(landing_root):
    root, prefix = landing_root
    generate_session(root, CI_RECIPE)
    layout = SessionLayout(root, CI_RECIPE.session_id)
    _use_dedicated_subject(layout, "xeyesref", CI_RECIPE.subject)
    xeyes = layout.dir / XEYES_SYSTEM
    shutil.copytree(GOLDEN["deeper"], xeyes)
    _edit_live_json(xeyes, 1, session="2027-01-14_02")
    # DONE written again over the edited copy, as `xeyes-copy` would have written it: verification at landing
    # proves every byte against it before this check is reached.
    write_done_marker(xeyes, XEYES_SYSTEM, datetime.datetime(2027, 3, 14, 10, tzinfo=datetime.UTC))

    result = scan_once(root, prefix=prefix)

    assert result.outcomes[str(layout.dir)] is Outcome.QUARANTINED
    reason, detail = _quarantine(layout.dir)
    assert reason == "xeyes_session_mismatch"
    assert detail == {"words": check_xeyes(xeyes, CI_RECIPE.session_id)[0].words}


def test_deepers_folder_lands_with_its_null_session_noted(landing_root):
    root, prefix = landing_root
    generate_session(root, CI_RECIPE)
    layout = SessionLayout(root, CI_RECIPE.session_id)
    _use_dedicated_subject(layout, "xeyesnul", CI_RECIPE.subject)
    shutil.copytree(GOLDEN["deeper"], layout.dir / XEYES_SYSTEM)

    result = scan_once(root, prefix=prefix)
    assert result.outcomes[str(layout.dir)] is Outcome.INGESTED
    key = _landed_key(layout.dir)

    assert XEYES_SYSTEM in (core.AcquisitionSystem & key).to_arrays("system").tolist()
    notes = (core.EyeRecordingNote & key).to_dicts()
    assert [(n["system"], n["note_code"], n["note_where"]) for n in notes] == [
        (XEYES_SYSTEM, "session_null", "recording 1"),
    ]
    assert notes[0]["note_text"]


def test_an_xeyes_session_lands_with_its_notes(landing_root):
    # The synthetic xeyes writer, through the session generator:
    #   generate_session(root, RECIPES["xeyes"])   # calls write_xeyes(<session>/xeyes, recipe, truth,
    #                                              #   drift_ppm=..., session_in_live=None) and writes its DONE
    # Then an `empty` recording 2 is added to recordings.json and DONE is written again over the folder, as
    # `xeyes-copy` would have written it, so DONE still covers every byte.
    from wl_xsavefile.synth.recipe import RECIPES

    root, prefix = landing_root
    recipe = RECIPES["xeyes"]
    generate_session(root, recipe)
    layout = SessionLayout(root, recipe.session_id)
    _use_dedicated_subject(layout, "xeyeslnd", recipe.subject)
    xeyes = layout.system_dir(XEYES_SYSTEM)
    about = json.loads((xeyes / "recordings.json").read_text(encoding="utf-8"))
    about["recordings"].append({"number": 2, "state": "empty", "why": "its program stopped before it began"})
    (xeyes / "recordings.json").write_text(json.dumps(about), encoding="utf-8")
    (xeyes / "2").mkdir()
    write_done_marker(xeyes, XEYES_SYSTEM, datetime.datetime(2027, 3, 14, 10, tzinfo=datetime.UTC))

    result = scan_once(root, prefix=prefix)

    assert result.outcomes[str(layout.dir)] is Outcome.INGESTED
    key = _landed_key(layout.dir)
    assert XEYES_SYSTEM in (core.AcquisitionSystem & key).to_arrays("system").tolist()
    assert [(n["note_code"], n["note_where"]) for n in (core.EyeRecordingNote & key).to_dicts()] == [
        ("recording_empty", "recording 2"),
    ]


def test_notes_whose_insert_failed_land_at_the_next_scan(landing_root, monkeypatch):
    """The notes are written before Ingestion, which marks the session done: a failed insert leaves the session
    to be landed whole by the next scan, never ALREADY with its notes lost."""
    root, prefix = landing_root
    generate_session(root, CI_RECIPE)
    layout = SessionLayout(root, CI_RECIPE.session_id)
    _use_dedicated_subject(layout, "xeyestwc", CI_RECIPE.subject)
    shutil.copytree(GOLDEN["deeper"], layout.dir / XEYES_SYSTEM)
    real, failed = landing.record_eye_notes, []

    def fails_once(*args, **kwargs):
        if not failed:
            failed.append(True)
            raise RuntimeError("the database went away")
        return real(*args, **kwargs)

    monkeypatch.setattr(landing, "record_eye_notes", fails_once)

    first = scan_once(root, prefix=prefix)
    assert first.outcomes[str(layout.dir)] is Outcome.QUARANTINED
    assert _quarantine(layout.dir)[0] == "unexpected_failure"
    assert len(ingest.Ingestion & {"session_dir": str(layout.dir)}) == 0

    second = scan_once(root, prefix=prefix)
    assert second.outcomes[str(layout.dir)] is Outcome.INGESTED
    key = _landed_key(layout.dir)
    assert [(n["note_code"], n["note_where"]) for n in (core.EyeRecordingNote & key).to_dicts()] == [
        ("session_null", "recording 1"),
    ]

    assert scan_once(root, prefix=prefix).outcomes[str(layout.dir)] is Outcome.ALREADY
    assert len(core.EyeRecordingNote & key) == 1


def test_notes_of_one_kind_in_one_place_are_stored_whole(landing_root):
    """The final review's M1: `core.EyeRecordingNote` is keyed by code and place, and both writers (landing's,
    and `Segment`'s for a recording's notes) used to keep only the first note of a kind in a place."""
    from wl_xsavefile.eye.xeyes import Note

    root, prefix = landing_root
    generate_session(root, CI_RECIPE)
    layout = SessionLayout(root, CI_RECIPE.session_id)
    _use_dedicated_subject(layout, "xeyesmny", CI_RECIPE.subject)
    shutil.copytree(GOLDEN["deeper"], layout.dir / XEYES_SYSTEM)
    assert scan_once(root, prefix=prefix).outcomes[str(layout.dir)] is Outcome.INGESTED
    key = _landed_key(layout.dir)
    lost = ["lost while recording: 3 events or settings' changes",
            "lost while recording: 4 exchanges of times with the rig",
            "lost while recording: 5 words on images or samples"]
    landing.record_eye_notes(key, [Note("lost_while_recording", "recording 8", text) for text in lost],
                             prefix=prefix)
    core.insert_eye_notes({**key, "system": XEYES_SYSTEM},
                          [("events_damaged", "recording 9", f"events.jsonl: line {n} is damaged") for n in (3, 7)])

    def text(code, where):
        return (core.EyeRecordingNote & key & {"note_code": code, "note_where": where}).fetch1("note_text")

    assert text("lost_while_recording", "recording 8") == "; ".join(lost)
    assert text("events_damaged", "recording 9") == "events.jsonl: line 3 is damaged; events.jsonl: line 7 is damaged"
