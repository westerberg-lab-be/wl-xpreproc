"""A kiosk animal's lab day in `GET /sessions` (design spec
`2026-12-13-kiosk-intake-design.md`, Task 9): its entry names its kiosk
session, its lab day and the other animals of that kiosk session, and no
staff member's name or account. A rig session's entry has no `kiosk` key at
all, so its digest, and with it every listed session's, does not move."""

from __future__ import annotations

import datetime
import json

import pytest

from tests.identities import new_animal
from tests.listing.test_entry import _SESSION_RECORD, _accepted, _facts

DAY = datetime.date(2024, 3, 9)
LAB_DAY = DAY + datetime.timedelta(days=1)


def test_a_kiosk_day_names_its_session_day_and_others():
    from wl_xsavefile.listing.entry import build_entry

    entry = build_entry(_facts(kiosk={"session_id": "2024-03-09_07", "lab_day": "2024-03-10",
                                      "others": ["monkA", "monkC"]}))
    # No cut yet: its counts and shortfall are null, not left out.
    assert entry["kiosk"] == {"session_id": "2024-03-09_07", "lab_day": "2024-03-10",
                              "others": ["monkA", "monkC"], "counts": None, "behind": None}


#: A kiosk day's cut counts, as `events.KioskCut` stores them.
COUNTS = {"kept": 16, "other_trials": 6, "own_unlined": 0, "unattributed": 15, "stray_decode_errors": 0,
          "unrecorded_words": 0}


def test_a_kiosk_day_lists_its_cut_counts_and_shortfall():
    """The design's "counted in the session's notes" reaches the listing too
    (the final review's I3, the controller's ruling): the cut's counts, and
    the files a shortfall declared final names, which the listing's own
    model accepts."""
    from wl_xsavefile.contracts.protocol import SessionListing
    from wl_xsavefile.listing.entry import build_entry

    kiosk = {"session_id": "2024-03-09_07", "lab_day": "2024-03-10", "others": ["monkA"], "counts": COUNTS,
             "behind": ["controls.jsonl", "trials.jsonl"]}
    entry = build_entry(_facts(kiosk=kiosk))

    assert entry["kiosk"] == kiosk
    dumped = SessionListing.model_validate({"cursor": 1, "sessions": [entry]}).model_dump(mode="json")
    assert dumped["sessions"][0]["kiosk"] == kiosk


def test_a_rig_session_has_no_kiosk_key():
    from wl_xsavefile.contracts.protocol import SessionListing
    from wl_xsavefile.listing.entry import build_entry

    entry = build_entry(_facts())
    assert "kiosk" not in entry
    # Nor does the listing the responder validates and dumps again.
    dumped = SessionListing.model_validate({"cursor": 1, "sessions": [entry]}).model_dump(mode="json")
    assert dumped["sessions"] == [entry]


def test_a_rig_entry_is_what_it_was_before_the_kiosk_field():
    """The keys a rig entry had at the base commit e327687c."""
    from wl_xsavefile.listing.entry import build_entry

    assert sorted(build_entry(_facts())) == sorted([
        "accepted_warnings", "calibration", "clock", "demo", "flags", "montages", "positions_seq",
        "positions_status", "probes", "rejected_segments", "reopens", "retired_groups", "retired_montages",
        "runs", "segments", "session_datetime", "session_kind", "session_name", "shared_groups", "subject",
        "t0_datetime", "t0_source", "tier", "training_records"])


def test_a_kiosk_days_warning_lists_its_actors_kind_only():
    """A staff member's name or account is never published: the listing leaves
    them out of a kiosk day whatever the table holds."""
    from wl_xsavefile.listing.entry import build_entry

    facts = _facts(rig_session=_SESSION_RECORD, warnings=[
        _accepted(1, "head-free", by_kind="member", by_name="staff-1", by_account="acct-staff-1")],
        kiosk={"session_id": "s", "lab_day": "2024-03-10", "others": []})
    entry = build_entry(facts)
    assert entry["accepted_warnings"][0]["by"] == {"kind": "member", "name": None, "account": None}
    assert "staff-1" not in json.dumps(entry)


@pytest.fixture(scope="module")
def daemon_module(dj_conn, prefix):
    from wl_xsavefile import daemon

    daemon.activate_all(prefix=prefix)
    return daemon


def test_a_landed_kiosk_day_lists_its_others_and_no_staff_name(daemon_module, prefix, tmp_path_factory):
    """Two animals over two lab days: each day's entry names the kiosk
    session, its own lab day, and the other animal once (not once per day)."""
    from tests.schema.frozen_cases import kiosk_spec, land_kiosk
    from wl_xsavefile.contracts.animals import animal_id
    from wl_xsavefile.contracts.kiosk import read_kiosk_day
    from wl_xsavefile.listing.entry import session_entry
    from wl_xsavefile.schema import events, ingest
    from wl_xsavefile.synth.kiosk import STAFF

    first, second, drinker = (new_animal().subject for _ in range(3))
    spec = kiosk_spec(first, second, drinker, DAY)
    keys = land_kiosk(daemon_module, prefix, tmp_path_factory, f"{second}-listing", spec)
    assert {lab_day for _animal, lab_day in keys} == {DAY, LAB_DAY}

    for (animal, lab_day), key in keys.items():
        entry = session_entry(key)
        other = ({animal_id(first), animal_id(second)} - {animal}).pop()
        cut = (events.KioskCut & key).fetch1()
        assert entry["kiosk"] == {"session_id": spec.session_id, "lab_day": lab_day.isoformat(),
                                  "others": [other], "counts": {name: cut[name] for name in COUNTS},
                                  "behind": []}
        assert STAFF["name"] not in json.dumps(entry)
        landed = (ingest.Ingestion & key).fetch1("session_dir")
        assert read_kiosk_day(landed).session_id == entry["kiosk"]["session_id"]


def test_a_kiosk_day_whose_landed_folder_is_freed_still_lists(daemon_module, prefix, tmp_path_factory):
    """Task 10 frees a day's scratch copy once it is archived: the listing
    reads the kiosk session from the database, never from the folder."""
    import shutil

    from tests.schema.frozen_cases import kiosk_spec, land_kiosk
    from wl_xsavefile.listing.entry import gather_all, session_entry
    from wl_xsavefile.schema import ingest

    first, second, drinker = (new_animal().subject for _ in range(3))
    spec = kiosk_spec(first, second, drinker, DAY)
    keys = land_kiosk(daemon_module, prefix, tmp_path_factory, f"{second}-freed", spec)
    before = {day: session_entry(key)["kiosk"] for day, key in keys.items()}
    freed = next(iter(keys.values()))
    shutil.rmtree((ingest.Ingestion & freed).fetch1("session_dir"))

    assert gather_all(list(keys.values()))
    assert {day: session_entry(key)["kiosk"] for day, key in keys.items()} == before
    assert spec.session_id in {kiosk["session_id"] for kiosk in before.values()}
