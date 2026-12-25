"""What each trial paid and why, and its tokens, as rows (design spec
`2026-12-24-rewards-and-tokens-design.md` goals 2, 3 and 8)."""

from __future__ import annotations

import math

from wl_xsavefile.events.rigtrials import Reward, RigTrial, TokenChange, Tokens

REWARD = Reward(size="reward_correct", kind="animal", why="default", ml=0.2, uncapped_ml=0.2, exact_ml=0.2,
                capped=False, doses=4, form="pour", groups=(4,), gap_s=0.0, delay_s=0.0, at=1000.5)
EXCHANGE = Reward(size="exchange", kind="task", why="exchange", ml=0.3, uncapped_ml=0.5, exact_ml=0.33, capped=True,
                  doses=6, form="pulses", groups=(3, 3), gap_s=0.2, delay_s=0.5, at=1002.0)


def _rig(number, rewards=None, tokens=None, fluid_ml=None, outcome="correct"):
    return RigTrial(number=number, index=0, outcome=outcome, block="b", condition="c", params={}, rewards=rewards,
                    tokens=tokens, fluid_ml=fluid_ml)


def _trials(*numbers):
    return [{"trial_id": number} for number in numbers]


def test_one_row_per_reward_in_the_order_paid():
    """A trial that paid its own reward and an exchange has two rows; one that
    paid none (an abort), one with no line and one the file does not hold have
    none."""
    from wl_xsavefile.nwb.rewards import reward_rows

    matched = {1: _rig(1, (REWARD, EXCHANGE), fluid_ml=0.5), 2: _rig(2, (), fluid_ml=0.0, outcome="fixation_break"),
               9: _rig(9, (REWARD,), fluid_ml=0.2)}
    tables, notes = reward_rows(_trials(1, 2, 3), matched, lambda at: at - 1000.0)
    assert tables["rewards"] == [
        {"trial_id": 1, "reward": 0, "size": "reward_correct", "size_kind": "animal", "why": "default", "ml": 0.2,
         "uncapped_ml": 0.2, "exact_ml": 0.2, "capped": 0, "doses": 4, "form": "pour", "groups": "[4]", "gap_s": 0.0,
         "delay_s": 0.0, "session_time": 0.5},
        {"trial_id": 1, "reward": 1, "size": "exchange", "size_kind": "task", "why": "exchange", "ml": 0.3,
         "uncapped_ml": 0.5, "exact_ml": 0.33, "capped": 1, "doses": 6, "form": "pulses", "groups": "[3, 3]",
         "gap_s": 0.2, "delay_s": 0.5, "session_time": 2.0}]
    assert (tables["token_changes"], notes) == ([], [])


def test_what_a_reward_does_not_say_is_missing_in_its_column():
    """No calibration writes null doses and no groups; without a clock fit no
    reward is timed."""
    from wl_xsavefile.nwb.rewards import reward_rows

    uncalibrated = Reward(size="a", ml=0.2, doses=None, groups=(), at=1000.0)
    tables, notes = reward_rows(_trials(1), {1: _rig(1, (uncalibrated, Reward()))}, None)
    first, second = tables["rewards"]
    assert (first["doses"], first["groups"], math.isnan(first["session_time"])) == (-1, "[]", True)
    assert (second["size"], second["size_kind"], second["why"], second["form"], second["groups"]) == ("",) * 5
    assert (second["capped"], second["doses"], second["reward"]) == (-1, -1, 1)
    assert all(math.isnan(second[name]) for name in ("ml", "uncapped_ml", "exact_ml", "gap_s", "delay_s",
                                                    "session_time"))
    assert notes == []


def test_one_row_per_token_change():
    from wl_xsavefile.nwb.rewards import reward_rows

    tokens = Tokens(start=2, end=0, changes=(
        TokenChange(kind="gain", count=2, reason="correct", frame=90),
        TokenChange(kind="refused", count=1, reason="action:star", frame=91),
        TokenChange(kind="exchange", count=-4, reason="every 5 trials", spent=4, kept=0)))
    tables, notes = reward_rows(_trials(4, 5), {4: _rig(4, tokens=tokens), 5: _rig(5)}, None)
    assert [(row["trial_id"], row["change"], row["kind"], row["count"], row["reason"], row["frame"])
            for row in tables["token_changes"]] == [
        (4, 0, "gain", 2.0, "correct", 90), (4, 1, "refused", 1.0, "action:star", 91),
        (4, 2, "exchange", -4.0, "every 5 trials", -1)]
    assert all(type(row["count"]) is float for row in tables["token_changes"])
    assert math.isnan(tables["token_changes"][0]["spent"]) and math.isnan(tables["token_changes"][0]["kept"])
    assert (tables["token_changes"][2]["spent"], tables["token_changes"][2]["kept"]) == (4.0, 0.0)
    assert notes == []


