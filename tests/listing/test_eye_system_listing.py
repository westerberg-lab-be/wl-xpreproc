"""A session's entry in `GET /sessions` names its eye tracker, and carries the two eye flags (design spec
`2026-12-19-xeyes-reader-design.md` sections 5 and 15). The key is absent, not null, for a session with no tracker,
as `kiosk` is for a rig session."""

from __future__ import annotations

import dataclasses

import pytest

from tests.listing.test_entry import _facts
from tests.schema.test_xeyes_timing import _write_xeyes_session  # noqa: F401
from tests.schema.test_xeyes_timing import landed  # noqa: F401
from wl_xpreproc.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM


def _dumped(entry: dict) -> dict:
    from wl_xpreproc.contracts.protocol import SessionListing

    (back,) = SessionListing.model_validate({"cursor": 1, "sessions": [entry]}).model_dump(mode="json")["sessions"]
    return back


def _eye_flags(entry: dict) -> list[dict]:
    return [flag for flag in entry["flags"] if flag["code"].startswith("eye_")]


def test_an_openiris_session_names_ohdpi():
    from wl_xpreproc.listing.entry import build_entry

    entry = build_entry(_facts(eye_system=OPENIRIS_SYSTEM))
    assert entry["eye_system"] == OPENIRIS_SYSTEM
    assert _dumped(entry) == entry


def test_an_xeyes_session_names_xeyes_and_its_warnings():
    from wl_xpreproc.listing.entry import build_entry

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
    from wl_xpreproc.listing.entry import build_entry

    entry = build_entry(_facts())
    assert "eye_system" not in entry and _eye_flags(entry) == []
    assert _dumped(entry) == entry


def test_an_eye_fault_is_one_flag_and_no_eye_system():
    """A session whose folders cannot say which tracker it has is listed, with a flag, not left out."""
    from wl_xpreproc.listing.entry import build_entry

    entry = build_entry(_facts(eye_fault="both eye trackers' folders hold data"))
    assert "eye_system" not in entry
    (flag,) = _eye_flags(entry)
    assert flag["code"] == "eye_recording_warning" and "both eye trackers" in flag["message"]


def test_the_kiosk_and_eye_system_fields_are_each_dropped_when_absent():
    from wl_xpreproc.listing.entry import build_entry

    both = build_entry(_facts(eye_system=XEYES_SYSTEM, kiosk={"session_id": "s", "lab_day": "2024-03-10",
                                                              "others": []}))
    assert {"kiosk", "eye_system"} <= set(both)
    assert "kiosk" not in build_entry(_facts(eye_system=XEYES_SYSTEM))


def test_an_xeyes_session_is_listed_with_its_tracker_and_a_recordings_note(landed):  # noqa: F811
    from wl_xpreproc.listing.entry import session_entry

    plain = session_entry(landed.key("xeyes"))
    assert plain["eye_system"] == XEYES_SYSTEM
    assert [flag for flag in _eye_flags(plain)] == []
    noted = session_entry(landed.key("rate_near"))
    assert noted["eye_system"] == XEYES_SYSTEM
    (flag,) = _eye_flags(noted)
    assert flag["code"] == "eye_recording_warning" and "not closed" in flag["message"]
    assert _dumped(noted) == noted


def test_an_openiris_and_an_eyeless_session_are_listed_from_their_folders(dj_conn, prefix, tmp_path_factory):
    from tests.identities import new_animal
    from tests.schema.test_eye_populate import _land
    from wl_xpreproc.listing.entry import session_entry
    from wl_xpreproc.schema import pipeline
    from wl_xpreproc.synth.recipe import RECIPES
    from wl_xpreproc.synth.session import generate_session
    from wl_xpreproc import daemon

    daemon.activate_all(prefix=prefix)
    keys = {}
    for name, systems in (("eye", RECIPES["eye"].systems),
                          ("none", tuple(s for s in RECIPES["eye"].systems if s != OPENIRIS_SYSTEM))):
        session = new_animal().session()
        recipe = RECIPES["eye"].model_copy(update={
            "subject": session.subject, "session_id": session.session_id, "systems": systems})
        root = tmp_path_factory.mktemp(name)
        generate_session(root, recipe)
        keys[name] = _land(root, recipe, session.session_datetime, acquisition_systems=recipe.systems)
    try:
        assert session_entry(keys["eye"])["eye_system"] == OPENIRIS_SYSTEM
        assert "eye_system" not in session_entry(keys["none"])
    finally:
        for key in keys.values():
            (pipeline.Session & key).delete(prompt=False)
