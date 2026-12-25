"""What each trial paid and why, and its tokens, from the rig's lines through
the database to the file (design spec
`2026-12-24-rewards-and-tokens-design.md`), and no person's name anywhere in
it."""

from __future__ import annotations

import json
import math

import pytest

from tests.identities import new_animal
from tests.schema.frozen_cases import REWARDS_MEMBER, rewards_session


@pytest.fixture(scope="module")
def daemon_module(dj_conn, prefix):
    from wl_xsavefile import daemon

    daemon.activate_all(prefix=prefix)
    return daemon


@pytest.fixture(scope="module")
def built(daemon_module, prefix, tmp_path_factory):
    from tests.schema.test_nwb_probes import _canonical, _position_each_probe
    from wl_xsavefile.nwb.build import build

    session = new_animal().session()
    _recipe, key = rewards_session(tmp_path_factory, session.subject, session.session_id, session.session_datetime)
    daemon_module.run_once(prefix=prefix)
    _position_each_probe(daemon_module, prefix, key)
    result = build(_canonical(daemon_module, prefix, key, f"{session.subject}-rewards", []),
                   tmp_path_factory.mktemp("nwb-rewards"))
    assert result.status == "written", (result.reason, result.findings)
    return key, result


@pytest.fixture(scope="module")
def tables(built):
    from pynwb import NWBHDF5IO

    _key, result = built
    with NWBHDF5IO(str(result.path), "r") as handle:
        nwb = handle.read()
        module = nwb.processing["rig_record"]
        return {"trials": nwb.trials.to_dataframe(), "runs": nwb.intervals["runs"].to_dataframe(),
                "events": nwb.intervals["task_events"].to_dataframe(),
                **{name: module[name].to_dataframe() for name in ("rewards", "token_changes", "reward_runs",
                                                                  "controls")}}


def test_the_rewards_table_has_each_reward_at_its_session_time(built, tables):
    """Through the rig's clock fit, whose own residual is a few ms."""
    rewards, trials = tables["rewards"], tables["trials"].set_index("trial_id")
    assert rewards[["trial_id", "reward", "size", "size_kind", "why", "ml", "capped", "doses", "form",
                    "groups"]].values.tolist() == [
        [1, 0, "reward_correct", "animal", "default", 0.2, 0, 4, "pour", "[4]"],
        [2, 0, "jackpot", "animal", "chance 1 in 10", 0.3, 1, 6, "pulses", "[3, 3]"],
        [3, 0, "reward_correct", "animal", "default", 0.2, 0, 4, "pour", "[4]"],
        [3, 1, "exchange", "animal", "exchange", 0.2, 0, 4, "pour", "[4]"]]
    assert rewards[["uncapped_ml", "exact_ml", "gap_s", "delay_s"]].values.tolist()[1] == [0.5, 0.33, 0.2, 0.0]
    for row in rewards.to_dict("records"):
        assert row["session_time"] == pytest.approx(trials.loc[row["trial_id"], "stop_time"], abs=0.05)


def test_the_token_changes_and_the_trials_balances(tables):
    changes, trials = tables["token_changes"], tables["trials"]
    assert changes[["trial_id", "change", "kind", "count", "frame"]].values.tolist() == [
        [1, 0, "gain", 2.0, 120], [2, 0, "gain", 1.0, 60], [2, 1, "gain", 1.0, 120], [2, 2, "refused", 1.0, 120],
        [3, 0, "loss", -1.0, 45], [3, 1, "gain", 1.0, 120], [3, 2, "refused", 1.0, 120], [3, 3, "exchange", -2.0, -1],
        [4, 0, "loss", -1.0, 45]]
    exchange = changes.to_dict("records")[7]
    assert (exchange["spent"], exchange["kept"], exchange["reason"]) == (2.0, 0.0, "every 3 trials")
    assert math.isnan(changes["spent"][0])
    assert trials["tokens_start"].tolist() == [0.0, 0.0, 2.0, 0.0, -1.0]
    assert trials["tokens_end"].tolist() == [2.0, 2.0, 0.0, -1.0, -1.0]
    assert trials["reward_sizes"].tolist() == ["animal"] * 3 + ["task"] * 2
    assert trials["task_amounts_changed"].tolist() == [-1, -1, -1, -1, 1]
    assert trials["pour_wait_s"].tolist() == [0.25, 0.0, 0.0, 0.25, 0.0]
    assert trials["run_s"].tolist() == [3.0, 6.0, 9.0, 3.0, 6.0]