def test_rewards_that_do_not_sum_to_the_fluid_are_noted_and_published_as_written():
    """wl-xcon holds its own lines to 1e-9 mL."""
    from wl_xsavefile.nwb.rewards import reward_rows

    def notes_of(rewards, fluid_ml):
        tables, notes = reward_rows(_trials(7), {7: _rig(7, rewards, fluid_ml=fluid_ml)}, None)
        assert [row["ml"] for row in tables["rewards"]][:1] == [reward.ml for reward in rewards][:1]
        return notes

    assert notes_of((EXCHANGE,), 0.2) == [
        "1 trial(s) paid rewards that do not sum to the fluid_ml their line gives, past 1e-09 mL; both are published "
        "as written (trial 7)"]
    assert notes_of((EXCHANGE,), 0.3 + 1e-10) == []
    assert notes_of((), 0.2) != [] and notes_of((), 0.0) == []
    # What cannot be read, or is not recorded, is not a disagreement.
    assert notes_of((EXCHANGE,), None) == []
    _tables, notes = reward_rows(_trials(7), {7: _rig(7, (Reward(size="a"),), fluid_ml=0.2)}, None)
    assert notes == []
    assert reward_rows(_trials(7), {7: _rig(7, None, fluid_ml=0.2)}, None)[1] == []


def test_token_changes_that_do_not_sum_to_the_balances_are_noted():
    """A refused change is the part the balance did not take, so it is in no
    sum."""
    from wl_xsavefile.nwb.rewards import reward_rows

    def notes_of(start, end, *changes):
        tokens = Tokens(start=start, end=end, changes=tuple(TokenChange(kind=kind, count=count)
                                                            for kind, count in changes))
        return reward_rows(_trials(3), {3: _rig(3, tokens=tokens)}, None)[1]

    assert notes_of(0, 1, ("gain", 3)) == [
        "1 trial(s) have token changes that do not sum to the difference of their tokens_start and tokens_end; both are "
        "published as written (trial 3)"]
    assert notes_of(0, 1, ("gain", 1), ("refused", 2)) == []
    assert notes_of(0, -1, ("loss", -1)) == [] and notes_of(0, 0) == [] and notes_of(1, 0) != []
    assert notes_of(None, 1, ("gain", 3)) == [] and notes_of(0, 1, ("gain", None)) == []


def test_more_than_five_trials_are_named_by_the_first_five():
    from wl_xsavefile.nwb.rewards import reward_rows

    matched = {number: _rig(number, (REWARD,), fluid_ml=0.0) for number in range(1, 8)}
    (note,) = reward_rows(_trials(*range(1, 8)), matched, None)[1]
    assert note.startswith("7 trial(s)") and note.endswith("(trial 1, 2, 3, 4, 5, ...)")


def test_the_tables_are_written_as_the_layout_declares_them(tmp_path):
    """Through the writer and back: a balance's floats stay floats, a frame an
    integer, and each table is where layout 5 has it."""
    import datetime

    import h5py
    from pynwb import NWBHDF5IO, NWBFile

    from wl_xsavefile.nwb.read_layouts.declared import _columns, load
    from wl_xsavefile.nwb.rewards import reward_rows
    from wl_xsavefile.nwb.rig_record import add_rig_tables

    tokens = Tokens(start=0, end=-1, changes=(TokenChange(kind="loss", count=-1, reason="error", frame=3),))
    tables, _notes = reward_rows(_trials(1), {1: _rig(1, (REWARD,), tokens, 0.2)}, None)
    tables["reward_runs"] = [{"run_number": 1, "rewards": "{}", "tokens": "", "reward_rules_from": "",
                              "tokens_from": "", "token_balance": math.nan, "lost_at_end": -1, "tokens_held": -1,
                              "held_exchange": ""}]
    nwb = NWBFile(session_description="a", identifier="b",
                  session_start_time=datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc))
    add_rig_tables(nwb, tables)
    path = tmp_path / "a.nwb"
    with NWBHDF5IO(str(path), "w") as io:
        io.write(nwb)
    declared = load(5)["objects"]
    with h5py.File(path, "r") as handle:
        for name in ("rewards", "token_changes", "reward_runs"):
            where, out = f"/processing/rig_record/{name}", []
            assert declared[where]["covered"] is False
            _columns(where, handle[where], declared[where], {}, out)
            assert out == []
            assert set(declared[where]["required"]) == set(tables[name][0])
        assert handle["/processing/rig_record/token_changes/count"][()].tolist() == [-1.0]


def test_the_controls_table_says_which_kinds_gave_fluid_no_trial_holds():
    """Design goal 6."""
    from wl_xsavefile.nwb.rig_record import CONTROLS_DESCRIPTION

    for said in ("tokens", "exchange", "payout", "payout_refused", "tokens_lost", "exchange_owed",
                 "exchange_refused", "reward", "no trial's fluid_ml"):
        assert said in CONTROLS_DESCRIPTION, said


def test_token_changes_that_could_not_be_read_are_not_a_sum_that_disagrees():
    """An unreadable `changes` is named by the reader already; a list of none
    that leaves a balance moved does disagree."""
    from wl_xsavefile.events.rigtrials import RigTrial, Tokens
    from wl_xsavefile.nwb.rewards import reward_rows

    def notes(changes):
        rig = RigTrial(number=1, index=0, outcome="correct", block="b", condition="c", params={},
                       tokens=Tokens(start=0, end=2, changes=changes))
        rows, said = reward_rows([{"trial_id": 1}], {1: rig}, None)
        assert rows["token_changes"] == []
        return said

    assert notes(None) == []
    assert len(notes(())) == 1
