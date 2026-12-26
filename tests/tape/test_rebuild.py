"""A lost record read back from cartridges, and a lost cartridge replaced."""

from __future__ import annotations

import pytest

from wl_xsavefile.tape import cartridge, run
from wl_xsavefile.tape.rebuild import Disagrees, rebuild
from wl_xsavefile.tape.record import Record


def _tables(tape):
    return (tape.Cartridge, tape.CartridgeChange, tape.TapeSet, tape.TapeSet.File, tape.TapeCopy, tape.TapeCheck)


def _all(tape):
    return {table.__name__: sorted(map(repr, table.to_dicts())) for table in _tables(tape)}


def _forget(tape):
    for table in reversed(_tables(tape)):
        table().delete_quick()


@pytest.fixture
def two_pairs(pair, nas, shelf, swap, prefix):
    """Two sessions, each filling a pair; the last run on each cartridge is
    made again at the end, so that its index knows all."""
    made = [nas.archive("tprb1", day=day, n_bytes=60_000) for day in (1, 2)]
    labels = []
    for _ in range(2):
        for label in pair():
            swap(label)
            run.write_loaded(shelf, nas.root, {}, prefix=prefix)
            labels.append(label)
    for label in labels:
        swap(label)
        run.write_loaded(shelf, nas.root, {}, prefix=prefix)
    return made, labels


def _safe(one, prefix):
    owner = f"{one['subject']} @ {one['session_datetime']:%Y-%m-%d %H:%M:%S}"
    return Record.read(prefix).on_tape("archive", owner, one["digest"])


def test_the_record_comes_back_row_for_row(two_pairs, tape, shelf, swap, prefix):
    made, labels = two_pairs
    before, first = _all(tape), min(tape.TapeSet.to_arrays("set_id"))
    assert all(_safe(one, prefix) for one in made)
    _forget(tape)
    swap("WL0002B")
    found = rebuild(shelf, prefix=prefix)
    # One cartridge knows every copy; the files of the other pair are on it.
    assert all(_safe(one, prefix) for one in made)
    assert found.without_files == [first] and found.load_for_files == ["WL0001A", "WL0001B"]
    swap("WL0001A")
    assert rebuild(shelf, prefix=prefix).without_files == []
    assert _all(tape) == before
    assert rebuild(shelf, prefix=prefix).added == 0


def test_a_cartridge_that_disagrees_changes_nothing(two_pairs, tape, shelf, swap, prefix):
    _forget(tape)
    swap("WL0001A")
    rebuild(shelf, prefix=prefix)
    first, second = (int(n) for n in sorted(tape.TapeSet.to_arrays("set_id")))
    tape.TapeSet.update1({"set_id": first, "digest": "f" * 64})
    # What the cartridge would add, were it not refused.
    (tape.TapeCheck & {"set_id": second}).delete_quick()
    before = _all(tape)
    with pytest.raises(Disagrees, match=f"TapeSet {first}"):
        rebuild(shelf, prefix=prefix)
    assert _all(tape) == before


def test_what_was_written_before_the_record_was_read_back_is_refused(two_pairs, tape, shelf, swap, prefix):
    _forget(tape)
    swap("WL0001A")
    rebuild(shelf, prefix=prefix)
    row = tape.TapeSet.to_dicts(order_by="set_id")[0]
    _forget(tape)
    tape.TapeSet.insert1({**row, "set_id": row["set_id"] + 50})
    before = _all(tape)
    with pytest.raises(Disagrees, match="after the record was lost"):
        rebuild(shelf, prefix=prefix)
    assert _all(tape) == before


def test_an_index_this_software_does_not_know_is_refused(pair, shelf, prefix, monkeypatch):
    pair()
    with pytest.raises(Disagrees, match="no whole index"):
        rebuild(shelf, prefix=prefix)
    monkeypatch.setattr(cartridge, "INDEX_SCHEMA", "wlxsf-tape-index/99")
    cartridge.write_index(shelf.mount(), {"label": "WL0001A"})
    with pytest.raises(Disagrees, match="index/99"):
        rebuild(shelf, prefix=prefix)


def _replace(shelf, label, staging, prefix):
    return run.replace_partner(shelf, label, staging, "folder", prefix=prefix)


def test_a_lost_cartridge_is_replaced_from_its_partner_alone(pair, nas, shelf, swap, tmp_path, prefix):
    label_a, label_b = pair()
    made = [nas.archive("tprb2", day=day) for day in (1, 2)]
    for label in (label_a, label_b):
        swap(label)
        run.write_loaded(shelf, nas.root, {}, prefix=prefix)
    staging = tmp_path / "staging"
    swap("blank")
    with pytest.raises(run.WrongCartridge, match="has a partner, WL0001A"):
        _replace(shelf, label_b, staging, prefix)
    run.mark(label_a, "lost", "missing", prefix=prefix)
    assert not any(_safe(one, prefix) for one in made)

    swap(label_b)
    assert "blank" in _replace(shelf, label_b, staging, prefix).wants
    swap("blank")
    result = _replace(shelf, label_b, staging, prefix)
    assert result.failed == [] and len(result.written) == 2 and result.wants is None
    assert all(_safe(one, prefix) for one in made)
    assert cartridge.read_label(shelf.mount()).label == "WL0001C" and list(staging.iterdir()) == []
    # The pair goes on being filled.
    assert Record.read(prefix).open_pair() == 1
    # The lost one, found again, is not the pair's any more by itself.
    swap(label_a)
    with pytest.raises(run.WrongCartridge, match="marked lost"):
        run.write_loaded(shelf, nas.root, {}, prefix=prefix)


