"""`ephys/reader.py`: a landed recording opens in microvolts, each channel on the site it recorded (design specs
`2026-08-26-phase-2b2-reader-and-chain-design.md` section 4 and `2026-12-25-neural-signals-design.md` section 2)."""

from __future__ import annotations

import shutil
import subprocess
import sys

import numpy as np
import pytest

from tests.ephys.recorded_run import (
    AP_BIT_UV,
    LF_BIT_UV,
    N_READOUT,
    NP2_BIT_UV,
    imro_1,
    imro_2013,
    write_band,
    write_run,
)
from wl_xsavefile.ephys.geometry import electrode_rows
from wl_xsavefile.ephys.reader import SitesDisagree, Unreadable, check_sites, open_intan, open_probe, stimulated

BITS = np.random.default_rng(3).integers(-200, 200, (3000, N_READOUT))


def _planted(uv: float, bit_uv: float, channel: int, n: int = 3000, n_channels: int = N_READOUT) -> np.ndarray:
    """A step of `uv` at sample 1000 on one column, and nothing else."""
    bits = np.zeros((n, n_channels), dtype=np.int16)
    bits[1000:, channel] = round(uv / bit_uv)
    return bits


def _rows(part: str, electrodes) -> list[dict]:
    rows = electrode_rows(part)
    return [rows[e] for e in electrodes]


# -- microvolts ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("band", ["ap", "lf"])
def test_a_step_of_100_uv_reads_as_100_uv_on_its_own_channel(tmp_path, band):
    """The two bands have gains of their own: the AP file's gain on the LF file would halve it."""
    nidq = write_run(tmp_path, _planted(100, AP_BIT_UV, 37), lf_bits=_planted(100, LF_BIT_UV, 37))
    recording = open_probe(nidq, "imec0", band)
    traces = recording.get_traces()
    assert traces.dtype == np.float32 and traces.shape == (3000, N_READOUT)
    assert recording.get_sampling_frequency() == (30000 if band == "ap" else 2500)
    step = traces[1000:].mean(axis=0) - traces[:1000].mean(axis=0)
    assert step[37] == pytest.approx(100, abs=LF_BIT_UV)
    assert np.flatnonzero(step).tolist() == [37]
    # What another reader of the recording scales it by, itself included: nothing twice.
    np.testing.assert_array_equal(recording.get_traces(return_in_uV=True), traces)


def test_every_channel_has_its_own_gain_when_a_part_is_saved(tmp_path):
    """SpikeInterface 0.105.4 takes the first gains of the table, not the saved channels' own."""
    gains = [500] * N_READOUT
    gains[200] = 1000
    saved = np.arange(100, 300)
    bits = np.full((3000, 200), 10)
    recording = open_probe(write_run(tmp_path, bits, saved=saved, imro=imro_1(ap_gains=gains)), "imec0", "ap")
    expected = np.where(saved == 200, AP_BIT_UV / 2, AP_BIT_UV) * 10
    np.testing.assert_allclose(recording.get_traces()[0], expected, rtol=1e-5)


