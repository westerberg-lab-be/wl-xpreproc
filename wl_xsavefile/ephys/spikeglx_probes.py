"""Which probes a SpikeGLX run recorded, read from the run's own `.meta` files
(design spec `2026-09-30-nwb-probes-design.md` section 2.1).

**The recording names the probe** (the requester's decision 2): its serial
(`imDatPrb_sn`), its part number (`imDatPrb_pn`), and the sites its channels
recorded (`~imroTbl`). wl.works' report of an insertion joins onto the serial.

**The table's header comes in two forms.** SpikeGLX before 20260115 named
the probe's type first, `(1030,384)`; from 20260115 it names the part
number, `(NP1032,384)`. probeinterface reads both from 0.4 on
(`pyproject.toml`). A part number in the header that is not `imDatPrb_pn`
is a recorded problem, and the sites are still placed.

**One run is one segment.** SpikeGLX stops every imec stream and the NI stream
together (parent spec section 4.1), and the segment is the NI stream's
`.nidq.bin`. A run's probes are the `.ap.meta` files beside it named for the
same run, flat (`<run>_imec<N>.ap.meta`, as the synthetic generator writes) or
in SpikeGLX's own per-probe folders (`<run>_g0_imec<N>/<run>_g0_t0.imec<N>.ap.meta`).
The rig's real layout has not been seen yet, so both are read.

**The sites come from `probeinterface.read_spikeglx`**, a runtime dependency
(`pyproject.toml`), which maps an imroTbl onto electrodes for every Neuropixels
format it knows. Each contact is then numbered by its place in the full probe,
`ephys/geometry.py::electrode_rows`'s numbering, so a recorded site and
`ProbeType.Electrode` name the same electrode.

**And each probe's clock** (`fit_probe_clock`; design spec
`2026-12-25-neural-signals-design.md` section 1), from the wave that its AP
file and the run's NI file both hold.
"""

from __future__ import annotations

import dataclasses
import os
import re
from pathlib import Path

import numpy as np

from wl_xsavefile.timebase import ni_lines, sync_wave
from wl_xsavefile.timebase.channels import column_chunks, n_rows, n_values

_STREAM = re.compile(r"imec(\d+)\.ap\.meta$")
# The first field of a `~imroTbl` header: the probe's type before SpikeGLX
# 20260115, its part number from it (SpikeGLX commit 8635f61).
_IMRO_HEADER_FIRST = re.compile(r"^\(([^,()]+),")


@dataclasses.dataclass(frozen=True)
class RecordedProbe:
    stream: str  # "imec0"
    serial: str | None
    part_number: str | None
    electrodes: tuple[int, ...] | None  # None when the sites cannot be mapped
    problem: str | None  # why something is missing, or None
    # The `.meta`'s `~imroTbl`, verbatim, for wl.works to compare with a
    # planned IMRO file with its own reader (design spec
    # `2026-10-01-session-listing-and-run-requests-design.md` section 2.2).
    imro_table: str | None = None


def _metas(nidq_bin: Path) -> list[Path]:
    stem = nidq_bin.name.removesuffix(".nidq.bin")
    run = nidq_bin.parent
    pattern = re.compile(rf"^{re.escape(stem)}[._]imec(\d+)\.ap\.meta$")
    candidates = [*run.iterdir(), *(p for d in run.iterdir() if d.is_dir() for p in d.iterdir())]
    found = [path for path in candidates if path.is_file() and pattern.match(path.name)]
    return sorted(found, key=lambda path: int(pattern.match(path.name).group(1)))


def ap_meta_of(nidq_bin: Path, stream: str) -> Path:
    """The `.ap.meta` of the probe `stream` ("imec0") of the run whose NI file is `nidq_bin`. Raises FileNotFoundError
    where it is gone: the census has read it, so the session's folder has been freed or moved."""
    for meta in _metas(nidq_bin):
        if f"imec{_STREAM.search(meta.name).group(1)}" == stream:
            return meta
    raise FileNotFoundError(f"{nidq_bin.parent}: {stream}'s .ap.meta is gone, which the census has read")


