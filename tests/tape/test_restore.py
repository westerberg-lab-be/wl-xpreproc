"""What is on tape comes back to its place on the NAS."""

from __future__ import annotations

import errno
import os
import shutil
from pathlib import Path

import pytest

from tests.tape.test_sources import published  # noqa: F401
from wl_xsavefile.tape import restore, run
from wl_xsavefile.tape.record import Record
from wl_xsavefile.tape.sources import sources


def _tree(root):
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*")
            if path.is_file() and not path.name.startswith(".wlxsf")}


def _after_copying(then):
    """`copytree`, and `then` when the whole tree is there."""
    real = shutil.copytree

    def copy(source, target, *args, **more):
        out = real(source, target, *args, **more)
        if isinstance(target, Path):  # not one of its own calls for the folders below
            then()
        return out

    return copy


def _owner(one):
    return f"{one['subject']} @ {one['session_datetime']:%Y-%m-%d %H:%M:%S}"


@pytest.fixture
def on_tape(pair, nas, shelf, swap, prefix):
    """Factory: archives of `subject`, on both cartridges of the first pair,
    whose A is loaded afterwards."""
    def make(subject, days=(1,)):
        labels = pair()
        made = [nas.archive(subject, day=day, content=b"day %d" % day) for day in days]
        for label in labels:
            swap(label)
            assert run.write_loaded(shelf, nas.root, {}, prefix=prefix).failed == []
        swap(labels[0])
        return made

    return make


@pytest.fixture
def ask(prefix):
    return lambda one, **more: restore.ask(("archive", _owner(one), one["digest"]), prefix=prefix, **more)


@pytest.fixture
def do(shelf, nas, prefix):
    return lambda shares=None: restore.restore_loaded(shelf, nas.root, shares or {}, prefix=prefix)


def _state(prefix, request_id):
    (one,) = [one for one in restore.states(Record.read(prefix), prefix=prefix) if one.request_id == request_id]
    return one


def _proven(nas, one, prefix):
    waiting, _ = sources(nas.root, {}, prefix=prefix)
    (found,) = [w for w in waiting if w.source.owner == _owner(one)]
    from wl_xsavefile.tape.write import entries_of, prove_source

    return prove_source(found.source, entries_of(found.source)) is None


def test_a_request_waits_for_the_cartridge_in_the_lab_first(on_tape, ask, prefix):
    (one,) = on_tape("tprs1")
    run.mark("WL0001A", None, "moved", place="offsite", prefix=prefix)
    state = _state(prefix, ask(one))
    assert (state.state, state.label, state.place) == ("waiting_for_cartridge", "WL0001B", "lab")
    run.mark("WL0001B", "lost", "missing", prefix=prefix)
    state = _state(prefix, state.request_id)
    assert (state.label, state.place) == ("WL0001A", "offsite")
    assert "WL0001A, which is offsite" in run.wants(Record.read(prefix), [], [state])
    run.mark("WL0001A", "damaged", "unreadable", prefix=prefix)
    state = _state(prefix, state.request_id)
    assert (state.state, state.code, state.label) == ("failed", "no_copy", None)


def test_the_same_request_twice_is_one_and_what_is_not_on_tape_is_refused(on_tape, ask, nas, tape, prefix):
    one, two = on_tape("tprs2", days=(1, 2))
    assert ask(one, request_id="w-1", asked_by="wl_works") == ask(one, request_id="w-1") == "w-1"
    assert len(tape.RestoreRequest()) == 1
    with pytest.raises(ValueError, match="something else"):
        ask(two, request_id="w-1")
    newer = nas.archive("tprs2", day=1, content=b"again")
    with pytest.raises(restore.NotOnTape):
        ask(newer)
    with pytest.raises(restore.NotOnTape, match="older version"):
        restore.version_on_tape("archive", _owner(newer), prefix=prefix)
    assert restore.version_on_tape("archive", _owner(two), prefix=prefix)[2] == two["digest"]


def test_an_archive_that_is_gone_comes_back_and_both_who_asked_are_answered(on_tape, ask, do, nas, prefix):
    one, other = on_tape("tprs3", days=(1, 2))
    before = _tree(one["store"])
    shutil.rmtree(one["store"])
    first, second = ask(one), ask(one, request_id="w-2")
    result = do()
    assert result.failed == [] and len(result.written) == 1 and result.wants is None
    assert _tree(one["store"]) == before and _proven(nas, one, prefix)
    for request_id in (first, second):
        state = _state(prefix, request_id)
        assert state.state == "restored" and (state.keep_until - run.now_utc()).days in (13, 14)
    assert [p.name for p in one["store"].parent.iterdir() if "restoring" in p.name] == []
    assert do().written == []


