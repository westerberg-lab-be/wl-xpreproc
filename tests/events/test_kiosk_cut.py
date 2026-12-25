"""The shared sync-box stream cut down to one kiosk animal's lab day, before
assembly (design spec `2026-12-13-kiosk-intake-design.md` section 6.5): a
trial's codes are kept when its `TRIAL_NUMBER` is the day's, a run or block
start when it is the animal's and open at one of those trials, and a
`DecodeError` inside one of those trials; the rest is dropped and counted, never given to an animal by
guessing. Ends are the next task's (plan `2026-12-13-kiosk-intake.md`,
Task 7): here they are dropped and counted."""

from __future__ import annotations

import datetime

from wl_xsavefile.contracts.events import DecodeError, Escape, Marker, PayloadEvent, SimpleEvent, decode_stream
from wl_xsavefile.events.kiosk import CutCounts, cut_for_day, day_trial_numbers, read_numbered
from wl_xsavefile.ingest.kiosk import build_day_copy, check_animal
from wl_xsavefile.synth.kiosk import KIOSK_SPEC, write_kiosk_session
from wl_xsavefile.timebase.clock import syncbox_codes

DAY1, DAY2 = datetime.date(2027, 3, 14), datetime.date(2027, 3, 15)


class _Stream:
    """A hand-built decoded stream, one event a millisecond."""

    def __init__(self):
        self.events: list = []

    def _at(self) -> float:
        return round(0.001 * len(self.events), 3)

    def run(self, number: int) -> PayloadEvent:
        event = PayloadEvent(self._at(), Escape.RUN_START, (number, 0))
        self.events.append(event)
        return event

    def block(self, number: int) -> PayloadEvent:
        event = PayloadEvent(self._at(), Escape.BLOCK_START, (number, 0))
        self.events.append(event)
        return event

    def code(self, code: int):
        event = SimpleEvent(self._at(), code)
        self.events.append(event)
        return event

    def number(self, number: int) -> PayloadEvent:
        event = PayloadEvent(self._at(), Escape.TRIAL_NUMBER, (number >> 16, number & 0xFFFF))
        self.events.append(event)
        return event

    def error(self) -> DecodeError:
        event = DecodeError(self._at(), "checksum mismatch")
        self.events.append(event)
        return event

    def trial(self, number: int, *, task_code: int | None = None, start=True, end=True) -> list:
        before = len(self.events)
        if start:
            self.code(Marker.TRIAL_START)
        self.number(number)
        if task_code is not None:
            self.code(task_code)
        self.code(Marker.TRIAL_CORRECT)
        if end:
            self.code(Marker.TRIAL_END)
        return self.events[before:]


def _kept_numbers(kept) -> list[int]:
    return [(event.words[0] << 16) | event.words[1] for event in kept
            if isinstance(event, PayloadEvent) and event.escape is Escape.TRIAL_NUMBER]


def test_back_to_back_trials_of_two_animals_split_exactly():
    """Two animals' trials back to back, with no gap between them: A's kept
    words are exactly A's words in the stream, in their order, and B's are
    each counted with their trial."""
    s = _Stream()
    a_run, a_block = s.run(1), s.block(1)
    a_one = s.trial(1)
    b_run, b_block = s.run(2), s.block(2)
    s.trial(2)
    a_three = s.trial(3, task_code=256)
    s.trial(4)

    kept, counts = cut_for_day(s.events, frozenset({1, 3}), frozenset({1}), frozenset({1}))

    assert kept == [a_run, a_block, *a_one, *a_three]
    # B's two trials, and B's run and block starts, which are no trial's.
    assert counts == CutCounts(kept=len(kept), other_trials=2, unattributed=2)
    assert b_run not in kept and b_block not in kept


def test_only_the_run_and_block_open_at_a_kept_trial_are_kept():
    """Controller ruling P2: an animal's start is kept only when it is the run
    or block open as one of the day's trials begins, once, in its own place.
    Day 2 holds none of day 1's blocks, though every one is the animal's."""
    s = _Stream()
    s.run(1), s.block(1)
    s.trial(1)  # the animal's, on day 1
    other = s.run(2), s.block(2)  # another animal's
    s.trial(2)
    s.code(4137)
    day_two_run, day_two_block = s.run(4), s.block(4)
    five = s.trial(5)
    s.trial(6)  # the other animal's, between two of this one's in one block
    eight = s.trial(8)
    s.code(Marker.BLOCK_END), s.code(Marker.RUN_END)
    s.run(7)  # the animal's, opened after its last trial of the day: no trial of it kept

    kept, counts = cut_for_day(s.events, frozenset({5, 8}), frozenset({1, 4, 7}), frozenset({1, 4}))

    assert kept == [day_two_run, day_two_block, *five, *eight]
    assert not set(other) & set(kept)
    # Trials 1, 2 and 6; then run 1, block 1, run 2, block 2, the 4137, the two
    # ends (Task 7's) and run 7.
    assert counts == CutCounts(kept=len(kept), other_trials=3, unattributed=8)