def test_a_neuropixels_2_is_scaled_by_its_own_range_and_gives_its_wide_band_for_lf(tmp_path):
    sites = [(c % 4, c // 4) for c in range(N_READOUT)]
    nidq = write_run(tmp_path, _planted(100, NP2_BIT_UV, 5), part="NP2013", imro=imro_2013(sites))
    for band in ("ap", "lf"):
        recording = open_probe(nidq, "imec0", band)
        assert recording.get_sampling_frequency() == 30000
        assert recording.get_traces()[-1, 5] == pytest.approx(100, abs=NP2_BIT_UV)
    # Sixteen channels share a converter, read one after the other, and no LF one after them.
    assert np.unique(recording.get_property("inter_sample_shift")).tolist() == (np.arange(16) / 16).tolist()
    # Four shanks: the electrode's number runs on over them, as `ProbeType.Electrode`'s does.
    check_sites(recording, _rows("NP2013", [shank * 1280 + site for shank, site in sites]))


def test_neuropixels_1_with_its_lf_file_gone_is_not_read_from_the_ap_band(tmp_path):
    """The AP band of a Neuropixels 1.0 has its low frequencies filtered out by the probe."""
    with pytest.raises(Unreadable, match="LF file"):
        open_probe(write_run(tmp_path, BITS), "imec0", "lf")


# -- the right electrodes --------------------------------------------------------------------------------------------


def test_383_of_384_saved_channels_keep_their_electrodes(tmp_path):
    saved = np.delete(np.arange(N_READOUT), 17)
    bits = np.tile(saved, (3000, 1))
    nidq = write_run(tmp_path, bits, lf_bits=bits, saved=saved, imro=imro_1(banks=[1] * N_READOUT))
    for band, bit_uv in (("ap", AP_BIT_UV), ("lf", LF_BIT_UV)):
        recording = open_probe(nidq, "imec0", band)
        # Each sample holds its channel's number, so the site is checked against the signal and not the header.
        in_the_file = np.rint(recording.get_traces()[0] / bit_uv).astype(int)
        np.testing.assert_array_equal(recording.get_property("electrode"), in_the_file + 384)
        np.testing.assert_array_equal(recording.get_property("channel"), in_the_file)
        assert recording.channel_ids[17] == f"{band.upper()}18"
        rows = _rows("NP1000", in_the_file + 384)
        np.testing.assert_array_equal(recording.get_channel_locations(), [[r["x_coord"], r["y_coord"]] for r in rows])
        check_sites(recording, rows[::-1])  # whatever order the database gives
        # Channel 18 is read tenth by its converter, whichever column of the file it is in.
        whole = open_probe(write_run(tmp_path / f"whole_{band}", BITS, lf_bits=BITS), "imec0", band)
        np.testing.assert_array_equal(recording.get_property("inter_sample_shift"),
                                      whole.get_property("inter_sample_shift")[saved])


def test_sites_from_several_banks_stay_on_their_channels(tmp_path):
    """The electrodes are then in another order than the channels."""
    banks = [1 if c < 10 else 0 for c in range(N_READOUT)]
    recording = open_probe(write_run(tmp_path, BITS, imro=imro_1(banks=banks)), "imec0", "ap")
    assert recording.get_property("electrode")[:12].tolist() == [*range(384, 394), 10, 11]
    np.testing.assert_allclose(recording.get_traces(), BITS * AP_BIT_UV, rtol=1e-5)


def test_a_changed_table_raises_and_names_the_channel(tmp_path):
    banks = [0] * N_READOUT
    banks[40] = banks[90] = 1
    recording = open_probe(write_run(tmp_path, BITS, imro=imro_1(banks=banks)), "imec0", "ap")
    with pytest.raises(SitesDisagree, match=r"2 of 384 channels.*AP40.*electrode 424"):
        check_sites(recording, _rows("NP1000", range(N_READOUT)))


@pytest.mark.parametrize("column", ["shank", "shank_col", "shank_row"])
def test_a_site_that_moved_raises(tmp_path, column):
    recording = open_probe(write_run(tmp_path, BITS), "imec0", "ap")
    rows = [dict(row) for row in _rows("NP1000", range(N_READOUT))]
    check_sites(recording, rows)
    rows[7][column] += 1
    with pytest.raises(SitesDisagree, match=r"1 of 384 channels.*AP7\b.*electrode 7\b"):
        check_sites(recording, rows)


def test_an_electrode_that_was_not_recorded_raises(tmp_path):
    saved = np.delete(np.arange(N_READOUT), 17)
    recording = open_probe(write_run(tmp_path, BITS[:, saved], saved=saved), "imec0", "ap")
    with pytest.raises(SitesDisagree, match=r"electrode 17\b"):
        check_sites(recording, _rows("NP1000", range(N_READOUT)))


def test_two_runs_in_one_folder_are_two_recordings(tmp_path):
    """SpikeInterface's folder reader makes one recording of them, with the first run's sites on both."""
    first = write_run(tmp_path, BITS)
    second = write_run(tmp_path, BITS[:2000], stem="run_g1_t0", imro=imro_1(banks=[1] * N_READOUT))
    for nidq, n, electrode in ((first, 3000, 0), (second, 2000, 384)):
        recording = open_probe(nidq, "imec0", "ap")
        assert recording.get_num_segments() == 1 and recording.get_num_samples() == n
        assert recording.get_property("electrode")[0] == electrode


@pytest.mark.parametrize(("part", "type_code"), [("NP1000", 0), ("NP1032", 1030)])
@pytest.mark.parametrize("band", ["ap", "lf"])
def test_an_ordinary_run_is_read_as_spikeinterface_reads_it(tmp_path, part, type_code, band):
    """Its own SpikeGLX reader as the check of what is worked out here: scale, places, sample times, order. The LF
    band's sample times are the exception: a thirteenth is a step of the AP band's clock."""
    from spikeinterface.extractors import read_spikeglx

    nidq = write_run(tmp_path, BITS, lf_bits=BITS, part=part, imro=imro_1(type_code=type_code))
    ours, theirs = open_probe(nidq, "imec0", band), read_spikeglx(tmp_path, stream_id=f"imec0.{band}")
    np.testing.assert_allclose(ours.get_traces(), theirs.get_traces(return_in_uV=True), rtol=1e-6)
    np.testing.assert_array_equal(ours.get_channel_locations(), theirs.get_channel_locations())
    steps = 13 if band == "ap" else 12
    np.testing.assert_allclose(ours.get_property("inter_sample_shift") * steps,
                               theirs.get_property("inter_sample_shift") * 13, atol=1e-9)
    assert np.ptp(ours.get_property("inter_sample_shift")) == pytest.approx(11 / steps)


@pytest.mark.parametrize("layout", ["flat", "folders"])
def test_a_generated_session_opens_with_the_sites_its_recipe_recorded(tmp_path, layout):
    from wl_xsavefile.synth.recipe import CI_RECIPE
    from wl_xsavefile.synth.session import generate_session

    recipe = CI_RECIPE.model_copy(update={"probe_part_number": "NP1032", "probe_bank": 2, "n_ap_channels": 24})
    generate_session(tmp_path / "s", recipe)
    (nidq,) = (tmp_path / "s").rglob("*.nidq.bin")
    if layout == "folders":
        # SpikeGLX's own: each probe in a folder beside the NI's files.
        run = tmp_path / "run_g0"
        (run / "run_g0_imec0").mkdir(parents=True)
        for path in nidq.parent.glob("*imec0*"):
            shutil.copy(path, run / "run_g0_imec0" / path.name.replace(f"{recipe.session_id}_", "run_g0_t0."))
        nidq = run / "run_g0_t0.nidq.bin"
        nidq.touch()
    for band in ("ap", "lf"):
        check_sites(open_probe(nidq, "imec0", band), recipe.recorded_sites())


def test_the_synthetic_lf_band_is_the_height_it_was_planted_at(tmp_path):
    from wl_xsavefile.synth.recipe import SPATIAL_RECIPE
    from wl_xsavefile.synth.session import generate_session
    from wl_xsavefile.synth.spikeglx import LFP_FREQ_HZ, LFP_UV

    generate_session(tmp_path, SPATIAL_RECIPE)
    (nidq,) = tmp_path.rglob("*.nidq.bin")
    lf = open_probe(nidq, "imec0", "lf").get_traces()
    wave = np.exp(-2j * np.pi * LFP_FREQ_HZ * np.arange(len(lf)) / 2500)
    # The lowest site has all of the field, which turns over up the shank.
    assert 2 * abs(np.mean(lf[:, 0] * wave)) == pytest.approx(LFP_UV, rel=0.05)


# -- what cannot be read ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("bytes_off", [1, 2, 2 * (N_READOUT + 1)])
@pytest.mark.parametrize("band", ["ap", "lf"])
def test_a_file_cut_short_is_unreadable(tmp_path, band, bytes_off):
    """The last is cut at a whole sample, which only the size its .meta gives can show."""
    nidq = write_run(tmp_path, BITS, lf_bits=BITS)
    path = tmp_path / f"run_g0_t0.imec0.{band}.bin"
    with path.open("r+b") as handle:
        handle.truncate(path.stat().st_size - bytes_off)
    with pytest.raises(Unreadable, match=path.name) as caught:
        open_probe(nidq, "imec0", band)
    assert str(tmp_path) not in str(caught.value)


@pytest.mark.parametrize(("edits", "says"), [
    ({"imSampRate": None}, "imSampRate"), ({"imMaxInt": None}, "imMaxInt"), ({"imAiRangeMax": "x"}, "imAiRangeMax"),
    ({"imDatPrb_pn": None}, "part number"), ({"imDatPrb_pn": "NP9999"}, "NP9999"), ({"~imroTbl": None}, "imroTbl"),
    ({"~imroTbl": "(0,384)(0 0 0 500 250 1)"}, "gives sites for 1 of"), ({"snsApLfSy": "383,1,1"}, "snsApLfSy"),
    ({"snsSaveChanSubset": "1:384,768"}, "snsSaveChanSubset"),
    ({"snsSaveChanSubset": "0:382,768"}, "snsSaveChanSubset"),
    ({"snsSaveChanSubset": "0:x"}, "snsSaveChanSubset"),
    # The table's rows are taken in the channels' order, so one in another order would put sites on the wrong channels.
    ({"~imroTbl": imro_1().replace("(0 0 0", "(x 0 0").replace("(1 0 0", "(0 0 0").replace("(x 0 0", "(1 0 0")},
     "order"),
    ({"~imroTbl": imro_1(ap_gains=[0] * N_READOUT)}, "gain")])
def test_a_header_that_does_not_hold_is_unreadable_and_says_why(tmp_path, edits, says):
    with pytest.raises(Unreadable, match=says):
        open_probe(write_run(tmp_path, BITS, **edits), "imec0", "ap")


def test_files_that_are_gone(tmp_path):
    """As `fit_probe_clock`: a .bin gone from beside its .meta is that probe's fault, a .meta gone is the folder's."""
    nidq = write_run(tmp_path, BITS)
    with pytest.raises(FileNotFoundError):
        open_probe(nidq, "imec1", "ap")
    (tmp_path / "run_g0_t0.imec0.ap.bin").unlink()
    with pytest.raises(Unreadable, match="missing"):
        open_probe(nidq, "imec0", "ap")


def test_an_lf_file_with_fewer_channels_than_the_ap_file_keeps_its_own(tmp_path):
    """The two are chosen apart, so the AP file's saved channels say nothing of the LF file's."""
    nidq = write_run(tmp_path, BITS)
    saved = np.arange(50, 100)
    write_band(tmp_path, "run_g0_t0.imec0", np.tile(saved, (1000, 1)), band="lf", saved=saved)
    recording = open_probe(nidq, "imec0", "lf")
    np.testing.assert_array_equal(recording.get_property("electrode"), saved)
    np.testing.assert_allclose(recording.get_traces()[0], saved * LF_BIT_UV, rtol=1e-5)
    check_sites(recording, _rows("NP1000", saved))


def test_an_lf_channel_the_ap_file_did_not_save_has_no_site(tmp_path):
    """The table is in both headers, but a site is placed by the AP one's."""
    nidq = write_run(tmp_path, BITS[:, :100], saved=np.arange(100))
    write_band(tmp_path, "run_g0_t0.imec0", BITS[:, :101], band="lf", saved=np.arange(101))
    with pytest.raises(Unreadable, match="LF100"):
        open_probe(nidq, "imec0", "lf")


# -- Intan -----------------------------------------------------------------------------------------------------------


@pytest.fixture
def rhs(tmp_path):
    from wl_xsavefile.synth.recipe import STIM_RECIPE
    from wl_xsavefile.synth.rhs import write_rhs
    from wl_xsavefile.synth.timeline import build_timeline

    return write_rhs(tmp_path, STIM_RECIPE, build_timeline(STIM_RECIPE))


def test_an_intan_recording_opens_in_microvolts(rhs):
    from spikeinterface.extractors import read_intan

    bits = np.fromfile(rhs / "amplifier.dat", dtype="<i2").reshape(-1, 4)
    bits[1000:2000, 2] = round(100 / 0.195)
    bits[:1000] = 0
    bits.tofile(rhs / "amplifier.dat")
    recording = open_intan(rhs)
    traces = recording.get_traces()
    assert traces.dtype == np.float32 and recording.get_sampling_frequency() == 30000
    np.testing.assert_allclose(traces[1500, 2] - traces[500, 2], 100, atol=0.195)
    theirs = read_intan(rhs / "info.rhs", stream_name="RHS2000 amplifier channel")
    np.testing.assert_allclose(traces, theirs.get_traces(return_in_uV=True), rtol=1e-6)
    assert recording.channel_ids.tolist() == theirs.channel_ids.tolist()
    assert recording.get_property("channel").tolist() == [0, 1, 2, 3]
    # Nothing in an Intan recording says where its electrodes are, and nothing here makes it up.
    assert not recording.has_channel_location()


@pytest.mark.parametrize("name", ["amplifier.dat", "time.dat"])
@pytest.mark.parametrize("bytes_off", [1, 8])
def test_an_intan_file_cut_short_is_unreadable(rhs, name, bytes_off):
    with (rhs / name).open("r+b") as handle:
        handle.truncate((rhs / name).stat().st_size - bytes_off)
    with pytest.raises(Unreadable, match=name):
        open_intan(rhs)


def test_an_intan_recording_with_samples_missing_is_unreadable(rhs, monkeypatch):
    """The gap is where two pieces of the file meet, which each piece alone does not show."""
    from wl_xsavefile.ephys import reader

    monkeypatch.setattr(reader, "TIME_CHUNK", 1000)
    open_intan(rhs)
    time = np.fromfile(rhs / "time.dat", dtype="<i4")
    time[3000:] += 5
    time.tofile(rhs / "time.dat")
    with pytest.raises(Unreadable, match="sample 3000"):
        open_intan(rhs)


@pytest.mark.parametrize("name", ["info.rhs", "amplifier.dat", "time.dat"])
def test_an_intan_file_that_is_gone(rhs, name):
    (rhs / name).unlink()
    with pytest.raises(FileNotFoundError if name == "info.rhs" else Unreadable, match=name):
        open_intan(rhs)


def test_an_intan_header_that_is_none_is_unreadable(rhs):
    (rhs / "info.rhs").write_bytes(b"not a header at all")
    with pytest.raises(Unreadable, match="info.rhs"):
        open_intan(rhs)


def test_whether_an_intan_stimulated_is_read_from_its_currents(rhs, monkeypatch):
    """The amplifiers' own bits, which are set without a current too, say nothing of it."""
    from wl_xsavefile.ephys import reader

    # So that no current is in the first piece.
    monkeypatch.setattr(reader, "TIME_CHUNK", 1000)
    words = np.fromfile(rhs / "stim.dat", dtype="<u2")
    assert not np.any(words[:1000]) and stimulated(rhs)
    (words & 0xFF00).tofile(rhs / "stim.dat")
    assert np.any(words & 0xFF00) and not stimulated(rhs)


@pytest.mark.parametrize("damage", ["gone", "empty", "odd"])
def test_an_intan_that_does_not_say_whether_it_stimulated_is_unreadable(rhs, damage):
    stim = rhs / "stim.dat"
    if damage == "gone":
        stim.unlink()
    else:
        stim.write_bytes(b"" if damage == "empty" else b"abc")
    with pytest.raises(Unreadable, match="stim.dat"):
        stimulated(rhs)


# -- cost ------------------------------------------------------------------------------------------------------------


def test_the_command_line_does_not_wait_for_spikeinterface():
    """It takes over half a second to import, and `wlxsf --help` needs none of it."""
    probe = ("import sys; import wl_xsavefile.cli.main, wl_xsavefile.ephys.reader; "
             "print(sorted({m.split('.')[0] for m in sys.modules} & {'spikeinterface', 'neo'}))")
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"
