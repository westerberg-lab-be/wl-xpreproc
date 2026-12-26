"""`ephys.Preprocessing` through the daemon (design spec `2026-12-25-neural-signals-design.md` section 3): which channels
of each probe were bad, by the default parameters of each band and by a person's own, and the filtered samples made
from that record."""

from __future__ import annotations

import contextlib
import datetime
import errno
from pathlib import Path

import numpy as np
import pytest

from tests.ephys.recorded_run import AP_BIT_UV, LF_BIT_UV, imro_1, write_band
from tests.ephys.test_chain import AP_HZ, LF_HZ, N, _planted
from tests.identities import new_animal, new_serial
from tests.positions import before_t0, land, passed, put
from tests.schema.test_spikeglx_restart import _session

#: Channels 0 to 47 are on the second bank, above the others, so no channel has its electrode's number, and the order of
#: the one is not the order of the other.
BANKS = [1 if channel < 48 else 0 for channel in range(384)]
#: The bad channels of each probe, by its file: no two alike, so that labels cannot pass for the other probe's.
PLANTED = {"imec0": {"dead": [20, 60], "noise": [10], "out": list(range(32, 48))},
           "imec1": {"dead": [5, 75], "noise": [90], "out": list(range(40, 48))}}


def _on(channels) -> list[int]:
    """The electrodes those channels are on."""
    return sorted(channel + 384 * BANKS[channel] for channel in channels)


def _bad(stream: str) -> dict[str, list[int]]:
    """The electrodes that must be found bad on that probe, by label."""
    return {label: _on(channels) for label, channels in PLANTED[stream].items()}


def _write(directory: Path, stream: str, serial: str, bands=("ap", "lf"), **said) -> None:
    """The planted channels of that file's probe in place of the generator's four, on 96 sites of two banks."""
    planted = PLANTED[stream]
    (meta,) = directory.glob(f"*_{stream}.ap.meta")
    for band, rate_hz, bit_uv in (("ap", AP_HZ, AP_BIT_UV), ("lf", LF_HZ, LF_BIT_UV)):
        for old in directory.glob(f"*_{stream}.{band}.*"):
            old.unlink()
        if band in bands:
            write_band(directory, meta.name.removesuffix(".ap.meta"),
                       np.round(_planted(rate_hz, top=planted["out"], dead=planted["dead"], noisy=planted["noise"])
                                / bit_uv).astype(np.int16),
                       band, saved=np.arange(N), imDatPrb_sn=serial, imro=imro_1(banks=BANKS), **said)


def _put(key, serials, prefix, seq=1) -> None:
    put(key, [{"serial": serial, "insertion_number": number, "inserted_at": before_t0(key)}
              for number, serial in enumerate(serials, start=1)], seq=seq, prefix=prefix)


def _recorded(tmp_path_factory, probes=1, mutate=None):
    """`(key, serials)` of a landed session with that many probes, each with its planted channels."""
    session = new_animal().session()
    serials = [new_serial() for _ in range(probes)]

    def write(directory: Path) -> None:
        for number, serial in enumerate(serials):
            _write(directory, f"imec{number}", serial)
        if mutate is not None:
            mutate(directory)

    _recipe, key = _session(
        tmp_path_factory, write, subject=session.subject, session_id=session.session_id,
        session_datetime=session.session_datetime, runs=True, probe_serial=serials[0],
        extra_probes=[{"serial": serial} for serial in serials[1:]])
    return key, serials


def _no_lf(directory: Path) -> None:
    for path in directory.glob("*_imec0.lf.*"):
        path.unlink()


def _stimulated(tmp_path_factory):
    """A session of the Intan alone, with stimulation."""
    from wl_xsavefile.synth.recipe import BlockSpec, SyntheticTask

    session = new_animal().session()
    return land(tmp_path_factory, systems=("syncbox", "rhs"), subject=session.subject, session_id=session.session_id,
                session_datetime=session.session_datetime,
                blocks=(BlockSpec(task_type=SyntheticTask.RF_MAP, n_trials=5, trial_duration_s=3.0,
                                  stim_per_trial=2),))


def _place_by_hand(key, system: str) -> None:
    """The Intan's probe, which no stage can place yet."""
    from wl_xsavefile.schema import core, ephys

    serial, where = new_serial(), {**key, "insertion_number": 200}
    ephys.register_probe_type("NP1000")
    ephys.Probe.insert1({"probe_serial": serial, "probe_type": "NP1000"})
    ephys.ProbeInsertion.insert1({**where, "probe_serial": serial})
    ephys.SegmentConfig.insert1({
        **where, **(core.Segment & key & {"system": system}).fetch1("KEY"), "probe_type": "NP1000",
        "electrode_config_hash": ephys.register_electrode_config("NP1000", [0, 1, 2, 3])})


