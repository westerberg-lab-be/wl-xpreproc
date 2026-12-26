"""What belongs on tape beside a session's archive: a kiosk folder's
leftovers, and published NWB files."""

from __future__ import annotations

import datetime

import pytest

from tests.nwb.test_helpers import _file
from wl_xsavefile.tape import run
from wl_xsavefile.tape.record import Record
from wl_xsavefile.tape.sources import sources

NOW = datetime.datetime(2027, 6, 1, 12, 0)


@pytest.fixture
def shelf(tmp_path):
    """Larger than `conftest.py`'s: an NWB file does not fit on that."""
    from wl_xsavefile.tape.drive import FolderDrive

    return FolderDrive(tmp_path / "shelf", capacity_bytes=10_000_000)


@pytest.fixture
def published(nas, tape, tmp_path):
    """Factory: a published NWB file of `subject`'s session, by its rows."""
    from wl_xsavefile.nwb.checksums import dataset_checksums
    from wl_xsavefile.nwb.publish import record_change, write_description
    from wl_xsavefile.schema import core, nwb, request

    made = []

    def make(subject: str) -> dict:
        archived = nas.archive(subject)
        key = {name: archived[name] for name in ("subject", "session_datetime")}
        core.Montage.insert1({**key, "montage_id": 0, "start_s": 0.0, "end_s": 10.0})
        activation = {**key, "montage_id": 0, "activation_id": 0}
        request.Request.insert1({"idempotency_key": f"{subject}-k", "task_type": "neural", "origin": "wl_works",
                                 "payload": {}, "requested_at": NOW})
        made.append((activation, f"{subject}-k"))
        request.Activation.insert1({**activation, "role": "canonical", "request_key": f"{subject}-k",
                                    "created_at": NOW})
        nwb.NwbFile.insert1({**activation, "status": "written", "built_at": NOW})
        folder = tmp_path / "hdd" / "nwb" / subject
        folder.mkdir(parents=True)
        path = _file(folder, "f.nwb", [1.0, 2.0])
        write_description(path, {"schema_version": 1})
        nwb.NwbFile.Dataset.insert({**activation, **row} for row in dataset_checksums(path))
        place = {"tier": "slow", "host": "vault", "share": "hdd", "path": f"nwb/{subject}/f.nwb",
                 "n_bytes": path.stat().st_size}
        record_change(activation, "published", place)
        return {"key": activation, "path": path, "place": place}

    yield make
    for activation, request_key in made:
        (nwb.NwbFile & activation).delete(prompt=False)
        (request.Request & {"idempotency_key": request_key}).delete(prompt=False)


def _nwb(nas, shares, prefix):
    waiting, problems = sources(nas.root, shares, prefix=prefix)
    return [one for one in waiting if one.source.kind == "nwb"], problems


def test_a_published_file_goes_to_both_sides_with_its_description(published, nas, pair, shelf, swap, tmp_path, prefix):
    label_a, label_b = pair()
    one = published("tpnwb1")
    shares = {"hdd": tmp_path / "hdd"}
    (waiting,), problems = _nwb(nas, shares, prefix)
    assert problems == [] and waiting.source.owner == "tpnwb1/2027-05-01T09:00:00/0/0"
    assert run.write_loaded(shelf, nas.root, shares, prefix=prefix).failed == []
    swap(label_b)
    result = run.write_loaded(shelf, nas.root, shares, prefix=prefix)
    assert result.failed == [] and result.wants is None
    assert Record.read(prefix).on_tape(*waiting.key)
    copies = sorted(p.name for p in (shelf._shelf / label_b / "sets").glob("*/f.*"))
    assert copies == ["f.json", "f.nwb"]
    (copy,) = (shelf._shelf / label_b / "sets").glob("*/f.nwb")
    assert copy.read_bytes() == one["path"].read_bytes()


def test_a_correction_and_an_annotation_are_new_versions_and_a_move_is_not(published, nas, tmp_path, prefix):
    from wl_xsavefile.nwb.publish import record_change

    one = published("tpnwb2")
    shares = {"hdd": tmp_path / "hdd"}

    def version():
        (waiting,), _ = _nwb(nas, shares, prefix)
        return waiting.source.version

    first = version()
    record_change(one["key"], "moved", one["place"])
    assert version() == first
    with one["path"].open("ab") as handle:
        handle.write(b"annotated")
    annotated = version()
    assert annotated != first
    # The same size, and other bytes.
    with one["path"].open("r+b") as handle:
        handle.seek(-9, 2)
        handle.write(b"ANNOTATED")
    changed = version()
    assert changed not in (first, annotated)
    one["path"].with_suffix(".json").write_text("{}")
    assert version() not in (first, annotated, changed)


