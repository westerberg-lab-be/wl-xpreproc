"""What leaves the NAS, and above all what does not (design spec
`2026-12-25-storage-and-tape-design.md`, section 7)."""

from __future__ import annotations

import datetime

import pytest

from tests.archive.test_reclaim import _hold, _timing
from tests.tape.test_sources import published, shelf  # noqa: F401 -- fixtures
from wl_xsavefile.tape import leaving, run

# The archives of `conftest.py` were recorded on 2027-05-01.
NOW = datetime.datetime(2027, 6, 15, 12, 0)
DAY = datetime.timedelta(days=1)


def test_leaving_is_off_until_switched_on_and_a_second_on_keeps_the_first(tape, prefix):
    assert leaving.on_since("archive", prefix=prefix) is None
    leaving.switch("archive", True, prefix=prefix)
    since = leaving.on_since("archive", prefix=prefix)
    assert abs(since - leaving.now_utc()) < datetime.timedelta(minutes=1)
    leaving.switch("archive", True, prefix=prefix)
    assert leaving.on_since("archive", prefix=prefix) == since
    leaving.switch("archive", False, prefix=prefix)
    assert leaving.on_since("archive", prefix=prefix) is None
    # On again: the week begins anew.
    leaving.switch("archive", True, prefix=prefix)
    assert leaving.on_since("archive", prefix=prefix) > since


@pytest.fixture
def ready(published, nas, pair, shelf, swap, tape, tmp_path, prefix):  # noqa: F811
    """Factory: sessions that meet every condition but the week on the list,
    with the switch on. Returns their `ArchiveArtifact` rows."""
    from wl_xsavefile.schema import archive, ingest, timebase

    for module in (archive, ingest, timebase):
        module.activate(prefix=prefix)

    def make(*subjects: str) -> list[dict]:
        labels, rows = pair(), []
        for subject in subjects:
            published(subject)
            key = nas.keys[-1]
            _timing(key, tier="A")
            archive.ScratchReclamation.insert1({**key, "reclaimed_at": NOW - 30 * DAY, "bytes_freed": 1})
            rows.append((archive.ArchiveArtifact & key).fetch1())
        for label in labels:
            swap(label)
            assert run.write_loaded(shelf, nas.root, {"hdd": tmp_path / "hdd"}, prefix=prefix).failed == []
            tape.Cartridge.update1({"label": label, "kind": "LTO-9"})
        leaving.switch("archive", True, prefix=prefix)
        return rows

    return make


@pytest.fixture
def stands(nas, tmp_path, prefix):
    def look(row: dict, now: datetime.datetime = NOW) -> leaving.Leaving:
        return leaving.assess(row, leaving.Facts.read(nas.root, {"hdd": tmp_path / "hdd"}, now, prefix))

    return look


def _names(found: leaving.Leaving) -> list[str]:
    return [line.name for line in found.blocks]


def _of(row: dict) -> dict:
    from wl_xsavefile.tape.sources import archive_owner

    return {"kind": "archive", "owner": archive_owner(row), "version": row["manifest_digest"]}


def _listed(tape, row: dict, days_ago: float = 8) -> None:
    tape.NasListing.insert1({**_of(row), "happened_at": NOW - days_ago * DAY, "listed": 1})


def _asked(tape, row: dict, request_id: str, **event) -> None:
    tape.RestoreRequest.insert1({"request_id": request_id, "asked_at": NOW - 20 * DAY, "asked_by": "command",
                                 **_of(row)})
    if event:
        tape.RestoreEvent.insert1({"request_id": request_id, "happened_at": NOW - 19 * DAY, **event})


def test_a_session_that_meets_every_line_leaves_a_week_after_it_was_listed(ready, stands, tape):
    (row,) = ready("nlv01")
    found = stands(row)
    assert _names(found) == ["listed"] and found.is_due(NOW) and found.leaves_on == NOW + 7 * DAY
    _listed(tape, row, 6)
    assert _names(stands(row)) == ["listed"] and stands(row).leaves_on == NOW + DAY
    _listed(tape, row, 5.5)  # listed again, so from then
    assert stands(row).leaves_on == NOW + 1.5 * DAY
    assert _names(stands(row, NOW + 2 * DAY)) == []


