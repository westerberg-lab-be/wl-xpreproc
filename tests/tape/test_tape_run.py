"""What `wlxsf tape` does with a NAS and a drive, against the database."""

from __future__ import annotations

import pytest

from wl_xsavefile.tape import cartridge, run
from wl_xsavefile.tape.cartridge import ForeignCartridge
from wl_xsavefile.tape.record import MAX_ATTEMPTS, Record


@pytest.fixture
def write(shelf, nas, prefix):
    return lambda drive=shelf: run.write_loaded(drive, nas.root, {}, prefix=prefix)


def _on_tape(one, prefix) -> bool:
    owner = f"{one['subject']} @ {one['session_datetime']:%Y-%m-%d %H:%M:%S}"
    return Record.read(prefix).on_tape("archive", owner, one["digest"])


def _sets(shelf, label):
    return sorted(path.name for path in (shelf._shelf / label / "sets").glob("*"))


def test_a_pair_is_labelled_one_side_after_the_other(pair, tape, prefix):
    assert pair() == ("WL0001A", "WL0001B")
    record = Record.read(prefix)
    assert record.open_pair() == 1 and {c.place for c in record.cartridges.values()} == {"lab"}
    with pytest.raises(run.WrongCartridge, match="pair 1 is open"):
        pair()


def test_a_label_written_before_the_run_was_cut_short_is_recorded(tape, shelf, monkeypatch, prefix):
    shelf.load("one")
    with monkeypatch.context() as patch:
        patch.setattr(run, "record_cartridge", lambda *a: (_ for _ in ()).throw(RuntimeError("power")))
        with pytest.raises(RuntimeError):
            run.new_pair(shelf, "folder", prefix=prefix)
    assert run.new_pair(shelf, "folder", prefix=prefix)[0] == "WL0001A"


def test_a_session_is_on_tape_only_after_both_sides(pair, nas, write, swap, prefix):
    label_a, label_b = pair()
    one = nas.archive("tprun1")
    first = write()
    assert first.failed == [] and len(first.written) == 1 and first.wants == f"load {label_b}"
    assert not _on_tape(one, prefix)
    swap(label_b)
    second = write()
    assert second.failed == [] and second.wants is None
    assert _on_tape(one, prefix)


def test_nothing_waiting_leaves_the_cartridge_untouched(pair, nas, write, shelf, swap):
    label_a, label_b = pair()
    nas.archive("tprun2")
    write(), swap(label_b), write()
    def seen():
        return sorted((str(p.relative_to(shelf._shelf)), p.stat().st_mtime_ns)
                      for p in (shelf._shelf / label_b).rglob("*"))
    before = seen()
    again = write()
    assert (again.written, again.failed, again.wants) == ([], [], None) and seen() == before


def test_no_nas_root_is_not_checked(pair, shelf, prefix):
    pair()
    assert run.write_loaded(shelf, None, {}, prefix=prefix) is None


def test_the_oldest_recording_goes_first(pair, nas, write):
    pair()
    nas.archive("tprun3", day=9), nas.archive("tprun3", day=2)
    assert ["-02 " in line for line in write().written] == [True, False]


def test_an_archive_made_again_between_the_sides_is_another_set(pair, nas, write, swap, shelf, prefix):
    label_a, label_b = pair()
    old = nas.archive("tprun4", content=b"first")
    write()
    new = nas.archive("tprun4", content=b"second")
    swap(label_b)
    assert len(write().written) == 1
    assert not _on_tape(old, prefix) and not _on_tape(new, prefix)
    assert [p.read_bytes() for p in (shelf._shelf / label_b / "sets").glob("*/a.bin")] == [b"second"]
    swap(label_a)
    assert write().wants is None
    assert _on_tape(new, prefix) and not _on_tape(old, prefix)


def test_a_damaged_archive_is_refused_and_the_others_go_on(pair, nas, write, shelf, swap):
    label_a, label_b = pair()
    bad, good = nas.archive("tprun5", day=1), nas.archive("tprun5", day=2)
    (bad["store"] / "a.bin").write_bytes(b"dbta")
    result = write()
    assert len(result.written) == 1 and len(result.failed) == 1 and "digest" in result.failed[0]
    assert len(_sets(shelf, label_a)) == 1
    # Damaged after its first copy: B takes nothing of it, however often.
    (good["store"] / "a.bin").write_bytes(b"dbta")
    swap(label_b)
    for _ in range(2):
        assert any("not what the first tape copy" in line for line in write().failed)
    assert _sets(shelf, label_b) == []