def test_a_damaged_archive_is_moved_aside_and_a_whole_one_left_alone(on_tape, ask, do, nas, prefix):
    bad, whole = on_tape("tprs4", days=(1, 2))
    (bad["store"] / "a.bin").write_bytes(b"dbta")
    stamp = (whole["store"] / "a.bin").stat().st_mtime_ns
    ask(bad), ask(whole)
    result = do()
    assert result.failed == [] and _proven(nas, bad, prefix)
    (kept,) = bad["store"].parent.glob("*.aside-*")
    assert (kept / "a.bin").read_bytes() == b"dbta" and any(kept.name in line for line in result.written)
    assert (whole["store"] / "a.bin").stat().st_mtime_ns == stamp
    assert any("already, whole" in line for line in result.written)


@pytest.mark.parametrize("cut_at", ["copytree", "_put", "_seal"])
def test_a_run_cut_short_leaves_nothing_half_done_that_counts(on_tape, ask, do, nas, prefix, monkeypatch, cut_at):
    (one,) = on_tape("tprs5")
    before = _tree(one["store"])
    shutil.rmtree(one["store"])
    request_id = ask(one)
    where = restore.shutil if cut_at == "copytree" else restore
    real = getattr(where, cut_at)

    def cut(*args, **more):
        if cut_at == "copytree":
            real(*args, **more)
            if isinstance(args[1], str):
                return  # copytree calls itself for the folders below
            next(args[1].rglob("a.bin")).write_bytes(b"ha")
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(where, cut_at, cut)
        with pytest.raises(KeyboardInterrupt):
            do()
    assert _state(prefix, request_id).state == "restoring" and sources(nas.root, {}, prefix=prefix)[0] == []
    assert do().failed == []
    assert _tree(one["store"]) == before and _proven(nas, one, prefix)
    assert _state(prefix, request_id).state == "restored"
    assert list(one["store"].parent.glob("*.aside-*")) == []


def test_a_version_that_was_overtaken_is_not_put_back(on_tape, ask, do, nas, prefix):
    (one,) = on_tape("tprs6")
    request_id = ask(one)
    newer = nas.archive("tprs6", content=b"again")
    before = _tree(newer["store"])
    assert "newer version" in do().failed[0]
    state = _state(prefix, request_id)
    assert (state.state, state.code) == ("failed", "overtaken") and _tree(newer["store"]) == before


def test_a_nas_without_room_or_failing_is_not_the_cartridges_fault(on_tape, ask, do, nas, tape, prefix, monkeypatch):
    one, two = on_tape("tprs7", days=(1, 2))
    shutil.rmtree(one["store"]), shutil.rmtree(two["store"])
    first, second = ask(one), ask(two)
    with monkeypatch.context() as patch:
        real = shutil.disk_usage
        answers = iter([shutil._ntuple_diskusage(9, 9, 0)])
        patch.setattr(restore.shutil, "disk_usage", lambda path: next(answers, None) or real(path))
        result = do()
    assert "no room" in result.failed[0] and len(result.written) == 1
    state = _state(prefix, first)
    assert (state.state, state.code, state.label) == ("waiting_for_cartridge", "no_room", "WL0001A")
    # It fills while it is copied to: what was copied is no use, and goes.
    with monkeypatch.context() as patch:
        patch.setattr(restore.shutil, "copytree", _after_copying(lambda: (_ for _ in ()).throw(
            shutil.Error([("a", "b", "[Errno 28] No space left on device: 'b'")]))))
        assert do().failed == [f"archive {_owner(one)}: the NAS could not take it: {os.strerror(errno.ENOSPC)}"]
    assert [p.name for p in one["store"].parent.iterdir() if "restoring" in p.name] == []
    assert _state(prefix, first).code == "nas_failed" and len(tape.TapeCheck & "good = 0") == 0
    assert _state(prefix, second).state == "restored"
    assert do().failed == [] and _state(prefix, first).state == "restored"


