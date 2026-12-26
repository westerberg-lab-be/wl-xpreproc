"""Probes on clocks of their own, and the 1 Hz wave that both the probes and the NI card record (design spec
`2026-12-25-neural-signals-design.md` section 1).

The tests read the files' bytes and work out where the wave and the spikes belong from the recipe's own numbers."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import numpy as np
import pytest

from tests.synth.test_eye_copy import NIDQ_HASHES_AT_FC33EBE
from wl_xsavefile.synth.recipe import (
    CI_RECIPE,
    RECIPES,
    BlockSpec,
    MontageSpec,
    SessionRecipe,
    SyncWaveSpec,
    SyntheticTask,
)
from wl_xsavefile.synth.session import generate_session
from wl_xsavefile.synth.spikeglx import (
    LF_SAMPLE_RATE_HZ,
    LFP_FREQ_HZ,
    NIDQ_N_DIGITAL_WORDS,
    NIDQ_SAMPLE_RATE_HZ,
    SPIKEGLX_PRE_ROLL_S,
)
from wl_xsavefile.synth.timeline import build_timeline
from wl_xsavefile.timebase._nidq_meta import read_nidq_meta
from wl_xsavefile.timebase.ni_lines import PROBE_WAVE_BIT, WAVE_LINE

AP_HZ = CI_RECIPE.ap_sample_rate_hz
SECOND_PROBE = {"serial": "19011110002"}

# sha256 of every imec `.bin` of `_plain_recipe`, in name order, computed at 621c0aa6, before the wave existed. The
# noise passes through log/exp, so they are compared where they were taken.
IMEC_HASH_AT_621C0AA6 = "49f982e99defc194d23d458e6c2cfd1b51c9dd0b8985c5b27b8f9894302ff6c0"


def _recipe(**update) -> SessionRecipe:
    return SessionRecipe.model_validate({**CI_RECIPE.model_dump(), **update})


def _plain_recipe(**update) -> SessionRecipe:
    """Everything the wave touches: a drifting system, a second probe and a restart."""
    return _recipe(system_drift_ppm=(("spikeglx", 18.0),), extra_probes=[SECOND_PROBE],
                   spikeglx_restart={"at_s": 9.0}, **update)


def _generate(root: Path, recipe: SessionRecipe) -> Path:
    generate_session(root, recipe)
    return root / recipe.session_id / "spikeglx"


def _ni_level(nidq: Path) -> np.ndarray:
    words = np.fromfile(nidq, dtype=np.int16).reshape(-1, NIDQ_N_DIGITAL_WORDS).astype(np.uint16)
    return (words[:, WAVE_LINE // 16] >> WAVE_LINE % 16) & 1


def _samples(imec_bin: Path) -> np.ndarray:
    return np.fromfile(imec_bin, dtype=np.int16).reshape(-1, CI_RECIPE.n_ap_channels + 1)


def _probe_level(imec_bin: Path) -> np.ndarray:
    return (_samples(imec_bin)[:, -1] >> PROBE_WAVE_BIT) & 1


def _edges(level: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Samples at which the level rises, and at which it falls."""
    change = np.diff(level.astype(int))
    return np.flatnonzero(change == 1) + 1, np.flatnonzero(change == -1) + 1


@pytest.mark.parametrize("name", sorted(NIDQ_HASHES_AT_FC33EBE))
def test_without_a_wave_the_files_are_what_they_were(tmp_path, name):
    assert RECIPES[name].sync_wave is None
    (nidq,) = _generate(tmp_path, RECIPES[name]).glob("*.nidq.bin")
    digests = tuple(hashlib.sha256(path.read_bytes()).hexdigest() for path in (nidq, nidq.with_suffix(".meta")))
    assert digests == NIDQ_HASHES_AT_FC33EBE[name]


@pytest.mark.skipif(sys.platform != "darwin", reason="log and exp round differently on Linux; hash taken on macOS")
def test_without_a_wave_the_probes_files_are_what_they_were(tmp_path, monkeypatch):
    """At the LF scale of then: until 2026-12-26 the LF file was written at the AP band's, which is all that changed."""
    monkeypatch.setattr("wl_xsavefile.synth.spikeglx.LF_UV_PER_BIT", 2.34375)
    digest = hashlib.sha256()
    for path in sorted(_generate(tmp_path, _plain_recipe()).glob("*imec*.bin")):
        digest.update(path.read_bytes())
    assert digest.hexdigest() == IMEC_HASH_AT_621C0AA6