@pytest.fixture(scope="module")
def sessions(dj_conn, prefix, tmp_path_factory):
    """Each `(key, serials)`: one pass, which times it, its positions, and the pass that places its probes. Deleted
    when the module ends."""
    from wl_xsavefile import daemon
    from wl_xsavefile.schema import pipeline

    daemon.activate_all(prefix=prefix)
    made = {
        "two": _recorded(tmp_path_factory, probes=2), "sites": _recorded(tmp_path_factory, probes=2),
        "no_lf": _recorded(tmp_path_factory, mutate=_no_lf), "swapped": _recorded(tmp_path_factory, probes=2),
        "chosen": _recorded(tmp_path_factory), "gone": _recorded(tmp_path_factory),
        "intan": (_stimulated(tmp_path_factory), []),
    }
    passed(daemon, prefix, made["two"][0])
    for key, serials in made.values():
        if serials:
            _put(key, serials, prefix)
    _place_by_hand(made["intan"][0], "rhs")
    # The census has read this table, and then the file is another.
    (meta,) = _folder(made["sites"][0]).glob("*_imec0.ap.meta")
    text = meta.read_text()
    assert imro_1(banks=BANKS) in text
    meta.write_text(text.replace(imro_1(banks=BANKS), imro_1(banks=[1] * 384)))
    report = daemon.run_once(prefix=prefix)
    mine = [error for error in report["errors"] if any(key["subject"] in error for key, _serials in made.values())]
    assert not mine, mine
    yield made
    for key, _serials in made.values():
        (pipeline.Session & key).delete(prompt=False)


def _folder(key, system="spikeglx") -> Path:
    from wl_xsavefile.schema import ingest

    return Path((ingest.Ingestion & key).fetch1("session_dir")) / system


def _rows(key, **where) -> list[dict]:
    from wl_xsavefile.schema import ephys

    return (ephys.Preprocessing & key & where).to_dicts(order_by=("insertion_number", "band", "paramset_idx"))


def _by_label(row) -> dict[str, list[int]]:
    from wl_xsavefile.schema import ephys

    where = {name: row[name] for name in ephys.Preprocessing.primary_key}
    found: dict[str, list[int]] = {}
    for channel in (ephys.Preprocessing.Channel & where).to_dicts(order_by="electrode"):
        found.setdefault(channel["label"], []).append(channel["electrode"])
    return found


def _segment(key, number=1) -> dict:
    from wl_xsavefile.schema import ephys

    return (ephys.SegmentConfig & key & {"insertion_number": number}).fetch1("KEY")


def _pass(prefix, key):
    from wl_xsavefile import daemon

    return passed(daemon, prefix, key)


# -- what is recorded ------------------------------------------------------------------------------------------------


def test_both_bands_of_both_probes_have_their_planted_channels(sessions):
    """In the pass that placed the probes, not the one after."""
    from spikeinterface import __version__

    from wl_xsavefile.schema import ephys

    rows = _rows(sessions["two"][0])
    assert [(row["insertion_number"], row["band"], row["paramset_type"]) for row in rows] == [
        (number, band, f"preprocessing_{band}") for number in (1, 2) for band in ("ap", "lf")]
    for row in rows:
        planted, found = _bad(f"imec{row['insertion_number'] - 1}"), _by_label(row)
        assert len(found.pop("good")) == N - sum(map(len, planted.values()))
        assert found == planted
        assert (row["problem"], row["software"]) == ("", __version__)
        where = {name: row[name] for name in ephys.Preprocessing.primary_key}
        channels = (ephys.Preprocessing.Channel & where).to_dicts()
        assert sorted(c["electrode"] for c in channels if c["interpolated"]) == sorted(
            planted["dead"] + planted["noise"])
        assert not any(c["overridden"] for c in channels)


def test_a_probe_whose_sites_disagree_is_named_and_the_other_is_complete(sessions):
    first_ap, first_lf, second_ap, second_lf = _rows(sessions["sites"][0])
    for row in (first_ap, first_lf):
        assert "disagree with the database about their sites" in row["problem"] and _by_label(row) == {}
    for row in (second_ap, second_lf):
        assert row["problem"] == "" and _by_label(row)["dead"] == _bad("imec1")["dead"]


def test_a_probe_without_its_lf_file_has_its_ap_band(sessions):
    ap, lf = _rows(sessions["no_lf"][0])
    assert ap["problem"] == "" and _by_label(ap)["dead"] == _bad("imec0")["dead"]
    assert "the LF file is gone" in lf["problem"] and _by_label(lf) == {}


def test_a_stimulated_intan_session_is_named_and_has_no_channels(sessions):
    rows = _rows(sessions["intan"][0])
    assert [row["band"] for row in rows] == ["ap", "lf"]
    assert all("stimulated" in row["problem"] and _by_label(row) == {} for row in rows)


def test_a_long_problem_is_cut_to_its_column(choices, monkeypatch):
    """The server refuses a longer one, and the key would stand in `error` for good."""
    from wl_xsavefile.ephys import preprocessing
    from wl_xsavefile.schema import ephys

    chosen = ephys.choose_preprocessing(_segment(choices), "ap", {"labels": {4: "dead"}})
    said = "".join(f"{k} " for k in range(200))
    monkeypatch.setattr(preprocessing, "look", lambda *_args: (said, []))
    ephys.Preprocessing.populate(chosen)
    assert (ephys.Preprocessing & chosen).fetch1("problem") == said[:255]