def test_a_share_that_is_not_mounted_gets_nothing(on_tape, ask, do, nas, prefix):
    from wl_xsavefile.archive.stage import SHARE_MARKER

    (one,) = on_tape("tprs8")
    shutil.rmtree(one["store"]), (nas.root / SHARE_MARKER).unlink()
    ask(one)
    assert "not reachable" in do().failed[0] and not one["store"].exists()


def test_a_bad_copy_sends_to_the_other_and_two_bad_ones_are_said(on_tape, ask, do, shelf, swap, prefix):
    (one,) = on_tape("tprs9")
    shutil.rmtree(one["store"])
    request_id = ask(one)

    def spoil(label):
        for path in (shelf._shelf / label / "sets").glob("*/a.bin"):
            path.write_bytes(b"dbta")

    spoil("WL0001A")
    result = do()
    assert "otherwise" in result.failed[0] and "load WL0001B" in result.wants
    assert _state(prefix, request_id).label == "WL0001B"
    spoil("WL0001B"), swap("WL0001B")
    assert any("no good copy is left" in line for line in do().failed)
    assert _state(prefix, request_id).code == "no_copy" and not one["store"].exists()


def test_a_cartridge_that_was_away_is_read_before_it_serves(on_tape, ask, do, shelf, prefix):
    (one,) = on_tape("tprsA")
    shutil.rmtree(one["store"])
    for label in ("WL0001A", "WL0001B"):
        run.mark(label, "lost", "missing", prefix=prefix)
    run.mark("WL0001A", "full", "found", prefix=prefix)
    request_id = ask(one)
    assert _state(prefix, request_id).label == "WL0001A"
    result = do()
    assert len(result.checked) == 1 and _state(prefix, request_id).state == "restored"


def test_an_archive_made_again_while_the_tape_is_read_stays(on_tape, ask, do, nas, prefix, monkeypatch):
    (one,) = on_tape("tprsB")
    shutil.rmtree(one["store"])
    request_id, made = ask(one), []
    with monkeypatch.context() as patch:
        patch.setattr(restore.shutil, "copytree", _after_copying(lambda: made.append(nas.archive("tprsB", content=b"new"))))
        assert "changed while the tape was read" in do().failed[0]
    assert (one["store"] / "a.bin").read_bytes() == b"new" and _proven(nas, made[0], prefix)
    assert [p.name for p in one["store"].parent.iterdir()] == ["1.zarr"]
    assert _state(prefix, request_id).code == "changed"
    assert "newer version" in do().failed[0] and _state(prefix, request_id).code == "overtaken"


def test_an_archive_being_made_again_is_not_mixed_with_the_old_one(on_tape, ask, do, nas, prefix, monkeypatch):
    """`archive_session` takes its row away before it writes to the NAS."""
    (one,) = on_tape("tprsC")
    shutil.rmtree(one["store"])
    request_id = ask(one)

    def begins():
        nas.forget({name: one[name] for name in ("subject", "session_datetime")})
        one["store"].mkdir()
        (one["store"] / "a.bin").write_bytes(b"half")

    with monkeypatch.context() as patch:
        patch.setattr(restore.shutil, "copytree", _after_copying(begins))
        assert "changed while the tape was read" in do().failed[0]
    assert _tree(one["store"]) == {"a.bin": b"half"}
    assert "being archived again" in do().failed[0] and _tree(one["store"]) == {"a.bin": b"half"}
    assert _state(prefix, request_id).code == "no_place"


