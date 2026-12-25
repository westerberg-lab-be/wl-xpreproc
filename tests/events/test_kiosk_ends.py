"""A kiosk's run and block ends, each given to the animal wl-xcon's session log
names (design spec `2026-12-13-kiosk-intake-design.md` sections 5.5, 5.6 and
6.5; plan `2026-12-13-kiosk-intake.md`, Task 7).

`BLOCK_END` and `RUN_END` carry no number, and on a kiosk every lane's ends
interleave on the one card. wl-xcon's `kiosk/session.jsonl` writes an `ended`
row for each, naming its animal and the word's place in `kiosk/words.jsonl`
(`process`, `n`); the stream is joined to that file word for word, and an end
is kept for the animal its row names, when the run or block it ends was kept
in that day's stream. A block a restart killed is owned by the `numbered` row
the restart writes for it. Anything else is dropped and counted, never given
to an animal by guessing."""

from __future__ import annotations

import dataclasses
import datetime
import json

import pytest

from tests.events.test_kiosk_cut import _kept_numbers, _Stream
from wl_xsavefile.contracts.events import Escape, Marker, PayloadEvent, SimpleEvent
from wl_xsavefile.events.assemble import assemble
from wl_xsavefile.events.kiosk import cut_for_day, end_words
from wl_xsavefile.ingest.kiosk import build_day_copy, check_animal
from wl_xsavefile.schema import events as schema_events
from wl_xsavefile.synth.kiosk import ALLOCATION_RUN_END, KIOSK_SPEC, TASKD, write_kiosk_session
from wl_xsavefile.timebase.clock import Clock

DAY1, DAY2 = datetime.date(2027, 3, 14), datetime.date(2027, 3, 15)
ENDS = (Marker.BLOCK_END, Marker.RUN_END)

#: monkB's lane opens its first block with trial 2, and the process is killed
#: inside that trial: after its line is written, before its `numbered` rows and
#: its words since the last boundary are (wl-xcon's `_restore`, the kiosk wire
#: answers' Q3).
KILLED_SPEC = dataclasses.replace(
    KIOSK_SPEC,
    trials=(("monkA", 1, "2027-03-14", "correct"), ("monkB", 2, "2027-03-14", "correct"),
            ("monkA", 3, "2027-03-14", "correct"), ("monkB", 4, "2027-03-14", "correct")),
    restart_after_trial=2, kill_in_trial=True, staff_stop=None)


def _copy(tmp_path, animal: str, day: datetime.date, spec=KIOSK_SPEC, out: str = "out"):
    """`animal`'s copy of lab day `day`, and its session key."""
    kiosk = tmp_path / "in" / spec.session_id
    if not kiosk.exists():
        kiosk = write_kiosk_session(tmp_path / "in", spec)
    state, manifest = check_animal(kiosk, kiosk / animal, verify=True)
    assert state == "ready", state
    copy = build_day_copy(kiosk, kiosk / animal, manifest, day, tmp_path / out)
    return {"subject": manifest.subject, "session_datetime": datetime.datetime(2027, 4, 1, 9, 0)}, copy


def _cut(key, copy, source: str = "syncbox"):
    return schema_events._cut_to_kiosk_day(key, copy, Clock(source, copy))


def _ends(kept) -> list:
    return [event for event in kept if isinstance(event, SimpleEvent) and event.code in ENDS]


def _rewrite(path, keep=lambda row: True, change=lambda row: row) -> None:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    path.write_text("".join(json.dumps(change(row), sort_keys=True) + "\n" for row in rows if keep(row)),
                    encoding="utf-8")


def _places(s: _Stream) -> list[tuple[int, int]]:
    """A hand-built stream's places: process 0, one word an event."""
    return [(0, index) for index in range(len(s.events))]