def test_no_problem_names_a_folder_of_this_machine(sessions):
    problems = [(row["problem"], str(_folder(key).parent)) for key, _serials in sessions.values() for row in _rows(key)]
    assert not [problem for problem, folder in problems if folder in problem or "/" in problem]


def test_a_second_pass_adds_nothing(sessions, prefix):
    from wl_xsavefile.schema import ephys

    before = ephys.Preprocessing.keys()
    _pass(prefix, sessions["two"][0])
    assert ephys.Preprocessing.keys() == before


# -- a person's choice -----------------------------------------------------------------------------------------------


@pytest.fixture
def choices(sessions):
    """The session "chosen", as it was afterwards: no choice, and the default rows alone."""
    from wl_xsavefile.schema import ephys

    key, _serials = sessions["chosen"]
    yield key
    if chosen := (ephys.PreprocessingChoice & key).keys():
        (ephys.Preprocessing & chosen).delete(prompt=False)
        (ephys.PreprocessingChoice & chosen).delete(prompt=False)
        # The default set may have been among them.
        ephys.Preprocessing.populate(key)


def test_a_persons_label_gives_a_second_row_and_leaves_the_first(choices, prefix):
    from wl_xsavefile.schema import ephys

    segment = _segment(choices)
    before = _rows(choices)
    default = ephys.held_preprocessing(segment, "ap")
    chosen = ephys.choose_preprocessing(segment, "ap", {"labels": {7: "dead", 20: "good"}})
    # It holds from the moment it is made, though nothing has been found by it yet.
    assert ephys.held_preprocessing(segment, "ap") == chosen != default
    assert not ephys.Preprocessing & chosen
    _pass(prefix, choices)
    after = _rows(choices)
    assert [row for row in after if row["paramset_idx"] != chosen["paramset_idx"] or row["band"] == "lf"] == before
    (row,) = _rows(choices, **chosen)
    assert _by_label(row)["dead"] == _on([7, 60])
    overridden = (ephys.Preprocessing.Channel & chosen & "overridden").to_arrays("electrode").tolist()
    assert sorted(overridden) == _on([7, 20])
    assert ephys.held_preprocessing(segment, "lf")["paramset_type"] == "preprocessing_lf"


def test_the_choice_made_last_holds_and_not_the_newest_parameters(choices):
    """An older set chosen again, or the default, holds over one registered after it."""
    from wl_xsavefile.schema import ephys, paramset

    segment = _segment(choices)
    default = ephys.held_preprocessing(segment, "ap")
    first = ephys.choose_preprocessing(segment, "ap", {"labels": {1: "dead"}})
    second = ephys.choose_preprocessing(segment, "ap", {"labels": {2: "dead"}})
    assert second["paramset_idx"] > first["paramset_idx"]
    assert ephys.held_preprocessing(segment, "ap") == second
    assert ephys.choose_preprocessing(segment, "ap", {"labels": {1: "dead"}}) == first
    assert ephys.held_preprocessing(segment, "ap") == first
    assert ephys.choose_preprocessing(segment, "ap", {}) == default == ephys.held_preprocessing(segment, "ap")
    assert paramset.register("preprocessing_ap", {}) == default["paramset_idx"]


def test_a_label_for_a_channel_the_probe_lacks_is_its_rows_problem(choices, prefix):
    from wl_xsavefile.schema import ephys

    chosen = ephys.choose_preprocessing(_segment(choices), "ap", {"labels": {300: "dead"}})
    _pass(prefix, choices)
    (row,) = _rows(choices, **chosen)
    assert "label channel 300" in row["problem"] and _by_label(row) == {}
    with pytest.raises(ValueError, match="channel 300"):
        ephys.filtered_recording(chosen)


@pytest.mark.parametrize("mode", ["demux_cmr", "destripe", "local_cmr"])
def test_a_reference_that_is_not_built_is_refused_when_it_is_chosen(choices, mode):
    """The person is there to hear it. A row that said so would still say so when the reference is built."""
    from wl_xsavefile.ephys.params import NotBuilt
    from wl_xsavefile.schema import ephys, paramset

    before = ephys.held_preprocessing(_segment(choices), "ap")
    with pytest.raises(NotBuilt, match=mode):
        ephys.choose_preprocessing(_segment(choices), "ap", {"reference_mode": mode})
    assert not ephys.PreprocessingChoice & choices
    assert ephys.held_preprocessing(_segment(choices), "ap") == before
    # Chosen past that, as by hand in the table, it is a job that failed and never a row.
    where = {**before, "paramset_idx": paramset.register("preprocessing_ap", {"reference_mode": mode})}
    ephys.PreprocessingChoice.insert1({**where, "band": "ap", "chosen_at": datetime.datetime(2026, 1, 1)})
    with pytest.raises(NotBuilt, match=mode):
        ephys.Preprocessing.populate(where)
    assert not ephys.Preprocessing & where