@pytest.mark.parametrize("cut_at", ["check_set", "write_set"])
def test_a_run_cut_short_is_no_copy_and_the_next_makes_one(pair, nas, write, swap, shelf, monkeypatch, prefix, cut_at):
    label_a, label_b = pair()
    one = nas.archive("tprun6")
    real = getattr(run, cut_at)

    def cut(*args):
        if cut_at == "write_set":
            real(*args)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(run, cut_at, cut)
        with pytest.raises(KeyboardInterrupt):
            write()
    assert not any(Record.read(prefix).copied_to(n) for n in Record.read(prefix).sets)
    assert len(write().written) == 1
    assert len(_sets(shelf, label_a)) == 2
    swap(label_b)
    write()
    assert _on_tape(one, prefix)


def test_a_failed_check_is_recorded_and_tried_again_and_then_given_up(pair, nas, write, monkeypatch, tape):
    pair()
    nas.archive("tprun7")
    with monkeypatch.context() as patch:
        patch.setattr(run, "check_set", lambda *a: "a.bin reads back otherwise")
        for _ in range(MAX_ATTEMPTS):
            assert "reads back otherwise" in write().failed[0]
        result = write()
        assert "Mark it damaged" in result.failed[0] and len(tape.TapeCheck & "good = 0") == MAX_ATTEMPTS
    assert write().written == []


def test_a_lost_cartridge_takes_its_sessions_off_the_safe_list(pair, nas, write, swap, prefix):
    label_a, label_b = pair()
    one = nas.archive("tprun8")
    write(), swap(label_b), write()
    assert _on_tape(one, prefix)
    run.mark(label_a, "lost", "missing", prefix=prefix)
    assert not _on_tape(one, prefix)
    swap(label_a)
    with pytest.raises(run.WrongCartridge, match="marked lost"):
        write()
    # Found again it counts for nothing until it has been read.
    run.mark(label_a, "open", "found", prefix=prefix)
    assert not _on_tape(one, prefix)
    swap(label_b)
    assert write().wants.startswith(f"load {label_a}")
    swap(label_a)
    result = write()
    assert len(result.checked) == 1 and result.written == [] and result.wants is None
    assert _on_tape(one, prefix)


def test_a_cartridge_found_again_without_its_sessions_gets_them_anew(pair, nas, write, swap, shelf, prefix):
    label_a, label_b = pair()
    one = nas.archive("tprunG")
    write(), swap(label_b), write()
    run.mark(label_a, "damaged", "unreadable", prefix=prefix)
    for path in (shelf._shelf / label_a / "sets").glob("*/a.bin"):
        path.write_bytes(b"dbta")
    run.mark(label_a, "open", "found", prefix=prefix)
    swap(label_a)
    result = write()
    assert "reads back otherwise" in result.failed[0] and len(result.written) == 1 and _on_tape(one, prefix)


def test_a_move_changes_no_state_and_needs_no_reading(pair, nas, write, swap, prefix):
    label_a, label_b = pair()
    one = nas.archive("tprunH")
    write(), swap(label_b), write()
    assert run.mark(label_b, None, "moved", place="offsite", prefix=prefix) == "open"
    assert _on_tape(one, prefix) and Record.read(prefix).cartridges[label_b].place == "offsite"
    run.mark(label_a, "damaged", "unreadable", prefix=prefix)
    assert run.mark(label_a, None, "moved", place="offsite", prefix=prefix) == "damaged"
    assert not _on_tape(one, prefix)


def test_a_cartridge_is_read_again_and_a_clock_set_back_hides_nothing(pair, nas, write, swap, shelf, prefix,
                                                                      monkeypatch):
    import datetime

    label_a, label_b = pair()
    one = nas.archive("tprunI")
    write(), swap(label_b), write()
    assert len(run.check_loaded(shelf, prefix=prefix).checked) == 1 and _on_tape(one, prefix)
    for path in (shelf._shelf / label_b / "sets").glob("*/a.bin"):
        path.write_bytes(b"dbta")
    earlier = run.now_utc() - datetime.timedelta(hours=1)
    monkeypatch.setattr(run, "now_utc", lambda: earlier)
    assert "reads back otherwise" in run.check_loaded(shelf, prefix=prefix).failed[0]
    assert not _on_tape(one, prefix)