def meta_fields(meta: Path) -> dict[str, str]:
    """A `.meta`'s lines, by name. `~imroTbl` and its like keep their `~`."""
    fields = {}
    for line in meta.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.partition("=")
        if sep:
            fields[name] = value
    return fields


def _saved_ap_channels(fields: dict[str, str]) -> int | None:
    """How many AP channels the file records (`snsApLfSy`'s first count), or
    None when the .meta does not say."""
    try:
        return int(fields["snsApLfSy"].split(",")[0])
    except (KeyError, ValueError):
        return None


def read_probe(meta: Path) -> RecordedProbe:
    """One imec stream's probe, from its `.meta`.

    Raises on nothing the file contains: what cannot be read is named in
    `problem` instead. The census records a segment once, and a landed file
    does not change, so a probe that raised would fail its segment on every
    pass and record nothing."""
    from probeinterface import read_spikeglx
    from probeinterface.neuropixels_tools import build_neuropixels_probe

    stream = f"imec{_STREAM.search(meta.name).group(1)}"
    try:
        fields = meta_fields(meta)
    except (OSError, UnicodeDecodeError) as exc:
        return RecordedProbe(stream=stream, serial=None, part_number=None, electrodes=None,
                             problem=f"the .meta could not be read: {exc}")
    serial = fields.get("imDatPrb_sn") or None
    part_number = fields.get("imDatPrb_pn") or None
    problems = [] if serial else ["the .meta names no serial (imDatPrb_sn)"]
    electrodes = None
    # A header naming a part number names the probe a second time. Where the
    # two disagree it is said; the sites are placed from imDatPrb_pn, as for
    # a header naming only the type (design spec
    # `2026-11-19-spikeglx-pn-header-design.md`).
    header = _IMRO_HEADER_FIRST.match(fields.get("~imroTbl", ""))
    named = header.group(1) if header else None
    if part_number is not None and named is not None and not named.isdigit() and named != part_number:
        problems.append(f"the imroTbl's header names part number {named}, the .meta {part_number} (imDatPrb_pn)")
    if part_number is None:
        problems.append("the .meta names no part number (imDatPrb_pn)")
    else:
        try:
            full = build_neuropixels_probe(part_number)
        except KeyError:
            problems.append(f"part number {part_number} is not in probeinterface's offline table, so its sites "
                            "cannot be placed")
        else:
            index = {contact: i for i, contact in enumerate(full.contact_ids)}
            # Anything probeinterface raises on a damaged table is a problem to
            # record, never a failed segment: it asserts on a missing imroTbl,
            # raises ValueError on a malformed one and TypeError on one holding
            # only its header (measured on 0.3.2, and again on 0.5.0; the final review's M1).
            try:
                placed = tuple(sorted(index[contact] for contact in read_spikeglx(meta).contact_ids))
            except Exception as exc:  # noqa: BLE001
                problems.append(f"the imroTbl could not be mapped onto {part_number}'s sites: "
                                f"{type(exc).__name__}: {exc}")
            else:
                # A table cut short parses as fewer sites than the file
                # records; read_spikeglx keeps only the saved channels, as
                # snsApLfSy counts them.
                saved = _saved_ap_channels(fields)
                if saved is not None and len(placed) != saved:
                    problems.append(f"the imroTbl places {len(placed)} of the {saved} AP channels the file records")
                else:
                    electrodes = placed
    return RecordedProbe(stream=stream, serial=serial, part_number=part_number, electrodes=electrodes,
                         problem="; ".join(problems) or None, imro_table=fields.get("~imroTbl"))


