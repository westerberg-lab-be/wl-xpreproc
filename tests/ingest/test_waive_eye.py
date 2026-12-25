"""`wlxsf waive-eye` on a session landing refuses (design spec `2026-12-23-eye-waiver-design.md` sections 3 and 4): a
wl-xeyes folder that cannot be read quarantines its session, and a person can land it without the eye tracker."""

from __future__ import annotations

import datetime
import json

import pytest

from tests.identities import new_animal
from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM, SessionLayout
from wl_xsavefile.eye import waiver
from wl_xsavefile.ingest import landing
from wl_xsavefile.ingest.watcher import Outcome, scan_once
from wl_xsavefile.ingest.xeyes import check_xeyes
from wl_xsavefile.schema import core, ingest, pipeline
from wl_xsavefile.synth.recipe import RECIPES
from wl_xsavefile.synth.session import generate_session, write_done_marker

FINISHED = datetime.datetime(2027, 3, 14, 10, tzinfo=datetime.UTC)


@pytest.fixture
def held(tmp_path, dj_conn, prefix):
    """A wl-xeyes session whose `recordings.json` names a format this code does not read, though its one recording
    could be read alone: `(root, layout, key, prefix)`. What it lands is deleted afterwards."""
    from wl_xsavefile import daemon

    daemon.activate_all(prefix=prefix)
    recipe = RECIPES["xeyes"].model_copy(update={"subject": new_animal().subject})
    generate_session(tmp_path, recipe)
    layout = SessionLayout(tmp_path, recipe.session_id)
    _edit_recordings(layout, format="something-else")
    manifest = _manifest(layout)
    key = landing.manifest_session_key(manifest)
    yield tmp_path, layout, key, prefix
    (pipeline.Session & key).delete(prompt=False)
    (ingest.EyeWaiver & key).delete(prompt=False)


def _manifest(layout):
    from wl_xsavefile.contracts.manifest import SessionManifest

    return SessionManifest.from_yaml(layout.manifest_path.read_text(encoding="utf-8"))


def _edit_recordings(layout, **changes) -> None:
    """`recordings.json` changed, and `DONE` written again over it, as the copier would have."""
    xeyes = layout.system_dir(XEYES_SYSTEM)
    path = xeyes / "recordings.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **changes}), encoding="utf-8")
    write_done_marker(xeyes, XEYES_SYSTEM, FINISHED)


def _words(layout) -> str:
    return check_xeyes(layout.system_dir(XEYES_SYSTEM), layout.dir.name)[0].words


def _outcome(root, layout, prefix):
    return scan_once(root, prefix=prefix).outcomes[str(layout.dir)]


def _store(key, layout, words):
    ingest.EyeWaiver.insert1({
        **key, "system": XEYES_SYSTEM, "piece": "", "fault": waiver.FOLDER_UNREADABLE, "words": words,
        "recorded_at": datetime.datetime(2026, 12, 23, 10), "actor": "J. W.", "reason": "r",
        "session_dir": str(layout.dir)})


def test_a_waived_folder_lands_and_no_piece_in_it_is_used(held):
    from wl_xsavefile.schema import eye, timebase

    root, layout, key, prefix = held
    assert _outcome(root, layout, prefix) is Outcome.QUARANTINED
    _store(key, layout, _words(layout))
    assert _outcome(root, layout, prefix) is Outcome.INGESTED
    # Its files arrived, so they are the session's: verified, and never what `land-without` leaves out.
    row = (ingest.Ingestion & key).fetch1()
    assert (row["integrity"], row["topology"][XEYES_SYSTEM]) == ("verified", "present")
    assert landing.waived_systems(key, prefix=prefix) == frozenset()
    assert eye.eye_system(key) is None
    system = {**key, "system": XEYES_SYSTEM}
    timebase.SystemTimebase.populate(system)
    assert (timebase.SystemTimebase & system).fetch1("fit_status") == "no_recording"
    assert not len(core.Segment & system) and not len(core.RejectedSegment & system)


def test_a_folder_waived_in_other_words_stays_quarantined(held):
    root, layout, key, prefix = held
    _store(key, layout, "recordings.json: not there")
    assert _outcome(root, layout, prefix) is Outcome.QUARANTINED


def test_a_waived_folder_that_can_be_read_again_is_used(held):
    """Spec section 8: the waiver covers nothing then, and stays as history."""
    from wl_xsavefile.schema import eye

    root, layout, key, prefix = held
    _store(key, layout, _words(layout))
    _edit_recordings(layout, format="xeyes-recordings")
    assert _outcome(root, layout, prefix) is Outcome.INGESTED
    assert eye.eye_system(key) == XEYES_SYSTEM and len(ingest.EyeWaiver & key) == 1


# --- The command, before landing ----------------------------------------------------------------------------------


def _waive(layout, prefix, **update):
    from wl_xsavefile.ingest.waive_eye import waive_eye

    return waive_eye(layout.dir, **{"actor": "J. W.", "reason": "the tracker's disk failed", "prefix": prefix,
                                    **update})