def _tier_d(row, tape, prefix):
    from wl_xsavefile.schema import timebase

    timebase.TimingProvenance.update1({"subject": row["subject"], "session_datetime": row["session_datetime"],
                                       "tier": "D"})


def _no_timing(row, tape, prefix):
    from wl_xsavefile.schema import timebase

    (timebase.TimingProvenance & {"subject": row["subject"]}).delete_quick()


def _rehydrated(row, tape, prefix):
    from wl_xsavefile.schema import archive

    archive.ScratchRehydration.insert1({"subject": row["subject"], "session_datetime": row["session_datetime"],
                                        "rehydrated_at": NOW - DAY, "bytes_written": 1})


def _in_a_kiosk_folder(row, tape, prefix):
    from wl_xsavefile.schema import ingest

    ingest.activate(prefix=prefix)
    ingest.KioskCopy.insert1({"subject": row["subject"], "session_datetime": row["session_datetime"],
                              "kiosk_dir": "/scratch/k1", "kiosk_session": "k1", "animal_folder": "a",
                              "lab_day": datetime.date(2027, 5, 1), "copied_at": NOW})


def _unpublished(row, tape, prefix):
    from wl_xsavefile.schema import nwb

    nwb.NwbFile.update1({**(nwb.NwbFile & {"subject": row["subject"]}).fetch1("KEY"), "status": "refused"})


def _off(row, tape, prefix):
    leaving.switch("archive", False, prefix=prefix)


# What is changed, and the one line that then blocks.
ALONE = {
    "a tape lost": (lambda row, tape, prefix: run.mark("WL0001B", "lost", "missing", prefix=prefix), ["on_tape", "nwb"]),
    "a tape damaged": (lambda row, tape, prefix: run.mark("WL0001A", "damaged", "unreadable", prefix=prefix),
                       ["on_tape", "nwb"]),
    "a folder for a tape": (lambda row, tape, prefix: tape.Cartridge.update1({"label": "WL0001A", "kind": "folder"}),
                            ["on_tape", "nwb"]),
    "on scratch again": (_rehydrated, ["scratch_freed"]),
    "its kiosk folder": (_in_a_kiosk_folder, ["scratch_freed"]),
    "no timing": (_no_timing, ["timing_resolved", "timing"]),
    "tier D": (_tier_d, ["timing"]),
    "no NWB file": (_unpublished, ["nwb"]),
    "a hold": (lambda row, tape, prefix: _hold({k: row[k] for k in ("subject", "session_datetime")}, verdict="hold"),
               ["no_hold"]),
    "asked for": (lambda row, tape, prefix: _asked(tape, row, "r1"), ["not_wanted"]),
    "just restored": (lambda row, tape, prefix: _asked(tape, row, "r2", what="restored", keep_until=NOW + DAY),
                      ["kept"]),
    "off": (_off, ["listed"]),
}


@pytest.mark.parametrize("number, change", list(enumerate(ALONE, start=10)), ids=list(ALONE))
def test_each_line_alone_keeps_a_session(ready, stands, tape, prefix, number, change):
    (row,) = ready(f"nlv{number}")
    _listed(tape, row)
    assert _names(stands(row)) == []
    do, blocks = ALONE[change]
    do(row, tape, prefix)
    assert _names(stands(row)) == blocks


def test_a_young_session_an_annotated_file_and_a_missing_archive_are_kept(ready, stands, tape, tmp_path):
    import shutil

    import h5py

    (row,) = ready("nlv30")
    _listed(tape, row)
    young = row["session_datetime"] + 29 * DAY
    assert "age" in _names(stands(row, young))
    with h5py.File(tmp_path / "hdd" / "nwb" / "nlv30" / "f.nwb", "a") as handle:
        handle.attrs["note"] = "added since"
    assert _names(stands(row)) == ["nwb"]
    shutil.rmtree(tmp_path / "nas" / row["archive_path"])
    assert _names(stands(row)) == ["on_nas", "nwb"]


