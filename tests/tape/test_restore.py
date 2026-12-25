"""What is on tape comes back to its place on the NAS."""

from __future__ import annotations

import errno
import shutil

import pytest

from tests.tape.test_sources import published  # noqa: F401
from wl_xsavefile.tape import restore, run
from wl_xsavefile.tape.record import Record
from wl_xsavefile.tape.sources import sources


def _tree(root):
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*")
            if path.is_file() and not path.name.startswith(".wlxsf")}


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
    (kept,) = bad["store"].parent.glob("*.damaged-*")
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
    assert list(one["store"].parent.glob("*.damaged-*")) == []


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
    with monkeypatch.context() as patch:
        patch.setattr(restore.shutil, "copytree",
                      lambda *a: (_ for _ in ()).throw(OSError(errno.EIO, "Input/output error")))
        assert "WL0001A is good" in do().failed[0]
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
        assert len(aside) == (damage == "spoilt") and all(name.startswith("f.nwb.damaged") for name in aside)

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
