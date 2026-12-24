"""What is worth a person's look in a session's NI recording (design spec
`2026-12-23-ni-checks-design.md`): a card not set as the lab sets it, and a
session with no nidq file at all.

Warnings only: nothing here refuses a session or moves its timing tier. The
listing (`listing/entry.py`) and the daily report give them, both from stored
rows, since scratch is freed.
"""

from __future__ import annotations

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

TERMINATION_WRONG = "ni_termination_not_nrse"
TERMINATION_ABSENT = "ni_termination_not_stated"
RATE_WRONG = "ni_rate_unexpected"
MISSING = "nidq_missing"
#: The listing's flag codes for all of it (`contracts/protocol.py::ListedFlagCode`).
CODES = (TERMINATION_WRONG, TERMINATION_ABSENT, RATE_WRONG, MISSING)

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


def nidq_missing(*, timed: bool, has_spikeglx: bool, fit_status: str | None, kiosk: bool, exempt: bool) -> bool:
    """Whether a landed session should have a nidq file and has none. Not
    before it is timed, when nobody has looked. `kiosk`: a kiosk has no
    SpikeGLX by design. `exempt`: a demo's or a synthetic session's data."""
    if not timed or kiosk or exempt:
        return False
    return not has_spikeglx or fit_status == "no_recording"
