"""What a probe did not record (design spec `2026-12-25-neural-signals-design.md` sections 4 and 9).

SpikeGLX puts zeros where the hardware missed samples, so that a file keeps its length: every channel nought, and in the
SY word bit 11 set, with the flags of the words beside it. It lists each run of them, as `(sample, how many)`, in
`<run>.missed_samples.imec<N>.txt` at the top of the data folder (its `Markdown/Metrics_Help.md`, and
`AIQ::enqueueZeroIM` in `Src-run/AIQ.cpp`, at 56ce7ad9, read on 2026-12-26). That list is not in the session's folder,
stops at 30,000 runs, and counts from the start of the acquisition and not of the file. Nor is the bit read here: the
zeros themselves are what must not pass for a recording, whatever wrote them.

A few channels at nought for a few samples is noise (`shortest`)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from spikeinterface.core import BaseRecording

#: Samples looked at together: 230 MB of 384 channels.
_CHUNK = 300_000
#: So many channels, spread over the file's, are looked at first. Most samples are settled by them.
_FIRST_LOOK = 8
#: As many stored zeros in a row over all channels as noise never makes: at most about half of a quiet channel's
#: samples are zero.
_NOT_BY_CHANCE = 96


def shortest(n_channels: int) -> int:
    """How many samples in a row must be zero on all of `n_channels` before it is a gap and not noise."""
    return max(1, -(-_NOT_BY_CHANCE // n_channels))


def filled(recording: BaseRecording, min_samples: int = 3, first: int = 0, last: int | None = None) -> np.ndarray:
    """The runs `[first, last)` of at least `min_samples` samples at which every channel of `recording`, as
    `ephys/reader.py` opens it, holds the stored zero: `(n, 2)`, in order. The stored numbers are looked at, before the
    scale and the offset. With `first` and `last`, what of the runs lies between those samples."""
    from spikeinterface.preprocessing.normalize_scale import ScaleRecording

    stored = recording.get_parent() if isinstance(recording, ScaleRecording) else recording
    last = stored.get_num_samples() if last is None else last
    ids = stored.channel_ids
    few = ids[np.unique(np.linspace(0, len(ids) - 1, _FIRST_LOOK).round().astype(int))]
    runs: list[list[int]] = []
    for start in range(first, last, _CHUNK):
        stop = min(start + _CHUNK, last)
        zero = ~stored.get_traces(start_frame=start, end_frame=stop, channel_ids=few).any(axis=1)
        maybe = np.flatnonzero(zero)
        if len(few) < len(ids) and len(maybe):
            a, b = maybe[0], maybe[-1] + 1
            zero[a:b] &= ~stored.get_traces(start_frame=start + a, end_frame=start + b).any(axis=1)
        for a, b in np.flatnonzero(np.diff(zero, prepend=False, append=False)).reshape(-1, 2).tolist():
            if runs and runs[-1][1] == start + a:
                runs[-1][1] = start + b
            else:
                runs.append([start + a, start + b])
    found = np.array(runs, dtype=np.int64).reshape(-1, 2)
    return found[found[:, 1] - found[:, 0] >= min_samples]