def test_the_synthetic_kiosk_writes_wl_xcons_ended_rows(tmp_path):
    """Each end word sent has its `ended` row, in wl-xcon's committed shape,
    at the place in `kiosk/words.jsonl` that holds that word."""
    kiosk = write_kiosk_session(tmp_path, KIOSK_SPEC)
    log = [json.loads(line) for line in (kiosk / "kiosk" / "session.jsonl").read_text().splitlines()]
    words = {(row["process"], row["n"]): row["word"]
             for row in map(json.loads, (kiosk / "kiosk" / "words.jsonl").read_text().splitlines())}
    ended = [row for row in log if row["kind"] == "ended"]

    assert {tuple(sorted(row)) for row in ended} == {tuple(sorted(
        ("kind", "at", "at_local", "animal", "level", "own", "wire", "word", "process", "n")))}
    # monkB's staff stop, then monkA's lane at the End; the restart's kill sent none.
    assert [(row["animal"], row["level"], row["own"], row["wire"], row["word"]) for row in ended] == [
        ("monkB", "block", 2, 5, 3), ("monkB", "run", 2, 5, 4),
        ("monkA", "block", 2, 4, 3), ("monkA", "run", 2, 4, 4)]
    assert all(words[(row["process"], row["n"])] == row["word"] for row in ended)
    assert end_words(kiosk, "monkB") == {(row["process"], row["n"]) for row in ended[:2]}
    assert end_words(kiosk, "MONKA") == {(row["process"], row["n"]) for row in ended[2:]}


def test_a_staff_stop_ends_only_its_animals_run_and_block(tmp_path):
    """monkB's lane is stopped by staff after trial 7, between monkA's trials
    of one run; monkA's lane is ended by the session's End after trial 9. Each
    day 2 keeps its own two ends and closes its own run and block; neither
    holds the other's, and day 1, whose runs a kill left open, holds none."""
    b_key, b_copy = _copy(tmp_path, "monkB", DAY2)
    a_key, a_copy = _copy(tmp_path, "monkA", DAY2)

    b_kept, b_row = _cut(b_key, b_copy)
    a_kept, a_row = _cut(a_key, a_copy)

    for kept in (a_kept, b_kept):
        last = max(e.time_s for e in kept if isinstance(e, PayloadEvent) and e.escape is Escape.TRIAL_NUMBER)
        assert [e.code for e in _ends(kept)] == [Marker.BLOCK_END, Marker.RUN_END]
        assert all(e.time_s > last for e in _ends(kept)), "each animal's own ends, after its last trial"
    assert not set(_ends(a_kept)) & set(_ends(b_kept))
    assert a_row["other_trials"] == 6 and b_row["other_trials"] == 7
    for kept in (a_kept, b_kept):
        assembly = assemble(kept)
        assert [run.end_s is not None for run in assembly.runs] == [True]
        assert [block.end_s is not None for block in assembly.blocks] == [True]
        # The allocation's 4136 after each stop has no row: no one's.
        assert not [e for e in kept if isinstance(e, SimpleEvent) and e.code == ALLOCATION_RUN_END]
    for animal in ("monkA", "monkB"):
        key, copy = _copy(tmp_path, animal, DAY1, out=f"out-{animal}")
        kept, _ = _cut(key, copy)
        assert _ends(kept) == []
        assert [run.end_s for run in assemble(kept).runs] == [None]


def test_the_ends_are_given_the_same_way_under_lab_time(tmp_path):
    """A kiosk with no sync box is timed by its own word log (design 6.8): the
    stream is that file, and the ends join it the same way."""
    key, copy = _copy(tmp_path, "monkB", DAY2)

    kept, _ = _cut(key, copy, source="lab")

    assert [e.code for e in _ends(kept)] == [Marker.BLOCK_END, Marker.RUN_END]
    assert _kept_numbers(kept) == [6, 7]


