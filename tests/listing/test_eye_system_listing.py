"""A session's entry in `GET /sessions` names its eye tracker, and carries the two eye flags (design spec
`2026-12-19-xeyes-reader-design.md` sections 5 and 15). The key is absent, not null, for a session with no tracker,
as `kiosk` is for a rig session."""

from __future__ import annotations

import dataclasses

import pytest

from tests.listing.test_entry import _facts
from tests.schema.test_xeyes_timing import _write_xeyes_session  # noqa: F401
from tests.schema.test_xeyes_timing import landed  # noqa: F401
from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM


def _dumped(entry: dict) -> dict:
    from wl_xsavefile.contracts.protocol import SessionListing

    (back,) = SessionListing.model_validate({"cursor": 1, "sessions": [entry]}).model_dump(mode="json")["sessions"]
    return back


def _eye_flags(entry: dict) -> list[dict]:
    return [flag for flag in entry["flags"] if flag["code"].startswith("eye_")]


def test_an_openiris_session_names_ohdpi():
    from wl_xsavefile.listing.entry import build_entry

    entry = build_entry(_facts(eye_system=OPENIRIS_SYSTEM))
    assert entry["eye_system"] == OPENIRIS_SYSTEM
    assert _dumped(entry) == entry


def test_an_xeyes_session_names_xeyes_and_its_warnings():
    from wl_xsavefile.listing.entry import build_entry

    notes = [{"code": "not_closed", "where": "recording 2", "text": "not closed: the recording stopped"},
             {"code": "rows_lost", "where": "1/0", "text": "lost while recording: 3 rows"}]
    outside = [{"segment_id": "1/1", "n_rows": 900, "max_residual_us": 4100.0, "bound_us": 2000.0}]
    entry = build_entry(_facts(eye_system=XEYES_SYSTEM, eye_notes=notes, eye_cross_checks=outside))

    assert entry["eye_system"] == XEYES_SYSTEM
    flags = _eye_flags(entry)
    assert [(flag["code"], flag["segment_id"]) for flag in flags] == [
        ("eye_recording_warning", "1/0"), ("eye_recording_warning", None), ("eye_cross_check_outside", "1/1")]
    assert "not closed" in flags[1]["message"] and "recording 2" in flags[1]["message"]
    assert "4100" in flags[2]["message"] and "2000" in flags[2]["message"]
    assert _dumped(entry) == entry


def test_a_session_without_an_eye_tracker_has_no_eye_system_key():
    from wl_xsavefile.listing.entry import build_entry

    entry = build_entry(_facts())
    assert "eye_system" not in entry and _eye_flags(entry) == []
    assert _dumped(entry) == entry


def test_an_eye_fault_is_one_flag_and_no_eye_system():
    """A session whose stored rows name both trackers is listed, with a flag of its own that names the systems and
    no path."""
    from wl_xsavefile.listing.entry import build_entry

    entry = build_entry(_facts(eye_fault=f"{OPENIRIS_SYSTEM}, {XEYES_SYSTEM}"))
    assert "eye_system" not in entry
    (flag,) = _eye_flags(entry)
    assert flag["code"] == "eye_system_unknown" and XEYES_SYSTEM in flag["message"] and "/" not in flag["message"]


def test_a_note_without_a_place_renders_cleanly():
    from wl_xsavefile.listing.entry import build_entry

    entry = build_entry(_facts(eye_system=XEYES_SYSTEM, eye_notes=[
        {"code": "rate_off", "where": "", "text": "the fitted rate is off"}]))
    (flag,) = _eye_flags(entry)
    assert flag["message"] == "the eye recording: the fitted rate is off" and flag["segment_id"] is None


def test_the_kiosk_and_eye_system_fields_are_each_dropped_when_absent():
    from wl_xsavefile.listing.entry import build_entry

    both = build_entry(_facts(eye_system=XEYES_SYSTEM, kiosk={"session_id": "s", "lab_day": "2024-03-10",
                                                              "others": []}))
    assert {"kiosk", "eye_system"} <= set(both)
    assert "kiosk" not in build_entry(_facts(eye_system=XEYES_SYSTEM))


def test_an_xeyes_session_is_listed_with_its_tracker_and_a_recordings_note(landed):  # noqa: F811
    from wl_xsavefile.listing.entry import session_entry

    plain = session_entry(landed.key("xeyes"))
    assert plain["eye_system"] == XEYES_SYSTEM
    assert [flag for flag in _eye_flags(plain)] == []
    noted = session_entry(landed.key("rate_near"))
    assert noted["eye_system"] == XEYES_SYSTEM
    (flag,) = _eye_flags(noted)
    assert flag["code"] == "eye_recording_warning" and "not closed" in flag["message"]
    assert _dumped(noted) == noted