def test_a_file_is_read_again_only_when_it_was_touched(published, nas, tmp_path, prefix, monkeypatch):
    from wl_xsavefile.tape import sources as module

    published("tpnwb6")
    shares = {"hdd": tmp_path / "hdd"}
    (first,), _ = _nwb(nas, shares, prefix)
    monkeypatch.setattr(module, "entries_of", lambda source: pytest.fail("read again"))
    assert _nwb(nas, shares, prefix)[0][0].key == first.key


def test_a_file_being_corrected_waits_and_one_that_differs_is_refused(published, nas, pair, shelf, tmp_path, prefix):
    from wl_xsavefile.nwb.checksums import dataset_checksums
    from wl_xsavefile.schema import nwb

    pair()
    one = published("tpnwb3")
    shares = {"hdd": tmp_path / "hdd"}
    nwb.NwbCorrecting.insert1({**one["key"], "started_at": NOW})
    assert _nwb(nas, shares, prefix) == ([], [])
    (nwb.NwbCorrecting & one["key"]).delete_quick()
    row = next(row for row in dataset_checksums(one["path"]))
    nwb.NwbFile.Dataset.update1({**one["key"], "dataset_path": row["dataset_path"], "sha256": "0" * 64})
    failed = run.write_loaded(shelf, nas.root, shares, prefix=prefix).failed
    assert len(failed) == 1 and "not as recorded" in failed[0]


def test_a_correction_that_begins_after_the_list_was_made_is_caught(published, nas, tmp_path, prefix):
    from wl_xsavefile.schema import nwb

    one = published("tpnwb4")
    (waiting,), _ = _nwb(nas, {"hdd": tmp_path / "hdd"}, prefix)
    nwb.NwbCorrecting.insert1({**one["key"], "started_at": NOW})
    assert "being corrected" in waiting.source.proof()
    (nwb.NwbCorrecting & one["key"]).delete_quick()


def test_a_share_not_named_or_not_there_is_a_problem_and_never_silence(published, nas, tmp_path, prefix):
    published("tpnwb5")
    for shares in ({}, {"hdd": tmp_path / "unmounted"}):
        waiting, problems = _nwb(nas, shares, prefix)
        assert waiting == [] and len(problems) == 1 and "tpnwb5" in problems[0]


def test_a_kiosk_folders_leftovers_belong_on_tape(nas, tape, prefix):
    from wl_xsavefile.archive.stage import SENTINEL_NAME
    from wl_xsavefile.archive.store import manifest_digest
    from wl_xsavefile.schema import archive

    store = nas.root / "_kiosk" / "k1.zarr"
    store.mkdir(parents=True)
    (store / "doses").write_bytes(b"1")
    digest = manifest_digest(store)
    (store / SENTINEL_NAME).write_text("")
    kiosk = {"kiosk_dir": "/landing/_kiosk/k1"}
    archive.KioskLeftoverArtifact.insert1({
        **kiosk, "kiosk_session": "k1", "archive_host": "vault", "archive_share": "cold",
        "archive_path": "_kiosk/k1.zarr", "codec": "zstd", "clevel": 5, "compressed_bytes": 1,
        "manifest_digest": digest, "compressed_at": NOW})
    try:
        assert sources(nas.root, {}, prefix=prefix)[0] == []  # nothing verified yet
        archive.KioskLeftoverVerification.insert1({
            **kiosk, "relative_path": "doses", "expected_blake3": "x", "actual_blake3": "x", "matched": 1,
            "verified_at": NOW})
        (one,), _ = sources(nas.root, {}, prefix=prefix)
        assert one.key == ("kiosk_leftovers", "k1", digest) and one.source.proof() is None
    finally:
        (archive.KioskLeftoverVerification & kiosk).delete_quick()
        (archive.KioskLeftoverArtifact & kiosk).delete_quick()
