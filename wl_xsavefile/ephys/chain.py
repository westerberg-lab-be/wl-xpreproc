"""The filters every neural signal goes through, and which channels were bad (design specs
`2026-08-26-phase-2b2-reader-and-chain-design.md` section 5 and `2026-12-25-neural-signals-design.md` section 3).

The order is fixed: align the channels' sample times, high-pass (AP only), find the bad channels, interpolate the dead
and the noisy ones, subtract the median over the live channels (AP by default). Each step is SpikeInterface's own;
what is here is the order, the places the bad channels are looked for, and the margins.

**The margins are longer than SpikeInterface's.** Aligning a channel by a part of a sample draws on samples far from it,
less and less, so a stretch read alone differs from the same stretch of a longer read near its edges. With the 40 ms and
17 ms of 0.105.4 that was up to 1.7 uV in the LF band and 0.16 uV in the AP band, measured on 2026-12-26 on noise of
the probe's own bandwidth with an offset of 1 mV; what a file holds would depend on how it was cut up to be read.

**Nothing is drawn at random.** `detect_bad_channels` looks at 100 random places and has other labels with another
seed. Its rule is used, on stretches evenly spaced over the segment.

SpikeInterface is imported where it is used, as in `ephys/reader.py`."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from wl_xsavefile.ephys.gaps import filled, shortest
from wl_xsavefile.ephys.params import PreprocessingApParams, PreprocessingLfParams, built

if TYPE_CHECKING:
    from spikeinterface.core import BaseRecording

#: Samples read on each side of a stretch to align it. More in the LF band, whose field is far higher than its noise;
#: at 2500 Hz they are two seconds, and cheap.
_SHIFT_MARGIN_AP, _SHIFT_MARGIN_LF = 3000, 5000
#: How far a stretch that bad channels are looked for in stays from a gap, whose step the filters spread.
_CLEAR_OF_A_GAP_S = 0.02
#: Periods of the high-pass read on each side to filter it. SpikeInterface takes 5.
_HIGHPASS_MARGIN_PERIODS = 10
#: A channel that moves by less than this (uV) over a stretch is flat: no converter has a step as small.
_FLAT_UV = 0.01
#: What `detect_bad_channels_ibl` returns.
_LABELS = np.array(["good", "dead", "noise", "out"])
_OUT = 3
_BAD = ("dead", "noise")


class TooShort(ValueError):
    """A segment shorter than one stretch, too short to say which channels are bad."""


class NothingRecorded(ValueError):
    """A segment without one stretch free of missed samples."""


class NoSites(ValueError):
    """A recording that does not say where its channels are, so none can be compared with its neighbours."""


class NothingLeft(ValueError):
    """A recording without one good channel, of which nothing can be made."""


class NoSuchChannel(ValueError):
    """A person's label for a channel that the recording does not have."""


@dataclass(frozen=True)
class Labels:
    """What each channel of a recording is, in the recording's order: "good", "dead", "noise" or "out" (of the brain),
    and whether `filtered` replaces it by its neighbours."""

    channel_ids: list[str]
    label: list[str]
    interpolated: list[bool]