@pytest.mark.parametrize("how", [OSError(errno.EACCES, "Permission denied"), KeyboardInterrupt()])
def test_what_was_moved_aside_is_named_also_after_a_cut(on_tape, ask, do, nas, prefix, monkeypatch, how):
    (one,) = on_tape("tprsD")
    (one["store"] / "a.bin").write_bytes(b"dbta")
    ask(one)
    real = Path.rename

    def rename(self, target):
        if self.name.startswith(".wlxsf-restoring"):
            raise how
        return real(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", rename)
        if isinstance(how, OSError):
            result = do()
            assert "Permission denied" in result.failed[0] and any("1.zarr.aside-" in line for line in result.written)
        else:
            with pytest.raises(KeyboardInterrupt):
                do()
    result = do()
    assert result.failed == [] and _proven(nas, one, prefix)
    assert any("1.zarr.aside-" in line for line in result.written)


def test_a_second_damaged_copy_does_not_take_the_place_of_the_first(on_tape, ask, do):
    (one,) = on_tape("tprsE")
    for content in (b"dbta", b"atad"):
        (one["store"] / "a.bin").write_bytes(content)
        ask(one)
        assert do().failed == []
    kept = sorted(one["store"].parent.glob("*.aside-*"))
    assert [(path / "a.bin").read_bytes() for path in kept] == [b"dbta", b"atad"]


def test_an_answered_request_stays_answered_when_its_cartridges_are_gone(on_tape, ask, do, prefix):
    one, two = on_tape("tprsF", days=(1, 2))
    ask(one, request_id="w-9"), do()
    for label in ("WL0001A", "WL0001B"):
        run.mark(label, "lost", "missing", prefix=prefix)
    assert ask(one, request_id="w-9") == "w-9" and _state(prefix, "w-9").state == "restored"
    with pytest.raises(ValueError, match="something else"):
        ask(two, request_id="w-9")


def test_a_request_that_waits_does_not_hide_the_writing(on_tape, ask, do, nas, shelf, prefix, monkeypatch):
    (one,) = on_tape("tprsG")
    shutil.rmtree(one["store"])
    request_id = ask(one)
    nas.archive("tprsG", day=3)
    with monkeypatch.context() as patch:
        patch.setattr(restore.shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(9, 9, 0))
        assert "when the NAS has room" in do().wants
    wanted = run.write_loaded(shelf, nas.root, {}, prefix=prefix).wants
    assert "when the NAS has room" in wanted and wanted.endswith("For writing: load WL0001B")
    restore.withdraw(request_id, prefix=prefix)
    assert _state(prefix, request_id).state == "withdrawn" and do().written == []
    with pytest.raises(ValueError, match="no request"):
        restore.withdraw(request_id, prefix=prefix)


def test_a_good_restore_writes_nothing_on_the_cartridge(on_tape, ask, do, shelf):
    (one,) = on_tape("tprsH")
    shutil.rmtree(one["store"])
    before = sorted((shelf._shelf / "WL0001A").rglob("*"))
    ask(one)
    assert do().failed == [] and sorted((shelf._shelf / "WL0001A").rglob("*")) == before


def test_a_kiosk_sessions_leftovers_come_back(nas, tape, pair, shelf, swap, do, prefix):
    import datetime

    from wl_xsavefile.archive.stage import SENTINEL_NAME
    from wl_xsavefile.archive.store import manifest_digest
    from wl_xsavefile.schema import archive

    moment, labels = datetime.datetime(2027, 6, 1), pair()
    store = nas.root / "_kiosk" / "tprsk.zarr"
    store.mkdir(parents=True)
    (store / "doses").write_bytes(b"dose")
    key = {"kiosk_dir": "/landing/_kiosk/tprsk"}
    archive.KioskLeftoverArtifact.insert1({
        **key, "kiosk_session": "tprsk", "archive_host": "vault", "archive_share": "cold",
        "archive_path": "_kiosk/tprsk.zarr", "codec": "zstd", "clevel": 5, "compressed_bytes": 4,
        "manifest_digest": manifest_digest(store), "compressed_at": moment})
    archive.KioskLeftoverVerification.insert1({
        **key, "relative_path": "doses", "expected_blake3": "x", "actual_blake3": "x", "matched": 1,
        "verified_at": moment})
    (store / SENTINEL_NAME).write_text("")
    try:
        for label in labels:
            swap(label)
            assert run.write_loaded(shelf, nas.root, {}, prefix=prefix).failed == []
        shutil.rmtree(nas.root / "_kiosk")
        restore.ask(restore.version_on_tape("kiosk_leftovers", "tprsk", prefix=prefix), prefix=prefix)
        assert do().failed == [] and (store / "doses").read_bytes() == b"dose" and (store / SENTINEL_NAME).exists()
    finally:
        (archive.KioskLeftoverVerification & key).delete_quick()
        (archive.KioskLeftoverArtifact & key).delete_quick()


class TestNwb:
    @pytest.fixture
    def shelf(self, tmp_path):
        from wl_xsavefile.tape.drive import FolderDrive

        return FolderDrive(tmp_path / "shelf", capacity_bytes=10_000_000)

    @pytest.fixture
    def one(self, published, nas, pair, shelf, swap, tmp_path, prefix):  # noqa: F811
        labels, made = pair(), published("tprsN")
        made["shares"] = {"hdd": tmp_path / "hdd"}
        for label in labels:
            swap(label)
            assert run.write_loaded(shelf, nas.root, made["shares"], prefix=prefix).failed == []
        made["labels"] = labels
        made["name"] = "tprsN/2027-05-01T09:00:00/0/0"
        return made

    def _ask(self, one, prefix):
        return restore.ask(restore.version_on_tape("nwb", one["name"], prefix=prefix), prefix=prefix)

    @pytest.mark.parametrize("damage", ["gone", "spoilt"])
    def test_a_file_comes_back_with_its_description(self, one, do, prefix, damage):
        path, described = one["path"], one["path"].with_suffix(".json")
        before = path.read_bytes(), described.read_bytes()
        if damage == "gone":
            path.unlink(), described.unlink()
        else:
            path.write_bytes(b"no hdf5 any more")
        request_id = self._ask(one, prefix)
        assert do(one["shares"]).failed == []
        assert (path.read_bytes(), described.read_bytes()) == before
        assert _state(prefix, request_id).state == "restored"
        # Only what was damaged is moved aside, and no folder of ours is left.
        aside = [p.name for p in path.parent.iterdir() if p not in (path, described)]
        assert len(aside) == (damage == "spoilt") and all(name.startswith("f.nwb.aside") for name in aside)

    def test_an_annotated_file_is_newer_and_a_share_not_named_waits(self, one, do, prefix):
        import h5py

        request_id = self._ask(one, prefix)
        assert "--nwb-share" in do().failed[0] and _state(prefix, request_id).state == "waiting_for_cartridge"
        with h5py.File(one["path"], "a") as handle:
            handle.create_dataset("scratch/note", data=[1.0])
        before = one["path"].read_bytes()
        assert "newer version" in do(one["shares"]).failed[0]
        assert one["path"].read_bytes() == before

    def test_a_file_being_corrected_is_left_alone(self, one, do, prefix):
        from wl_xsavefile.schema import nwb

        self._ask(one, prefix)
        one["path"].write_bytes(b"half")
        nwb.NwbCorrecting.insert1({**one["key"], "started_at": run.now_utc()})
        assert "being corrected" in do(one["shares"]).failed[0] and one["path"].read_bytes() == b"half"
        (nwb.NwbCorrecting & one["key"]).delete_quick()

    def _annotate(self, one):
        import h5py

        with h5py.File(one["path"], "a") as handle:
            handle.create_dataset("scratch/note", data=[1.0])
        return one["path"].read_bytes()

    def _write_both(self, one, nas, shelf, swap, prefix):
        for label in reversed(one["labels"]):  # A stays loaded
            swap(label)
            assert run.write_loaded(shelf, nas.root, one["shares"], prefix=prefix).failed == []

    def test_an_annotation_made_while_the_tape_is_read_stays(self, one, do, prefix, monkeypatch):
        one["path"].unlink()
        whole = one["path"].with_suffix(".json").read_bytes()
        self._ask(one, prefix)
        assert do(one["shares"]).failed == []
        one["path"].write_bytes(b"damaged")
        request_id, made = self._ask(one, prefix), []

        def somebody_writes():
            one["path"].write_bytes(b"other data")
            made.append(True)

        with monkeypatch.context() as patch:
            patch.setattr(restore.shutil, "copytree", _after_copying(somebody_writes))
            assert "changed while the tape was read" in do(one["shares"]).failed[0]
        assert made and one["path"].read_bytes() == b"other data"
        assert one["path"].with_suffix(".json").read_bytes() == whole
        assert _state(prefix, request_id).code == "changed"

    @pytest.mark.parametrize("what", ["a correction began", "it moved to another share"])
    def test_what_the_database_says_of_the_place_counts_at_the_end_too(self, one, do, prefix, monkeypatch, what):
        from wl_xsavefile.nwb.publish import record_change
        from wl_xsavefile.schema import nwb

        one["path"].unlink()
        self._ask(one, prefix)

        def happens():
            if what == "a correction began":
                nwb.NwbCorrecting.insert1({**one["key"], "started_at": run.now_utc()})
            else:
                record_change(one["key"], "moved", {**one["place"], "tier": "fast", "share": "ssd"})

        with monkeypatch.context() as patch:
            patch.setattr(restore.shutil, "copytree", _after_copying(happens))
            assert "changed while the tape was read" in do(one["shares"]).failed[0]
        assert not one["path"].exists()
        (nwb.NwbCorrecting & one["key"]).delete_quick()

    def test_the_newest_of_two_versions_is_the_one_put_back(self, one, do, nas, shelf, swap, prefix):
        old = self._ask(one, prefix)
        first = one["path"].read_bytes()
        newest = self._annotate(one)
        self._write_both(one, nas, shelf, swap, prefix)
        one["path"].write_bytes(first)  # an old copy, put there by hand
        new = self._ask(one, prefix)
        result = do(one["shares"])
        assert [line for line in result.failed if "newer version" in line] == result.failed and len(result.failed) == 1
        assert one["path"].read_bytes() == newest
        assert (_state(prefix, old).code, _state(prefix, new).state) == ("overtaken", "restored")

    def test_a_copy_from_before_a_correction_is_not_put_back(self, one, do, prefix):
        import h5py

        from wl_xsavefile.nwb.checksums import dataset_checksums
        from wl_xsavefile.schema import nwb

        with h5py.File(one["path"], "r+") as handle:
            handle["session_description"][()] = "corrected"
        (nwb.NwbFile.Dataset & one["key"]).delete_quick()
        nwb.NwbFile.Dataset.insert({**one["key"], **row} for row in dataset_checksums(one["path"]))
        one["path"].unlink()
        request_id = self._ask(one, prefix)
        assert "corrected after it went on tape" in do(one["shares"]).failed[0] and not one["path"].exists()
        assert _state(prefix, request_id).code == "overtaken"
        assert [p.name for p in one["path"].parent.iterdir()] == ["f.json"]

    @pytest.mark.parametrize("damage", ["gone", "spoilt"])
    def test_a_description_alone_comes_back(self, one, do, prefix, damage):
        described = one["path"].with_suffix(".json")
        before, stamp = described.read_bytes(), one["path"].stat().st_mtime_ns
        described.unlink() if damage == "gone" else described.write_bytes(b"{")
        request_id = self._ask(one, prefix)
        assert do(one["shares"]).failed == [] and described.read_bytes() == before
        assert one["path"].stat().st_mtime_ns == stamp and _state(prefix, request_id).state == "restored"

    def test_a_description_written_anew_is_newer(self, one, do, prefix):
        from wl_xsavefile.nwb.publish import write_description
        from wl_xsavefile.schema import nwb

        request_id = self._ask(one, prefix)
        nwb.NwbFile.update1({**one["key"], "description": {"schema_version": 1, "corrected": True}})
        write_description(one["path"], {"schema_version": 1, "corrected": True})
        before = one["path"].with_suffix(".json").read_bytes()
        assert "newer version" in do(one["shares"]).failed[0]
        assert one["path"].with_suffix(".json").read_bytes() == before
        assert _state(prefix, request_id).code == "overtaken"

    def test_damage_that_hdf5_chokes_on_is_replaced(self, one, do, prefix, monkeypatch):
        from wl_xsavefile.nwb.checksums import NotReadable, checksums_of_a_doubtful_file, dataset_checksums

        whole = one["path"].read_bytes()
        for at in range(0, len(whole) - 512, 512):  # find such a place: most damage is no OSError
            one["path"].write_bytes(whole[:at] + bytes(512) + whole[at + 512:])
            try:
                dataset_checksums(one["path"])
            except OSError:
                continue
            except Exception:
                break
        else:
            pytest.fail("no damage of that kind was found")
        with pytest.raises(NotReadable):
            checksums_of_a_doubtful_file(one["path"])
        self._ask(one, prefix)
        assert do(one["shares"]).failed == [] and one["path"].read_bytes() == whole

    def test_a_file_that_cannot_be_judged_in_time_is_left_to_a_person(self, one, do, prefix, monkeypatch):
        from wl_xsavefile.nwb import checksums

        before = self._annotate(one)
        request_id = self._ask(one, prefix)
        with monkeypatch.context() as patch:
            patch.setattr(checksums, "READ_SECONDS", 0.0)
            assert "cannot be judged" in do(one["shares"]).failed[0]
        assert one["path"].read_bytes() == before and _state(prefix, request_id).code == "nas_failed"
        assert "newer version" in do(one["shares"]).failed[0]