def _refused(layout, key, prefix) -> str:
    """The words the command refuses in, having stored and landed nothing."""
    from wl_xsavefile.ingest.without import Refused

    with pytest.raises(Refused) as raised:
        _waive(layout, prefix)
    assert not len(ingest.EyeWaiver & key) and not len(ingest.Ingestion & key)
    return str(raised.value)


def test_the_command_lands_a_session_whose_folder_cannot_be_read(held, monkeypatch):
    root, layout, key, prefix = held
    monkeypatch.chdir(root)
    at = datetime.datetime(2026, 12, 23, 11, 30, 5, 900000, tzinfo=datetime.UTC)
    relative = SessionLayout(type(root)("."), layout.session_id)
    done = _waive(relative, prefix, now=at)
    fault = waiver.Fault(XEYES_SYSTEM, "", waiver.FOLDER_UNREADABLE, _words(layout))
    assert (done.faults, done.outcome, done.tier, done.holds) == ([fault], Outcome.INGESTED, None, [])
    row = (ingest.EyeWaiver & key).fetch1()
    assert (row["actor"], row["reason"], row["recorded_at"]) == (
        "J. W.", "the tracker's disk failed", datetime.datetime(2026, 12, 23, 11, 30, 5))
    assert row["session_dir"] == (ingest.Ingestion & key).fetch1("session_dir") and row["session_dir"][0] == "/"


def test_a_transfer_that_has_not_finished_is_not_waived(held):
    """An unreadable folder may only be half copied."""
    _root, layout, key, prefix = held
    layout.done_marker(XEYES_SYSTEM).unlink()
    assert "transfer is not finished" in _refused(layout, key, prefix)


def test_another_sessions_folder_is_not_waived(held):
    _root, layout, key, prefix = held
    _edit_recordings(layout, format="xeyes-recordings", session="2027-01-14_02")
    assert "2027-01-14_02" in _refused(layout, key, prefix)


def test_two_trackers_are_not_waived(held):
    from wl_xsavefile.synth.ohdpi import write_ohdpi
    from wl_xsavefile.synth.timeline import build_timeline

    _root, layout, key, prefix = held
    layout.system_dir(OPENIRIS_SYSTEM).mkdir()
    write_ohdpi(layout.system_dir(OPENIRIS_SYSTEM), RECIPES["xeyes"], build_timeline(RECIPES["xeyes"]), drift_ppm=0.0)
    assert "both eye trackers" in _refused(layout, key, prefix)


def test_a_session_no_eye_fault_holds_is_refused(held):
    _root, layout, key, prefix = held
    _edit_recordings(layout, format="xeyes-recordings")
    assert "no eye fault" in _refused(layout, key, prefix)


def test_a_folder_that_is_not_there_is_refused(held):
    root, _layout, key, prefix = held
    assert "rehydrate" in _refused(SessionLayout(root, "2027-01-01_09"), key, prefix)


def test_a_session_that_still_does_not_land_says_why(held, capsys):
    """The final review's M2: the waiver is stored, and something else quarantines the session."""
    from wl_xsavefile.cli.main import main

    _root, layout, key, prefix = held
    victim = next(path for path in sorted(layout.system_dir("spikeglx").rglob("*.bin")))
    victim.write_bytes(b"x" + victim.read_bytes()[1:])
    args = ["waive-eye", "--session", str(layout.dir), "--actor", "J. W.", "--reason", "r", "--prefix", prefix]
    assert main(args) == 1
    said = capsys.readouterr().out
    assert "quarantined" in said and "not landed: checksum_mismatch" in said and victim.name in said
    assert len(ingest.EyeWaiver & key) == 1 and not len(ingest.Ingestion & key)


def test_two_waivers_in_the_same_second_are_one(held, monkeypatch):
    """The final review's M6: neither command saw the other's row."""
    from wl_xsavefile.ingest import waive_eye as module

    _root, layout, key, prefix = held
    at = datetime.datetime(2026, 12, 23, 11, 30, 5, tzinfo=datetime.UTC)
    monkeypatch.setattr(module, "_scan_one", lambda *a: Outcome.INGESTED)
    monkeypatch.setattr(module.waiver, "covered", lambda key, faults: [])
    for actor in ("J. W.", "A. B."):
        assert _waive(layout, prefix, now=at, actor=actor).outcome is Outcome.INGESTED
    assert (ingest.EyeWaiver & key).fetch1("actor") == "J. W."


def test_the_command_line_says_what_it_waived(held, capsys):
    from wl_xsavefile.cli.main import main

    _root, layout, key, prefix = held
    args = ["waive-eye", "--session", str(layout.dir), "--actor", "J. W.", "--reason", "r", "--prefix", prefix]
    assert main(args) == 0
    said = capsys.readouterr().out
    assert f"waived: xeyes (folder_unreadable): {_words(layout)}" in said and "ingested" in said
    # Landed now, and not timed: its faults are not all known.
    assert main(args) == 1
    assert "refusing: its timing is not worked out yet" in capsys.readouterr().out
    assert len(ingest.EyeWaiver & key) == 1
