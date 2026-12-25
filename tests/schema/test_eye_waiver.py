"""Waiving a refused eye recording (design spec `2026-12-23-eye-waiver-design.md`): what a session's eye faults are,
which of them a waiver covers, and the tier that is left once they are."""

from __future__ import annotations

import datetime

import pytest

from tests.identities import new_animal
from tests.schema.test_xeyes_timing import REFUSED_WORDS, landed  # noqa: F401
from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM
from wl_xsavefile.eye import waiver
from wl_xsavefile.eye.waiver import Fault

AT = datetime.datetime(2026, 12, 23, 10, 0, 0)


def _give(key, *faults, actor="J. W.", reason="the tracker was restarted", at=AT):
    from wl_xsavefile.schema import ingest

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


def _row(fault, system=XEYES_SYSTEM):
    return {"system": system, "fault": fault}


@pytest.mark.parametrize("rows, placed, sentence", [
    ([], True, ""),
    ([_row("piece_refused")], True,
     " Part of the eye recording was refused and a person waived it: the notes name it."),
    ([_row("no_recording", OPENIRIS_SYSTEM)], True,
     " One eye tracker recorded nothing and a person waived it: the notes name it."),
    ([_row("no_recording", OPENIRIS_SYSTEM), _row("timing_rejected")], True,
     " Part of the eye recording was refused and a person waived it: the notes name it."),
    ([_row("folder_unreadable")], False,
     " The eye recording was refused and a person waived it, so the file has no eye data."),
    ([_row("no_recording")], False,
     " The eye tracker recorded nothing and a person waived it, so the file has no eye data."),
])
def test_the_files_description_says_refused_only_of_what_was(rows, placed, sentence):
    assert waiver.description_sentence(rows, placed=placed) == sentence


# --- The table ----------------------------------------------------------------------------------------------------


def test_the_table_is_shaped_as_landed_without_and_names_no_parent(dj_conn, prefix):
    from wl_xsavefile.schema import ingest

    ingest.activate(prefix=prefix)
    mine, theirs = ingest.EyeWaiver.heading.attributes, ingest.LandedWithout.heading.attributes
    for name in ("subject", "session_datetime", "actor", "reason", "recorded_at", "session_dir"):
        assert mine[name].type == theirs[name].type, name
    assert f"({waiver.WORDS_MAX_LEN})" in mine["words"].type
    assert ingest.EyeWaiver.primary_key == ["subject", "session_datetime", "system", "piece", "recorded_at"]
    assert not ingest.EyeWaiver.parents()


def test_a_waiver_covers_the_same_piece_in_the_same_words_alone(dj_conn, prefix):
    from wl_xsavefile.schema import ingest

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


# --- The tier -----------------------------------------------------------------------------------------------------


@pytest.fixture
def refused(landed):  # noqa: F811
    """The `refused` session's key: every eye piece refused, all else as `xeyes`'s. Its row is worked out again when
    the test ends, without the test's waivers."""
    from wl_xsavefile.schema import ingest, timebase

    key = landed.key("refused")
    yield key
    (ingest.EyeWaiver & key).delete(prompt=False)
    timebase.TimingProvenance().retime(key)


def _provenance(key) -> dict:
    from wl_xsavefile.schema import timebase

    return (timebase.TimingProvenance & key).fetch1()


def _retime(key):
    from wl_xsavefile.schema import timebase

    return timebase.TimingProvenance().retime(key)


def _faults(key):
    from wl_xsavefile.schema import timebase

    return timebase.stored_eye_faults(key)


def test_a_waived_refusal_leaves_the_tier_the_rest_earned(landed, refused):  # noqa: F811
    """Spec section 5: the tier is that of the same session with a good eye piece, never one the waiver set, and the
    refused piece is still counted."""
    before = _provenance(refused)
    fault = Fault(XEYES_SYSTEM, "1/0", "piece_refused", REFUSED_WORDS)
    assert (before["tier"], _faults(refused)) == ("D", [fault])
    tier, holds = _retime(refused)
    assert (tier, holds) == ("D", ["xeyes file 1/0 is rejected: xeyes_refused"])
    _give(refused, fault)
    tier, holds = _retime(refused)
    assert tier == _provenance(landed.key("xeyes"))["tier"] != "D" and holds == []
    assert _provenance(refused) == {**before, "tier": tier}
    assert before["n_rejected_segments"] == 1


def test_a_piece_refused_in_other_words_holds_the_session_again(refused):
    _give(refused, Fault(XEYES_SYSTEM, "1/0", "piece_refused", "other words"))
    assert _retime(refused)[0] == "D"