def test_an_end_at_the_next_turn_after_another_animals_trial():
    """A run's own end goes out at its lane's next turn (wl-xcon's kiosk wire
    answers, Q1), after another animal's trial: its row gives it to its own
    animal, never to the animal whose trial it follows."""
    s = _Stream()
    a_run, a_block = s.run(1), s.block(1)
    a_one = s.trial(1)
    s.run(2), s.block(2)
    s.trial(2)  # monkB's
    a_ends = [s.code(Marker.BLOCK_END), s.code(Marker.RUN_END)]  # monkA's, at its next turn
    s.code(ALLOCATION_RUN_END)
    a_new = s.run(3)
    a_three = s.trial(3)
    places = _places(s)
    a_places = frozenset(places[s.events.index(end)] for end in a_ends)

    a_kept, a_counts = cut_for_day(s.events, frozenset({1, 3}), frozenset({1, 3}), frozenset({1}),
                                   ends=a_places, places=places)
    b_kept, b_counts = cut_for_day(s.events, frozenset({2}), frozenset({2}), frozenset({2}),
                                   ends=frozenset(), places=places)

    assert a_kept == [a_run, a_block, *a_one, *a_ends, a_new, *a_three]
    assert [run.end_s is not None for run in assemble(a_kept).runs] == [True, False]
    assert _ends(b_kept) == []
    # monkB's run and block stay open; its count holds monkA's two ends and the 4136.
    assert [run.end_s for run in assemble(b_kept).runs] == [None]
    assert b_counts.unattributed == 2 + 1 + 3  # the ends, the 4136, monkA's three starts
    assert a_counts.unattributed == 2 + 1  # monkB's two starts, the 4136


def test_an_end_of_a_run_going_on_into_the_next_day_is_that_days():
    """A run that goes on into the next lab day is assembled unclosed on its
    first day, as on a rig: its end follows a trial of the animal's on
    another day, so it is the later day's."""
    s = _Stream()
    run, block = s.run(1), s.block(1)
    one = s.trial(1)  # monkA's, day 1
    s.trial(2)  # monkB's, day 1
    three = s.trial(3)  # monkA's, day 2, in the same run
    ends = [s.code(Marker.BLOCK_END), s.code(Marker.RUN_END)]
    places = _places(s)
    mine = frozenset(places[s.events.index(end)] for end in ends)
    every = frozenset({1, 3})

    first, first_counts = cut_for_day(s.events, frozenset({1}), frozenset({1}), frozenset({1}), ends=mine,
                                      places=places, animal_trials=every)
    second, _ = cut_for_day(s.events, frozenset({3}), frozenset({1}), frozenset({1}), ends=mine, places=places,
                            animal_trials=every)

    assert first == [run, block, *one]
    assert [r.end_s for r in assemble(first).runs] == [None]
    assert first_counts.unattributed == 2
    assert second == [run, block, *three, *ends]
    assert [r.end_s is not None for r in assemble(second).runs] == [True]


def test_an_end_with_no_row_is_dropped_and_counted(tmp_path):
    """An end word no `ended` row names is no one's: dropped and counted,
    never given to the animal whose run is open."""
    key, copy = _copy(tmp_path, "monkB", DAY2)
    whole, whole_row = _cut(key, copy)
    _rewrite(copy / "kiosk" / "session.jsonl",
             keep=lambda row: not (row["kind"] == "ended" and row["animal"] == "monkB" and row["level"] == "run"))

    kept, row = _cut(key, copy)

    assert [e.code for e in _ends(whole)] == [Marker.BLOCK_END, Marker.RUN_END]
    assert [e.code for e in _ends(kept)] == [Marker.BLOCK_END]
    assert row["unattributed"] == whole_row["unattributed"] + 1
    assert row["kept"] == whole_row["kept"] - 1
    assert [r.end_s for r in assemble(kept).runs] == [None]


