"""One probe's clock from its files (`wl_xsavefile/ephys/spikeglx_probes.py::fit_probe_clock`): what is wrong with a
file is recorded with its reason, and what is wrong with the machine that reads it is raised. Files made by hand."""

from __future__ import annotations

import errno
import os
from pathlib import Path

import numpy as np
import pytest

from wl_xsavefile.ephys.spikeglx_probes import fit_probe_clock

NI_HZ, AP_HZ = 25_000.0, 30_000.0
SECONDS = 20
FAST_PPM = 20.0
AP_META = "imSampRate=30000\nnSavedChans=5\nsnsApLfSy=4,0,1\n"


def _high(rate_hz: float) -> np.ndarray:
    """Whether the wave is high at each sample of a file of `SECONDS` at `rate_hz`."""
    times = np.arange(round(SECONDS * rate_hz)) / rate_hz
    return (times >= 0.35) & ((times - 0.35) % 1.0 < 0.5)


def _ni(folder: Path, high: np.ndarray) -> Path:
    path = folder / "r_g0_t0.nidq.bin"
    (high.astype(np.int16) << 7).tofile(path)
    path.with_suffix(".meta").write_text(f"niSampRate={NI_HZ}\nsnsMnMaXaDw=0,0,0,1\nniXDChans1=7\n")
    return path


def _ap(folder: Path, high: np.ndarray, meta: str = AP_META) -> Path:
    path = folder / "r_g0_t0.imec0.ap.bin"
    samples = np.zeros((len(high), 5), dtype=np.int16)
    samples[:, 4] = high.astype(np.int16) << 6
    samples.tofile(path)
    path.with_suffix(".meta").write_text(meta)
    return path


@pytest.fixture
def run(tmp_path) -> tuple[Path, Path]:
    """The NI file and the probe's AP file of one good run."""
    # At its header's rate, a clock that is 20 ppm fast takes 20 ppm more samples in the same time.
    return _ni(tmp_path, _high(NI_HZ)), _ap(tmp_path, _high(AP_HZ * (1 + FAST_PPM * 1e-6)))


def test_a_good_run_is_placed_by_the_wave(run):
    fit = fit_probe_clock(run[0], "imec0")
    assert (fit.method, fit.reason, fit.n_pairs) == ("wave", "", 40)
    assert fit.drift_ppm == pytest.approx(FAST_PPM, abs=5.0)


# --- The machine's faults --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("code", [errno.EMFILE, errno.EIO, errno.ESTALE, errno.EACCES, errno.ENOMEM, errno.ENOENT])
@pytest.mark.parametrize("which", ["nidq.bin", "ap.bin"])
def test_a_fault_of_the_machine_is_raised_and_not_recorded(run, monkeypatch, which, code):
    """It passes, and a row would say for good that the probe had no wave."""
    from wl_xsavefile.timebase import channels

    real = np.memmap

    def failing(path, *args, **kwargs):
        if str(path).endswith(which):
            raise OSError(code, os.strerror(code), str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(channels.np, "memmap", failing)
    with pytest.raises(OSError) as raised:
        fit_probe_clock(run[0], "imec0")
    assert raised.value.errno == code


@pytest.mark.parametrize("suffix", [".bin", ".meta"])
@pytest.mark.parametrize("which", [0, 1])
def test_a_file_that_may_not_be_read_is_raised(run, which, suffix):
    if os.geteuid() == 0:
        pytest.skip("root reads every file")
    path = run[which].with_suffix(suffix)
    path.chmod(0)
    try:
        with pytest.raises(PermissionError):
            fit_probe_clock(run[0], "imec0")
    finally:
        path.chmod(0o644)


# --- The files' faults -----------------------------------------------------------------------------------------------


def test_a_probe_without_its_ap_file_is_recorded_so(run):
    """Its `.meta` is there, so the folder is, and the file was never landed."""
    run[1].unlink()
    fit = fit_probe_clock(run[0], "imec0")
    assert (fit.method, fit.reason) == ("header", "r_g0_t0.imec0.ap.bin is missing, and its .meta is there")


@pytest.mark.parametrize(("counts", "says"), [
    ("1536,0,4", "has 4 SY channels, and this software knows only a file with one"),
    ("4,0,0", "has no SY channel"), ("", "does not say")])
def test_a_probe_without_one_sy_channel_says_how_many_it_has(run, counts, says):
    """A quad base's file has four, one for each shank, and no such recording has been seen here."""
    run[1].with_suffix(".meta").write_text(AP_META.replace("4,0,1", counts))
    fit = fit_probe_clock(run[0], "imec0")
    assert fit.method == "header" and says in fit.reason


@pytest.mark.parametrize("stuck", [0, 1])
@pytest.mark.parametrize("side", ["probe", "the NI card"])
def test_a_line_that_is_stuck_is_no_wave_whichever_way(run, side, stuck):
    """High is what the board's P0.7 reads with SpikeGLX's sync wave off, since the base station pulls the line up."""
    if side == "probe":
        _ap(run[0].parent, np.full(round(SECONDS * AP_HZ), bool(stuck)))
    else:
        _ni(run[0].parent, np.full(round(SECONDS * NI_HZ), bool(stuck)))
    fit = fit_probe_clock(run[0], "imec0")
    assert fit.method == "header" and f"{side} has no wave" in fit.reason
    # The file's length and rate are known all the same.
    assert (fit.sample_rate_hz, fit.clock.probe_s[-1]) == (AP_HZ, fit.n_samples / AP_HZ)


@pytest.mark.parametrize(("side", "says"), [("probe", "the probe's line (bit 6 of its SY channel)"),
                                            ("ni", "the NI card's line P0.7")])
def test_a_line_that_chatters_is_named_and_not_read_to_its_end(run, monkeypatch, side, says):
    """An edge at every other sample: 300 000 of them in 20 s, and over a gigabyte of tuples in an hour."""
    from wl_xsavefile.timebase import sync_wave

    # Its edges are never paired, so the limit alone has stopped it.
    monkeypatch.setattr(sync_wave, "pair", None)
    chatter = np.arange(round(SECONDS * (AP_HZ if side == "probe" else NI_HZ))) % 2 == 1
    (_ap if side == "probe" else _ni)(run[0].parent, chatter)
    fit = fit_probe_clock(run[0], "imec0")
    assert fit.method == "header" and says in fit.reason and "20 a second" in fit.reason


def test_a_line_that_bounces_is_still_read(run):
    """Three times the wave's edges are far below the limit: what they say is for the pairing to judge."""
    high = _high(NI_HZ)
    rises = np.flatnonzero(np.diff(high.astype(int)) == 1) + 1
    high[rises + 10] = False
    _ni(run[0].parent, high)
    fit = fit_probe_clock(run[0], "imec0")
    assert "a second" not in fit.reason and fit.n_unpaired_ni >= 40