def test_when_both_sides_are_lost_the_session_goes_to_a_new_pair(pair, nas, write, swap, prefix):
    label_a, label_b = pair()
    one = nas.archive("tprunJ")
    write(), swap(label_b), write()
    for label in (label_a, label_b):
        run.mark(label, "lost", "missing", prefix=prefix)
    label_c, label_d = pair()
    assert len(write().written) == 1
    swap(label_d)
    assert write().wants is None and _on_tape(one, prefix)


def test_one_copy_left_asks_for_another(pair, nas, write, swap, prefix):
    label_a, label_b = pair()
    nas.archive("tprunK")
    write(), swap(label_b), write()
    run.mark(label_a, "lost", "missing", prefix=prefix)
    assert f"wlxsf tape copy {label_b}" in write().wants


def test_after_a_lost_record_an_old_cartridge_is_no_new_one(pair, nas, write, swap, shelf, tape, prefix):
    label_a, label_b = pair()
    nas.archive("tprunL")
    write()
    for table in (tape.TapeCheck, tape.TapeCopy, tape.TapeSet.File, tape.TapeSet, tape.CartridgeChange, tape.Cartridge):
        table().delete_quick()
    before = sorted((shelf._shelf / label_a).rglob("*"))
    with pytest.raises(ForeignCartridge, match="rebuild"):
        run.new_pair(shelf, "folder", prefix=prefix)
    # Two others are labelled first: the old one is still not taken for one.
    for blank in ("x", "y"):
        swap(blank)
        run.new_pair(shelf, "folder", prefix=prefix)
    swap(label_a)
    with pytest.raises(ForeignCartridge, match="not in the record as its label says"):
        write()
    assert sorted((shelf._shelf / label_a).rglob("*")) == before


def test_two_cartridges_of_one_name_made_in_one_second_are_told_apart(pair, swap, shelf, tape, prefix, monkeypatch):
    import datetime
    import itertools

    ticks = itertools.count()
    start = datetime.datetime(2027, 1, 1)
    monkeypatch.setattr(run, "now_utc", lambda: start + datetime.timedelta(milliseconds=next(ticks)))
    label_a, _ = pair()
    for table in (tape.CartridgeChange, tape.Cartridge):
        table().delete_quick()
    for blank in ("x", "y"):
        swap(blank)
        run.new_pair(shelf, "folder", prefix=prefix)
    run._loaded(shelf, Record.read(prefix))
    swap(label_a)
    with pytest.raises(ForeignCartridge, match="not in the record as its label says"):
        run._loaded(shelf, Record.read(prefix))


def test_a_medium_error_is_counted_and_the_cartridge_is_given_up(pair, nas, write, monkeypatch, tape, prefix):
    import errno

    label_a, _ = pair()
    nas.archive("tprunM", day=1), nas.archive("tprunM", day=2)

    def broken(drive, source, entries, begin):
        begin()
        raise OSError(errno.EIO, "Input/output error", "/somebody/secret")

    with monkeypatch.context() as patch:
        patch.setattr(run, "write_set", broken)
        for _ in range(MAX_ATTEMPTS + 3):
            result = write()
    assert len(tape.TapeCopy()) == MAX_ATTEMPTS  # one set a run, and then none
    assert "Mark it damaged" in result.failed[-1]
    assert not any("secret" in row["reason"] for row in tape.TapeCheck.to_dicts())
    assert write().written == []


def test_a_cartridge_that_is_full_without_saying_so_takes_one_try(pair, nas, write, swap, shelf, tape, prefix,
                                                                  monkeypatch):
    label_a, label_b = pair()
    nas.archive("tprunN", n_bytes=50_000)
    write(), swap(label_b), shelf.mount(), shelf.charge(60_000)
    monkeypatch.setattr(type(shelf), "free_bytes", lambda self: 100_000)
    assert "is full" in write().failed[0]
    assert "new-pair" in write().wants and len(tape.TapeCopy & {"label": label_b}) == 1


def test_names_that_differ_in_case_only_are_two_files(pair, nas, write, tape):
    from wl_xsavefile.tape.write import FileEntry

    pair()
    entries = (FileEntry("Notes.txt", 1, "a" * 64), FileEntry("notes.txt", 1, "b" * 64))
    source = run.Source(kind="archive", owner="tprunO", version="v", root=nas.root)
    set_id, _ = run._begin(tape, source, entries, None, 1, "WL0001A")
    assert len(tape.TapeSet.File & {"set_id": set_id}) == 2