@pytest.fixture
def refuse_again(landed, refused):  # noqa: F811
    """The stage's own writer, given the `refused` session's piece in other words; put back when the test ends."""
    from wl_xsavefile.schema import core
    from wl_xsavefile.timebase.segments import RefusedPiece

    xeyes = landed.session_dir("refused") / XEYES_SYSTEM

    def refuse(words):
        core.Segment._write_refused({**refused, "system": XEYES_SYSTEM}, xeyes, [RefusedPiece(xeyes / "1" / "0", words)])

    yield refuse
    where = {**refused, "system": XEYES_SYSTEM, "note_code": "piece_refused", "note_where": "1/0"}
    core.EyeRecordingNote.update1({**where, "note_text": REFUSED_WORDS})


def test_a_refused_pieces_words_leave_out_the_sessions_folder(landed, refused, refuse_again):  # noqa: F811
    """The final review's I1: a fault of the disk names the file in full, and the words reach the waiver, the listing
    and the NWB file."""
    from wl_xsavefile.listing.entry import session_entry

    session_dir = landed.session_dir("refused")
    refuse_again(f"1: no live.json that can be read: [Errno 13] Permission denied: '{session_dir}/xeyes/1/live.json'")
    (fault,) = _faults(refused)
    assert fault.words == "1: no live.json that can be read: [Errno 13] Permission denied: 'xeyes/1/live.json'"
    _give(refused, fault)
    flags = [flag for flag in session_entry(refused)["flags"]
             if flag["code"] in ("eye_recording_waived", "eye_recording_warning")]
    assert len(flags) == 2 and str(session_dir) not in str(flags)


def test_a_piece_refused_for_a_new_reason_is_no_longer_covered(refused, refuse_again):
    """The final review's M5: the piece's note says why it is refused now, so the old waiver does not cover it."""
    from wl_xsavefile.schema import core

    _give(refused, *_faults(refused))
    refuse_again("a new reason")
    assert [fault.words for fault in _faults(refused)] == ["a new reason"]
    assert _retime(refused)[0] == "D" and waiver.in_force([refused]) == {}
    assert len(core.EyeRecordingNote & refused & {"note_code": "piece_refused"}) == 1


def test_another_systems_rejected_file_still_holds_it(refused):
    """Ruling W1: a SpikeGLX or RHS file rejected for its timing is no eye fault. It is named, and a waiver naming it,
    which no command writes, excuses nothing."""
    from wl_xsavefile.schema import core

    fault = Fault(XEYES_SYSTEM, "1/0", "piece_refused", REFUSED_WORDS)
    row = {**refused, "system": "spikeglx", "file_path": "r_g1/r_g1_t0.nidq.bin", "reason": "too_short"}
    core.RejectedSegment.insert1(row)
    try:
        assert _faults(refused) == [fault]
        _give(refused, fault, Fault("spikeglx", row["file_path"], "timing_rejected", "too_short"))
        assert _retime(refused) == ("D", ["spikeglx file r_g1/r_g1_t0.nidq.bin is rejected: too_short"])
    finally:
        (core.RejectedSegment & {name: row[name] for name in core.RejectedSegment.primary_key}).delete(prompt=False)


def test_a_waiver_never_excuses_lost_sync_box_records(refused, monkeypatch):
    from wl_xsavefile.timebase.segments import SyncBoxSession

    _give(refused, *_faults(refused))
    monkeypatch.setattr(SyncBoxSession, "fails_the_timing_check", lambda self, runs: True)
    assert _retime(refused) == ("D", ["the sync box lost records in a run"])


@pytest.mark.parametrize("system", [OPENIRIS_SYSTEM, XEYES_SYSTEM])
def test_a_piece_rejected_for_its_timing_is_waived(landed, system):  # noqa: F811
    """Ruling W1, for either tracker: beside an accepted piece, one too short to place holds the session until it is
    waived."""
    from wl_xsavefile.schema import core, ingest, timebase

    key = landed.key("xeyes")
    good = _provenance(key)
    path = "9/0" if system == XEYES_SYSTEM else "late.txt"
    core.AcquisitionSystem.insert1({**key, "system": system}, skip_duplicates=True)
    if system == OPENIRIS_SYSTEM:
        timebase.SystemTimebase.insert1({**key, "system": system, "time_source": "barcode", "n_barcodes_decoded": 0,
                                         "n_barcodes_matched": 0, "fit_status": "unfittable"}, allow_direct_insert=True)
    core.RejectedSegment.insert1({**key, "system": system, "file_path": path, "reason": "too_short"})
    try:
        assert _retime(key) == ("D", [f"{system} file {path} is rejected: too_short"])
        assert _faults(key) == [Fault(system, path, "timing_rejected", "too_short")]
        _give(key, *_faults(key))
        assert _retime(key) == (good["tier"], [])
        assert _provenance(key)["n_rejected_segments"] == good["n_rejected_segments"] + 1
    finally:
        (ingest.EyeWaiver & key).delete(prompt=False)
        (core.RejectedSegment & key & {"file_path": path}).delete(prompt=False)
        if system == OPENIRIS_SYSTEM:
            (core.AcquisitionSystem & key & {"system": system}).delete(prompt=False)
        _retime(key)
    assert _provenance(key) == good