def test_a_new_run_closes_the_animals_block():
    """A block lies inside its run: a trial in the animal's new run, before
    that run's first block start, is in no block, so the old run's block is
    not kept with it."""
    s = _Stream()
    s.run(1), s.block(1)
    s.trial(1)  # the animal's, another day
    new_run = s.run(4)
    five = s.trial(5)

    kept, counts = cut_for_day(s.events, frozenset({5}), frozenset({1, 4}), frozenset({1}))

    assert kept == [new_run, *five]
    assert counts == CutCounts(kept=len(kept), other_trials=1, unattributed=2)


def test_other_animals_codes_never_survive(tmp_path):
    """On every day copy of the synthetic kiosk -- two animals interleaved
    over two lab days, a restart between them, a staff stop -- the kept
    trial numbers are exactly the day's, every run and block start kept is the
    animal's, and nothing else of the stream survives."""
    kiosk = write_kiosk_session(tmp_path / "in", KIOSK_SPEC)
    for animal, day in (("monkA", DAY1), ("monkA", DAY2), ("monkB", DAY1), ("monkB", DAY2)):
        _, manifest = check_animal(kiosk, kiosk / animal, verify=True)
        copy = build_day_copy(kiosk, kiosk / animal, manifest, day, tmp_path / "out")
        trials = day_trial_numbers(copy, manifest.subject)
        numbered = read_numbered(copy, animal)
        runs = frozenset(wire for (level, _), wire in numbered.items() if level == "run")
        blocks = frozenset(wire for (level, _), wire in numbered.items() if level == "block")
        decoded = decode_stream(syncbox_codes(copy))

        kept, counts = cut_for_day(decoded, trials, runs, blocks)

        assert sorted(_kept_numbers(kept)) == sorted(trials), (animal, day)
        for event in kept:
            if isinstance(event, PayloadEvent) and event.escape is Escape.RUN_START:
                assert event.words[0] in runs, (animal, day, event)
            if isinstance(event, PayloadEvent) and event.escape is Escape.BLOCK_START:
                assert event.words[0] in blocks, (animal, day, event)
            assert not (isinstance(event, SimpleEvent) and event.code in (4135, 4136, 4137, Marker.RUN_END,
                                                                           Marker.BLOCK_END)), (animal, day, event)
        assert counts.other_trials == len(KIOSK_SPEC.trials) - len(trials), (animal, day)
        assert kept == [event for event in decoded if event in kept], "the stream's order is kept"


def test_a_lost_marker_never_joins_two_animals_trials():
    """A `TRIAL_END` lost ends its trial at the next `TRIAL_START`; a
    `TRIAL_START` lost opens the trial at its `TRIAL_NUMBER`, as the assembler
    reads them. Either way the next animal's trial is not kept with it."""
    s = _Stream()
    a_one = s.trial(1, end=False)  # its TRIAL_END lost
    s.trial(2)  # another animal's
    s.trial(3)  # another animal's...
    s.events.pop(-1)  # ... its TRIAL_END lost too
    a_four = s.trial(4, start=False)  # its TRIAL_START lost: it opens at its number

    kept, counts = cut_for_day(s.events, frozenset({1, 4}), frozenset(), frozenset())

    assert kept == [*a_one, *a_four]
    assert _kept_numbers(kept) == [1, 4]
    assert counts.other_trials == 2


def test_a_decode_error_is_kept_only_by_the_day_whose_trial_holds_it():
    """A decode error counts against the animal-day whose kept trial holds it
    and no other (the user's decision on the final review's I4, "Only its
    own day"): one inside another animal's trial goes with that trial, and
    one in no trial, or in a trial whose number was lost, is kept by no
    animal-day and counted as the kiosk session's (`stray_decode_errors`)."""
    s = _Stream()
    s.code(Marker.TRIAL_START), s.number(1)
    own = s.error()  # inside this animal's trial
    s.code(Marker.TRIAL_CORRECT), s.code(Marker.TRIAL_END)
    a_one = s.events[:]
    s.error()  # between trials
    s.code(Marker.TRIAL_START)
    s.error()  # where a trial's number was
    s.code(Marker.TRIAL_CORRECT), s.code(Marker.TRIAL_END)
    s.code(Marker.TRIAL_START), s.number(2)
    s.error()  # inside another animal's trial
    s.code(Marker.TRIAL_END)

    kept, counts = cut_for_day(s.events, frozenset({1}), frozenset(), frozenset())
    other, other_counts = cut_for_day(s.events, frozenset({2}), frozenset(), frozenset())

    assert own in kept and kept == a_one
    # The numberless trial's three markers; trial 2 is another's.
    assert counts == CutCounts(kept=5, other_trials=1, unattributed=3, stray_decode_errors=2)
    assert [e for e in other if isinstance(e, DecodeError)] == [s.events[-2]]
    assert other_counts.stray_decode_errors == 2