def test_a_full_pair_is_closed_and_its_second_side_still_catches_up(pair, nas, write, swap, prefix):
    label_a, label_b = pair()
    first, second = nas.archive("tprun9", day=1, n_bytes=60_000), nas.archive("tprun9", day=2, n_bytes=60_000)
    result = write()
    assert len(result.written) == 1 and result.wants == f"load {label_b}"
    record = Record.read(prefix)
    assert {c.state for c in record.cartridges.values()} == {"full"} and record.open_pair() is None
    swap(label_b)
    assert "new-pair" in write().wants
    assert _on_tape(first, prefix)
    label_c, label_d = pair()
    assert label_c == "WL0002A"
    write(), swap(label_d), write()
    assert _on_tape(second, prefix)


def test_a_smaller_set_still_goes_on_while_one_does_not_fit(pair, nas, write, prefix):
    pair()
    for day, size in ((1, 60_000), (2, 60_000), (3, 20_000)):
        nas.archive("tprunA", day=day, n_bytes=size)
    assert len(write().written) == 2


def test_a_set_larger_than_a_cartridge_is_named_and_the_others_go_on(pair, nas, write, prefix):
    pair()
    nas.archive("tprunB", day=1, n_bytes=99_000), nas.archive("tprunB", day=2)
    result = write()
    assert len(result.written) == 1 and "more than an empty cartridge" in result.failed[0]
    assert Record.read(prefix).open_pair() == 1


def test_a_cartridge_that_fills_early_strands_nothing(pair, nas, write, swap, shelf, prefix):
    """Less room than its maker says: the set goes whole to the next pair."""
    label_a, label_b = pair()
    one = nas.archive("tprunC", n_bytes=50_000)
    write()
    swap(label_b)
    shelf.mount()
    shelf.charge(60_000)
    result = write()
    assert result.failed == [] and "new-pair" in result.wants
    assert not _on_tape(one, prefix)
    # Also for the record alone, which `status` reads.
    assert Record.read(prefix).room(label_b) < 50_000
    label_c, label_d = pair()
    write()
    assert _on_tape(one, prefix)


@pytest.mark.parametrize("prepare", ["blank", "foreign", "unknown"])
def test_a_cartridge_that_is_not_ours_to_write_is_left_alone(pair, nas, write, swap, shelf, prepare):
    pair()
    nas.archive("tprunD")
    swap("other")
    folder = shelf._shelf / "other"
    if prepare == "foreign":
        (folder / "holiday.mov").write_bytes(b"x")
    elif prepare == "unknown":
        cartridge.write_label(folder, cartridge.label_for(7, "A", made_at="2027-01-01T00:00:00"))
    before = sorted(folder.rglob("*"))
    with pytest.raises((run.WrongCartridge, ForeignCartridge)):
        write()
    assert sorted(folder.rglob("*")) == before


def test_the_index_tells_all_and_names_nobody(pair, nas, write, shelf, prefix, tape):
    from wl_xsavefile.schema import archive

    label_a, _ = pair()
    one = nas.archive("tprunE")
    archive.ReclamationHold.insert1({"subject": one["subject"], "session_datetime": one["session_datetime"],
                                     "held_at": one["session_datetime"], "actor": "somebody", "verdict": "hold",
                                     "reason": "a sentence"})
    write()
    index = cartridge.latest_index(shelf.mount())
    assert [entry["owner"] for entry in index["sets"]] == ["tprunE @ 2027-05-01 09:00:00"]
    assert sorted(f[0] for f in index["sets"][0]["files"]) == ["a.bin", "inner/b.bin"]
    assert index["sets"][0]["copies"][0]["checks"][0]["good"] is True
    assert {c["label"] for c in index["cartridges"]} == {"WL0001A", "WL0001B"}
    # Other test files leave holds of their own in the shared database.
    assert [hold for hold in index["holds"] if hold[0] == "tprunE"] == [["tprunE", "2027-05-01T09:00:00", "2027-05-01T09:00:00", "hold"]]
    assert "somebody" not in str(index) and "a sentence" not in str(index)


def test_an_index_that_does_not_read_back_is_a_failure(pair, nas, write, monkeypatch):
    pair()
    nas.archive("tprunF")
    monkeypatch.setattr(run.cartridges, "latest_index", lambda root: None)
    assert "index" in write().failed[-1]
