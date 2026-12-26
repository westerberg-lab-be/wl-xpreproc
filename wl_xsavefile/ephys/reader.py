"""A landed recording, opened as microvolts with each channel on the electrode it recorded (design specs
`2026-08-26-phase-2b2-reader-and-chain-design.md` section 4 and `2026-12-25-neural-signals-design.md` section 2).

What is returned is a SpikeInterface recording that reads its file as it is asked to, never whole. Traces are always
microvolts, since every threshold downstream is.

**SpikeInterface's own SpikeGLX reader is not used**, though a test holds this one to it on an ordinary run. Read in
its installed source (0.105.4, over Neo 0.14.5) on 2026-12-26, it goes wrong without a word on three things a landed
session can hold:

- It opens a folder and not a run. Two runs in one folder, as a restart leaves them, become one recording of two
  segments, with the first run's sites on both.
- Where only a part of the channels was saved, it scales them by the first gains of the table and not by their own.
- It gives an LF file the AP file's saved channels, though the two are chosen apart.

And it aligns the LF band by the AP band's clock. A Neuropixels 1.0 converter takes thirteen steps in an AP sample:
its twelve channels' AP, and then the LF of one of them. So in an LF sample, twelve times as long, the LF channels are
a twelfth apart. SpikeInterface has a thirteenth for both. CatGT, by SpikeGLX's author, has thirteen for AP and twelve
for LF (`Tool.cpp` at 0492ea38, read on 2026-12-26). The difference is 28 us at most.

So the samples are read by its binary reader, and the scale and the channels' numbers are worked out here from the
`.meta`. The sites and the converters' order are probeinterface's.

**Nor is its Intan reader:** to check that no sample is missing it loads all of `time.dat` and its differences, over
4 GB for 8 hours. The header is read by Neo's own parser, and the check is made here a piece at a time.

SpikeInterface takes over half a second to import, so it is imported where it is used."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import numpy as np

from wl_xsavefile.ephys.geometry import UnknownProbeType, electrode_rows
from wl_xsavefile.ephys.spikeglx_probes import ap_meta_of, meta_fields, positive_number, samples_per_channel
from wl_xsavefile.timebase._rhs_header import INFO_FILENAME, read_sample_rate_hz
from wl_xsavefile.timebase.channels import n_rows, n_values

if TYPE_CHECKING:
    from probeinterface import Probe
    from spikeinterface.core import BaseRecording

#: Samples of `time.dat` looked at together, 64 MB of them.
TIME_CHUNK = 16_000_000

_RHS_AMPLIFIER = "amplifier.dat"
_RHS_TIME = "time.dat"
_RHS_STIM = "stim.dat"
#: The bits of a stimulation word that hold the size of the current. The rest say its sign and what the amplifiers did.
_RHS_STIM_CURRENT = 0x00FF
# Neo's name for them, among the header's other channels.
_RHS_AMPLIFIER_SIGNAL_TYPE = 0


class Unreadable(ValueError):
    """A recording whose files do not hold what their headers say, or say too little. The files do not change, so
    reading them again gives the same. A fault of the machine, or a session's folder that is gone, stays an OSError."""


class SitesDisagree(ValueError):
    """The recording's sites are not the ones the database has for it. Neither is taken over the other: signals on
    the wrong electrodes look like any others."""