def test_a_lost_trial_end_never_takes_another_animals_end_or_start():
    """A kept trial whose `TRIAL_END` was lost stays open in the stream until
    the next `TRIAL_START`. It must not take another animal's end, a start
    numbered to another animal, or anything after them (the Task 6 review):
    every end and start is out of a trial on wl-xcon's wire, so each closes
    it."""
    s = _Stream()
    run, block = s.run(1), s.block(1)
    a_one = s.trial(1, end=False)  # monkA's, its TRIAL_END lost
    b_ends = [s.code(Marker.BLOCK_END), s.code(Marker.RUN_END)]  # monkB's, by its rows
    s.code(ALLOCATION_RUN_END)
    s.run(2)  # monkB's next run
    s.code(4137)
    a_three = s.trial(3)
    places = _places(s)
    b_places = frozenset(places[s.events.index(end)] for end in b_ends)

    kept, counts = cut_for_day(s.events, frozenset({1, 3}), frozenset({1}), frozenset({1}), ends=frozenset(),
                               places=places)
    b_kept, _ = cut_for_day(s.events, frozenset(), frozenset({2}), frozenset({2}), ends=b_places, places=places)

    assert kept == [run, block, *a_one, *a_three]
    assert counts.unattributed == 2 + 1 + 1 + 1  # monkB's ends, the 4136, its start, the 4137
    assert not set(b_ends) & set(kept)
    assert _ends(b_kept) == [], "monkB's run is open at none of its day's trials here"

    # Another animal's start straight after the lost TRIAL_END closes it too.
    s = _Stream()
    run, block = s.run(1), s.block(1)
    a_one = s.trial(1, end=False)
    s.run(2)  # monkB's
    s.code(4137)
    a_three = s.trial(3)

    kept, counts = cut_for_day(s.events, frozenset({1, 3}), frozenset({1}), frozenset({1}), ends=frozenset(),
                               places=_places(s))

    assert kept == [run, block, *a_one, *a_three]
    assert counts.unattributed == 2


def test_an_interrupt_inside_a_lanes_own_trial_leaves_its_run_open():
    """wl-xcon's XC-743: a Ctrl-C inside a lane's own trial sends no ends for
    that lane, only for the others. Its run is assembled unclosed, as a rig's
    run stopped with its process."""
    s = _Stream()
    s.run(1), s.block(1)
    s.trial(1)
    b_run, b_block = s.run(2), s.block(2)
    b_two = s.trial(2)  # monkB's, the Ctrl-C inside it: monkB sends no ends
    a_ends = [s.code(Marker.BLOCK_END), s.code(Marker.RUN_END)]
    s.code(ALLOCATION_RUN_END)
    places = _places(s)
    a_places = frozenset(places[s.events.index(end)] for end in a_ends)

    b_kept, _ = cut_for_day(s.events, frozenset({2}), frozenset({2}), frozenset({2}), ends=frozenset(),
                            places=places)
    a_kept, _ = cut_for_day(s.events, frozenset({1}), frozenset({1}), frozenset({1}), ends=a_places,
                            places=places)

    assert b_kept == [b_run, b_block, *b_two]
    assert [(r.run_number, r.end_s) for r in assemble(b_kept).runs] == [(2, None)]
    assert [r.end_s is not None for r in assemble(a_kept).runs] == [True]


