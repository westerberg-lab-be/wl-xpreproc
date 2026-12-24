"""A session wl-xcon took in itself, end to end: its own `session_manifest.yaml`
and `xcon/DONE` (wl-xcon's XC-356), landed by the scan as they were written,
with no sync box, no graft and nothing edited (tests/fixtures/xcon/PROVENANCE.md).
A demo is an end-to-end test of the chain (the requester's ruling of
2026-11-14)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

FOLDER = Path(__file__).resolve().parents[1] / "fixtures" / "xcon" / "manifest-demo-testmonk" / "2026-12-13_00"


@pytest.fixture(scope="module")
def landed(dj_conn, prefix, tmp_path_factory):
    """The folder copied whole into a landing root, scanned, and passed once;
    deleted when the module ends, so no later module's reads meet it."""
    from wl_xsavefile import daemon
    from wl_xsavefile.contracts.paths import SessionLayout
    from wl_xsavefile.ingest import watcher
    from wl_xsavefile.ingest.watcher import scan_once
    from wl_xsavefile.schema import ingest, pipeline

    daemon.activate_all(prefix=prefix)
    root = tmp_path_factory.mktemp("xcon-manifest")
    shutil.copytree(FOLDER, root / FOLDER.name)
    layout = SessionLayout(root, FOLDER.name)
    # This machine's real free space, as `tests/conftest.py`'s per-test
    # `_healthy_scratch_by_default` sets it, which a module fixture runs before.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(watcher, "scratch_headroom", lambda path: (4000, True))
        outcome = scan_once(root, prefix=prefix).outcomes[str(layout.dir)]
    row = (ingest.Ingestion & {"session_dir": str(layout.dir)}).fetch1()
    key = {"subject": row["subject"], "session_datetime": row["session_datetime"]}
    daemon.run_once(prefix=prefix)
    yield outcome, row, key
    (pipeline.Session & key).delete(prompt=False)


def test_it_lands_verified_with_only_the_rigs_record(landed):
    from wl_xsavefile.ingest.watcher import Outcome

    outcome, row, key = landed
    assert outcome is Outcome.INGESTED
    assert key["subject"] == "testmonk"
    assert row["integrity"] == "verified"
    assert row["topology"]["syncbox"] == "absent"


def test_it_is_timed_by_the_rig_and_holds_its_eight_trials(landed):
    from wl_xsavefile.schema import core, timebase

    _outcome, _row, key = landed
    assert (timebase.SessionClock & key).fetch1("source") == "lab"
    assert len(core.measured_trials(key)) == 8


def test_it_is_listed_as_a_demo(landed):
    from wl_xsavefile.listing.entry import session_entry

    _outcome, _row, key = landed
    entry = session_entry(key)
    assert entry["demo"] is not None and entry["demo"]["gaze"] == "mouse"
