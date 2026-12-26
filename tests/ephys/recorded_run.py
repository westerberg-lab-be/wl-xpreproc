"""Neuropixels files with exactly the samples a test plants, and a `.meta` written as SpikeGLX writes one.

The synthetic session's writer always saves every channel of one bank at one gain, and only for Neuropixels 1.0. What
these add is what a real `.meta` can say besides: a part of the channels, sites from several banks, a gain for each
channel, two shanks, and an LF file whose channels are numbered after the AP ones (`snsSaveChanSubset=384:768`). Those
forms were read off real files, probeinterface's and Neo's own examples, on 2026-12-26."""

from __future__ import annotations

from pathlib import Path

import numpy as np

N_READOUT = 384
AP_GAIN, LF_GAIN = 500, 250
#: Microvolts in one step of the file, by band, at the gains above; and of a Neuropixels 2.0.
AP_BIT_UV = 0.6 / 512 / AP_GAIN * 1e6
LF_BIT_UV = 0.6 / 512 / LF_GAIN * 1e6
NP2_BIT_UV = 0.62 / 2048 / 100 * 1e6


def imro_1(banks=None, ap_gains=None, type_code: int = 0) -> str:
    """Neuropixels 1.0's table: each channel's bank, and its two gains."""
    banks = [0] * N_READOUT if banks is None else banks
    ap_gains = [AP_GAIN] * N_READOUT if ap_gains is None else ap_gains
    return f"({type_code},{N_READOUT})" + "".join(
        f"({c} {bank} 0 {gain} {LF_GAIN} 1)" for c, (bank, gain) in enumerate(zip(banks, ap_gains, strict=True)))


def imro_2013(sites) -> str:
    """Neuropixels 2.0's with four shanks: each channel's shank and electrode on it, from `sites`."""
    return f"(2013,{N_READOUT})" + "".join(f"({c} {shank} 0 0 {site})" for c, (shank, site) in enumerate(sites))


def ranges(numbers) -> str:
    """`0:15,17,384`, as `snsSaveChanSubset` lists channels."""
    parts = np.split(np.asarray(numbers), np.flatnonzero(np.diff(numbers) != 1) + 1)
    return ",".join(str(p[0]) if len(p) == 1 else f"{p[0]}:{p[-1]}" for p in parts)


def write_band(folder: Path, name: str, bits: np.ndarray, band: str = "ap", part: str = "NP1000",
               imro: str | None = None, saved=None, rate_hz: float | None = None, **edits) -> Path:
    """`<folder>/<name>.<band>.bin` and its `.meta`. `bits` is (samples, saved channels), int16, to which an SY column
    is added; `saved` is the readout channels it holds, all by default. An edit of None leaves the line out."""
    folder.mkdir(parents=True, exist_ok=True)
    saved = np.arange(N_READOUT) if saved is None else np.asarray(saved)
    n_samples, n = bits.shape
    assert n == len(saved)
    two = part.startswith("NP2")
    n_lf = 0 if two else N_READOUT
    sync = N_READOUT + n_lf
    numbers = np.append(saved + (N_READOUT if band == "lf" else 0), sync)
    path = folder / f"{name}.{band}.bin"
    with_sync = np.concatenate((bits, np.full((n_samples, 1), 64)), axis=1).astype("<i2")
    with_sync.tofile(path)
    names = "".join(f"({band.upper()}{c};{k}:{k})" for c, k in zip(saved, numbers, strict=False))
    lines = {
        "typeThis": "imec", "fileName": f"D:/data/{path.name}", "firstSample": 0,
        "imSampRate": rate_hz or (30000 if band == "ap" else 2500), "nSavedChans": n + 1,
        "fileSizeBytes": with_sync.nbytes, "acqApLfSy": f"{N_READOUT},{n_lf},1",
        "snsApLfSy": f"{n},0,1" if band == "ap" else f"0,{n},1", "snsSaveChanSubset": ranges(numbers),
        "imAiRangeMax": 0.62 if two else 0.6, "imMaxInt": 2048 if two else 512,
        **({"imChan0apGain": 100} if two else {}),
        "imDatPrb_pn": part, "imDatPrb_sn": "19011110001",
        "~imroTbl": imro or imro_1(), "~snsChanMap": f"({N_READOUT},{n_lf},1){names}(SY0;{sync}:{sync})", **edits}
    path.with_suffix(".meta").write_text("".join(f"{k}={v}\n" for k, v in lines.items() if v is not None))
    return path


def write_run(folder: Path, bits: np.ndarray, stem: str = "run_g0_t0", lf_bits: np.ndarray | None = None,
              **said) -> Path:
    """One run with `imec0` in it, and the path of its NI file, which is empty: no reader of a probe opens it."""
    write_band(folder, f"{stem}.imec0", bits, **said)
    if lf_bits is not None:
        write_band(folder, f"{stem}.imec0", lf_bits, band="lf", **said)
    nidq = folder / f"{stem}.nidq.bin"
    nidq.touch()
    return nidq
