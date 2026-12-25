"""Lab time on a kiosk day: the card's words and the process's clock pairs
are the kiosk's, in `kiosk/` (design spec `2026-12-13-kiosk-intake-design.md`
section 6.8), one pair of files for every animal of the session."""

from __future__ import annotations

import datetime
import json

from wl_xsavefile.ingest.kiosk import build_day_copy, check_animal
from wl_xsavefile.synth.kiosk import KIOSK_SPEC, write_kiosk_session


def _rows(path):
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


def test_lab_time_reads_the_kiosk_words_on_a_kiosk_day(tmp_path):
    from wl_xsavefile.timebase.labtime import read_clock_rows, read_lab_timeline

    kiosk = write_kiosk_session(tmp_path / "in", KIOSK_SPEC)
    _, manifest = check_animal(kiosk, kiosk / "monkA", verify=True)
    copy = build_day_copy(kiosk, kiosk / "monkA", manifest, datetime.date(2027, 3, 15), tmp_path / "out")
    assert not (copy / "xcon" / "words.jsonl").exists()

    rows, problems = read_clock_rows(copy)
    assert problems == [] and len(rows) == len(_rows(copy / "kiosk" / "clock.jsonl"))
    assert {row.process for row in rows} == {0, 1}

    timeline = read_lab_timeline(copy)
    assert timeline is not None
    words = _rows(copy / "kiosk" / "words.jsonl")
    # Process 0 opens at session time 0; the restarted process 1 is joined
    # to it through the host clock, so every word is placed, in order.
    assert timeline.opened == next(row.opened for row in rows if row.kind == "open" and row.process == 0)
    assert timeline.unjoined == ()
    # The restart was a kill: process 0 wrote no close row, and says so.
    assert [problem.split(":")[0] for problem in timeline.problems] == ["process 0 has no close row"]
    placed = [word for stretch in timeline.stretches for _, word in stretch]
    assert placed == [row["word"] for row in words]
    times = [t for stretch in timeline.stretches for t, _ in stretch]
    assert times == sorted(times)