def test_a_probe_with_no_good_channel_left_says_so(choices, prefix):
    from wl_xsavefile.schema import ephys

    chosen = ephys.choose_preprocessing(_segment(choices), "ap", {"labels": {c: "dead" for c in range(N)}})
    _pass(prefix, choices)
    (row,) = _rows(choices, **chosen)
    assert "none of the 96 channels is good" in row["problem"] and _by_label(row) == {}


def test_a_choice_for_the_other_band_is_refused(choices):
    import datajoint as dj

    from wl_xsavefile.schema import ephys

    default = ephys.held_preprocessing(_segment(choices), "ap")
    with pytest.raises(dj.DataJointError, match="not for the lf band"):
        ephys.PreprocessingChoice.insert1({**default, "band": "lf", "chosen_at": datetime.datetime(2026, 1, 1)})


def test_default_parameters_may_not_label_a_channel(sessions, monkeypatch):
    """They are for every probe."""
    from wl_xsavefile.schema import ephys

    monkeypatch.setattr(ephys, "checked", lambda paramset_type, params: {"labels": {3: "dead"}})
    with pytest.raises(ValueError, match="for every probe"):
        ephys.register_default_paramsets()


# -- the default parameters change ------------------------------------------------------------------------------------


def _other_defaults(monkeypatch) -> None:
    """A later version of this package, whose default sets are not the ones this module's sessions were looked at by."""
    from wl_xsavefile.ephys.params import checked
    from wl_xsavefile.schema import ephys

    monkeypatch.setattr(
        ephys, "checked", lambda paramset_type, params: checked(paramset_type, {"dead": -0.45, **params}))


def test_a_change_of_the_defaults_does_not_touch_a_session_looked_at(sessions, prefix, monkeypatch):
    """Its results stand on the first labels. Only a probe that was never looked at gets the new parameters."""
    from wl_xsavefile.schema import ephys

    key, gone = sessions["two"][0], sessions["gone"][0]
    segment = _segment(key)
    before, held = _rows(key), ephys.held_preprocessing(segment, "ap")
    old = ephys.held_preprocessing(_segment(gone), "ap")
    try:
        with monkeypatch.context() as patched:
            _other_defaults(patched)
            # Before the new sets are registered, and after.
            assert ephys.bands_waiting(key) == (0, 0) and ephys.held_preprocessing(segment, "ap") == held
            (ephys.Preprocessing & gone & {"band": "ap"}).delete(prompt=False)
            assert ephys.bands_waiting(gone) == (0, 1)
            _pass(prefix, key)
            assert _rows(key) == before
            assert ephys.bands_waiting(key) == (0, 0) and ephys.held_preprocessing(segment, "ap") == held
            new = ephys.held_preprocessing(_segment(gone), "ap")
            assert new["paramset_idx"] > old["paramset_idx"]
            assert [(row["band"], row["paramset_idx"]) for row in _rows(gone)] == [
                ("ap", new["paramset_idx"]), ("lf", ephys.held_preprocessing(_segment(gone), "lf")["paramset_idx"])]
            assert _by_label(_rows(gone)[0])["dead"] == _bad("imec0")["dead"]
        # The first made holds, though the older set is the default again and was used for this probe since.
        assert ephys.held_preprocessing(_segment(gone), "ap") == new
        assert ephys.choose_preprocessing(_segment(gone), "ap", {}) == old
        _pass(prefix, gone)
        assert ephys.held_preprocessing(_segment(gone), "ap") == old and len(_rows(gone, band="ap")) == 2
        (ephys.PreprocessingChoice & gone).delete(prompt=False)
        assert ephys.held_preprocessing(_segment(gone), "ap") == new
    finally:
        (ephys.PreprocessingChoice & gone).delete(prompt=False)
        (ephys.Preprocessing & gone).delete(prompt=False)
        ephys.Preprocessing.populate(gone)


def test_a_persons_own_row_does_not_stand_in_for_the_default(choices):
    """With the default's row gone and the choice too, the probe is owed one by the default set."""
    from wl_xsavefile.schema import ephys

    segment = _segment(choices)
    default = ephys.held_preprocessing(segment, "ap")
    chosen = ephys.choose_preprocessing(segment, "ap", {"labels": {6: "dead"}})
    ephys.Preprocessing.populate(chosen)
    (ephys.PreprocessingChoice & chosen).delete(prompt=False)
    (ephys.Preprocessing & default).delete(prompt=False)
    try:
        assert ephys.held_preprocessing(segment, "ap") == default and ephys.bands_waiting(choices) == (0, 1)
    finally:
        (ephys.Preprocessing & chosen).delete(prompt=False)
        ephys.Preprocessing.populate(choices)


