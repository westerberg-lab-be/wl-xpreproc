"""Waiving a refused eye recording (design spec `2026-12-23-eye-waiver-design.md`): what a session's eye faults are,
which of them a waiver covers, and the tier that is left once they are."""

from __future__ import annotations

import datetime

import pytest

from tests.identities import new_animal
from tests.schema.test_xeyes_timing import REFUSED_WORDS, landed  # noqa: F401
from wl_xpreproc.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM
from wl_xpreproc.eye import waiver
from wl_xpreproc.eye.waiver import Fault

AT = datetime.datetime(2026, 12, 23, 10, 0, 0)


def _give(key, *faults, actor="J. W.", reason="the tracker was restarted", at=AT):
    from wl_xpreproc.schema import ingest

    ingest.EyeWaiver.insert([{**key, **fault._asdict(), "recorded_at": at, "actor": actor, "reason": reason,
                              "session_dir": "/scratch/s"} for fault in faults])


# --- Without a database -------------------------------------------------------------------------------------------


def test_the_faults_are_the_eye_trackers_rejected_pieces_alone():
    """Ruling W1: a refusal and a timing rejection, from either tracker, and never another system's file."""
    rejected = [{"system": XEYES_SYSTEM, "file_path": "1/1", "reason": "xeyes_refused"},
                {"system": XEYES_SYSTEM, "file_path": "1/0", "reason": "no_barcode"},
                {"system": OPENIRIS_SYSTEM, "file_path": "a.txt", "reason": "too_short"},
                {"system": "spikeglx", "file_path": "r_g0/r.nidq.bin", "reason": "too_short"},
                {"system": "rhs", "file_path": "x.rhs", "reason": "unfitted_system"}]
    notes = [{"system": XEYES_SYSTEM, "note_code": "piece_refused", "note_where": "1/1", "note_text": "its words"},
             {"system": XEYES_SYSTEM, "note_code": "not_closed", "note_where": "1/1", "note_text": "other words"}]
    assert waiver.piece_faults(rejected, notes) == [
        Fault(OPENIRIS_SYSTEM, "a.txt", "timing_rejected", "too_short"),
        Fault(XEYES_SYSTEM, "1/0", "timing_rejected", "no_barcode"),
        Fault(XEYES_SYSTEM, "1/1", "piece_refused", "its words")]


def test_stored_words_leave_out_the_sessions_own_folder_and_fit_the_column():
    words = "recordings.json: cannot be read: [Errno 13] Permission denied: '/scratch/a/s1/xeyes/recordings.json'"
    assert waiver.stored_words(words, "/scratch/a/s1") == (
        "recordings.json: cannot be read: [Errno 13] Permission denied: 'xeyes/recordings.json'")
    assert len(waiver.stored_words("w" * 5000, "/s")) == waiver.WORDS_MAX_LEN


# --- The table ----------------------------------------------------------------------------------------------------


def test_the_table_is_shaped_as_landed_without_and_names_no_parent(dj_conn, prefix):
    from wl_xpreproc.schema import ingest

    ingest.activate(prefix=prefix)
    mine, theirs = ingest.EyeWaiver.heading.attributes, ingest.LandedWithout.heading.attributes
    for name in ("subject", "session_datetime", "actor", "reason", "recorded_at", "session_dir"):
        assert mine[name].type == theirs[name].type, name
    assert f"({waiver.WORDS_MAX_LEN})" in mine["words"].type
    assert ingest.EyeWaiver.primary_key == ["subject", "session_datetime", "system", "piece", "recorded_at"]
    assert not ingest.EyeWaiver.parents()


def test_a_waiver_covers_the_same_piece_in_the_same_words_alone(dj_conn, prefix):
    from wl_xpreproc.schema import ingest

    ingest.activate(prefix=prefix)
    session = new_animal().session()
    key = {"subject": session.subject, "session_datetime": session.session_datetime}
    fault = Fault(XEYES_SYSTEM, "1/1", "piece_refused", "its words")
    _give(key, fault)
    try:
        others = [fault._replace(piece="1/2"), fault._replace(words="Its words"), fault._replace(system=OPENIRIS_SYSTEM),
                  fault._replace(fault="timing_rejected")]
        assert waiver.covered(key, [fault, *others]) == [fault]
        assert waiver.covered({**key, "subject": "nobody"}, [fault]) == []
    finally:
        (ingest.EyeWaiver & key).delete(prompt=False)