def test_a_wave_and_no_drift_change_only_the_waves_own_bits(tmp_path):
    """Planted units included, whose bytes are spikeinterface's to change and so are not kept as a hash."""
    plain = _generate(tmp_path / "plain", _plain_recipe(n_units=2))
    waved = _generate(tmp_path / "waved", _plain_recipe(n_units=2, sync_wave=SyncWaveSpec(probe_drift_ppm=(0.0, 0.0))))
    names = sorted(path.name for path in plain.glob("*.bin"))
    assert len(names) == 10 and names == sorted(path.name for path in waved.glob("*.bin"))
    for name in names:
        before, after = (np.fromfile(folder / name, dtype=np.int16) for folder in (plain, waved))
        if ".nidq." in name:
            after = after.reshape(-1, NIDQ_N_DIGITAL_WORDS)
            after[:, 0] &= ~np.int16(1 << WAVE_LINE)
            assert np.array_equal(before, after.ravel()), name
        else:
            after = after.reshape(-1, CI_RECIPE.n_ap_channels + 1)
            assert set(np.unique(after[:, -1])) == {0, 1 << PROBE_WAVE_BIT}, name
            after[:, -1] = 0
            assert np.array_equal(before, after.ravel()), name


def test_the_wave_is_on_both_sides(tmp_path):
    """Edge k is at `phase_s + k / 2` NI seconds, and at `1 + ppm * 1e-6` times that on each probe, in both bands."""
    ppm = (40.0, -200.0)
    recipe = _recipe(extra_probes=[SECOND_PROBE], sync_wave=SyncWaveSpec(probe_drift_ppm=ppm),
                     system_drift_ppm=(("spikeglx", 500.0),))
    folder = _generate(tmp_path, recipe)
    nidq = folder / f"{recipe.session_id}.nidq.bin"
    assert (WAVE_LINE, PROBE_WAVE_BIT) == (7, 6)
    assert "niXDChans1=7:31\n" in nidq.with_suffix(".meta").read_text()
    assert WAVE_LINE in read_nidq_meta(nidq.with_suffix(".meta")).digital_lines

    streams = [(_ni_level(nidq), NIDQ_SAMPLE_RATE_HZ, 0.0)]
    for k, drift in enumerate(ppm):
        streams.append((_probe_level(folder / f"{recipe.session_id}_imec{k}.ap.bin"), AP_HZ, drift))
        streams.append((_probe_level(folder / f"{recipe.session_id}_imec{k}.lf.bin"), LF_SAMPLE_RATE_HZ, drift))
    for level, fs, drift in streams:
        rises, falls = _edges(level)
        assert len(rises) >= 15 and len(falls) >= 15
        for samples, first in ((rises, 0.35), (falls, 0.85)):
            expected = (first + np.arange(len(samples))) * (1 + drift * 1e-6) * fs
            assert np.all(np.abs(samples - expected) <= 1.0 + 1e-6), (fs, drift)


def test_every_stream_of_a_run_stops_together(tmp_path):
    """A fast probe has more samples of the same seconds."""
    recipe = _recipe(sync_wave=SyncWaveSpec(probe_drift_ppm=(400.0,)))
    folder = _generate(tmp_path, recipe)
    seconds = (recipe.duration_s + SPIKEGLX_PRE_ROLL_S) * 1.0004
    for band, fs in (("ap", AP_HZ), ("lf", LF_SAMPLE_RATE_HZ)):
        n = len(_samples(folder / f"{recipe.session_id}_imec0.{band}.bin"))
        assert abs(n - seconds * fs) <= 1, band


def test_a_planted_spike_moves_with_its_probes_clock(tmp_path):
    """40 ppm over 60 s: the trough is 2.4 ms later in the probe's file than on a probe that keeps the NI's time."""
    base = {
        "blocks": (BlockSpec(task_type=SyntheticTask.RF_MAP, n_trials=20, trial_duration_s=3.0),),
        "montages": (MontageSpec(start_s=0.0, end_s=60.0),),
        "n_units": 1,
    }
    troughs = []
    for ppm in (0.0, 40.0):
        recipe = _recipe(**base, sync_wave=SyncWaveSpec(probe_drift_ppm=(ppm,)))
        spike_s = [time_s for time_s, _ in build_timeline(recipe).spikes if time_s < 59.9][-1]
        assert spike_s > 59.0
        data = _samples(_generate(tmp_path / str(ppm), recipe) / f"{recipe.session_id}_imec0.ap.bin")[:, :-1]
        near = round((spike_s + SPIKEGLX_PRE_ROLL_S) * AP_HZ)
        window = data[near - 40 : near + 150]
        channel = np.argmin(window.min(axis=0))
        troughs.append(near - 40 + int(np.argmin(window[:, channel])))
    late = troughs[1] - troughs[0]
    assert abs(late - (spike_s + SPIKEGLX_PRE_ROLL_S) * 40e-6 * AP_HZ) <= 1.0
    assert abs(late / AP_HZ - 2.4e-3) <= 0.1e-3


