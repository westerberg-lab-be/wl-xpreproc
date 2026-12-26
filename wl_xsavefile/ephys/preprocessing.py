"""One segment of one probe looked at for `ephys.Preprocessing` (design spec `2026-12-25-neural-signals-design.md`
section 3): its files opened, and its bad channels found, or the reason they were not.

No table is read here. `schema/ephys.py` gives what the database says of the probe, and stores what comes back."""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from wl_xsavefile.ephys.chain import (
    NoSites,
    NoSuchChannel,
    NothingLeft,
    NothingRecorded,
    TooShort,
    filtered,
    find_labels,
)
from wl_xsavefile.ephys.params import PreprocessingApParams, PreprocessingLfParams
from wl_xsavefile.ephys.reader import SitesDisagree, Unreadable, check_sites, open_intan, open_probe, stimulated
from wl_xsavefile.ephys.spikeglx_probes import ap_meta_of
from wl_xsavefile.timebase._rhs_header import INFO_FILENAME

if TYPE_CHECKING:
    from spikeinterface.core import BaseRecording


_INTAN = "rhs"


class Stimulated(ValueError):
    """An Intan recording made with stimulation, whose artifacts nothing removes yet."""


#: What is wrong with the recording or with what a person chose, and stays so. Anything else raises: a fault of the
#: machine passes, one of the program is not the recording's, and a choice that is not built is refused when it is made.
_FAULTS = (Unreadable, SitesDisagree, TooShort, NothingRecorded, NoSites, NothingLeft, NoSuchChannel, Stimulated)


def open_segment(run: Path, system: str, stream: str | None, band: Literal["ap", "lf"],
                 electrodes: Iterable[dict]) -> BaseRecording:
    """The samples of one probe in one segment: `stream` ("imec0") of the run whose NI file is `run`, whose sites must
    be `electrodes` (`reader.check_sites`), or the Intan recording in the folder `run`."""
    if system != _INTAN:
        recording = open_probe(run, stream, band)
        check_sites(recording, electrodes)
        return recording
    recording = open_intan(run)
    if stimulated(run):
        raise Stimulated("the Intan stimulated in this recording, and its artifacts are not removed yet, so nothing "
                         "is made of it")
    return recording


def look(run: Path, system: str, stream: str | None, band: Literal["ap", "lf"], electrodes: Iterable[dict],
         params: PreprocessingApParams | PreprocessingLfParams) -> tuple[str, list[dict]]:
    """`(problem, channels)` of one probe in one segment: a row for each channel (`electrode`, `label`, `interpolated`,
    and `overridden`, where the label is a person's), or none and why.

    **Files that are gone raise,** as in `fit_probe_clock` and for its reason: the session's folder has been freed or
    moved, whole, and a problem recorded for that would stay. So does every OSError."""
    try:
        recording = open_segment(run, system, stream, band, electrodes)
        labels = find_labels(recording, params)
        # Nothing is read. What cannot be filtered is found out here, not by the stage that wants the signal.
        filtered(recording, params, labels)
    except _FAULTS as exc:
        folder = run if system == _INTAN else run.parent
        needed = ((run / INFO_FILENAME,) if system == _INTAN
                  else (ap_meta_of(run, stream), run, run.with_suffix(".meta")))
        gone = [path.name for path in needed if not path.is_file()]
        if gone:
            raise FileNotFoundError(f"{folder}: {', '.join(gone)} gone while the channels were looked at") from exc
        # A person reads it in the report. This machine's folders are not for the database.
        return str(exc).replace(f"{folder}{os.sep}", ""), []
    return "", [
        {"electrode": electrode, "label": label, "interpolated": interpolated, "overridden": channel in params.labels}
        for electrode, channel, label, interpolated in zip(
            recording.get_property("electrode").tolist(), recording.get_property("channel").tolist(), labels.label,
            labels.interpolated, strict=True)]