def open_probe(nidq_bin: Path, stream: str, band: Literal["ap", "lf"]) -> BaseRecording:
    """The probe `stream` ("imec0") of the run whose NI file is `nidq_bin`: its AP or its LF band in float32
    microvolts, without the SY channel.

    `band="lf"` on a probe that records one wide band (Neuropixels 2.0) is that band, at its own rate. A Neuropixels
    1.0 without its LF file is Unreadable instead: its AP band has lost the low frequencies in the probe.

    The channels are named `AP12` or `LF12`, by the number SpikeGLX gives them. Four properties say what each is:
    `channel`, that number; `electrode`, as `ProbeType.Electrode` counts; `shank`, `shank_col` and `shank_row`.
    `inter_sample_shift` is how late its converter reads it, in samples."""
    from spikeinterface.core import read_binary
    from spikeinterface.extractors.neuropixels_utils import get_neuropixels_sample_shifts_from_probe
    from spikeinterface.preprocessing import scale_to_uV

    ap_meta = ap_meta_of(Path(nidq_bin), stream)
    try:
        ap_fields = meta_fields(ap_meta)
        probe = _probe(ap_meta, ap_fields)
        meta, fields = ap_meta, ap_fields
        # Neuropixels 2.0 has no rate for an LF band, since it has no such band.
        if band == "lf" and probe.annotations.get("lf_sample_frequency_hz"):
            meta = ap_meta.with_name(ap_meta.name.removesuffix("ap.meta") + "lf.meta")
            if not meta.is_file():
                raise Unreadable(f"{meta.name}: the LF file is gone, and the AP band of a {fields['imDatPrb_pn']} does "
                                 "not hold the low frequencies")
            fields = meta_fields(meta)
            probe = _of_lf_channels(probe, _saved_channels(ap_meta, ap_fields, "ap"), meta, fields)
        file_band = "ap" if meta is ap_meta else "lf"
        channels = _saved_channels(meta, fields, file_band)
        _whole(meta, fields)
        gains = _uv_per_bit(meta, fields, probe, file_band)
        rate_hz = positive_number(fields, "imSampRate", meta)
        part_number = fields.get("imDatPrb_pn")
        electrodes = _electrodes(probe, part_number)
    except (SitesDisagree, Unreadable):
        raise
    except ValueError as exc:
        raise Unreadable(str(exc)) from exc
    shifts = get_neuropixels_sample_shifts_from_probe(probe)
    if shifts is not None and file_band == "lf":
        shifts = probe.contact_annotations["adc_sample_order"] / probe.annotations["num_channels_per_adc"]
    if shifts is None:
        raise Unreadable(f"{meta.name}: probeinterface does not know when a {part_number}'s converters read each "
                         "channel, so its channels cannot be aligned")

    n_saved = int(positive_number(fields, "nSavedChans", meta))
    names = [f"{file_band.upper()}{channel}" for channel in channels]
    # The band's channels come first in each sample, and SY last.
    whole = read_binary(meta.with_suffix(".bin"), sampling_frequency=rate_hz, dtype="<i2", num_channels=n_saved,
                        channel_ids=[*names, *(f"SY{k}" for k in range(n_saved - len(names)))],
                        gain_to_uV=np.append(gains, np.ones(n_saved - len(names))), offset_to_uV=np.zeros(n_saved))
    recording = whole.select_channels(names)
    probe.set_device_channel_indices(np.arange(len(names)))
    recording.set_probe(probe)
    recording.set_property("inter_sample_shift", np.asarray(shifts, dtype=float))
    recording.set_property("channel", channels)
    rows = electrode_rows(part_number)
    recording.set_property("electrode", electrodes)
    for name in _PLACE:
        recording.set_property(name, np.array([rows[electrode][name] for electrode in electrodes]))
    return scale_to_uV(recording)


# What places a site on its probe, as `ProbeType.Electrode` names it.
_PLACE = ("shank", "shank_col", "shank_row")


def check_sites(recording: BaseRecording, electrodes: Iterable[dict]) -> None:
    """Raises SitesDisagree unless the recording's channels are on exactly these electrodes, each in the same place.

    `electrodes` is `ElectrodeConfig.Electrode` joined with `ProbeType.Electrode`: `electrode`, `shank`, `shank_col`
    and `shank_row`, in any order. The database holds no channel for an electrode, so what is compared is the set."""
    expected = {row["electrode"]: tuple(int(row[name]) for name in _PLACE) for row in electrodes}
    recorded = recording.get_property("electrode")
    if recorded is None:
        raise SitesDisagree("the recording does not say which electrodes it was made on")
    places = zip(*(recording.get_property(name).tolist() for name in _PLACE), strict=True)
    differ = []
    for name, electrode, place in zip(recording.channel_ids, recorded.tolist(), places, strict=True):
        if electrode not in expected:
            differ.append(f"{name} recorded electrode {electrode}, which the database does not have")
        elif expected[electrode] != place:
            differ.append(f"{name} recorded electrode {electrode} at shank, column and row {place}, and the database "
                          f"has it at {expected[electrode]}")
    if differ:
        raise SitesDisagree(f"{len(differ)} of {len(recorded)} channels disagree with the database about their sites. "
                            f"The first: {differ[0]}")
    absent = sorted(expected.keys() - set(recorded.tolist()))
    if absent:
        raise SitesDisagree(f"{len(absent)} of the database's {len(expected)} electrodes were not recorded. The first: "
                            f"electrode {absent[0]}")