def test_a_killed_block_is_its_animals_by_its_numbered_row(tmp_path):
    """A process killed inside the trial that opened a block leaves that
    block's `BLOCK_START` on the wire with no `numbered` row; the restart
    writes it, by `taskd`, with the trial it framed. The block is then its
    animal's, kept with that trial; without the row it is no one's. The words
    the killed process never wrote to its log are on the sync box all the
    same, and the join passes over them."""
    kiosk = write_kiosk_session(tmp_path / "in", KILLED_SPEC)
    log = [json.loads(line) for line in (kiosk / "kiosk" / "session.jsonl").read_text().splitlines()]
    killed = [row for row in log if row["kind"] == "numbered" and "by" in row]
    restarted = next(index for index, row in enumerate(log) if row["kind"] == "restarted")
    assert [{k: v for k, v in row.items() if k not in ("at", "at_local")} for row in killed] == [
        {"kind": "numbered", "by": TASKD, "animal": "monkB", "level": "block", "own": 1, "wire": 2, "trial": 2}]
    assert log[restarted - 1] == killed[0]
    assert log[restarted]["skipped"] == {"run": 3, "block": 2}

    key, copy = _copy(tmp_path, "monkB", DAY1, KILLED_SPEC)
    kept, _ = _cut(key, copy)
    blocks = [e.words[0] for e in kept if isinstance(e, PayloadEvent) and e.escape is Escape.BLOCK_START]
    assert _kept_numbers(kept) == [2, 4]
    assert blocks == [2, 4]
    assert [b.block_id for b in assemble(kept).blocks] == [2, 4]

    _rewrite(copy / "kiosk" / "session.jsonl", keep=lambda row: not (row["kind"] == "numbered" and "by" in row))
    without, row = _cut(key, copy)
    assert [e.words[0] for e in without if isinstance(e, PayloadEvent) and e.escape is Escape.BLOCK_START] == [4]
    assert _kept_numbers(without) == [2, 4]


def test_words_and_stream_disagreeing_refuse_the_day(tmp_path):
    """The join is checked word for word: one word of `kiosk/words.jsonl`
    that is not the stream's refuses the day, naming the first disagreement,
    rather than give an end by a misplaced row."""
    key, copy = _copy(tmp_path, "monkA", DAY1)
    _rewrite(copy / "kiosk" / "words.jsonl",
             change=lambda row: {**row, "word": 9999} if row.get("process") == 0 and row.get("n") == 3 else row)

    with pytest.raises(ValueError, match=r"kiosk day: .*process 0, n 3.*9999"):
        schema_events.session_stream(key, copy, Clock("syncbox", copy))


def _move_row(copy, place) -> None:
    """monkB's `RUN_END` row moved to `place(row)`."""
    _rewrite(copy / "kiosk" / "session.jsonl",
             change=lambda row: {**row, **place(row)} if row["kind"] == "ended" and row["level"] == "run"
             and row["animal"] == "monkB" else row)


def test_an_ended_row_naming_another_word_refuses_the_day(tmp_path):
    """An `ended` row whose `word` is not the word at its place is the session
    log disagreeing with the word log: the day is refused."""
    key, copy = _copy(tmp_path, "monkB", DAY2)
    _move_row(copy, lambda row: {"n": row["n"] - 1})  # monkB's BLOCK_END, a 3

    with pytest.raises(ValueError, match=r"kiosk day: kiosk/session.jsonl's ended row for monkB names word 4 at "
                                         r"process 1, n \d+, where kiosk/words.jsonl holds word 3"):
        schema_events.session_stream(key, copy, Clock("syncbox", copy))


def test_an_ended_row_inside_another_event_refuses_the_day(tmp_path):
    """A row whose place holds its word, but as a payload word of another
    event, not as an end marker, refuses the day too."""
    key, copy = _copy(tmp_path, "monkB", DAY2)
    words = [json.loads(line) for line in (copy / "kiosk" / "words.jsonl").read_text().splitlines()]
    # Trial 4's TRIAL_NUMBER: its escape, then 0 and 4, the 4 a payload word.
    four = next(words[i + 2] for i in range(len(words) - 2) if words[i]["word"] == Escape.TRIAL_NUMBER
                and words[i + 1]["word"] == 0 and words[i + 2]["word"] == 4)
    _move_row(copy, lambda row: {"process": four["process"], "n": four["n"]})

    with pytest.raises(ValueError, match=r"kiosk day: .*ended row for monkB .*inside another event"):
        schema_events.session_stream(key, copy, Clock("syncbox", copy))


