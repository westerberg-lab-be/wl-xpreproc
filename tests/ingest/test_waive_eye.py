"""`wlxpp waive-eye` on a session landing refuses (design spec `2026-12-23-eye-waiver-design.md` sections 3 and 4): a
wl-xeyes folder that cannot be read quarantines its session, and a person can land it without the eye tracker."""

from __future__ import annotations

import datetime
import json

import pytest

from tests.identities import new_animal
from wl_xpreproc.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM, SessionLayout
from wl_xpreproc.eye import waiver
from wl_xpreproc.ingest import landing
from wl_xpreproc.ingest.watcher import Outcome, scan_once
from wl_xpreproc.ingest.xeyes import check_xeyes
from wl_xpreproc.schema import core, ingest, pipeline
from wl_xpreproc.synth.recipe import RECIPES
from wl_xpreproc.synth.session import generate_session, write_done_marker

FINISHED = datetime.datetime(2027, 3, 14, 10, tzinfo=datetime.UTC)


@pytest.fixture
def held(tmp_path, dj_conn, prefix):
    """A wl-xeyes session whose `recordings.json` names a format this code does not read, though its one recording
    could be read alone: `(root, layout, key, prefix)`. What it lands is deleted afterwards."""
    from wl_xpreproc import daemon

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
    from wl_xpreproc.contracts.manifest import SessionManifest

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
    from wl_xpreproc.schema import eye, timebase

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
    from wl_xpreproc.schema import eye

    root, layout, key, prefix = held
    _store(key, layout, _words(layout))
    _edit_recordings(layout, format="xeyes-recordings")
    assert _outcome(root, layout, prefix) is Outcome.INGESTED
    assert eye.eye_system(key) == XEYES_SYSTEM and len(ingest.EyeWaiver & key) == 1