def test_a_person_can_release_three_lines_and_no_other(ready, stands, tape, prefix):
    (row,) = ready("nlv31")
    _listed(tape, row)
    owner, version = _of(row)["owner"], row["manifest_digest"]
    _tier_d(row, tape, prefix)
    _unpublished(row, tape, prefix)
    young = row["session_datetime"] + 10 * DAY
    tape.NasListing.insert1({**_of(row), "happened_at": young - 8 * DAY, "listed": 1})
    # The later listing holds, so look with only the earlier one.
    (tape.NasListing & f"happened_at > '{young}'").delete_quick()
    assert _names(stands(row, young)) == ["timing", "nwb", "age"]
    for line in ("age", "timing", "nwb"):
        leaving.release(owner, version, line, prefix=prefix)
    assert _names(stands(row, young)) == []
    leaving.release(owner, version, "nwb", released=False, prefix=prefix)
    assert _names(stands(row, young)) == ["nwb"]
    for line in ("on_tape", "no_hold", "listed", "scratch_freed", "kept"):
        with pytest.raises(ValueError):
            leaving.release(owner, version, line, prefix=prefix)


def test_a_release_of_another_version_and_a_force_for_scratch_release_nothing(ready, stands, tape, prefix):
    (row,) = ready("nlv32")
    _listed(tape, row)
    _tier_d(row, tape, prefix)
    leaving.release(_of(row)["owner"], "0" * 64, "timing", prefix=prefix)
    _hold({name: row[name] for name in ("subject", "session_datetime")}, verdict="force")
    assert _names(stands(row)) == ["timing"]


@pytest.fixture
def leave(nas, tmp_path, prefix):
    def go(now: datetime.datetime = NOW, **more) -> leaving.Pass:
        return leaving.leave(nas.root, {"hdd": tmp_path / "hdd"}, now=now, prefix=prefix, **more)

    return go


def _there(nas, row) -> bool:
    return (nas.root / row["archive_path"]).exists()


def test_it_is_listed_and_leaves_a_week_later_with_nothing_else(ready, leave, nas, tape):
    row, _ = ready("nlv40", "nlv41")
    neighbour = nas.root / "nlv40" / "other.txt"
    neighbour.write_text("not ours")
    first = leave()
    assert len(first.listed) == 2 and first.removed == first.problems == first.unlisted == []
    second = leave(NOW + 6 * DAY)
    assert second.listed == second.removed == second.problems == [] and _there(nas, row)
    third = leave(NOW + 7 * DAY)
    assert len(third.removed) == 2 and third.problems == [] and not _there(nas, row)
    assert [path.name for path in (nas.root / "nlv40").iterdir()] == ["other.txt"]
    gone = (tape.NasRemoval & {"owner": _of(row)["owner"]}).fetch1()
    assert gone["version"] == row["manifest_digest"] and gone["released"] == "" and gone["n_bytes"] > 0
    fourth = leave(NOW + 30 * DAY)
    assert fourth == leaving.Pass()


def test_switched_off_it_lists_and_removes_nothing(ready, leave, nas, prefix):
    (row,) = ready("nlv42")
    leaving.switch("archive", False, prefix=prefix)
    assert len(leave().listed) == 1
    assert leave(NOW + 60 * DAY).removed == [] and _there(nas, row)


def test_a_week_begins_when_it_is_switched_on(ready, leave, nas, tape, prefix):
    (row,) = ready("nlv43")
    leave()
    tape.NasSwitch().delete_quick()
    tape.NasSwitch.insert1({"kind": "archive", "changed_at": NOW + 10 * DAY, "is_on": 1, "reason": "person"})
    assert leave(NOW + 16 * DAY).removed == [] and _there(nas, row)
    assert len(leave(NOW + 17 * DAY).removed) == 1