# -- the filtered samples --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("band", ["ap", "lf"])
def test_the_filtered_recording_is_the_chains_by_the_stored_labels(sessions, band):
    from wl_xsavefile.ephys.chain import Labels, filtered
    from wl_xsavefile.ephys.params import MODELS
    from wl_xsavefile.ephys.reader import open_probe
    from wl_xsavefile.schema import ephys

    key, _serials = sessions["two"]
    held = ephys.held_preprocessing(_segment(key, 2), band)
    made = ephys.filtered_recording(held)
    raw = open_probe(_folder(key) / held["segment_id"], "imec1", band)
    label = np.full(N, "good", dtype=object)
    for name, channels in PLANTED["imec1"].items():
        label[channels] = name
    expected = filtered(raw, MODELS[held["paramset_type"]](), Labels(
        raw.channel_ids.tolist(), label.tolist(), np.isin(label, ["dead", "noise"]).tolist()))
    assert np.array_equal(made.get_traces(start_frame=1000, end_frame=3000),
                          expected.get_traces(start_frame=1000, end_frame=3000))


def test_the_filtered_recording_uses_the_rows_labels_and_finds_none_again(choices, prefix):
    from wl_xsavefile.schema import ephys

    segment = _segment(choices)
    by_default = ephys.filtered_recording(ephys.held_preprocessing(segment, "ap"))
    ephys.choose_preprocessing(segment, "ap", {"labels": {20: "good"}, "reference_mode": "none"})
    _pass(prefix, choices)
    chosen = ephys.filtered_recording(ephys.held_preprocessing(segment, "ap"))
    a, b = (made.get_traces(start_frame=30_000, end_frame=33_000)[:, 20] for made in (by_default, chosen))
    assert b.std() < 2 < a.std()


# -- files that are gone, and links that change ----------------------------------------------------------------------


@pytest.mark.parametrize("gone", ["folder", "ni", "ap_meta"])
def test_files_that_are_gone_are_waited_for_and_never_recorded(sessions, tmp_path, gone):
    from wl_xsavefile.schema import ephys

    key, _serials = sessions["gone"]
    row = _rows(key)[1]
    where = {name: row[name] for name in ephys.Preprocessing.primary_key}
    folder = _folder(key)
    # The LF file is gone with them: by itself that is a problem to record.
    _lf = [path.rename(tmp_path / path.name) for path in folder.glob("*_imec0.lf.*")]
    moved = {"folder": folder, "ni": next(folder.glob("*.nidq.bin")),
             "ap_meta": next(folder.glob("*_imec0.ap.meta"))}[gone]
    (ephys.Preprocessing & where).delete(prompt=False)
    moved.rename(tmp_path / "away")
    try:
        with pytest.raises(FileNotFoundError):
            ephys.Preprocessing.populate(where)
        assert not ephys.Preprocessing & where
    finally:
        (tmp_path / "away").rename(moved)
        for path in _lf:
            path.rename(folder / path.name)
        ephys.Preprocessing.populate(where)
    assert (ephys.Preprocessing & where).fetch1("problem") == ""


def test_a_fault_of_the_machine_leaves_no_row(sessions, monkeypatch):
    from wl_xsavefile.ephys import preprocessing
    from wl_xsavefile.schema import ephys

    key, _serials = sessions["gone"]
    row = _rows(key)[0]
    where = {name: row[name] for name in ephys.Preprocessing.primary_key}
    (ephys.Preprocessing & where).delete(prompt=False)

    def full(*_args):
        raise OSError(errno.EMFILE, "Too many open files")

    with monkeypatch.context() as patched:
        patched.setattr(preprocessing, "open_probe", full)
        with pytest.raises(OSError, match="Too many"):
            ephys.Preprocessing.populate(where)
    assert not ephys.Preprocessing & where
    ephys.Preprocessing.populate(where)
    assert ephys.Preprocessing & where


def test_a_freed_session_is_skipped_and_looked_at_when_it_is_back(sessions, prefix):
    from tests.schema.test_daemon_skips_freed_sessions import _freed, _restored
    from wl_xsavefile.schema import archive, ephys

    key, _serials = sessions["gone"]
    (ephys.Preprocessing & key).delete(prompt=False)
    _freed(key, 10, prefix)
    try:
        _pass(prefix, key)
        assert _rows(key) == []
        _restored(key, 11, prefix)
        _pass(prefix, key)
        assert [row["problem"] for row in _rows(key)] == ["", ""]
    finally:
        for table in (archive.ScratchRehydration, archive.ScratchReclamation):
            (table & key).delete(prompt=False)