def test_an_ended_row_at_a_word_never_logged_gives_no_end(tmp_path):
    """A row whose word never reached the word log (its process killed between
    the session log's write and the word log's) joins nothing: its end is no
    one's, and the day is built."""
    key, copy = _copy(tmp_path, "monkB", DAY2)
    _move_row(copy, lambda row: {"n": 10 ** 6})

    kept, _ = _cut(key, copy)

    assert [e.code for e in _ends(kept)] == [Marker.BLOCK_END]


def test_an_end_two_animals_rows_name_refuses_the_day(tmp_path):
    """Two `ended` rows giving one word to two animals: the record contradicts
    itself, and neither animal's day takes the end by choosing."""
    key, copy = _copy(tmp_path, "monkB", DAY2)
    rows = [json.loads(line) for line in (copy / "kiosk" / "session.jsonl").read_text().splitlines()]
    b_run = next(row for row in rows if row["kind"] == "ended" and row["animal"] == "monkB" and row["level"] == "run")
    _rewrite(copy / "kiosk" / "session.jsonl",
             change=lambda row: {**row, "process": b_run["process"], "n": b_run["n"]}
             if row["kind"] == "ended" and row["animal"] == "monkA" and row["level"] == "run" else row)

    with pytest.raises(ValueError, match=r"kiosk day: .*give the word at process 1, n \d+ to both monkB and monkA"):
        schema_events.session_stream(key, copy, Clock("syncbox", copy))


def _words(*values: int) -> list[tuple[float, int]]:
    """A stream's words, one a millisecond."""
    return [(round(0.001 * index, 3), value) for index, value in enumerate(values)]


def test_a_resync_matching_twice_refuses_the_day():
    """The review's probe (Task 7 review, M1): a killed process's unlogged
    tail holding a copy of the next process's whole logged stretch would let
    the join take the first copy, and give the killed process's own words
    the next one's places. The log taking up again at two places refuses the
    day, naming both."""
    from wl_xsavefile.contracts.events import decode_stream
    from wl_xsavefile.events.kiosk import join_places

    codes = _words(300, 301, 4, 302, 303, 4, 302, 303)
    log = [(0, 0, 300), (0, 1, 301), (1, 0, 4), (1, 1, 302), (1, 2, 303)]

    with pytest.raises(ValueError, match=r"kiosk day: process 1's logged words .* stream words 3 and 6"):
        join_places(decode_stream(codes), codes, log, card=True, closed=frozenset())

    # Unique, it joins: the killed tail is unplaced.
    codes = _words(300, 301, 4, 9, 9, 4, 302, 303)
    joined = join_places(decode_stream(codes), codes, log, card=True, closed=frozenset())
    assert joined.events == [(0, 0), (0, 1), None, None, None, (1, 0), (1, 1), (1, 2)]


def test_an_overflow_is_that_many_unlogged_words_of_the_stream():
    """A gap in a process's `n` is words wl-xcon sent and its log lost
    (`codelog.py`: an overflowed word is still strobed): exactly that many
    stream words go unplaced there, inside a process and at a process's
    start, and the words after them are still checked one for one."""
    from wl_xsavefile.contracts.events import decode_stream
    from wl_xsavefile.events.kiosk import join_places

    codes = _words(300, 301, 302, 303, 304, 400, 401, 402)
    log = [(0, 0, 300), (0, 1, 301), (0, 4, 304), (1, 2, 402)]

    joined = join_places(decode_stream(codes), codes, log, card=True, closed=frozenset({0, 1}))

    assert joined.events == [(0, 0), (0, 1), None, None, (0, 4), None, None, (1, 2)]

    with pytest.raises(ValueError, match=r"kiosk day: .*process 0, n 4 \(305\)"):
        join_places(decode_stream(codes), codes, [*log[:2], (0, 4, 305), log[3]], card=True,
                    closed=frozenset({0, 1}))