def test_at_most_so_many_a_pass_the_oldest_first_and_one_refused_holds_up_none(ready, leave, nas, tape):
    from wl_xsavefile.schema import archive

    rows = ready("nlv44", "nlv45", "nlv46")
    leave()
    (nas.root / rows[0]["archive_path"] / "inner" / "added.bin").write_bytes(b"new")
    later = NOW + 7 * DAY
    done = leave(later, limit=1)
    assert [_there(nas, row) for row in rows] == [True, False, True]
    assert len(done.problems) == 1 and "nlv44" in done.problems[0] and "has changed since" in done.problems[0]
    leave(later, limit=1)
    assert [_there(nas, row) for row in rows] == [True, False, False]
    assert len(archive.ArchiveArtifact & rows[1]) == 1  # the record of it stays


def test_a_hold_after_the_listing_takes_it_off_the_list(ready, leave, nas):
    (row,) = ready("nlv47")
    key = {name: row[name] for name in ("subject", "session_datetime")}
    leave()
    _hold(key, verdict="hold")
    done = leave(NOW + 8 * DAY)
    assert done.removed == [] and len(done.unlisted) == 1 and "no_hold" in done.unlisted[0] and _there(nas, row)
    # Lifted: a new week.
    _hold(key, verdict="force", hour=12)
    assert len(leave(NOW + 9 * DAY).listed) == 1
    assert leave(NOW + 15 * DAY).removed == [] and len(leave(NOW + 16 * DAY).removed) == 1


@pytest.mark.parametrize("change", ["hold", "tape", "off", "file"])
def test_what_happens_while_it_is_read_keeps_it(ready, leave, nas, monkeypatch, prefix, change):
    from wl_xsavefile.archive import proof

    (row,) = ready({"hold": "nlv48", "tape": "nlv49", "off": "nlv50", "file": "nlv51"}[change])
    leave()
    real = proof.prove_artifact

    def meanwhile(*args):
        found = real(*args)
        if change == "hold":
            _hold({name: row[name] for name in ("subject", "session_datetime")}, verdict="hold")
        elif change == "tape":
            run.mark("WL0001B", "lost", "missing", prefix=prefix)
        elif change == "off":
            leaving.switch("archive", False, prefix=prefix)
        else:
            (nas.root / row["archive_path"] / "late.bin").write_bytes(b"late")
        return found

    monkeypatch.setattr(proof, "prove_artifact", meanwhile)
    done = leave(NOW + 8 * DAY)
    assert done.removed == [] and len(done.problems) == 1 and _there(nas, row)
    assert (nas.root / row["archive_path"] / "a.bin").exists()
    assert [path.name for path in (nas.root / row["subject"]).iterdir()] == ["1.zarr"]


def test_a_share_that_is_not_mounted_changes_nothing(ready, leave, nas, tape, tmp_path):
    (row,) = ready("nlv52")
    leave()
    before = tape.NasListing.to_dicts()
    for gone in (nas.root, tmp_path / "hdd"):
        gone.rename(tmp_path / "away")
        gone.mkdir()
        done = leave(NOW + 8 * DAY)
        assert done.removed == done.unlisted == [] and len(done.problems) == 1
        gone.rmdir()
        (tmp_path / "away").rename(gone)
    assert tape.NasListing.to_dicts() == before and _there(nas, row)


def test_a_deletion_cut_short_is_named_and_the_session_can_be_restored(
        ready, leave, nas, tape, shelf, monkeypatch, tmp_path, prefix):  # noqa: F811
    import shutil

    from wl_xsavefile.archive import scratch
    from wl_xsavefile.tape.restore import ask, restore_loaded

    (row,) = ready("nlv53")
    leave()

    def cut(path, *args, **kwargs):
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr(scratch.shutil, "rmtree", cut)
        with pytest.raises(KeyboardInterrupt):
            leave(NOW + 8 * DAY)
    assert not _there(nas, row) and len(tape.NasRemoval()) == 1
    (problem,) = leave(NOW + 9 * DAY).problems
    assert ".1.zarr.reclaiming" in problem and "by hand" in problem
    ask(tuple(_of(row).values()), prefix=prefix)
    assert restore_loaded(shelf, nas.root, {"hdd": tmp_path / "hdd"}, prefix=prefix).failed == []
    assert _there(nas, row)
    shutil.rmtree(nas.root / "nlv53" / ".1.zarr.reclaiming")