def test_two_probes_corrected_for_each_other_are_looked_at_again(sessions, prefix):
    """They have the same sites, so nothing of `SegmentConfig` changes: what was found is the other probe's. Each
    insertion then has the labels of the probe that is in it, whose file has the other's number."""
    from wl_xsavefile.schema import ephys

    key, (first, second) = sessions["swapped"]

    def dead() -> list:
        return [(row["insertion_number"], row["band"], _by_label(row)["dead"]) for row in _rows(key)]

    by_file = [_bad(stream)["dead"] for stream in ("imec0", "imec1")]
    assert dead() == [(number, band, by_file[number - 1]) for number in (1, 2) for band in ("ap", "lf")]
    configs = (ephys.SegmentConfig & key).to_dicts(order_by="insertion_number")
    _put(key, [second, first], prefix, seq=2)
    _pass(prefix, key)
    assert (ephys.SegmentConfig & key).to_dicts(order_by="insertion_number") == configs
    assert (ephys.ProbeInsertion & key).to_arrays("probe_serial", order_by="insertion_number").tolist() == [second, first]
    assert dead() == [(number, band, by_file[2 - number]) for number in (1, 2) for band in ("ap", "lf")]


def test_a_link_taken_back_takes_what_was_found_with_it(sessions, prefix):
    from wl_xsavefile.schema import ephys

    key, serials = sessions["swapped"]
    # The second probe's place is now given to a serial that no file names.
    _put(key, [serials[0], new_serial()], prefix, seq=3)
    _pass(prefix, key)
    assert {row["insertion_number"] for row in _rows(key)} == {1}
    assert (ephys.ProbeInsertion & key).to_arrays("insertion_number").tolist() == [1]
    # Freeing scratch does not wait for the probe that has no place now, and the person who frees it is told.
    left = _condition(key, prefix)
    assert left.passed and f"probe {serials[1]} (imec1) of " in left.detail and serials[0] not in left.detail


def test_a_file_that_leaves_an_insertion_takes_what_was_found_with_it(sessions, prefix):
    """As when the time the probe went in is corrected to after the file. The insertion and its probe stay."""
    from wl_xsavefile.schema import ephys

    key, (serial,) = sessions["gone"]
    where = {**key, "insertion_number": 1}

    def rows() -> list[dict]:
        return [{name: value for name, value in row.items() if name != "looked_at"} for row in _rows(key)]

    before = rows()
    assert ephys._link(where, serial, None, {}) == 1
    assert _rows(key) == [] and ephys.ProbeInsertion & where and not ephys.SegmentConfig & where
    _pass(prefix, key)
    assert rows() == before


def test_a_persons_choice_stops_a_correction_until_it_is_deleted(sessions, prefix):
    from wl_xsavefile import daemon
    from wl_xsavefile.schema import ephys

    key, (serial, *_rest) = sessions["no_lf"]
    chosen = ephys.choose_preprocessing(_segment(key), "ap", {"labels": {1: "dead"}})
    _pass(prefix, key)
    before = _rows(key)
    _put(key, [new_serial()], prefix, seq=2)
    errors = [error for error in daemon.run_once(prefix=prefix)["errors"] if key["subject"] in error]
    assert len(errors) == 1 and "link_insertions" in errors[0] and "PreprocessingChoice" in errors[0]
    assert (ephys.ProbeInsertion & key).fetch1("probe_serial") == serial and _rows(key) == before
    (ephys.PreprocessingChoice & chosen).delete(prompt=False)
    _pass(prefix, key)
    assert _rows(key) == [] and not ephys.ProbeInsertion & key


# -- jobs that failed ------------------------------------------------------------------------------------------------


@contextlib.contextmanager
def _standing(errors: dict, minutes: int = 0):
    """A job in `error` in each table of `errors`, `{table: (key, message)}`, for `minutes` already."""
    for table, (key, message) in errors.items():
        (table.jobs & key).delete_quick()
        table.jobs.insert1({**key, "status": "error", "priority": 5, "error_message": message})
        _age(table, key, minutes)
    try:
        yield
    finally:
        for table, (key, _message) in errors.items():
            (table.jobs & key).delete_quick()


def _age(table, key, minutes: int) -> None:
    """The failures of `table` under `key` were that long ago, by the server's clock."""
    import datajoint as dj

    now = dj.conn().query("SELECT CURRENT_TIMESTAMP(3)").fetchone()[0]
    for row in (table.jobs.errors & key).proj().to_dicts():
        table.jobs.update1({**row, "completed_time": now - datetime.timedelta(minutes=minutes)})


def _status(table, key) -> list[str]:
    return (table.jobs & key).to_arrays("status").tolist()


def _made_again(table, key) -> None:
    """The session as the other tests expect it, whatever this one came to."""
    (table.jobs & key).delete_quick()
    table.populate(key)