def test_the_lf_sine_moves_with_its_probes_clock(tmp_path):
    """On top of the system's own drift, which the probe's multiplies."""
    recipe = _recipe(n_units=1, sync_wave=SyncWaveSpec(probe_drift_ppm=(2000.0,)),
                     system_drift_ppm=(("spikeglx", 1000.0),))
    lf = _samples(_generate(tmp_path, recipe) / f"{recipe.session_id}_imec0.lf.bin")[:, 0].astype(float)
    t = np.arange(len(lf)) / LF_SAMPLE_RATE_HZ
    turns = LFP_FREQ_HZ * t / (1.002 * 1.001)
    last = slice(-int(2 * LF_SAMPLE_RATE_HZ), None)
    phase = np.angle(np.sum(lf[last] * np.exp(-2j * np.pi * turns[last]))) + np.pi / 2
    assert abs(phase) < 0.02


def test_a_lost_stretch_and_a_dead_line_have_no_edges(tmp_path):
    spec = SyncWaveSpec(probe_drift_ppm=(0.0, 0.0), lost_s=(("ni", 4.0, 8.0), ("imec0", 10.0, 12.0)), dead=("imec1",))
    recipe = _recipe(extra_probes=[SECOND_PROBE], sync_wave=spec)
    folder = _generate(tmp_path, recipe)
    ni = np.concatenate(_edges(_ni_level(folder / f"{recipe.session_id}.nidq.bin"))) / NIDQ_SAMPLE_RATE_HZ
    first, second = (_probe_level(folder / f"{recipe.session_id}_imec{k}.ap.bin") for k in (0, 1))
    first = np.concatenate(_edges(first)) / AP_HZ
    for edges, start, stop in ((ni, 4.0, 8.0), (first, 10.0, 12.0)):
        assert not np.any((edges > start) & (edges < stop))
        assert np.any(edges < start) and np.any(edges > stop)
    # Each side loses only its own.
    assert np.sum((first > 4.0) & (first < 8.0)) == 8 and np.sum((ni > 10.0) & (ni < 12.0)) == 4
    assert not second.any()


def test_a_dead_ni_line_is_recorded_and_low(tmp_path):
    recipe = _recipe(sync_wave=SyncWaveSpec(dead=("ni",)))
    folder = _generate(tmp_path, recipe)
    nidq = folder / f"{recipe.session_id}.nidq.bin"
    assert WAVE_LINE in read_nidq_meta(nidq.with_suffix(".meta")).digital_lines
    assert not _ni_level(nidq).any()
    assert _probe_level(folder / f"{recipe.session_id}_imec0.ap.bin").any()


def test_the_wave_can_start_late(tmp_path):
    recipe = _recipe(sync_wave=SyncWaveSpec(phase_s=5.2))
    folder = _generate(tmp_path, recipe)
    rises, falls = _edges(_ni_level(folder / f"{recipe.session_id}.nidq.bin"))
    assert abs(rises[0] / NIDQ_SAMPLE_RATE_HZ - 5.2) < 1e-4 and falls[0] > rises[0]


def test_a_restart_starts_every_stream_at_one_moment(tmp_path):
    """The second run's files begin together, so its wave is at one place on the NI card and on a fast probe."""
    recipe = _recipe(spikeglx_restart={"at_s": 9.0}, sync_wave=SyncWaveSpec(probe_drift_ppm=(2000.0,)))
    folder = _generate(tmp_path, recipe)
    ni, _ = _edges(_ni_level(folder / f"{recipe.session_id}_g1_t0.nidq.bin"))
    probe, _ = _edges(_probe_level(folder / f"{recipe.session_id}_g1_t0.imec0.ap.bin"))
    assert len(ni) == len(probe) >= 5
    assert np.all(np.abs(probe / AP_HZ - ni / NIDQ_SAMPLE_RATE_HZ * 1.002) <= 3 / AP_HZ)


@pytest.mark.parametrize("wave, expect", [
    ({"dead": ["imec1"]}, "imec1"),
    ({"dead": ["nidq"]}, "nidq"),
    ({"lost_s": [["imec2", 1.0, 2.0]]}, "imec2"),
    ({"lost_s": [["ni", 2.0, 2.0]]}, "ends at or before it starts"),
    ({"probe_drift_ppm": [0.0, 10.0]}, "2 probe clocks"),
    ({"probe_drift_ppm": []}, "0 probe clocks"),
])
def test_a_stream_the_session_lacks_is_refused(wave, expect):
    with pytest.raises(ValueError, match=expect):
        _recipe(sync_wave=wave)


def test_a_wave_without_spikeglx_is_refused():
    with pytest.raises(ValueError, match="records no spikeglx"):
        _recipe(sync_wave={}, systems=["syncbox", "bcam"])
