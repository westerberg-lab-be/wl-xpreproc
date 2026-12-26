"""`ephys/gaps.py`: what a probe missed, which SpikeGLX fills with zeros (design spec
`2026-12-25-neural-signals-design.md` sections 4 and 9)."""

from __future__ import annotations

import numpy as np
import pytest
from pydantic import ValidationError
from spikeinterface.core import NumpyRecording

from tests.ephys.recorded_run import write_run
from wl_xsavefile.ephys import gaps
from wl_xsavefile.ephys.gaps import filled, shortest
from wl_xsavefile.ephys.reader import open_probe
from wl_xsavefile.synth.recipe import CI_RECIPE, SessionRecipe, SyncWaveSpec
from wl_xsavefile.synth.session import generate_session
from wl_xsavefile.synth.spikeglx import SPIKEGLX_PRE_ROLL_S
from wl_xsavefile.timebase.ni_lines import PROBE_WAVE_BIT

N = 96


def _bits(n_samples: int, n: int = N, seed: int = 0) -> np.ndarray:
    return np.random.default_rng(seed).integers(-6, 7, (n_samples, n)).astype(np.int16)


def _opened(tmp_path, bits, band="ap"):
    """The SY column beside them is 64 throughout, as while the wave is high."""
    return open_probe(write_run(tmp_path, bits, lf_bits=bits, saved=np.arange(bits.shape[1])), "imec0", band)


@pytest.mark.parametrize("band", ["ap", "lf"])
@pytest.mark.parametrize("chunk", [gaps._CHUNK, 7001])
def test_planted_runs_are_found_to_the_sample(tmp_path, monkeypatch, band, chunk):
    """Also where the pieces the file is read in cut one, and at the file's two ends."""
    monkeypatch.setattr(gaps, "_CHUNK", chunk)
    planted = [[0, 5], [1000, 1003], [6990, 7290], [20_000, 50_000], [50_010, 50_013], [59_997, 60_000]]
    bits = _bits(60_000)
    for first, last in planted:
        bits[first:last] = 0
    # Two samples are fewer than three.
    bits[3000:3002] = 0
    found = filled(_opened(tmp_path, bits, band))
    assert found.tolist() == planted and found.dtype == np.int64


def test_a_run_shorter_than_asked_for_is_none(tmp_path):
    bits = _bits(5000)
    bits[100:101] = 0
    bits[200:203] = 0
    recording = _opened(tmp_path, bits)
    assert filled(recording, 1).tolist() == [[100, 101], [200, 203]]
    assert filled(recording, 4).shape == (0, 2)


@pytest.mark.parametrize("alive", [N - 1, 1])
def test_silent_channels_are_no_gap_while_one_is_not(tmp_path, alive):
    """Whichever it is: the first look is at a few of the channels only."""
    for channel in (0, 1, 50, N - 1):
        bits = _bits(4000) | 1
        silent = np.setdiff1d(np.arange(N), [channel]) if alive == 1 else [channel]
        bits[1000:2000, silent] = 0
        assert filled(_opened(tmp_path / f"{alive}_{channel}", bits), 1).shape == (0, 2)


def test_what_is_looked_for_is_the_stored_zero_and_not_zero_microvolts():
    """An offset lifts a gap off nought, and may bring a value that was recorded to it."""
    from spikeinterface.preprocessing import scale_to_uV

    bits = _bits(1000)
    bits[100:200], bits[500:600] = 0, 10
    stored = NumpyRecording([bits], 30_000)
    stored.set_channel_gains(2.0)
    stored.set_channel_offsets(-20.0)
    assert filled(scale_to_uV(stored)).tolist() == [[100, 200]]


def test_a_stretch_of_the_file_is_looked_at_alone(tmp_path):
    bits = _bits(9000)
    bits[1000:1100] = bits[5000:5100] = 0
    assert filled(_opened(tmp_path, bits), first=1050, last=5010).tolist() == [[1050, 1100], [5000, 5010]]


def test_the_shortest_run_that_chance_does_not_make_depends_on_the_channels():
    """Noise is a stored zero on up to half the samples of a quiet channel, so three samples of four channels are so
    several times a minute; and one of 384 is so never."""
    assert [shortest(n) for n in (384, 96, 95, 32, 4, 1)] == [1, 1, 2, 3, 24, 96]
    rng = np.random.default_rng(1)
    quiet = NumpyRecording([rng.normal(0, 1.7, (150_000, 4)).astype(np.int16)], 2500)
    assert len(filled(quiet)) > 0 and len(filled(quiet, shortest(4))) == 0


