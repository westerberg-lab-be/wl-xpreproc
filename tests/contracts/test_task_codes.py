"""The task-specific codes this pipeline names (design spec
`2026-12-24-rewards-and-tokens-design.md` goal 7)."""

from __future__ import annotations

from wl_xsavefile.contracts.events import Escape, Marker


def test_the_four_token_codes_have_wl_xtasks_names():
    from wl_xsavefile.contracts.task_codes import TASK_CODE_NAMES, event_name

    assert TASK_CODE_NAMES == {4146: "TOKEN_GAINED", 4147: "TOKEN_LOST", 4148: "TOKEN_EXCHANGED", 4149: "HAND_TOKEN"}
    assert [event_name(code) for code in (4146, 4147, 4148, 4149)] == list(TASK_CODE_NAMES.values())


def test_a_marker_keeps_its_name_and_any_other_code_its_number():
    from wl_xsavefile.contracts.task_codes import event_name

    assert event_name(Marker.TRIAL_START) == "TRIAL_START"
    assert [event_name(code) for code in (256, 257, 4131, 4145, 4150)] == [
        "CODE_256", "CODE_257", "CODE_4131", "CODE_4145", "CODE_4150"]


def test_no_name_is_a_markers_or_an_escapes():
    """`EventType` holds all three kinds of name in one column."""
    from wl_xsavefile.contracts.task_codes import TASK_CODE_NAMES

    taken = {each.name for each in Marker} | {each.name for each in Escape}
    assert not taken & set(TASK_CODE_NAMES.values())