def _probe(ap_meta: Path, fields: dict[str, str]) -> Probe:
    """The sites of the AP file's channels, in their order."""
    from probeinterface import read_spikeglx

    part_number = fields.get("imDatPrb_pn")
    if part_number is None:
        raise Unreadable(f"{ap_meta.name} names no part number (imDatPrb_pn)")
    try:
        electrode_rows(part_number)
    except UnknownProbeType as exc:
        raise Unreadable(f"{ap_meta.name}: {exc}") from exc
    channels = _saved_channels(ap_meta, fields, "ap")
    # Whatever it raises on a damaged table is the table's fault (`spikeglx_probes.read_probe`), and a fault of the
    # machine is not.
    try:
        probe = read_spikeglx(ap_meta)
    except OSError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise Unreadable(f"{ap_meta.name}: its imroTbl could not be read: {type(exc).__name__}: {exc}") from exc
    if probe.get_contact_count() != len(channels):
        raise Unreadable(f"{ap_meta.name}: its imroTbl gives sites for {probe.get_contact_count()} of the "
                         f"{len(channels)} AP channels it saved")
    # probeinterface takes the table's rows to be channels 0, 1, 2 and so on, and never looks at the number in them.
    numbered = probe.contact_annotations.get("channel_ids")
    if numbered is not None and not np.array_equal(numbered, channels):
        raise Unreadable(f"{ap_meta.name}: its imroTbl is not in the channels' order, so its sites cannot be placed")
    return probe


def _saved_channels(meta: Path, fields: dict[str, str], band: Literal["ap", "lf"]) -> np.ndarray:
    """The readout channel in each column of one band's file, before its SY.

    `snsSaveChanSubset` counts AP, LF and SY through, so an LF file has `384:768`, or `all`, which the synthetic
    session writes for its one band."""
    counts, acquired = (_three(meta, fields, name) for name in ("snsApLfSy", "acqApLfSy"))
    here = 0 if band == "ap" else 1
    if counts[here] == 0 or counts[1 - here] != 0 or sum(counts) != int(positive_number(fields, "nSavedChans", meta)):
        raise Unreadable(f"{meta.name}: its snsApLfSy, {fields['snsApLfSy']}, is not that of one band's file")
    subset = fields.get("snsSaveChanSubset", "")
    if subset == "all":
        return np.arange(counts[here])
    try:
        bounds = [[int(bound) for bound in part.split(":")] for part in subset.split(",")]
        numbers = np.concatenate([np.arange(bound[0], bound[-1] + 1) for bound in bounds])
    except ValueError as exc:
        raise Unreadable(f"{meta.name}: its snsSaveChanSubset cannot be read: {subset[:80]}") from exc
    first = 0 if band == "ap" else acquired[0]
    channels = numbers[: counts[here]] - first
    if (len(numbers) != sum(counts) or np.any(np.diff(numbers) <= 0) or channels[0] < 0
            or channels[-1] >= acquired[here]):
        raise Unreadable(f"{meta.name}: its snsSaveChanSubset, {subset[:80]}, is not the {counts[here]} {band.upper()} "
                         f"and {counts[2]} SY channels its snsApLfSy counts")
    return channels


def _three(meta: Path, fields: dict[str, str], name: str) -> tuple[int, int, int]:
    try:
        ap, lf, sy = (int(count) for count in fields.get(name, "").split(","))
    except ValueError as exc:
        raise Unreadable(f"{meta.name}: its {name} does not give three counts") from exc
    return ap, lf, sy


def _of_lf_channels(probe: Probe, ap_channels: np.ndarray, meta: Path, fields: dict[str, str]) -> Probe:
    """The sites of the LF file's channels: what the AP file has for the same readout channels."""
    column = {channel: k for k, channel in enumerate(ap_channels.tolist())}
    channels = _saved_channels(meta, fields, "lf").tolist()
    unplaced = [channel for channel in channels if channel not in column]
    if unplaced:
        raise Unreadable(f"{meta.name}: the AP file did not save channel {unplaced[0]}, so LF{unplaced[0]} has no site")
    return probe.get_slice(np.array([column[channel] for channel in channels]))


def _whole(meta: Path, fields: dict[str, str]) -> None:
    """Raises unless the file is as long as its `.meta` says, or the `.meta`, of a run that never closed, does not."""
    samples_per_channel(meta, fields)
    said = fields.get("fileSizeBytes")
    size = meta.with_suffix(".bin").stat().st_size
    if said is not None and said != str(size):
        raise Unreadable(f"{meta.with_suffix('.bin').name} is {size} bytes and its .meta says {said}, so it was cut "
                         "short or is another recording's")


def _uv_per_bit(meta: Path, fields: dict[str, str], probe: Probe, band: Literal["ap", "lf"]) -> np.ndarray:
    """Microvolts in one step of each channel, as SpikeGLX's own tools work it out: the converter's range over its
    steps, over the channel's gain."""
    volts = positive_number(fields, "imAiRangeMax", meta) / positive_number(fields, "imMaxInt", meta)
    gains = probe.contact_annotations.get(f"{band}_gains")
    if gains is None:
        # Neuropixels 2.0 has one gain for all. The newer headers give it, and the part number does otherwise.
        gain = (positive_number(fields, "imChan0apGain", meta) if "imChan0apGain" in fields
                else probe.annotations.get(f"{band}_gain") or 0)
        gains = np.full(probe.get_contact_count(), float(gain))
    gains = np.asarray(gains, dtype=float)
    if not np.all(gains > 0):
        raise Unreadable(f"{meta.name}: column {int(np.argmin(gains > 0))} has no {band.upper()} gain, so its scale "
                         "is unknown")
    return volts / gains * 1e6