@pytest.mark.parametrize("which", ["Preprocessing", "ProbeClock"])
def test_a_fault_that_passes_costs_an_hour_and_not_the_probe(sessions, prefix, monkeypatch, which):
    from wl_xsavefile import daemon
    from wl_xsavefile.ephys import preprocessing, spikeglx_probes
    from wl_xsavefile.schema import ephys

    key, _serials = sessions["gone"]
    table = getattr(ephys, which)
    n_rows = len(table & key)
    (table & key).delete(prompt=False)

    def errors() -> list[str]:
        return [error for error in daemon.run_once(prefix=prefix)["errors"] if key["subject"] in error]

    def fault(*_args, **_kwargs):
        raise OSError(errno.EIO, "Input/output error")

    try:
        with monkeypatch.context() as patched:
            patched.setattr(preprocessing, "open_probe", fault)
            patched.setattr(spikeglx_probes, "fit_probe_clock", fault)
            said = errors()
        assert len(said) == n_rows > 0 and all(which in error and "Input/output" in error for error in said)
        # The disk is well again. Within the hour the key is left alone.
        _age(table, key, 58)
        assert errors() == [] and not table & key and set(_status(table, key)) == {"error"}
        _age(table, key, 61)
        assert errors() == [] and len(table & key) == n_rows and _status(table, key) == []
    finally:
        _made_again(table, key)


def test_only_a_fault_of_the_machine_is_tried_again_and_only_in_the_two_tables(sessions):
    """By the class of the error, as DataJoint stored it, and not by a word somewhere in its text."""
    from wl_xsavefile import daemon
    from wl_xsavefile.schema import ephys, timebase

    key = sessions["two"][0]
    changed = "DataJointError: Referential integrity failed! The `make_fetch` data has changed"
    session = (timebase.TimingProvenance & key).fetch1("KEY")
    for message, again in (
            ("OSError: [Errno 5] Input/output error: '/a/b'", True), ("FileNotFoundError: /a/b gone", True),
            ("PermissionError", True), (changed, True),
            ("RuntimeError: OSError: [Errno 5] Input/output error", False), ("ValueError: FileNotFoundError", False),
            ("DataJointError: another", False), ("IntegrityError: " + changed, False), ("", False)):
        planted = {ephys.Preprocessing: ((ephys.Preprocessing & key).keys(limit=1)[0], message),
                   ephys.ProbeClock: ((ephys.ProbeClock & key).keys(limit=1)[0], message),
                   timebase.TimingProvenance: (session, message)}
        with _standing(planted, minutes=3 * 24 * 60):
            daemon.retry_passing_faults()
            assert [_status(table, where) for table, (where, _message) in planted.items()] == [
                ["pending" if again else "error"]] * 2 + [["error"]], message


def test_a_file_gone_for_good_is_told_once_and_costs_an_hourly_look(sessions, prefix, tmp_path, monkeypatch, caplog):
    """The daily report names it as long as it stands. The daemon's log does not repeat it with every try."""
    from wl_xsavefile import daemon
    from wl_xsavefile.ephys import preprocessing
    from wl_xsavefile.schema import ephys

    key, _serials = sessions["gone"]
    folder = _folder(key)
    n_rows = len(_rows(key))
    (ephys.Preprocessing & key).delete(prompt=False)
    tries = []

    def passed_with(look=preprocessing.look) -> tuple[int, int, int]:
        """How often a pass looked at this session, spoke of it, and logged of it."""
        tries.clear()
        caplog.clear()
        with monkeypatch.context() as patched:
            patched.setattr(preprocessing, "look", lambda run, *args: tries.append(run) or look(run, *args))
            said = daemon.run_once(prefix=prefix)["errors"]
        return (sum(folder in run.parents for run in tries), sum(key["subject"] in error for error in said),
                sum(str(folder.parent) in record.getMessage() for record in caplog.records))

    folder.rename(tmp_path / "away")
    try:
        assert passed_with() == (n_rows, n_rows, n_rows) != (0, 0, 0)
        assert passed_with() == (0, 0, 0)
        _age(ephys.Preprocessing, key, 61)
        assert passed_with() == (n_rows, 0, 0)
        assert passed_with() == (0, 0, 0)
        assert set(_status(ephys.Preprocessing, key)) == {"error"}
        # Another fault is news.
        _age(ephys.Preprocessing, key, 61)
        assert passed_with(_refused) == (n_rows, n_rows, 0)
    finally:
        (tmp_path / "away").rename(folder)
        _made_again(ephys.Preprocessing, key)


def _refused(*_args):
    raise PermissionError(errno.EACCES, "Permission denied")