def test_the_tracker_is_named_from_stored_rows_never_the_disk(dj_conn, prefix, tmp_path_factory):
    """Reclamation deletes the scratch folder: the entry, and its digest, must not move. A session whose eye stream
    was only refused names its tracker from `RejectedSegment`; one whose rows name both is flagged, not left out;
    one with neither has no `eye_system`."""
    import shutil

    from tests.identities import new_animal
    from tests.schema.test_eye_populate import _land
    from wl_xsavefile import daemon
    from wl_xsavefile.listing.entry import session_entry
    from wl_xsavefile.listing.stage import digest
    from wl_xsavefile.schema import core, pipeline
    from wl_xsavefile.synth.recipe import RECIPES
    from wl_xsavefile.synth.session import generate_session

    daemon.activate_all(prefix=prefix)
    keys, dirs = {}, {}
    no_eye = tuple(s for s in RECIPES["eye"].systems if s != OPENIRIS_SYSTEM)
    for name, systems in (("eye", RECIPES["eye"].systems), ("refused", RECIPES["eye"].systems),
                          ("both", RECIPES["eye"].systems), ("none", no_eye)):
        session = new_animal().session()
        recipe = RECIPES["eye"].model_copy(update={
            "subject": session.subject, "session_id": session.session_id, "systems": systems})
        root = tmp_path_factory.mktemp(name)
        generate_session(root, recipe)
        dirs[name] = root
        keys[name] = _land(root, recipe, session.session_datetime, acquisition_systems=recipe.systems)
    daemon.run_once(prefix=prefix)
    try:
        before = session_entry(keys["eye"])
        assert before["eye_system"] == OPENIRIS_SYSTEM
        assert "eye_system" not in session_entry(keys["none"])

        shutil.rmtree(dirs["eye"])
        after = session_entry(keys["eye"])
        assert after["eye_system"] == OPENIRIS_SYSTEM and digest(after) == digest(before)

        # Refused only: the pieces gone, a rejection stored in their place.
        (core.Segment & keys["refused"] & {"system": OPENIRIS_SYSTEM}).delete(prompt=False)
        core.RejectedSegment.insert1({**keys["refused"], "system": OPENIRIS_SYSTEM, "file_path": "x.bin",
                                      "reason": "refused"})
        assert session_entry(keys["refused"])["eye_system"] == OPENIRIS_SYSTEM

        # Both: stored rows name two trackers, which landing refuses.
        core.AcquisitionSystem.insert1({**keys["both"], "system": XEYES_SYSTEM}, skip_duplicates=True)
        core.RejectedSegment.insert1({**keys["both"], "system": XEYES_SYSTEM, "file_path": "y.bin",
                                      "reason": "refused"})
        both = session_entry(keys["both"])
        assert "eye_system" not in both
        (flag,) = [f for f in both["flags"] if f["code"] == "eye_system_unknown"]
        assert OPENIRIS_SYSTEM in flag["message"] and XEYES_SYSTEM in flag["message"]
        assert str(dirs["both"]) not in flag["message"]
    finally:
        for key in keys.values():
            (pipeline.Session & key).delete(prompt=False)


def test_each_waiver_in_force_is_a_flag_with_no_name():
    """Design spec `2026-12-23-eye-waiver-design.md` section 7: the piece, why it was refused and when it was waived;
    never who waived it, nor their reason."""
    import datetime

    from wl_xsavefile.listing.entry import build_entry

    given = {"recorded_at": datetime.datetime(2026, 12, 23, 10), "actor": "Waiving Person", "reason": "typed by hand"}
    rejected = [{"system": XEYES_SYSTEM, "file_path": "1/1", "reason": "too_short"}]
    entry = build_entry(_facts(eye_system=XEYES_SYSTEM, rejected=rejected, eye_waivers=[
        {**given, "system": XEYES_SYSTEM, "piece": "1/1", "fault": "timing_rejected", "words": "too_short"},
        {**given, "system": OPENIRIS_SYSTEM, "piece": "", "fault": "no_recording", "words": "no recording"}]))
    first, second = _eye_flags(entry)
    assert (first["code"], first["segment_id"]) == ("eye_recording_waived", "1/1")
    assert first["message"] == ("wl-xeyes piece 1/1 is left out: rejected for its timing, too_short; a person waived "
                                "it on 2026-12-23")
    assert (second["code"], second["segment_id"]) == ("eye_recording_waived", None)
    assert second["message"].startswith("OpenIris recording is left out: no recording; ")
    assert "Waiving Person" not in str(entry) and "typed by hand" not in str(entry)
    assert [row["file_path"] for row in entry["rejected_segments"]] == ["1/1"]
    assert _dumped(entry) == entry