def test_a_probe_that_missed_everything_has_a_problem_and_no_channels(tmp_path):
    """The recording's own fault, so it is recorded and stops nothing else."""
    from wl_xsavefile.ephys.geometry import electrode_rows
    from wl_xsavefile.ephys.params import PreprocessingApParams
    from wl_xsavefile.ephys.preprocessing import look

    nidq = write_run(tmp_path, np.zeros((60_000, N), dtype=np.int16), saved=np.arange(N))
    nidq.with_suffix(".meta").touch()
    problem, channels = look(nidq, "spikeglx", "imec0", "ap", electrode_rows("NP1000")[:N], PreprocessingApParams())
    assert "missed samples all through" in problem and channels == []


# -- the synthetic recording -------------------------------------------------------------------------------------------


def _recipe(**update) -> SessionRecipe:
    return SessionRecipe.model_validate({**CI_RECIPE.model_dump(), "extra_probes": [{"serial": "19011110002"}], **update})


def _files(root, recipe) -> dict[str, np.ndarray]:
    generate_session(root, recipe)
    return {path.name.removeprefix(f"{recipe.session_id}_"): np.fromfile(path, dtype=np.int16).reshape(
                -1, recipe.n_ap_channels + 1)
            for path in sorted((root / recipe.session_id / "spikeglx").glob("*imec*.bin"))}


def test_a_filled_stretch_is_zero_with_the_miss_bit_and_all_else_as_it_was(tmp_path):
    """As SpikeGLX writes it: every channel nought, and in SY bit 11 and the wave's level, high only where it is high on
    both sides. Seconds are the NI file's, so a fast probe misses more samples of the same stretch."""
    wave = SyncWaveSpec(probe_drift_ppm=(0.0, 1000.0))
    # The wave is high from 0.35 to 0.85 of each second.
    fills = (("imec1", 4.4, 4.5), ("imec1", 6.4, 7.0), ("imec0", 9.0, 9.0001))
    plain = _files(tmp_path / "plain", _recipe(sync_wave=wave))
    made = _files(tmp_path / "filled", _recipe(sync_wave=wave, probe_fills=fills))
    assert plain.keys() == made.keys()
    miss, high = 1 << 11, 1 << PROBE_WAVE_BIT
    for stream, start_s, stop_s in fills:
        rate = 1.001 if stream == "imec1" else 1.0
        first, last = (round(at * rate * 30_000) for at in (start_s, stop_s))
        for band, step in (("ap", 1), ("lf", 12)):
            a, b = -(-first // step), -(-last // step)
            assert (b > a) or (stream, band) == ("imec0", "lf")
            stretch = made[f"{stream}.{band}.bin"][a:b]
            assert not stretch[:, :-1].any()
            assert np.all(stretch[:, -1] == miss | (high if start_s == 4.4 else 0)), (stream, band, start_s)
            plain[f"{stream}.{band}.bin"][a:b] = stretch
    assert all(np.array_equal(plain[name], made[name]) for name in plain)


def test_a_probe_with_no_filled_stretch_is_byte_for_byte_what_it_was(tmp_path):
    """The hash of the files before the field existed is in `tests/synth/test_sync_wave_synth.py`."""
    assert _recipe().probe_fills == ()
    plain, made = (_files(tmp_path / name, _recipe(probe_fills=fills))
                   for name, fills in (("plain", ()), ("filled", (("imec1", 3.0, 3.1),))))
    assert np.array_equal(plain["imec0.ap.bin"], made["imec0.ap.bin"])
    assert not np.array_equal(plain["imec1.ap.bin"], made["imec1.ap.bin"])


def test_a_stretch_may_reach_the_files_ends(tmp_path):
    long = CI_RECIPE.duration_s + SPIKEGLX_PRE_ROLL_S
    made = _files(tmp_path, _recipe(probe_fills=(("imec0", 0.0, 0.5), ("imec0", long - 0.5, long + 1))))["imec0.ap.bin"]
    assert not made[:15_000, :-1].any() and not made[-14_990:, :-1].any() and made[15_000:-15_010, :-1].any()


@pytest.mark.parametrize("fill", [("imec2", 1.0, 2.0), ("ni", 1.0, 2.0), ("imec0", 2.0, 2.0), ("imec0", -1.0, 2.0)])
def test_a_stretch_that_cannot_be_is_refused(fill):
    with pytest.raises(ValidationError, match="probe_fills"):
        _recipe(probe_fills=(fill,))