def test_the_daily_report_names_every_job_that_failed(sessions, prefix, tmp_path, tmp_path_factory, monkeypatch):
    """Of every table the daemon fills, the first and the last among them, until the row is made or cannot be."""
    from tests.positions import land
    from wl_xsavefile.cli import report
    from wl_xsavefile.schema import ephys, timebase

    key = sessions["gone"][0]
    done = _rows(key)[0]
    (ephys.Preprocessing & key).delete(prompt=False)
    new = new_animal().session()
    fresh = land(tmp_path_factory, systems=("syncbox",), subject=new.subject, session_id=new.session_id,
                 session_datetime=new.session_datetime)
    probe = {name: done[name] for name in ephys.Preprocessing.primary_key}
    folder = _folder(key)
    computed = (ephys.ProbeClock & sessions["two"][0]).keys(limit=1)[0]
    planted = {
        timebase.SessionClock: (fresh, f"RuntimeError: {folder.parent}/a b/nidq.bin and '/Volumes/a disk/x/one.bin' "
                                       "and (/etc/two.bin) broke, Input/output\nTraceback: line two"),
        timebase.TimingProvenance: (fresh, "KeyError: " + "long " * 200),
        ephys.Preprocessing: (probe, f"FileNotFoundError: {folder}: run.meta gone"),
        ephys.ProbeClock: (computed, "ValueError: done since"),
    }

    def section() -> list[str]:
        text = report.build_report(tmp_path, prefix=prefix)
        (found,) = [part for part in text.split("\n## ") if part.startswith("Jobs that failed")]
        return found.splitlines()

    try:
        with _standing(planted):
            heading, *lines = section()
            clock, = [line for line in lines if "SessionClock" in line]
            timing, = [line for line in lines if "TimingProvenance" in line]
            filters, = [line for line in lines if "Preprocessing" in line and key["subject"] in line]
            assert fresh["subject"] in clock and "RuntimeError" in clock and "Input/output" in clock
            assert "nidq.bin" in clock and "one.bin" in clock and "two.bin" in clock and "line two" not in clock
            assert not any(part in clock for part in (str(folder.parent.parent), "Volumes", "a disk", "/etc"))
            assert "KeyError: long" in timing and len(timing) < 400
            assert "gone" in filters and "insertion_number 1" in filters and str(folder.parent) not in filters
            # A row that is there now is owed no longer.
            assert "done since" not in "".join(lines)
            n = int(heading.rpartition(" ")[2])
            assert n == len([line for line in lines if line.startswith("- `")]) >= 3
            monkeypatch.setattr(report, "_FAILED_SHOWN", 1)
            heading, *lines = section()
            assert int(heading.rpartition(" ")[2]) == n and len([line for line in lines if line.startswith("- `")]) == 1
            assert f"- and {n - 1} more" in lines
    finally:
        from wl_xsavefile.schema import pipeline

        (pipeline.Session & fresh).delete(prompt=False)
        ephys.Preprocessing.populate(key)


# -- who waits for it, and who hears of it ----------------------------------------------------------------------------


def _condition(key, prefix):
    from wl_xsavefile.archive.reclaim import reclaim_conditions

    (found,) = [one for one in reclaim_conditions(key, 0, prefix=prefix).conditions
                if one.name == "bad_channels_looked_for"]
    return found


def test_freeing_scratch_waits_until_the_channels_were_looked_at(sessions, prefix):
    from wl_xsavefile.schema import ephys

    key, _serials = sessions["gone"]
    # A row with a problem is done: no wait would change it.
    for done in (key, sessions["sites"][0]):
        assert (_condition(done, prefix).passed, _condition(done, prefix).detail) == (True, "")
    owed = (ephys.Preprocessing & key).keys(order_by="paramset_type")
    (ephys.Preprocessing & owed).delete(prompt=False)
    waits = _condition(key, prefix)
    assert (waits.passed, waits.overridable) == (False, True) and "2 not yet run" in waits.detail
    assert "failed" not in waits.detail
    with _standing({ephys.Preprocessing: (owed[0], "ValueError: no")}):
        assert "1 failed, 1 not yet run" in _condition(key, prefix).detail
        # A job that failed is waited for as much as one not run.
        ephys.Preprocessing.populate(owed[1])
        waits = _condition(key, prefix)
        assert not waits.passed and waits.detail.endswith("bands: 1 failed")
    ephys.Preprocessing.populate(key)
    assert _condition(key, prefix).passed


def test_the_daily_report_names_each_problem_that_holds(sessions, choices, prefix, tmp_path, monkeypatch):
    from wl_xsavefile.cli.report import build_report
    from wl_xsavefile.schema import ephys, ingest

    now = datetime.datetime(2024, 7, 1, 12, tzinfo=datetime.UTC)
    for key, _serials in sessions.values():
        ingest.Ingestion.update1({**key, "ingested_at": datetime.datetime(2024, 6, 28)})

    def lines(name, at=now):
        text = build_report(tmp_path, prefix=prefix, now=at)
        (found,) = [part for part in text.split("\n## ") if part.startswith("Probes that cannot be filtered")]
        return [line for line in found.splitlines() if f"`{sessions[name][0]['subject']}`" in line]

    ap, lf = lines("sites")
    assert sessions["sites"][1][0] in ap and "insertion 1" in ap and "ap band" in ap and "sites" in ap
    assert "lf band" in lf
    assert lines("two") == [] and len(lines("intan")) == 2
    assert lines("sites", now + datetime.timedelta(days=7)) == []
    # A choice that cannot be used is named, and no longer once another holds.
    ephys.choose_preprocessing(_segment(choices), "ap", {"labels": {300: "dead"}})
    _pass(prefix, choices)
    (line,) = lines("chosen")
    assert "label channel 300" in line
    ephys.choose_preprocessing(_segment(choices), "ap", {})
    assert lines("chosen") == []
    # This host's daemon has not yet run since the default parameters changed.
    _other_defaults(monkeypatch)
    assert len(lines("sites")) == 2
