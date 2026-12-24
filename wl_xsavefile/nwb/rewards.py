"""What each trial paid and why, and how its token balance moved, as rows of
two tables (design spec `2026-12-24-rewards-and-tokens-design.md` goals 2, 3 and
8; wl-xcon's XC-802).

Pure functions over plain data, beside `nwb/stimuli.py`: one row per entry of a
trial line's `rewards`, in the order paid, and one per change its `tokens` list.
A trial with no line, and one that paid nothing, has none; a line of a trial the
file does not hold gives none.

**Checked, never corrected** (goal 8): a trial's rewards sum to the fluid its
line says it commanded, to wl-xcon's own tolerance (`AGREE_ML`), and its token
changes but the refused ones, which the balance never took, to the difference of
its balances. One that does not is named in the file's notes, and both are
published as written. A sum with a part that could not be read is not checked:
that part is said already (`events/rigfields.py`)."""

from __future__ import annotations

import json
import math
from collections.abc import Callable

from wl_xsavefile.events.rigtrials import RigTrial

#: How far the sum of a line's rewards may lie from its `fluid_ml`: the
#: tolerance wl-xcon's own test and session fuzzer hold them to.
AGREE_ML = 1e-9
#: The kind of a change the balance did not take.
REFUSED = "refused"


def _number(value: float | None) -> float:
    return math.nan if value is None else float(value)


def _whole(value: int | None) -> int:
    return -1 if value is None else value


def _said(trials: list[int], what: str) -> list[str]:
    if not trials:
        return []
    named = ", ".join(str(number) for number in trials[:5]) + (", ..." if len(trials) > 5 else "")
    return [f"{len(trials)} trial(s) {what}; both are published as written (trial {named})"]


def _fluid_disagrees(rig: RigTrial) -> bool:
    if rig.rewards is None or rig.fluid_ml is None or any(reward.ml is None for reward in rig.rewards):
        return False
    return abs(math.fsum(reward.ml for reward in rig.rewards) - rig.fluid_ml) > AGREE_ML


def _balance_disagrees(rig: RigTrial) -> bool:
    if rig.tokens is None or None in (rig.tokens.start, rig.tokens.end, rig.tokens.changes):
        return False
    # A change whose kind could not be read may be a refused one.
    if any(change.kind is None or change.count is None for change in rig.tokens.changes):
        return False
    taken = sum(change.count for change in rig.tokens.changes if change.kind != REFUSED)
    return taken != rig.tokens.end - rig.tokens.start


def reward_rows(trials: list[dict], matched: dict[int, RigTrial],
                clock: Callable[[float], float] | None) -> tuple[dict[str, list[dict]], list[str]]:
    """The `rewards` and `token_changes` rows of `trials`' matched lines, in
    trial order and the order paid or changed, and the notes on the lines whose
    sums disagree. `clock` turns the rig's POSIX seconds into session seconds
    (`events/rigtiming.py::RigClock.session_time`); None leaves every reward untimed."""
    rewards, changes, fluid, balance = [], [], [], []
    for trial in trials:
        number = trial["trial_id"]
        rig = matched.get(number)
        if rig is None:
            continue
        for place, paid in enumerate(rig.rewards or ()):
            rewards.append({
                "trial_id": number, "reward": place, "size": paid.size or "", "size_kind": paid.kind or "",
                "why": paid.why or "", "ml": _number(paid.ml), "uncapped_ml": _number(paid.uncapped_ml),
                "exact_ml": _number(paid.exact_ml), "capped": -1 if paid.capped is None else int(paid.capped),
                "doses": _whole(paid.doses), "form": paid.form or "",
                "groups": "" if paid.groups is None else json.dumps(list(paid.groups)),
                "gap_s": _number(paid.gap_s), "delay_s": _number(paid.delay_s),
                "session_time": math.nan if clock is None or paid.at is None else clock(paid.at)})
        for place, change in enumerate((rig.tokens.changes if rig.tokens else None) or ()):
            changes.append({
                "trial_id": number, "change": place, "kind": change.kind or "", "count": _number(change.count),
                "reason": change.reason or "", "frame": _whole(change.frame), "spent": _number(change.spent),
                "kept": _number(change.kept)})
        if _fluid_disagrees(rig):
            fluid.append(number)
        if _balance_disagrees(rig):
            balance.append(number)
    return {"rewards": rewards, "token_changes": changes}, [
        *_said(fluid, f"paid rewards that do not sum to the fluid_ml their line gives, past {AGREE_ML:g} mL"),
        *_said(balance, "have token changes that do not sum to the difference of their tokens_start and tokens_end")]