# --- words the sync box never recorded: its edges and its recorded downtimes ---
#
# The user's decision on the final review's I2, "Allow edge gaps": log words
# before the box's first decoded word, after its last, or inside a downtime
# the bridged session records are given no place, and counted; their ends
# are no one's. Any other disagreement still refuses the kiosk session.

ANIMAL_DAYS = [(animal, day) for animal in ("monkA", "monkB") for day in (DAY1, DAY2)]


def _every_day(tmp_path, spec) -> dict:
    """Each animal-day of `spec`, copied and cut: `{(animal, day): (kept,
    KioskCut row)}`."""
    out = {}
    for animal, day in ANIMAL_DAYS:
        key, copy = _copy(tmp_path, animal, day, spec)
        out[(animal, day)] = _cut(key, copy)
    return out


def _sent(tmp_path) -> list[dict]:
    """The synthetic kiosk's words in the order it sent them: its word log's
    rows, which it writes in that order."""
    kiosk = write_kiosk_session(tmp_path / "probe", KIOSK_SPEC)
    return [json.loads(line) for line in (kiosk / "kiosk" / "words.jsonl").read_text().splitlines()]


def _trial_span(sent: list[dict], number: int) -> tuple[int, int]:
    """`(start, stop)`, the slice of `sent` holding trial `number` from its
    `TRIAL_START` to its `TRIAL_END`."""
    at = next(i for i in range(len(sent) - 2) if sent[i]["word"] == Escape.TRIAL_NUMBER
              and sent[i + 1]["word"] == number >> 16 and sent[i + 2]["word"] == number & 0xFFFF)
    end = next(i for i in range(at, len(sent)) if sent[i]["word"] == Marker.TRIAL_END)
    return at - 1, end + 1


def test_a_late_start_of_the_sync_box_builds_every_animal_day(tmp_path):
    whole = _every_day(tmp_path / "whole", KIOSK_SPEC)

    late = _every_day(tmp_path / "late", dataclasses.replace(KIOSK_SPEC, box_missed=((0, 3),)))

    assert set(late) == set(whole)
    assert {row["unrecorded_words"] for _kept, row in late.values()} == {3}
    assert {row["unrecorded_words"] for _kept, row in whole.values()} == {0}
    # monkB's days never needed the first three words, monkA's run start.
    for day in (DAY1, DAY2):
        assert late[("monkB", day)][0] == whole[("monkB", day)][0]


def test_an_early_end_of_the_sync_box_builds_every_animal_day(tmp_path):
    """The box stops before the End's last three words, monkA's block and
    run ends and the 4136 after them: every day builds, and monkA's second
    day keeps neither end, its ends counted as no one's."""
    whole = _every_day(tmp_path / "whole", KIOSK_SPEC)

    early = _every_day(tmp_path / "early", dataclasses.replace(KIOSK_SPEC, box_missed=((-3, None),)))

    assert {row["unrecorded_words"] for _kept, row in early.values()} == {3}
    assert [e.code for e in _ends(early[("monkA", DAY2)][0])] == []
    assert [e.code for e in _ends(whole[("monkA", DAY2)][0])] == list(ENDS)
    assert early[("monkA", DAY2)][1]["unattributed"] == whole[("monkA", DAY2)][1]["unattributed"] - 1 + 2
    for animal, day in ANIMAL_DAYS:
        if (animal, day) != ("monkA", DAY2):
            assert early[(animal, day)][0] == whole[(animal, day)][0]