def test_what_was_restored_stays_two_weeks_and_leaves_again(ready, leave, nas, tape, shelf, tmp_path, prefix):  # noqa: F811
    from wl_xsavefile.tape.restore import ask, restore_loaded

    (row,) = ready("nlv54")
    leave()
    assert len(leave(NOW + 7 * DAY).removed) == 1
    request = ask(tuple(_of(row).values()), prefix=prefix)
    assert restore_loaded(shelf, nas.root, {"hdd": tmp_path / "hdd"}, prefix=prefix).failed == []
    until = NOW + 22 * DAY
    event = (tape.RestoreEvent & {"request_id": request, "what": "restored"}).fetch1()
    tape.RestoreEvent.update1({"request_id": request, "happened_at": event["happened_at"], "keep_until": until})
    assert leave(NOW + 8 * DAY) == leaving.Pass()  # not on the list any more, nor yet again
    assert len(leave(until - 7 * DAY).listed) == 1
    assert leave(until - DAY).removed == [] and _there(nas, row)
    assert len(leave(until).removed) == 1 and not _there(nas, row)
    assert len(tape.NasRemoval()) == 2


def test_without_a_cartridge_nothing_is_looked_at(tape, nas, leave):
    nas.archive("nlv55")
    assert leave() == leaving.Pass()


def test_the_daemon_makes_a_pass_and_an_error_of_it_stops_nothing(ready, nas, tmp_path, monkeypatch, prefix):
    from wl_xsavefile import daemon
    from wl_xsavefile.nwb.publish import Share

    (row,) = ready("nlv56")
    shares = [Share("slow", tmp_path / "hdd", "vault", "hdd"), None]
    assert daemon._leave_nas_stage(None, shares, prefix=prefix) == (None, [])
    monkeypatch.setattr(leaving, "now_utc", lambda: NOW)
    assert daemon._leave_nas_stage(nas.root, shares, prefix=prefix) == (0, [])
    monkeypatch.setattr(leaving, "now_utc", lambda: NOW + 8 * DAY)
    assert daemon._leave_nas_stage(nas.root, shares, prefix=prefix) == (1, []) and not _there(nas, row)
    monkeypatch.setattr(leaving, "leave", lambda *a, **k: 1 / 0)
    assert daemon._leave_nas_stage(nas.root, shares, prefix=prefix) == (
        0, ["leaving the NAS: ZeroDivisionError: division by zero"])


def test_the_report_names_what_leaves_what_is_stuck_and_what_left(ready, leave, nas, tape, tmp_path, prefix):
    shares = {"hdd": tmp_path / "hdd"}

    def report(now=NOW, nwb=shares):
        return leaving.report_lines(now, nas.root, nwb, prefix=prefix)

    assert report() == ["## Leaving the NAS — off", "", "- nothing is on tape yet"]
    rows = ready("nlv57", "nlv58")
    _tier_d(rows[1], tape, prefix)
    leaving.switch("archive", False, prefix=prefix)
    head, _, soon, stuck = report()
    assert head.endswith("— off") and soon == "- would leave: nlv57 @ 2027-05-01 09:00:00: on 2027-06-22"
    assert stuck == "- stays though its time is over: nlv58 @ 2027-05-01 09:00:00: timing: tier D"
    assert "not checked" in report(nwb={})[-1]
    leaving.switch("archive", True, prefix=prefix)
    leave()
    leave(NOW + 7 * DAY)
    assert leaving.on_tape_only(prefix=prefix) == [rows[0]]
    left = tape.NasRemoval().fetch1("happened_at")
    assert any(line.startswith("- left in the last 24 h: nlv57") for line in report(left + DAY / 2))
    # A tape lost since: its rig's copy may be the one that is needed.
    run.mark("WL0001A", "lost", "missing", prefix=prefix)
    assert leaving.on_tape_only(prefix=prefix) == []