def test_a_replacement_labelled_before_the_run_was_cut_short_is_used(pair, nas, shelf, swap, tmp_path, prefix,
                                                                     monkeypatch):
    label_a, label_b = pair()
    nas.archive("tprb4")
    for label in (label_a, label_b):
        swap(label)
        run.write_loaded(shelf, nas.root, {}, prefix=prefix)
    run.mark(label_a, "lost", "missing", prefix=prefix)
    _replace(shelf, label_b, tmp_path / "staging", prefix)
    swap("blank")
    with monkeypatch.context() as patch:
        patch.setattr(run, "record_cartridge", lambda *a: (_ for _ in ()).throw(RuntimeError("power")))
        with pytest.raises(RuntimeError):
            _replace(shelf, label_b, tmp_path / "staging", prefix)
    assert _replace(shelf, label_b, tmp_path / "staging", prefix).wants is None


def test_a_disk_too_small_or_failing_is_not_the_cartridges_fault(pair, nas, shelf, swap, tmp_path, prefix,
                                                                 monkeypatch, tape):
    import shutil

    label_a, label_b = pair()
    nas.archive("tprb5")
    for label in (label_a, label_b):
        swap(label)
        run.write_loaded(shelf, nas.root, {}, prefix=prefix)
    run.mark(label_a, "lost", "missing", prefix=prefix)
    with monkeypatch.context() as patch:
        patch.setattr(run.shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(10, 10, 0))
        assert "no room" in _replace(shelf, label_b, tmp_path / "staging", prefix).failed[0]
    with monkeypatch.context() as patch:
        patch.setattr(run.shutil, "copytree", lambda *a: (_ for _ in ()).throw(shutil.Error([("/somebody", "x", "y")])))
        assert "cartridge is good" in _replace(shelf, label_b, tmp_path / "staging", prefix).failed[0]
    assert len(tape.TapeCheck & "good = 0") == 0


def test_a_bad_file_on_the_partner_is_named_and_no_longer_a_copy(pair, nas, shelf, swap, tmp_path, prefix):
    label_a, label_b = pair()
    good, bad = nas.archive("tprb3", day=1), nas.archive("tprb3", day=2, content=b"spoilt")
    for label in (label_a, label_b):
        swap(label)
        run.write_loaded(shelf, nas.root, {}, prefix=prefix)
    run.mark(label_a, "damaged", "unreadable", prefix=prefix)
    for path in (shelf._shelf / label_b / "sets").glob("*/a.bin"):
        if path.read_bytes() == b"spoilt":
            path.write_bytes(b"sp0ilt")
    swap(label_b)
    first = _replace(shelf, label_b, tmp_path / "staging", prefix)
    assert len(first.failed) == 1 and "reads back otherwise" in first.failed[0]
    swap("blank")
    assert len(_replace(shelf, label_b, tmp_path / "staging", prefix).written) == 1
    assert _safe(good, prefix) and not _safe(bad, prefix)
    # It is still on the NAS, so the ordinary run makes its copies again.
    for label in (label_b, "blank"):
        swap(label)
        run.write_loaded(shelf, nas.root, {}, prefix=prefix)
    assert _safe(bad, prefix)


def test_a_rebuild_has_removals_and_releases_and_switches_leaving_off(two_pairs, tape, shelf, swap, prefix):
    from wl_xsavefile.tape import leaving

    made, _ = two_pairs
    owner = f"{made[0]['subject']} @ {made[0]['session_datetime']:%Y-%m-%d %H:%M:%S}"
    of = {"kind": "archive", "owner": owner, "version": made[0]["digest"]}
    leaving.release(owner, made[0]["digest"], "age", request_id="r-1", prefix=prefix)
    tape.NasRemoval.insert1({**of, "happened_at": run.now_utc(), "n_bytes": 5, "released": "age"})
    before = [table.to_dicts() for table in (tape.NasRelease, tape.NasRemoval)]
    swap("WL0002B")
    assert run.write_index(shelf, "WL0002B", prefix) is None
    leaving.switch("archive", True, prefix=prefix)
    _forget(tape)
    for table in (tape.NasRelease, tape.NasRemoval):
        table().delete_quick()
    assert rebuild(shelf, prefix=prefix).releases == [f"`age` of {owner}"]
    assert [table.to_dicts() for table in (tape.NasRelease, tape.NasRemoval)] == before
    assert leaving.on_since("archive", prefix=prefix) is None