def read_run(nidq_bin: Path) -> list[RecordedProbe]:
    """Every probe the run whose NI stream is `nidq_bin` recorded, by stream."""
    return [read_probe(meta) for meta in _metas(Path(nidq_bin))]


def unmatched_probe_files(spikeglx: Path, nidq_bins: list[Path]) -> list[str]:
    """Every file or folder named `*imec*` under `spikeglx`, relative to it,
    that belongs to no probe `read_run` reads from any of `nidq_bins`: a stream
    whose `.ap.meta` is lost, LF files alone, another run's name. A probe may
    have recorded it, so a session with one is never taken to have recorded
    none (design spec `2026-12-23-ni-checks-design.md` section 5).

    `nidq_bins` are all of the session's, since a restart leaves two runs in
    one folder. A folder is named only when nothing under it is; the NI's own
    files and folders are never a probe's, whatever the run is called."""
    probes = tuple(meta.name.removesuffix("ap.meta") for path in nidq_bins for meta in _metas(Path(path)))
    of_the_ni = {parent for path in nidq_bins for parent in Path(path).parents}
    named = [path for path in sorted(spikeglx.rglob("*"))
             if "imec" in path.name.lower() and path not in of_the_ni and ".nidq." not in path.name]
    holding = {parent for path in named for parent in path.parents}
    return [str(path.relative_to(spikeglx)) for path in named
            if path not in holding and not path.name.startswith(probes)]


def positive_number(fields: dict[str, str], name: str, meta: Path) -> float:
    """A positive number of the `.meta`, by name."""
    try:
        value = float(fields[name])
    except (KeyError, ValueError):
        value = 0.0
    if not 0 < value < float("inf"):
        raise ValueError(f"{meta.name}: {name} is {fields.get(name, 'missing')}, and a positive number is needed")
    return value


def samples_per_channel(meta: Path, fields: dict[str, str]) -> int:
    """How many samples of each channel a probe's file has. `fields` is its `.meta`. Raises ValueError where that can't
    be said."""
    bin_path = meta.with_suffix(".bin")
    n_channels = int(positive_number(fields, "nSavedChans", meta))
    try:
        bin_path.stat()
    except FileNotFoundError as exc:
        # What the folder holds, and no fault of reading it, so not an OSError (`fit_probe_clock`).
        raise ValueError(f"{bin_path.name} is missing, and its .meta is there") from exc
    if n_values(bin_path, np.int16) % n_channels:
        raise ValueError(f"{bin_path.name}: {n_values(bin_path, np.int16)} int16 samples do not divide into the "
                         f"{n_channels} channels its .meta declares, so it was cut short or is another recording's")
    return n_rows(bin_path, n_channels, np.int16)


def wave_edges(ap_meta: Path, fields: dict[str, str], duration_s: float) -> sync_wave.Edges:
    """The edges of the 1 Hz wave in one probe's AP file of `duration_s`, in its own seconds. `fields` is its `.meta`.

    The wave is in the SY word, the last channel saved. The AP file is read and not the LF one: its SY word is
    sampled twelve times as often, and a Neuropixels 2.0 probe has no LF file. Every page of the file is read for that
    one channel."""
    rate_hz = positive_number(fields, "imSampRate", ap_meta)
    n_channels = int(positive_number(fields, "nSavedChans", ap_meta))
    counts = fields.get("snsApLfSy", "").split(",")
    n_sy = counts[2].strip() if len(counts) == 3 else ""
    if not (n_sy.isascii() and n_sy.isdigit()):
        raise ValueError(f"{ap_meta.name}: its snsApLfSy does not say how many SY channels it has, and one would hold "
                         "the wave")
    if int(n_sy) == 0:
        raise ValueError(f"{ap_meta.name}: the file has no SY channel, which would hold the wave")
    if int(n_sy) > 1:
        raise ValueError(f"{ap_meta.name}: the file has {int(n_sy)} SY channels, and this software knows only a file "
                         "with one, so the wave was not looked for")
    words = column_chunks(ap_meta.with_suffix(".bin"), n_channels, n_channels - 1, np.int16)
    return ni_lines.wave_on(words, ni_lines.PROBE_WAVE_BIT, rate_hz, duration_s,
                            f"the probe's line (bit {ni_lines.PROBE_WAVE_BIT} of its SY channel)")