def find_labels(recording: BaseRecording, params: PreprocessingApParams | PreprocessingLfParams) -> Labels:
    """Which channels of `recording`, as `ephys/reader.py` opens it, are bad.

    Each of `n_stretches` stretches, evenly spaced and never overlapping, gives every channel a label; a shorter segment
    gives as many as fit. A channel is good if it was in at least half of them, and otherwise the bad label it was given
    most often: "dead", "noise" or "out", the first of them in a tie. A person's labels (`params.labels`) stand over
    what was found.

    A stretch that meets samples the probe missed (`ephys/gaps.py`) moves to the nearest place without any in its share
    of the segment, and is dropped where there is none.

    The AP band is judged after its high-pass. The LF band is judged as it is, since that is the signal kept: where the
    field turns over along the probe, sites above may be labelled "out" that are in the brain. In the LF chain nothing
    follows from that label but that a dead channel among them is not interpolated."""
    from spikeinterface.core import order_channels_by_depth

    built(params)
    if not recording.has_channel_location():
        raise NoSites("the recording does not say where its channels are, so its bad channels cannot be found")
    rate_hz, n_samples = recording.get_sampling_frequency(), recording.get_num_samples()
    length = round(params.stretch_s * rate_hz)
    if n_samples < length:
        raise TooShort(f"{n_samples / rate_hz:.3f} s is too short to find bad channels in, which takes "
                       f"{params.stretch_s:g} s")
    count = min(params.n_stretches, n_samples // length)
    # Each in the middle of its share of the segment, so away from the ends, where filters have nothing to go on.
    middles = [round((k + 0.5) * n_samples / count - length / 2) for k in range(count)]
    placed = [_clear_of_gaps(recording, middle, length, k * n_samples // count, (k + 1) * n_samples // count)
              for k, middle in enumerate(middles)]
    starts = [start for start in placed if start is not None]
    if not starts:
        raise NothingRecorded(f"the probe missed samples all through the segment, so there is no stretch of "
                              f"{params.stretch_s:g} s to find bad channels in")
    order, back = order_channels_by_depth(recording, dimensions=("x", "y"))
    conditioned = _conditioned(recording, params)
    votes = []
    for start in starts:
        traces = conditioned.get_traces(start_frame=start, end_frame=start + length)
        votes.append(_LABELS[_judged(traces[:, order], rate_hz, params)[back]])
    label = [_most(column) for column in np.array(votes).T.tolist()]
    if params.labels:
        numbers = recording.get_property("channel").tolist()
        for channel, said in params.labels.items():
            if channel not in numbers:
                raise NoSuchChannel(f"the parameters label channel {channel}, which this recording does not have")
            label[numbers.index(channel)] = said
    bad = np.isin(label, _BAD)
    interpolated = np.zeros(len(label), dtype=bool)
    if bad.any() and not bad.all():
        interpolated[bad] = _weights(recording, bad).any(axis=0)
    return Labels(recording.channel_ids.tolist(), label, interpolated.tolist())


def _clear_of_gaps(recording: BaseRecording, start: int, length: int, first: int, last: int) -> int | None:
    """The start nearest to `start` of a stretch in `[first, last)` that stays clear of every gap, or None."""
    clear, n_samples = round(_CLEAR_OF_A_GAP_S * recording.get_sampling_frequency()), recording.get_num_samples()
    fewest = shortest(recording.get_num_channels())
    # Far enough to know a gap of which one sample is too near.
    beside = clear + fewest

    def gaps(begin: int, end: int) -> np.ndarray:
        return filled(recording, fewest, max(begin - beside, 0), min(end + beside, n_samples))

    if not len(gaps(start, start + length)):
        return start
    # The whole share is read only now. A gap just far enough away gives `start` itself.
    met = gaps(first, last)
    places = [at for at in (*(met[:, 0] - clear - length), *(met[:, 1] + clear)) if first <= at <= last - length]
    free = [int(at) for at in places if np.all((met[:, 1] + clear <= at) | (met[:, 0] - clear >= at + length))]
    return min(free, key=lambda at: abs(at - start), default=None)


def _judged(traces: np.ndarray, rate_hz: float, params: PreprocessingApParams | PreprocessingLfParams) -> np.ndarray:
    """One stretch's labels, as places in `_LABELS`: SpikeInterface's rule, on channels in order from the tip up.

    It is asked twice where some channels are out of the brain. The rule measures each channel against the median of
    all, and with most of a probe outside there is so little in that median that sound channels in the brain differ by
    more than its thresholds. So those inside are judged again among themselves.

    With under a fifth of the probe inside, on synthetic noise, the top is no longer found and all of it passes for
    good. Then a person has to say it."""
    from spikeinterface.preprocessing.detect_bad_channels import detect_bad_channels_ibl

    def judge(some: np.ndarray) -> np.ndarray:
        # A flat median divides by nought. What that leaves unlabelled is seen to below.
        with np.errstate(invalid="ignore", divide="ignore"):
            return detect_bad_channels_ibl(
                some, rate_hz, psd_hf_threshold=params.psd_hf_threshold, dead_channel_thr=params.dead,
                noisy_channel_thr=params.noisy, outside_channel_thr=params.outside, outside_channels_location="top")

    codes = judge(traces)
    inside = codes != _OUT
    if inside.any() and not inside.all():
        again = judge(traces[:, inside])
        # The top is found once: a second look at a shorter probe would only take more off it.
        codes[inside] = np.where(again == _OUT, codes[inside], again)
    # Where the median is flat, no channel differs from it.
    codes[(codes == 0) & (np.ptp(traces, axis=0) < _FLAT_UV)] = 1
    return codes


def filtered(recording: BaseRecording, params: PreprocessingApParams | PreprocessingLfParams,
             labels: Labels) -> BaseRecording:
    """`recording` through the chain, in float32 microvolts: worked out for a stretch when it is read, and the same
    however it is cut up, to 0.1 uV where no channel's offset is over 1 mV. The difference grows with the offset.

    A dead or noisy channel is replaced by its neighbours where it has a live one in reach, and else keeps its samples
    and stays out of the median. So does a channel outside the brain. At the two ends of a segment the filters have
    nothing to go on, and the first and last few milliseconds are not to be trusted."""
    from spikeinterface.preprocessing import common_reference, interpolate_bad_channels

    built(params)
    if labels.channel_ids != recording.channel_ids.tolist():
        raise ValueError("the labels are another recording's: their channels are not this one's, in its order")
    if "good" not in labels.label:
        raise NothingLeft(f"none of the {len(labels.label)} channels is good")
    made = _conditioned(recording, params)
    bad, interpolated = np.isin(labels.label, _BAD), np.array(labels.interpolated)
    if interpolated.any():
        # Nothing of a bad channel that keeps its samples goes into another.
        weights = np.zeros((len(bad), interpolated.sum()))
        weights[~bad] = _weights(recording, bad)[:, interpolated[bad]]
        made = interpolate_bad_channels(made, bad_channel_ids=recording.channel_ids[interpolated],
                                        weights=weights[~interpolated])
    if params.reference_mode == "global_cmr":
        live = interpolated | (np.array(labels.label) == "good")
        made = common_reference(made, reference="global", operator="median",
                                ref_channel_ids=recording.channel_ids[live].tolist())
    return made


def _conditioned(recording: BaseRecording, params: PreprocessingApParams | PreprocessingLfParams) -> BaseRecording:
    """The steps before the bad channels are looked for: aligned and, for the AP chain, high-passed.

    A recording that does not say when its channels are sampled is not aligned. That is an Intan's: `reader.open_probe`
    refuses a probe of which it is not known."""
    from spikeinterface.preprocessing import highpass_filter, phase_shift

    ap = isinstance(params, PreprocessingApParams)
    made = recording
    if recording.get_property("inter_sample_shift") is not None:
        margin = _SHIFT_MARGIN_AP if ap else _SHIFT_MARGIN_LF
        made = phase_shift(made, margin_ms=margin / recording.get_sampling_frequency() * 1000)
    if ap:
        made = highpass_filter(made, freq_min=params.highpass_hz,
                               margin_ms=_HIGHPASS_MARGIN_PERIODS / params.highpass_hz * 1000)
    return made


def _weights(recording: BaseRecording, bad: np.ndarray) -> np.ndarray:
    """How much of each live channel goes into each bad one, (live, bad): SpikeInterface's own, by distance. A column of
    noughts is a channel with no live one in reach."""
    from spikeinterface.preprocessing.interpolate_bad_channels import estimate_recommended_sigma_um
    from spikeinterface.preprocessing.preprocessing_tools import get_kriging_channel_weights

    sites = recording.get_channel_locations()
    return get_kriging_channel_weights(sites[~bad], sites[bad], estimate_recommended_sigma_um(recording), p=1.3)


def _most(votes: list[str]) -> str:
    """A channel bad in more than half the stretches is bad, though it was not called the same in each. Which of the bad
    labels were given equally often is settled by the order of `_LABELS`, so that it is not the stretches' order."""
    times = Counter(votes)
    if 2 * times["good"] >= len(votes):
        return "good"
    return max(_LABELS[1:].tolist(), key=times.__getitem__)
