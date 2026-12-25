"""The names of the task-specific event codes this pipeline has been told of
(design spec `2026-12-24-rewards-and-tokens-design.md` goal 7).

**A mirror, not the source.** Codes 4096 to 32767 are wl-xtasks' to allocate
(wl-xcon's ADR-0007, as `contracts/events.py` says): it allocated these four
on 2026-12-21. **A number is requested there, never here**, and one it
allocates later is `CODE_<number>` in a file until it is added below.

The gaze calibration task's own codes, 256 and 257, keep their `CODE_` names
(the design's goal 7)."""

from __future__ import annotations

from wl_xsavefile.contracts.events import Marker

TASK_CODE_NAMES: dict[int, str] = {
    4146: "TOKEN_GAINED",
    4147: "TOKEN_LOST",
    # Strobed by an exchange at a trial's end and by a person's pay-out alike.
    4148: "TOKEN_EXCHANGED",
    # A person gave or took tokens.
    4149: "HAND_TOKEN",
}


def event_name(code: int) -> str:
    """The name of a code that carries no payload: the `Marker`'s, else
    `TASK_CODE_NAMES`', else `CODE_<code>`."""
    try:
        return Marker(code).name
    except ValueError:
        return TASK_CODE_NAMES.get(int(code), f"CODE_{int(code)}")
