"""What is worth a person's look in a session's NI recording (design spec
`2026-12-23-ni-checks-design.md`): a card not set as the lab sets it, a
session with no nidq file at all, and a probe whose clock the shared 1 Hz wave
did not place on the card's, or did only in part or doubtfully (design spec
`2026-12-25-neural-signals-design.md` section 1).

Warnings only: nothing here refuses a session or moves its timing tier. The
listing (`listing/entry.py`) and the daily report give them, both from stored
rows, since scratch is freed.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple

#: The lab records its analog inputs on NRSE; any other reference makes what
#: they recorded suspect.
TERMINATION = "NRSE"
#: The lab's NI rate, per input.
RATE_HZ = 50_000.0
#: How far `niSampRate` may lie from `RATE_HZ`, as a fraction: 50 Hz. AN
#: ENGINEERING DEFAULT, not measured on the lab's card. SpikeGLX writes the
#: calibrated rate, so it is never exactly 50 000; a crystal or a calibration
#: is off by tens of parts per million, a few Hz, and a rate set by mistake by
#: far more than 50.
RATE_TOLERANCE = 1e-3
#: How long the probes' wave may be away before a person is told, in seconds. The map crosses a gap in a straight line,
#: so a longer one costs accuracy only if the clock's rate changed meanwhile; but a wave that goes has a cause, a cable
#: or a board without power, that the next session has too. The lab's own number, not measured.
WAVE_GAP_S = 60.0

#: How far apart the two files may end by the map before it is doubted, in seconds: the quarter period that an edge may
#: be from its place. The vendor's manual says that a run's files end about a thousandth of a second apart
#: (`docs/hardware-checks.md` row 44). A warning and no refusal, since no recording of ours has shown it yet.
END_DIFFERENCE_S = 0.25
#: How far from the map an edge may be before it is doubted, in microseconds. Both files know an edge to a sample, 33 us
#: on a probe, and clocks do not jump: a larger distance is samples that one file lost or gained.
RESIDUAL_US = 250.0
#: The part of either file's edges that may be without a partner, where both have the wave, before the map is doubted.
#: The lab's own number, not measured.
UNPAIRED_SHARE = 0.05

TERMINATION_WRONG = "ni_termination_not_nrse"
TERMINATION_ABSENT = "ni_termination_not_stated"
RATE_WRONG = "ni_rate_unexpected"
MISSING = "nidq_missing"
CLOCK_UNCERTAIN = "probe_clock_uncertain"
CLOCK_DOUBTFUL = "probe_clock_doubtful"
WAVE_INTERRUPTED = "probe_wave_interrupted"
#: The listing's flag codes for all of it (`contracts/protocol.py::ListedFlagCode`).
CODES = (TERMINATION_WRONG, TERMINATION_ABSENT, RATE_WRONG, MISSING, CLOCK_UNCERTAIN, CLOCK_DOUBTFUL,
         WAVE_INTERRUPTED)

#: What every `wave` row says of how well its map holds.
_FIGURES = ("longest_gap_s", "end_difference_s", "residual_us_max", "unpaired_share")
#: What `probe_clock_problems` reads of an `ephys.ProbeClock` row.
CLOCK_COLUMNS = ("method", "reason", *_FIGURES)

MISSING_WORDS = "the session has no nidq file: SpikeGLX's NI recording was never found"


class Problem(NamedTuple):
    code: str
    words: str


def header_problems(sample_rate_hz: float, ai_termination: str | None) -> list[Problem]:
    """What one NI file's `.meta` says that the lab's setting does not."""
    problems = []
    if ai_termination is None:
        problems.append(Problem(TERMINATION_ABSENT, "its .meta does not state how the analog inputs were referenced "
                                                    f"(niAiTermination), which should be {TERMINATION}"))
    elif ai_termination != TERMINATION:
        problems.append(Problem(TERMINATION_WRONG, f"its analog inputs were recorded as {ai_termination}, not "
                                                   f"{TERMINATION}: its analog channels are suspect"))
    if abs(sample_rate_hz - RATE_HZ) > RATE_HZ * RATE_TOLERANCE:
        problems.append(Problem(RATE_WRONG, f"it was recorded at {sample_rate_hz:.10g} Hz, not about {RATE_HZ:.0f} Hz"))
    return problems


def probe_clock_problems(row: Mapping) -> list[Problem]:
    """What one `ephys.ProbeClock` row says that a person should look at, one of each code at most. A map can be
    doubtful and its wave interrupted."""
    if row["method"] != "wave":
        return [Problem(CLOCK_UNCERTAIN, "its clock was not measured against the NI card's, so its times may drift "
                                         f"from the session's, by 0.3 s or more in 8 hours: {row['reason']}")]
    # `make` stores every figure of a `wave` row. One written another way may lack some, and must not stop the report
    # or the listing of every other session.
    if missing := [name for name in _FIGURES if row[name] is None]:
        return [Problem(CLOCK_DOUBTFUL, "its clock is recorded as measured against the NI card's, and without "
                                        f"{', '.join(missing)}, so whether that holds was not checked")]
    problems = []
    if doubts := _doubts(row):
        problems.append(Problem(CLOCK_DOUBTFUL, "its clock was measured against the NI card's, and the result does "
                                                f"not hold everywhere: {'; '.join(doubts)}"))
    if row["longest_gap_s"] > WAVE_GAP_S:
        problems.append(Problem(WAVE_INTERRUPTED, "the wave that its clock is measured by was away for "
                                                  f"{row['longest_gap_s']:.0f} s, on the probe or on the NI card, and "
                                                  "its times there are read between or beyond the rest"))
    return problems


def _doubts(row: Mapping) -> list[str]:
    """Why the map of a `wave` row may be wrong, and by how much."""
    doubts = []
    ends_s, residual_us = row["end_difference_s"], row["residual_us_max"]
    if abs(ends_s) > END_DIFFERENCE_S:
        doubts.append(f"by it the probe's file ends {abs(ends_s):.3f} s {'after' if ends_s > 0 else 'before'} the NI "
                      "card's, and the two should end together, so times on this probe may be wrong by that much")
    if residual_us > RESIDUAL_US:
        doubts.append(f"an edge of the wave lies {residual_us / 1000:.1f} ms from where it puts it, as when a file "
                      "lost samples, so times on this probe may be wrong by that much")
    if row["unpaired_share"] > UNPAIRED_SHARE:
        doubts.append(f"{100 * row['unpaired_share']:.0f} % of the wave's edges in one file have no partner in the "
                      "other where both have the wave, so a false edge may have been taken for a true one: times on "
                      "this probe may be wrong by milliseconds, and nothing here says by how many")
    return doubts


def nidq_missing(*, timed: bool, has_spikeglx: bool, fit_status: str | None, kiosk: bool, exempt: bool) -> bool:
    """Whether a landed session should have a nidq file and has none. Not
    before it is timed, when nobody has looked. `kiosk`: a kiosk has no
    SpikeGLX by design. `exempt`: a demo's or a synthetic session's data."""
    if not timed or kiosk or exempt:
        return False
    return not has_spikeglx or fit_status == "no_recording"