def _electrodes(probe: Probe, part_number: str) -> np.ndarray:
    """Each contact's number in the whole probe, as `geometry.electrode_rows` counts them."""
    from probeinterface.neuropixels_tools import build_neuropixels_probe

    index = {contact: i for i, contact in enumerate(build_neuropixels_probe(part_number).contact_ids)}
    return np.array([index[contact] for contact in probe.contact_ids])


def open_intan(rhs_dir: Path) -> BaseRecording:
    """The Intan recording in `rhs_dir`, the folder that holds `info.rhs`: its amplifier channels in float32
    microvolts, named as the controller names them (`A-000`).

    `channel` is a channel's place in the file. **The recording has no sites:** no file of an Intan says which
    electrode a channel is on. The caller gives it a probe before anything that compares neighbours."""
    from neo.rawio.intanrawio import read_rhs
    from spikeinterface.core import read_binary
    from spikeinterface.preprocessing import scale_to_uV

    rhs_dir = Path(rhs_dir)
    info = rhs_dir / INFO_FILENAME
    try:
        rate_hz = read_sample_rate_hz(info)
    except ValueError as exc:
        raise Unreadable(str(exc).replace(str(info), INFO_FILENAME)) from exc
    try:
        described = read_rhs(info, "one-file-per-signal")[1]
    except OSError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise Unreadable(f"{INFO_FILENAME} could not be read: {type(exc).__name__}: {exc}") from exc
    channels = [one for one in described if one["signal_type"] == _RHS_AMPLIFIER_SIGNAL_TYPE]
    if not channels:
        raise Unreadable(f"{INFO_FILENAME} names no amplifier channel")
    _check_intan_samples(rhs_dir, len(channels))
    recording = read_binary(
        rhs_dir / _RHS_AMPLIFIER, sampling_frequency=rate_hz, dtype="<i2", num_channels=len(channels),
        channel_ids=[one["native_channel_name"] for one in channels],
        gain_to_uV=np.array([one["gain"] for one in channels]),
        offset_to_uV=np.array([one["offset"] for one in channels]))
    recording.set_property("channel", np.arange(len(channels)))
    return scale_to_uV(recording)


def _check_intan_samples(rhs_dir: Path, n_channels: int) -> None:
    """Raises unless `amplifier.dat` has a whole sample for each one numbered in `time.dat`, and none is missing."""
    amplifier, time = rhs_dir / _RHS_AMPLIFIER, rhs_dir / _RHS_TIME
    for path, value_bytes in ((amplifier, 2 * n_channels), (time, 4)):
        try:
            size = path.stat().st_size
        except FileNotFoundError as exc:
            raise Unreadable(f"{path.name} is missing, and {INFO_FILENAME} is there") from exc
        if size == 0 or size % value_bytes:
            raise Unreadable(f"{path.name}: {size} bytes are not whole samples, so it was cut short")
    n_samples = n_values(time, np.int32)
    if n_rows(amplifier, n_channels, np.int16) != n_samples:
        raise Unreadable(f"{amplifier.name} has {n_rows(amplifier, n_channels, np.int16)} samples and {time.name} "
                         f"{n_samples}, so one was cut short")
    numbers = np.memmap(time, dtype="<i4", mode="r")
    for start in range(0, n_samples, TIME_CHUNK):
        # One more than the piece, so that the step into the next is seen.
        jumps = np.flatnonzero(np.diff(numbers[start:start + TIME_CHUNK + 1]) != 1)
        if len(jumps):
            raise Unreadable(f"{time.name}: samples are missing before sample {start + int(jumps[0]) + 1}")


def stimulated(rhs_dir: Path) -> bool:
    """Whether the Intan recording in `rhs_dir` passed current through any channel. One that did not has its whole
    `stim.dat` read. Raises Unreadable where that is missing or cut, since it is then not known."""
    stim = Path(rhs_dir) / _RHS_STIM
    try:
        size = stim.stat().st_size
    except FileNotFoundError as exc:
        raise Unreadable(f"{stim.name} is missing, so it is not known whether the Intan stimulated") from exc
    if size == 0 or size % 2:
        raise Unreadable(f"{stim.name}: {size} bytes are not whole samples, so it was cut short")
    words = np.memmap(stim, dtype="<u2", mode="r")
    return any(bool(np.any(words[start:start + TIME_CHUNK] & _RHS_STIM_CURRENT))
               for start in range(0, len(words), TIME_CHUNK))