def test_an_eye_tracker_the_ni_could_not_place_is_waived(landed):  # noqa: F811
    """An unfitted clock (W1), as the daemon left it: the NI's barcode line dead, so nothing places the piece."""
    from wl_xsavefile.schema import ingest

    key = landed.key("dead_ni_line")
    assert _faults(key) == [Fault(XEYES_SYSTEM, "1/0", "timing_rejected", "unfitted_system")]
    _give(key, *_faults(key))
    try:
        _tier, holds = _retime(key)
        assert not any(XEYES_SYSTEM in hold for hold in holds)
    finally:
        (ingest.EyeWaiver & key).delete(prompt=False)
        _retime(key)


@pytest.mark.parametrize("system", [OPENIRIS_SYSTEM, XEYES_SYSTEM])
def test_a_tracker_that_recorded_nothing_is_waived(landed, refused, system):  # noqa: F811
    from wl_xsavefile.schema import core, timebase

    fault = Fault(system, "", "no_recording", waiver.NO_RECORDING_WORDS)
    piece = Fault(XEYES_SYSTEM, "1/0", "piece_refused", REFUSED_WORDS)
    stored = (timebase.SystemTimebase & refused & {"system": XEYES_SYSTEM}).fetch1()
    if system == OPENIRIS_SYSTEM:
        core.AcquisitionSystem.insert1({**refused, "system": system})
        timebase.SystemTimebase.insert1({**refused, "system": system, "time_source": "barcode",
                                         "n_barcodes_decoded": 0, "n_barcodes_matched": 0,
                                         "fit_status": "no_recording"}, allow_direct_insert=True)
        expected = [piece, fault]
    else:
        (core.RejectedSegment & refused).delete(prompt=False)
        timebase.SystemTimebase.update1({**stored, "fit_status": "no_recording"})
        expected = [fault]
    try:
        assert _faults(refused) == expected
        assert _retime(refused)[0] == "D"
        _give(refused, *expected)
        assert _retime(refused) == (_provenance(landed.key("xeyes"))["tier"], [])
    finally:
        if system == OPENIRIS_SYSTEM:
            (core.AcquisitionSystem & refused & {"system": system}).delete(prompt=False)
        else:
            timebase.SystemTimebase.update1(stored)
            core.RejectedSegment.insert1({**refused, "system": XEYES_SYSTEM, "file_path": "1/0",
                                          "reason": "xeyes_refused"})


def test_lab_times_hold_is_no_eye_fault(landed):  # noqa: F811
    """The requester's ruling of 2026-12-06 stands: a device lab time cannot place holds the session, and there is
    nothing here for a waiver to cover."""
    key = landed.key("lab")
    assert _faults(key) == [] and _provenance(key)["tier"] == "D"


def test_the_listing_and_the_report_name_a_waiver(landed, refused, prefix, tmp_path):  # noqa: F811
    """Section 7. Held: the report says why, and how a person lets it go. Waived: the report says who, when and why;
    the listing says only that it was, and keeps the piece among the rejected."""
    from wl_xsavefile.cli.report import build_report
    from wl_xsavefile.listing.entry import session_entry

    def section(title):
        _head, _mark, rest = build_report(tmp_path, prefix=prefix, now=AT.replace(tzinfo=datetime.UTC)
                                          + datetime.timedelta(hours=1)).partition(f"## {title}")
        return rest.partition("\n## ")[0]

    session_dir = landed.session_dir("refused")
    held = section("Eye recordings holding a session")
    assert f"xeyes piece 1/0: {REFUSED_WORDS}" in held and f"wlxsf waive-eye --session {session_dir}" in held
    assert str(landed.session_dir("xeyes")) not in held
    assert not [flag for flag in session_entry(refused)["flags"] if flag["code"] == "eye_recording_waived"]

    _give(refused, *_faults(refused))
    unfinished = section("Eye recordings holding a session")
    assert f"wlxsf waive-eye --session {session_dir}" in unfinished and "already waived" in unfinished
    _retime(refused)
    assert str(session_dir) not in section("Eye recordings holding a session")
    given = section("Eye recordings waived (24 h)")
    assert "waived by J. W. at 2026-12-23 10:00 UTC: the tracker was restarted" in given
    entry = session_entry(refused)
    (flag,) = [flag for flag in entry["flags"] if flag["code"] == "eye_recording_waived"]
    assert flag["segment_id"] == "1/0" and "J. W." not in str(entry) and "restarted" not in str(entry)
    assert [row["reason"] for row in entry["rejected_segments"]] == ["xeyes_refused"] and entry["tier"] != "D"