def test_each_runs_declarations_and_balance(tables):
    runs = tables["reward_runs"]
    assert runs[["run_number", "token_balance", "lost_at_end", "tokens_held", "reward_rules_from",
                 "held_exchange"]].values.tolist() == [[1, 0.0, 0, 0, "", ""], [2, -1.0, 0, 0, "", ""]]
    assert [json.loads(text)["kind"] for text in runs["rewards"]] == ["animal", "task"]
    assert [json.loads(text)["class"] for text in runs["tokens"]] == ["Tokens", "Tokens"]
    assert [json.loads(text) for text in runs["tokens_from"]] == [{"balance": 0, "completed": 0}] * 2


def test_the_pay_out_is_a_control_and_its_code_is_named_in_the_file_and_the_database(built, tables):
    from wl_xsavefile.schema import pipeline

    controls = tables["controls"].to_dict("records")
    payout, exchange, note = controls
    assert (payout["kind"], payout["by_kind"], exchange["kind"], exchange["by_kind"], note["kind"]) == (
        "payout", "member", "exchange", "", "note")
    detail = json.loads(payout["detail"])
    assert (detail["reason"], detail["spent"], detail["ml"]) == ("paid out by member (wl.works)", 2, 0.2)
    assert json.loads(note["detail"])["note"] == "member saw it drink"
    named = tables["events"]
    assert named[named["code"] == 4148]["event_type"].tolist() == ["TOKEN_EXCHANGED"] * 2
    key, _result = built
    stored = (pipeline.event.Event & key & {"event_type": "TOKEN_EXCHANGED"}).to_dicts()
    assert len(stored) == 2


def test_the_file_and_its_description_have_no_persons_name(built, tables):
    """Every dataset of text and every attribute, wherever it is in the file,
    and the description and notes published beside it; NWB's own schema,
    which every file has, is left out."""
    import h5py
    import numpy as np

    _key, result = built
    texts = {"": json.dumps(result.description, default=str)}

    def keep(name, item):
        if name.split("/", 1)[0] == "specifications":
            return  # NWB's own schema, which pynwb puts in every file
        held = {f"{name}@{key}": value for key, value in item.attrs.items()}
        if isinstance(item, h5py.Dataset):
            held[name] = item[()]
        for where, value in held.items():
            for each in np.asarray(value, dtype=object).ravel().tolist():
                if isinstance(each, (str, bytes)):
                    texts[f"{where}#{len(texts)}"] = each.decode("utf-8", "replace") if isinstance(each, bytes) else each

    with h5py.File(result.path, "r") as handle:
        keep("", handle)
        handle.visititems(keep)
    assert len(texts) > 500, "the file's text is read"
    assert any("paid out by member" in text for text in texts.values())
    for name in (*REWARDS_MEMBER["name"].split(), REWARDS_MEMBER["account"], REWARDS_MEMBER["token_id"], "Colorist"):
        assert [where for where, text in texts.items() if name in text] == [], name
    assert all("defined on rig1 by member on 2024-01-15" in text for text in tables["runs"]["color_sets"])
    assert tables["runs"]["stopped_because"].tolist() == ["every block is finished", "stopped by member (wl.works)"]


def test_a_layout_5_reader_reads_the_new_trial_columns(built):
    from wl_xsavefile.nwb.read import read_session
    from wl_xsavefile.nwb.read_layouts.declared import findings, load

    _key, result = built
    session = read_session(result.path)
    assert session.layout == 6
    assert session.trials["tokens_end"].tolist() == [2.0, 2.0, 0.0, -1.0, -1.0]
    assert findings(result.path, load(5)) == []
