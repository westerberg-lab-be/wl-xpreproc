"""What follows from the record: what is safe, and what goes where."""

from wl_xsavefile.tape.record import MAX_ATTEMPTS, MAX_UNFINISHED, CartridgeRow, CopyRow, Record, SetRow

CAPACITY = 1000  # 980 to use


def _record(states=("open", "open"), sets=(), copies=()) -> Record:
    record = Record()
    for number, state in enumerate(states):
        pair, side = number // 2 + 1, "AB"[number % 2]
        label = f"WL{pair:04d}{side}"
        record.cartridges[label] = CartridgeRow(label, pair, side, CAPACITY, state, "lab")
    for set_id, (owner, n_bytes, pair) in enumerate(sets, start=1):
        record.sets[set_id] = SetRow(set_id, "archive", owner, f"v-{owner}", "d", n_bytes, pair)
    record.copies = [CopyRow(set_id, label, attempt, f"{set_id}-{attempt}", good)
                     for set_id, label, attempt, good in copies]
    return record


def _on_tape(record, owner="one"):
    return record.on_tape("archive", owner, f"v-{owner}")


def test_two_good_copies_on_two_cartridges_are_on_tape():
    one = [("one", 10, 1)]
    assert not _on_tape(_record(sets=one))
    assert not _on_tape(_record(sets=one, copies=[(1, "WL0001A", 1, True)]))
    assert not _on_tape(_record(sets=one, copies=[(1, "WL0001A", 1, True), (1, "WL0001A", 2, True)]))
    assert not _on_tape(_record(sets=one, copies=[(1, "WL0001A", 1, True), (1, "WL0001B", 1, None)]))
    assert not _on_tape(_record(sets=one, copies=[(1, "WL0001A", 1, True), (1, "WL0001B", 1, False)]))
    assert _on_tape(_record(sets=one, copies=[(1, "WL0001A", 1, True), (1, "WL0001B", 1, False),
                                              (1, "WL0001B", 2, True)]))


def test_another_version_is_not_on_tape():
    record = _record(sets=[("one", 10, 1)], copies=[(1, "WL0001A", 1, True), (1, "WL0001B", 1, True)])
    assert _on_tape(record) and not record.on_tape("archive", "one", "v-newer")


def test_a_lost_cartridge_takes_all_it_held_with_it():
    copies = [(1, "WL0001A", 1, True), (1, "WL0001B", 1, True)]
    for state in ("lost", "damaged", "retired"):
        assert not _on_tape(_record((state, "open"), [("one", 10, 1)], copies))
    assert _on_tape(_record(("full", "full"), [("one", 10, 1)], copies))


def test_a_side_lacks_what_it_has_no_good_copy_of_also_when_the_pair_is_full():
    record = _record(("full", "full"), [("one", 10, 1), ("two", 10, 1)],
                     [(1, "WL0001A", 1, True), (2, "WL0001A", 1, True), (1, "WL0001B", 1, True)])
    assert [row.owner for row in record.lacks("WL0001B")] == ["two"] and record.lacks("WL0001A") == []


def test_the_newest_pair_with_both_sides_open_is_the_open_one():
    assert _record().open_pair() == 1
    assert _record(("full", "full")).open_pair() is None
    assert _record(("full", "full", "open", "open")).open_pair() == 2
    assert _record(("open", "lost")).open_pair() is None
    assert Record().open_pair() is None


def test_room_counts_every_attempt_and_what_is_promised():
    record = _record(sets=[("one", 400, 1)], copies=[(1, "WL0001A", 1, False), (1, "WL0001A", 2, True)])
    assert record.room("WL0001A") == 180 and record.room("WL0001B") == 980
    # B still owes 400, but A's 180 is what decides.
    assert record.fits_pair(1, 180) and not record.fits_pair(1, 181)
    promised = _record(sets=[("one", 400, 1)])
    assert promised.fits_pair(1, 580) and not promised.fits_pair(1, 581)


def test_a_set_that_its_pair_cannot_take_any_more_is_placed_again():
    record = _record(("full", "full", "open", "open"), [("one", 600, 1)],
                     [(1, "WL0001A", 1, True), (1, "WL0001B", 1, False)])
    key = ("archive", "one", "v-one")
    assert record.stranded(record.sets[1]) and record.unplaced([key]) == [key]
    # It keeps no room on the pair it is stranded on.
    assert record.fits_pair(1, 380)


def test_what_waits_keeps_its_order_and_what_is_placed_is_left_out():
    record = _record(sets=[("one", 10, 1)])
    keys = [("archive", name, f"v-{name}") for name in ("zebra", "one", "ant")]
    assert record.unplaced(keys) == [keys[0], keys[2]]


def test_a_set_whose_pair_is_gone_is_placed_again():
    record = _record(("lost", "damaged"), [("one", 10, 1)], [(1, "WL0001A", 1, True), (1, "WL0001B", 1, True)])
    assert record.unplaced([record.sets[1].key]) == [record.sets[1].key]


def test_a_version_that_was_overtaken_is_promised_no_room():
    record = _record(sets=[("old", 400, 1)])
    assert record.fits_pair(1, 900, waiting={("archive", "new", "v")})
    assert not record.fits_pair(1, 900, waiting={record.sets[1].key})


def test_what_has_too_few_copies_is_named_by_its_present_version():
    record = _record(sets=[("one", 1, 1), ("two", 1, 1)], copies=[(1, "WL0001A", 1, True)])
    record.sets[2] = SetRow(2, "archive", "one", "v-newer", "d", 1, 1)
    assert [row.version for row in record.short([])] == ["v-newer"]
    assert [row.version for row in record.short([("archive", "one", "v-one")])] == ["v-one"]


def test_attempts_cut_short_give_up_later_than_failed_ones():
    cut = [(1, "WL0001A", n + 1, None) for n in range(MAX_UNFINISHED)]
    assert not _record(sets=[("one", 1, 1)], copies=cut[1:]).is_bad("WL0001A")
    bad = _record(sets=[("one", 1, 1)], copies=cut)
    assert bad.is_bad("WL0001A") and bad.open_pair() is None


def test_a_cartridge_that_keeps_failing_a_set_is_given_up():
    failed = [(1, "WL0001A", n + 1, False) for n in range(MAX_ATTEMPTS)]
    assert _record(sets=[("one", 1, 1)], copies=failed).given_up(1, "WL0001A")
    assert not _record(sets=[("one", 1, 1)], copies=failed[1:]).given_up(1, "WL0001A")