def test_a_freed_sessions_eye_faults_are_not_judged_from_the_disk(landed, refused, prefix, tmp_path, monkeypatch):  # noqa: F811
    """The final review's M4: with the files gone, a folder's own state says nothing. The stored refusals are named,
    and the person is sent to rehydrate first; a stray empty `xeyes/` beside OpenIris is not called a fault."""
    from wl_xsavefile.archive import scratch
    from wl_xsavefile.cli.report import build_report
    from wl_xsavefile.schema import core, eye, timebase

    monkeypatch.setattr(scratch, "currently_freed", lambda **_: [dict(refused)])
    monkeypatch.setattr(eye, "eye_system", lambda *a, **k: pytest.fail("the disk was read"))
    # As a waived folder's session: the only case whose folder is looked at.
    _give(refused, Fault(XEYES_SYSTEM, "", "folder_unreadable", "recordings.json: not there"))
    session_dir = str(landed.session_dir("refused"))

    def held() -> list[str]:
        body = build_report(tmp_path, prefix=prefix, now=AT.replace(tzinfo=datetime.UTC))
        section = body.partition("## Eye recordings holding a session")[2].partition("\n## ")[0]
        return [line for line in section.splitlines() if session_dir in line]

    (line,) = held()
    assert f"xeyes piece 1/0: {REFUSED_WORDS}" in line and "rehydrate it first" in line
    assert line.index(f"wlxsf rehydrate --session {session_dir}") < line.index("wlxsf waive-eye")

    stored = (timebase.SystemTimebase & refused & {"system": XEYES_SYSTEM}).fetch1()
    core.AcquisitionSystem.insert1({**refused, "system": OPENIRIS_SYSTEM})
    core.RejectedSegment.insert1({**refused, "system": OPENIRIS_SYSTEM, "file_path": "a.txt", "reason": "too_short"})
    (core.RejectedSegment & refused & {"system": XEYES_SYSTEM}).delete(prompt=False)
    timebase.SystemTimebase.update1({**stored, "fit_status": "no_recording"})
    try:
        (line,) = held()
        assert "ohdpi piece a.txt: too_short" in line
    finally:
        (core.AcquisitionSystem & refused & {"system": OPENIRIS_SYSTEM}).delete(prompt=False)
        timebase.SystemTimebase.update1(stored)
        core.RejectedSegment.insert1({**refused, "system": XEYES_SYSTEM, "file_path": "1/0",
                                      "reason": "xeyes_refused"})


def test_an_unreadable_folders_quarantine_names_the_command():
    from wl_xsavefile.cli.report import _quarantine_lines

    row = {"session_dir": "/scratch/s", "reason": "xeyes_unreadable", "failed_at": AT, "detail": {"words": "w"},
           "subject": None, "session_dt": None}
    assert "wlxsf waive-eye --session /scratch/s" in "\n".join(_quarantine_lines(row, AT))
    assert "waive-eye" not in "\n".join(_quarantine_lines({**row, "reason": "xeyes_session_mismatch"}, AT))


def test_the_waivers_in_force_are_read_without_the_disk(landed, refused, monkeypatch):  # noqa: F811
    """What the listing and the NWB file name: a waiver that covers something stored now. One whose piece is refused
    in other words is history."""
    fault = Fault(XEYES_SYSTEM, "1/0", "piece_refused", REFUSED_WORDS)
    monkeypatch.setattr(waiver, "folder_refusal", lambda *a: pytest.fail("the disk was read"))
    _give(refused, fault, fault._replace(piece="1/7"))
    session = (refused["subject"], refused["session_datetime"])
    found = waiver.in_force([refused, landed.key("xeyes")])
    assert list(found) == [session] and [row["piece"] for row in found[session]] == ["1/0"]
