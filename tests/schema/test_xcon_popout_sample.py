"""wl-xcon's pop-out sample, end to end: 100 trials of its visual search in two
runs, special trials among them, landed by the scan as it was written,
processed, and built into its file. What the file must say is `expected.json`,
which wl-xcon worked out from what its scripted animal was told to do and never
from the record (`tests/fixtures/xcon/PROVENANCE.md`)."""

from __future__ import annotations

import json
import math

import pytest

from tests.schema.xcon_sample import SAMPLES, built_sample

#: One frame of the rig's display: how near the rig's reaction time comes to
#: the script's (`expected.json`'s own note).
FRAME_S = 1 / 240


@pytest.fixture(scope="module")
def expected():
    return json.loads((SAMPLES / "popout-sample" / "expected.json").read_text("utf-8"))


@pytest.fixture(scope="module")
def built(dj_conn, prefix, tmp_path_factory):
    with built_sample(prefix, tmp_path_factory, "popout-sample", "2026-12-25_00") as sample:
        yield sample


@pytest.fixture(scope="module")
def session(built):
    from wl_xsavefile.nwb.read import read_session

    return read_session(built[1].path)


def test_every_trial_is_the_one_the_script_played(session, expected):
    trials, said = session.trials, expected["trials"]
    assert list(trials["trial_id"]) == [trial["trial_number"] for trial in said]
    assert list(trials["rig_outcome"]) == [trial["outcome"] for trial in said]
    blocks = dict(zip(session.blocks["block_number"], session.blocks["block_type"], strict=True))
    assert [blocks[number] for number in trials["block_id"]] == [trial["block"] for trial in said]
    assert list(trials["condition"]) == [trial["condition"] for trial in said]
    assert list(trials["run_number"]) == [trial["run"] + 1 for trial in said]
    assert list(trials["trial_kind"]) == [trial["trial_kind"] for trial in said]
    assert list(trials["counting"]) == [trial["counting"] or "" for trial in said]
    assert list(trials["shown"]) == [int(trial["shown"]) for trial in said]
    assert list(trials["stepped"]) == [-1 if trial["stepped"] is None else int(trial["stepped"]) for trial in said]
    assert list(trials["fluid_ml"]) == pytest.approx([trial["fluid_ml"] for trial in said])


def test_the_rigs_reaction_time_is_each_trials_or_missing(session, expected):
    for trial, held in zip(expected["trials"], session.trials["rig_rt_s"], strict=True):
        if trial["rig_rt_s"] is None:
            assert math.isnan(held), trial["trial_number"]
        else:
            assert held == pytest.approx(trial["rig_rt_s"], abs=FRAME_S * 1.01), trial["trial_number"]


def test_each_run_says_the_program_that_ran_it(session):
    assert [json.loads(text) for text in session.runs["software"]] == [
        {"name": "wl-xcon", "version": "0.0.1", "commit": "c637719f4742ccd3d453d39abd7bee79c6632902",
         "clean": True}] * 2


def test_each_conditions_right_and_wrong_answers(built, expected):
    """`wrong` counts wrong answers only, so right and wrong are fewer than
    the trials, as the column says."""
    from pynwb import NWBHDF5IO

    with NWBHDF5IO(str(built[1].path), "r") as handle:
        table = handle.read().processing["rig_record"]["condition_counts"]
        counts, says = table.to_dataframe(), table["wrong"].description
    names = ["trials", "presentations", "right", "wrong", "right_first"]
    assert counts[["run_number", "block", "condition", *names]].values.tolist() == [
        [condition["run"] + 1, condition["block"], condition["condition"], *(condition[name] for name in names)] for condition in expected["conditions"]]
    assert (counts["right"] + counts["wrong"] < counts["trials"]).all()
    assert "no response, in a task that makes withholding an answer" in says and "rig_outcome" in says