def test_words_inside_a_recorded_downtime_build_every_animal_day(tmp_path, monkeypatch):
    """The box was down over monkA's trial 3, and the bridged session records
    the downtime: its words have no place, and every day builds. The record
    of the downtime is stood in for here (`_recorded_downtimes`); reading it
    from a bridged session is the clock's own (`timebase/segments.py::
    SyncBoxSession.losses`)."""
    start, stop = _trial_span(_sent(tmp_path), 3)
    spec = dataclasses.replace(KIOSK_SPEC, box_missed=((start, stop),))
    key, copy = _copy(tmp_path / "down", "monkB", DAY1, spec)
    codes = Clock("syncbox", copy).codes()
    window = (codes[start - 1][0] + 0.001, codes[start][0] - 0.001)
    monkeypatch.setattr(schema_events, "_recorded_downtimes", lambda session_dir: [window])

    down = _every_day(tmp_path / "down", spec)

    assert {row["unrecorded_words"] for _kept, row in down.values()} == {stop - start}
    assert 3 not in _kept_numbers(down[("monkA", DAY1)][0])
    assert _kept_numbers(down[("monkA", DAY1)][0]) == [1]


def test_a_word_missing_mid_stream_with_no_downtime_still_refuses(tmp_path):
    """One word of trial 3 never recorded, with no downtime recorded around
    it: the stream and the word log disagree, and the day is refused."""
    start, _stop = _trial_span(_sent(tmp_path), 3)
    spec = dataclasses.replace(KIOSK_SPEC, box_missed=((start + 2, start + 3),))
    key, copy = _copy(tmp_path / "gap", "monkB", DAY2, spec)

    with pytest.raises(ValueError, match=r"kiosk day: .*disagree"):
        schema_events.session_stream(key, copy, Clock("syncbox", copy))


def test_the_join_gives_no_place_to_log_words_at_the_edges_or_in_a_downtime():
    """`join_places` directly: log rows before the stream's first word,
    after its last and inside a recorded downtime have no place, and are
    named; elsewhere a missing word refuses."""
    from wl_xsavefile.contracts.events import decode_stream
    from wl_xsavefile.events.kiosk import join_places

    log = [(0, n, 300 + n) for n in range(12)]
    # The box recorded words 2 to 4, was down over 5 and 6, recorded 7 to 9.
    codes = [(float(n), 300 + n) for n in (2, 3, 4, 7, 8, 9)]

    with pytest.raises(ValueError, match="kiosk day: "):
        join_places(decode_stream(codes), codes, log, card=True, closed=frozenset({0}))
    joined = join_places(decode_stream(codes), codes, log, card=True, closed=frozenset({0}),
                         downtimes=[(4.5, 6.5)])

    assert joined.events == [(0, n) for n in (2, 3, 4, 7, 8, 9)]
    assert joined.unrecorded == frozenset((0, n) for n in (0, 1, 5, 6, 10, 11))


def test_the_animals_own_trial_with_a_start_and_no_line_is_counted_as_its_own():
    """A trial of the animal's own that a kill cut short has a start row and
    no trial line: it is left out, and counted as the animal's own unlined
    trial of the day, not as another animal's or day's (the final review's
    I3)."""
    s = _Stream()
    s.run(1), s.block(1)
    one = s.trial(1)
    s.trial(2)  # the animal's own: a start row, no line
    s.trial(3)  # another animal's

    kept, counts = cut_for_day(s.events, frozenset({1}), frozenset({1}), frozenset({1}),
                               animal_trials=frozenset({1, 2}), unlined=frozenset({2}))

    assert _kept_numbers(kept) == [1] and all(event in kept for event in one)
    assert (counts.own_unlined, counts.other_trials) == (1, 1)


def test_a_day_copy_counts_its_animals_unlined_trial(tmp_path):
    """Through the copy: monkA's trial 3 loses its line, keeping its start,
    and the day's cut counts it as monkA's own unlined trial."""
    key, copy = _copy(tmp_path, "monkA", DAY1)
    _, whole = _cut(key, copy)
    _rewrite(copy / "xcon" / "trials.jsonl", keep=lambda row: row.get("trial_number") != 3)

    _, row = _cut(key, copy)

    assert (row["own_unlined"], row["other_trials"]) == (1, whole["other_trials"])
    assert whole["own_unlined"] == 0