@dataclasses.dataclass(frozen=True)
class ProbeClockFit:
    """How one probe's clock was placed on the NI card's: `ephys.ProbeClock`'s columns."""

    method: str  # "wave" or "header"
    reason: str  # why not by the wave; empty for "wave"
    clock: sync_wave.ClockMap
    sample_rate_hz: float | None = None  # the AP file's, by its header
    n_samples: int | None = None
    n_pairs: int = 0
    n_unpaired_probe: int = 0
    n_unpaired_ni: int = 0
    unpaired_share: float | None = None
    longest_gap_s: float | None = None
    end_difference_s: float | None = None
    drift_ppm: float | None = None
    residual_us_max: float | None = None


def fit_probe_clock(nidq_bin: Path, stream: str) -> ProbeClockFit:
    """The clock of the probe `stream` ("imec0") of the run whose NI file is `nidq_bin`.

    What the files hold never raises, as in `read_probe`: a landed file does not change, so a wave that can't be used
    is the headers' map with the reason, a missing `.ap.bin` beside its `.meta` among them.

    **Every OSError raises**, too many open files or a disk that did not answer as much as a file that is gone: it
    passes, and a reason recorded for it would stay. FileNotFoundError where the run's folder, its NI file or the
    probe's `.meta` is gone. The segment was placed from the one and the census read the other, so they were there: the
    session's folder has been freed or moved, whole."""
    ap_meta = ap_meta_of(nidq_bin, stream)
    probe = ni = rate_hz = n_samples = None
    duration_s = 0.0
    try:
        # What the probe's file is, which costs nothing and is stored whatever becomes of the wave.
        fields = meta_fields(ap_meta)
        rate_hz = positive_number(fields, "imSampRate", ap_meta)
        n_samples = samples_per_channel(ap_meta, fields)
        duration_s = n_samples / rate_hz
        # The NI's edges before the probe's: its file is a small part of the size, and one without the line needs no
        # probe's file read.
        ni, ni_duration_s = ni_lines.wave_edges(nidq_bin)
        probe = wave_edges(ap_meta, fields, duration_s)
        paired = sync_wave.pair(probe, ni)
        clock, drift_ppm, residual_us_max = sync_wave.build(paired, duration_s)
    except ValueError as exc:
        needed = (ap_meta, nidq_bin, nidq_bin.with_suffix(".meta"))
        gone = [path.name for path in needed if not path.is_file()]
        if gone:
            raise FileNotFoundError(f"{nidq_bin.parent}: {', '.join(gone)} gone while the clock was read") from exc
        # The reason goes to wl.works, which has no use for this machine's folders.
        reason = str(exc).replace(f"{ap_meta.parent}{os.sep}", "").replace(f"{nidq_bin.parent}{os.sep}", "")
        return ProbeClockFit("header", reason, sync_wave.from_headers(duration_s), rate_hz, n_samples,
                             n_unpaired_probe=len(probe or ()), n_unpaired_ni=len(ni or ()))
    return ProbeClockFit(
        "wave", "", clock, rate_hz, n_samples, n_pairs=len(paired.ni_s), n_unpaired_probe=paired.n_unpaired_probe,
        n_unpaired_ni=paired.n_unpaired_ni, unpaired_share=paired.unpaired_share,
        longest_gap_s=sync_wave.longest_gap_s(paired, clock, duration_s, ni_duration_s),
        end_difference_s=sync_wave.end_difference_s(clock, duration_s, ni_duration_s),
        drift_ppm=drift_ppm, residual_us_max=residual_us_max)
