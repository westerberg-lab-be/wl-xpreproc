"""wl-xcon's token sample, end to end: a session of its own whose tasks pay
tokens, landed by the scan as it was written, processed, and built into its
file. What the file must say is `expected.json`, which wl-xcon worked out from
the script of the session and never from the record
(`tests/fixtures/xcon/PROVENANCE.md`): it proves the reading of rewards and
tokens (design spec `2026-12-24-rewards-and-tokens-design.md`) against a record
this repository did not write."""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import pytest

SAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "xcon" / "token-sample"
SESSION = "2026-12-25_00"


@pytest.fixture(scope="module")
def expected():
    return json.loads((SAMPLE / "expected.json").read_text("utf-8"))


@pytest.fixture(scope="module")
def built(dj_conn, prefix, tmp_path_factory):
    """The folder copied whole into a landing root, scanned, passed, and built
    over montage 0; deleted when the module ends, so no later module's reads
    meet it."""
    from tests.schema.frozen_cases import kiosk_canonical
    from wl_xsavefile import daemon
    from wl_xsavefile.contracts.paths import SessionLayout
    from wl_xsavefile.ingest import watcher
    from wl_xsavefile.ingest.watcher import Outcome, scan_once
    from wl_xsavefile.nwb.build import build
    from wl_xsavefile.schema import ingest, pipeline

    daemon.activate_all(prefix=prefix)
    root = tmp_path_factory.mktemp("xcon-tokens")
    shutil.copytree(SAMPLE / SESSION, root / SESSION)
    layout = SessionLayout(root, SESSION)
    # As in `test_xcon_manifest_demo.py`: a module fixture runs before the
    # per-test stand-in for this machine's free space.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(watcher, "scratch_headroom", lambda path: (4000, True))
        assert scan_once(root, prefix=prefix).outcomes[str(layout.dir)] is Outcome.INGESTED
    row = (ingest.Ingestion & {"session_dir": str(layout.dir)}).fetch1()
    key = {"subject": row["subject"], "session_datetime": row["session_datetime"]}
    daemon.run_once(prefix=prefix)
    result = build(kiosk_canonical(daemon, prefix, key, "xcon-token-sample"), tmp_path_factory.mktemp("nwb-tokens"))
    assert result.status == "written", (result.reason, result.findings)
    yield key, result
    (pipeline.Session & key).delete(prompt=False)


@pytest.fixture(scope="module")
def tables(built):
    from pynwb import NWBHDF5IO

    _key, result = built
    with NWBHDF5IO(str(result.path), "r") as handle:
        nwb = handle.read()
        module = nwb.processing["rig_record"]
        return {"trials": nwb.trials.to_dataframe(),
                **{name: module[name].to_dataframe() for name in ("rewards", "token_changes", "reward_runs",
                                                                  "controls")}}


def _details(tables, kind):
    controls = tables["controls"]
    return [json.loads(detail) for detail in controls[controls["kind"] == kind]["detail"]]


def test_every_trials_outcome_balance_and_fluid(tables, expected):
    trials = tables["trials"]
    assert trials["trial_id"].tolist() == [trial["trial_number"] for trial in expected["trials"]]
    assert trials["rig_outcome"].tolist() == [trial["outcome"] for trial in expected["trials"]]
    assert trials["tokens_start"].tolist() == [trial["start"] for trial in expected["trials"]]
    assert trials["tokens_end"].tolist() == [trial["end"] for trial in expected["trials"]]
    assert trials["fluid_ml"].tolist() == pytest.approx([trial["fluid_ml"] for trial in expected["trials"]])


def test_every_change_of_the_balance_in_order(tables, expected):
    held = tables["token_changes"]
    assert held[["trial_id", "kind", "count", "reason"]].values.tolist() == [
        [trial["trial_number"], change["kind"], change["count"], change["reason"]]
        for trial in expected["trials"] for change in trial["changes"]]
    exchanges = held[held["kind"] == "exchange"]
    assert exchanges[["trial_id", "spent", "kept"]].values.tolist() == [
        [exchange["trial_number"], exchange["spent"], exchange["kept"]] for exchange in expected["exchanges"]]


def test_the_rewards_are_the_correct_ones_and_the_exchanges(tables, expected):
    rewards = tables["rewards"]
    paid = {trial["trial_number"]: trial["fluid_ml"] for trial in expected["trials"] if trial["fluid_ml"]}
    assert rewards.groupby("trial_id")["ml"].sum().to_dict() == pytest.approx(paid)
    exchanged = rewards[rewards["why"] == "exchange"]
    assert exchanged[["trial_id", "ml"]].values.tolist() == [
        [exchange["trial_number"], exchange["ml"]] for exchange in expected["exchanges"]]


def test_what_a_person_did_to_the_tokens_is_in_the_controls(tables, expected):
    def of(kind, *fields):
        return [{field: detail[field] for field in fields} for detail in _details(tables, kind)]

    assert of("tokens", "asked", "count", "balance") == [
        {field: hand[field] for field in ("asked", "count", "balance")} for hand in expected["hand_tokens"]]
    assert of("payout", "spent", "kept", "ml") == [
        {field: payout[field] for field in ("spent", "kept", "ml")} for payout in expected["payouts"]]
    assert of("exchange_refused", "reason", "balance") == [
        {field: refused[field] for field in ("reason", "balance")} for refused in expected["exchanges_refused"]]
    assert of("tokens_lost", "count") == expected["tokens_lost"]


def test_the_sessions_fluid_is_the_trials_and_the_payouts(tables, expected):
    """As the handoff tells a reader to add it: an exchange whose trial has a
    line is in both tables and is counted once."""
    paid_out = math.fsum(detail["ml"] for detail in _details(tables, "payout"))
    assert tables["trials"]["fluid_ml"].sum() + paid_out == pytest.approx(expected["fluid_ml"])


def test_each_run_ends_holding_the_tokens_it_held(tables, expected):
    """A file's runs count from 1, the rig's from 0."""
    runs = tables["reward_runs"]
    assert runs[["run_number", "tokens_held", "lost_at_end"]].values.tolist() == [
        [run["run"] + 1, run["tokens_held"], run["lost_at_end"]] for run in expected["runs"]]


def test_no_note_says_the_sums_disagree(built):
    from pynwb import NWBHDF5IO

    _key, result = built
    with NWBHDF5IO(str(result.path), "r") as handle:
        assert "published as written" not in (handle.read().notes or "")
