"""`ephys/chain.py`: the filters and the bad channels (design specs `2026-08-26-phase-2b2-reader-and-chain-design.md`
section 5 and `2026-12-25-neural-signals-design.md` section 3)."""

from __future__ import annotations

import functools

import numpy as np
import pytest
from probeinterface.neuropixels_tools import build_neuropixels_probe
from scipy.signal import butter, resample, sosfilt
from spikeinterface.core import NumpyRecording

from tests.ephys.recorded_run import AP_BIT_UV, write_run
from wl_xsavefile.ephys.chain import Labels, NoSites, NothingLeft, NothingRecorded, TooShort, filtered, find_labels
from wl_xsavefile.ephys.params import NotBuilt, PreprocessingApParams, PreprocessingLfParams
from wl_xsavefile.ephys.reader import open_probe

AP, LF = PreprocessingApParams(), PreprocessingLfParams()
AP_HZ, LF_HZ = 30_000, 2500
N = 96
DEAD, NOISY, TOP = [20, 41], [60], list(range(80, N))


def _recording(uv: np.ndarray, rate_hz: float, shifts=None, channels=None) -> NumpyRecording:
    """`uv` on the lowest sites of a Neuropixels 1.0, with what `reader.open_probe` says of a channel."""
    channels = np.arange(uv.shape[1]) if channels is None else np.asarray(channels)
    probe = build_neuropixels_probe("NP1000").get_slice(channels)
    probe.set_device_channel_indices(np.arange(len(channels)))
    recording = NumpyRecording([uv.astype(np.float32)], rate_hz, channel_ids=[f"AP{c}" for c in channels])
    recording.set_probe(probe)
    recording.set_channel_gains(1.0)
    recording.set_channel_offsets(0.0)
    recording.set_property("channel", channels)
    # Channels 0 and 1 are read first, then 2 and 3, twelve to a converter.
    steps = 13 if rate_hz == AP_HZ else 12
    recording.set_property("inter_sample_shift", (channels % 24 // 2) / steps if shifts is None else np.asarray(shifts))
    return recording


def _brain(rate_hz: float, seconds: float, seed: int = 0, n: int = N) -> np.ndarray:
    """What every site in the brain shares, and each one's own noise. In the LF band the shared part is slow."""
    rng = np.random.default_rng(seed)
    shared = rng.normal(0, 10, (round(rate_hz * seconds), 1))
    if rate_hz == LF_HZ:
        shared = 60 * _slow(rng, len(shared), 1, rate_hz) + shared / 5
    return shared + rng.normal(0, 4, (len(shared), n))


def _slow(rng, n_samples: int, n: int, rate_hz: float) -> np.ndarray:
    """1/f, of height 1."""
    frequency = np.fft.rfftfreq(n_samples, 1 / rate_hz)
    wave = np.fft.irfft(np.fft.rfft(rng.normal(size=(n_samples, n)), axis=0) / np.maximum(frequency, 1)[:, None],
                        n_samples, axis=0)
    return wave / wave.std(axis=0)


def _planted(rate_hz: float, seconds: float = 4.0, top=TOP, dead=DEAD, noisy=NOISY) -> np.ndarray:
    rng = np.random.default_rng(7)
    uv = _brain(rate_hz, seconds)
    uv[:, dead] = rng.normal(0, 1, (len(uv), len(dead)))
    uv[:, noisy] += rng.normal(0, 80, (len(uv), len(noisy)))
    uv[:, top] = rng.normal(0, 4, (len(uv), len(top)))
    return uv


def _by_label(labels: Labels) -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for name, label in zip(labels.channel_ids, labels.label, strict=True):
        found.setdefault(label, []).append(int(name[2:]))
    return {label: sorted(channels) for label, channels in found.items() if label != "good"}


BANDS = pytest.mark.parametrize(("rate_hz", "params"), [(AP_HZ, AP), (LF_HZ, LF)], ids=["ap", "lf"])


# -- bad channels ----------------------------------------------------------------------------------------------------


@BANDS
def test_the_planted_channels_are_found_and_no_good_one_is(rate_hz, params):
    labels = find_labels(_recording(_planted(rate_hz), rate_hz), params)
    assert _by_label(labels) == {"dead": DEAD, "noise": NOISY, "out": TOP}
    assert labels.channel_ids == [f"AP{c}" for c in range(N)]
    assert [c for c in range(N) if labels.interpolated[c]] == sorted(DEAD + NOISY)


@BANDS
def test_a_probe_wholly_in_the_brain_has_no_bad_channel(rate_hz, params):
    assert _by_label(find_labels(_recording(_brain(rate_hz, 3), rate_hz), params)) == {}


@pytest.mark.parametrize("first_out", [70, 48, 30])
def test_a_probe_mostly_outside_is_out_at_the_top_only(first_out):
    """The median is then mostly of channels outside, and sound ones inside differ from it."""
    uv = _brain(AP_HZ, 3)
    top = list(range(first_out, N))
    uv[:, top] = np.random.default_rng(1).normal(0, 4, (len(uv), len(top)))
    uv[:, 7] = np.random.default_rng(2).normal(0, 1, len(uv))
    assert _by_label(find_labels(_recording(uv, AP_HZ), AP)) == {"dead": [7], "out": top}


def test_a_quiet_stretch_of_the_probe_below_its_top_is_not_out():
    """Only the end above the brain is outside it: sites in between, or at the tip, are not labelled so."""
    for quiet in (range(30, 60), range(0, 30)):
        uv = _brain(AP_HZ, 3)
        uv[:, list(quiet)] = np.random.default_rng(1).normal(0, 4, (len(uv), len(quiet)))
        assert "out" not in _by_label(find_labels(_recording(uv, AP_HZ), AP))


def test_labels_follow_the_sites_and_not_the_files_order():
    """A file may hold a part of the channels, and a table of several banks puts them out of order along the probe."""
    order = np.random.default_rng(2).permutation(np.delete(np.arange(N), [5, 33]))
    labels = find_labels(_recording(_planted(AP_HZ)[:, order], AP_HZ, channels=order), AP)
    assert labels.channel_ids == [f"AP{c}" for c in order]
    assert _by_label(labels) == {"dead": DEAD, "noise": NOISY, "out": TOP}


@pytest.mark.parametrize(("share", "found"), [(0.6, {"dead": [30]}), (0.4, {}), (0.5, {})])
def test_a_channel_dead_for_a_part_of_the_file_is_what_it_was_for_most_of_it(share, found):
    """Half and half is good: a channel is not given up on a tie."""
    uv = _brain(AP_HZ, 10)
    dead = slice(0, round(share * len(uv)))
    uv[dead, 30] = np.random.default_rng(3).normal(0, 1, len(uv[dead]))
    assert _by_label(find_labels(_recording(uv, AP_HZ), AP)) == found


@pytest.mark.parametrize(("votes", "said"), [
    ({"dead": 5, "noise": 5}, "dead"), ({"good": 4, "dead": 3, "noise": 3}, "dead"),
    ({"good": 5, "dead": 5}, "good"), ({"good": 5, "noise": 5}, "good"), ({"good": 4, "noise": 6}, "noise"),
    ({"good": 4, "dead": 2, "noise": 2, "out": 2}, "dead"), ({"noise": 5, "out": 5}, "noise"),
    ({"good": 4, "dead": 1, "noise": 2, "out": 3}, "out"),
])
def test_a_channel_bad_in_most_stretches_is_bad_whatever_it_was_called(monkeypatch, votes, said):
    """Dead in five and noisy in five is bad in ten, and never "good". Neither does the order of the stretches count."""
    from wl_xsavefile.ephys import chain

    said_so = [label for label, times in votes.items() for _ in range(times)]
    for order in (said_so, said_so[::-1]):
        left = iter(order)

        def judged(traces, *_args, left=left):
            codes = np.zeros(traces.shape[1], dtype=int)
            codes[7] = chain._LABELS.tolist().index(next(left))
            return codes

        monkeypatch.setattr(chain, "_judged", judged)
        assert find_labels(_recording(_brain(AP_HZ, 10), AP_HZ), AP).label[7] == said


def test_two_runs_give_equal_labels():
    """On channels at the edge of being bad, where stretches picked at random would differ."""
    uv = _brain(AP_HZ, 12)
    rng = np.random.default_rng(4)
    for channel in range(10, 60, 5):
        uv[:, channel] *= np.repeat(rng.uniform(0.2, 0.8, 12), AP_HZ)
    np.random.seed(1)
    first = find_labels(_recording(uv, AP_HZ), AP)
    np.random.seed(2)
    assert find_labels(_recording(uv, AP_HZ), AP) == first


@pytest.mark.parametrize(("seconds", "stretches"), [(1.0, 1), (3.5, 3), (10.0, 10), (25.0, 10)])
def test_stretches_are_spread_evenly_and_never_overlap(monkeypatch, seconds, stretches):
    read = []

    class Watched(NumpyRecording):
        def get_traces(self, start_frame=None, end_frame=None, **said):
            # Gaps are looked for on a few channels.
            if said.get("channel_ids") is None:
                read.append((start_frame, end_frame))
            return super().get_traces(start_frame=start_frame, end_frame=end_frame, **said)

    monkeypatch.setattr("wl_xsavefile.ephys.chain._conditioned", lambda recording, params: recording)
    uv = _brain(LF_HZ, seconds)
    recording = _recording(uv, LF_HZ)
    recording.__class__ = Watched
    find_labels(recording, LF)
    starts, ends = np.array(read).T
    assert len(read) == stretches and np.all(ends - starts == LF_HZ)
    assert np.all(starts[1:] >= ends[:-1]) and starts[0] >= 0 and ends[-1] <= len(uv)
    assert np.ptp(np.diff(starts)) <= 1 if stretches > 1 else True
    # As far from the start as from the end.
    assert abs(starts[0] - (len(uv) - ends[-1])) <= 1


@BANDS
def test_a_recording_with_40_gaps_keeps_its_labels(rate_hz, params):
    """Filled with zeros where channels stand 1 mV off nought, one of them in each stretch the labels are taken from.
    A gap is a step of that size on every channel."""
    uv = np.rint(_planted(rate_hz, 20) + np.resize([1000.0, -1000.0, 700.0], N))
    without = find_labels(_recording(uv, rate_hz), params)
    for at_s in np.linspace(0.25, 19.5, 40):
        uv[round(at_s * rate_hz):round((at_s + 0.02) * rate_hz)] = 0
    for at_s in 2 * np.arange(10) + 1.0:
        uv[round((at_s - 0.01) * rate_hz):round((at_s + 0.01) * rate_hz)] = 0
    assert find_labels(_recording(uv, rate_hz), params.model_copy(update={"stretch_s": 0.3})) == without
    assert _by_label(without) == {"dead": DEAD, "noise": NOISY, "out": TOP}


def _stretches(monkeypatch, uv, params=AP) -> list[tuple[int, int]]:
    """What `find_labels` judged, in samples."""
    from wl_xsavefile.ephys import chain

    judged = []

    class Watched:
        def __init__(self, recording):
            self.recording = recording

        def get_traces(self, start_frame, end_frame):
            judged.append((start_frame, end_frame))
            return self.recording.get_traces(start_frame=start_frame, end_frame=end_frame)

    conditioned = chain._conditioned
    with monkeypatch.context() as patched:
        patched.setattr(chain, "_conditioned", lambda *args: Watched(conditioned(*args)))
        find_labels(_recording(uv, AP_HZ), params)
    return judged


def test_a_stretch_that_meets_a_gap_moves_to_the_nearest_place_without_one(monkeypatch):
    """Clear of the gap by 20 ms, which its step reaches into the filters, and never into the next stretch's share. One
    with no such place is dropped, and the others stay where they are."""
    params = AP.model_copy(update={"n_stretches": 4, "stretch_s": 0.5})
    uv = _brain(AP_HZ, 8, n=24)
    plain = _stretches(monkeypatch, uv, params)
    assert plain == [(22_500 + 60_000 * k, 37_500 + 60_000 * k) for k in range(4)]
    # In the first share the nearer side is after the gap, in the second before it, and the third has no half second.
    uv[23_000:23_100] = uv[97_000:97_300] = 0
    for at in range(120_000, 180_000, 12_000):
        uv[at:at + 10] = 0
    guard = 600
    assert _stretches(monkeypatch, uv, params) == [
        (23_100 + guard, 38_100 + guard), (82_000 - guard, 97_000 - guard), plain[3]]
    # Near enough to reach into it, though not in it.
    uv = _brain(AP_HZ, 8, n=24)
    uv[37_500 + guard - 1:37_500 + guard + 50] = 0
    uv[82_500 - guard - 50:82_500 - guard] = 0
    assert _stretches(monkeypatch, uv, params) == [(22_499, 37_499), *plain[1:]]


def test_a_recording_with_no_stretch_free_of_gaps_is_named():
    uv = _brain(AP_HZ, 3)
    uv[::AP_HZ // 2] = 0
    for nothing in (uv, np.zeros((2 * AP_HZ, N))):
        with pytest.raises(NothingRecorded, match="1 s"):
            find_labels(_recording(nothing, AP_HZ), AP)


def test_a_segment_too_short_to_judge_is_named():
    with pytest.raises(TooShort, match=r"0\.9.* s"):
        find_labels(_recording(_brain(AP_HZ, 0.9), AP_HZ), AP)


def test_a_recording_without_sites_is_named():
    """An Intan recording, until somebody says where its electrodes are."""
    bare = NumpyRecording([_brain(AP_HZ, 2).astype(np.float32)], AP_HZ)
    with pytest.raises(NoSites):
        find_labels(bare, AP)


def test_a_flat_probe_is_dead_and_nothing_can_be_made_of_it():
    """Compared with a probe whose channels all stand still, no channel is unlike it: each would be labelled good."""
    recording = _recording(np.full((2 * AP_HZ, N), 7.0), AP_HZ)
    labels = find_labels(recording, AP.model_copy(update={"n_stretches": 2, "stretch_s": 0.5}))
    assert set(labels.label) == {"dead"}
    with pytest.raises(NothingLeft):
        filtered(recording, AP, labels)


def test_a_person_overrides_what_was_found():
    params = AP.model_copy(update={"labels": {20: "good", 3: "dead", 79: "out"}})
    recording = _recording(_planted(AP_HZ), AP_HZ)
    labels = find_labels(recording, params)
    assert _by_label(labels) == {"dead": [3, 41], "noise": NOISY, "out": [79, *TOP]}
    assert labels.interpolated[3] and not labels.interpolated[20]
    with pytest.raises(ValueError, match="channel 200"):
        find_labels(recording, AP.model_copy(update={"labels": {200: "dead"}}))


def test_an_override_goes_by_the_channels_number_and_not_its_place_in_the_file():
    channels = np.arange(4, 4 + 48)
    recording = _recording(_brain(AP_HZ, 1, n=48), AP_HZ, channels=channels)
    found = find_labels(recording, AP.model_copy(update={"labels": {10: "dead"}}))
    assert _by_label(found) == {"dead": [10]}


# -- the chain -------------------------------------------------------------------------------------------------------


def _labels(recording, **said) -> Labels:
    label = ["good"] * recording.get_num_channels()
    for name, channels in said.items():
        for channel in channels:
            label[channel] = name
    return Labels(recording.channel_ids.tolist(), label, [one in ("dead", "noise") for one in label])


@BANDS
def test_a_spike_lines_up_on_channels_sampled_at_different_times(rate_hz, params):
    """The later a converter reads a channel, the earlier in its samples the spike is."""
    shifts = np.arange(13) / 13
    late = np.arange(2000)[:, None] + shifts
    uv = -100 * np.exp(-0.5 * ((late - 1000.3) / 4) ** 2)
    recording = _recording(uv, rate_hz, shifts=shifts)

    def peaks(traces):
        return 900 + resample(traces[900:1100], 200 * 100).argmin(axis=0) / 100

    assert np.ptp(peaks(uv)) == pytest.approx(12 / 13, abs=0.03)
    # The median of channels that are all the spike would take it away.
    alone = params.model_copy(update={"reference_mode": "none"})
    np.testing.assert_allclose(peaks(filtered(recording, alone, _labels(recording)).get_traces()), 1000.3, atol=0.05)


def test_the_steps_are_those_of_the_design_in_its_order():
    recording = _recording(_brain(AP_HZ, 1), AP_HZ)

    def steps(params, **said):
        made, names = filtered(recording, params, _labels(recording, **said)), []
        while made is not recording:
            names.append(type(made).__name__.removesuffix("Recording"))
            made = made.get_parent()
        return names[::-1]

    assert steps(AP, dead=[3]) == ["PhaseShift", "HighpassFilter", "InterpolateBadChannels", "CommonReference"]
    assert steps(AP) == ["PhaseShift", "HighpassFilter", "CommonReference"]
    assert steps(LF, noise=[3]) == ["PhaseShift", "InterpolateBadChannels"]


def test_a_slow_gradient_along_the_probe_survives_the_lf_chain():
    t = np.arange(10 * LF_HZ) / LF_HZ
    uv = 200 * np.sin(2 * np.pi * 4 * t)[:, None] * np.linspace(-1, 1, N) + 30
    recording = _recording(uv, LF_HZ, shifts=np.zeros(N))
    kept = filtered(recording, LF, _labels(recording)).get_traces()
    middle = slice(LF_HZ, -LF_HZ)
    np.testing.assert_allclose(kept[middle], uv[middle], atol=0.1)


def test_a_step_common_to_all_channels_leaves_the_ap_chain():
    uv = np.random.default_rng(5).normal(0, 0.1, (AP_HZ, N))
    uv[AP_HZ // 2:] += 500
    recording = _recording(uv, AP_HZ, shifts=np.zeros(N))
    alone = filtered(recording, AP.model_copy(update={"reference_mode": "none"}), _labels(recording)).get_traces()
    assert np.abs(alone).max() > 200
    middle = slice(AP_HZ // 4, -AP_HZ // 4)
    assert np.abs(filtered(recording, AP, _labels(recording)).get_traces()[middle]).max() < 1


def test_an_out_channel_does_not_change_the_median_and_keeps_its_samples():
    """Enough of them to move the median, had they a part in it."""
    quiet = _brain(AP_HZ, 1)
    loud = quiet.copy()
    loud[:, TOP] += 2000 * np.sin(np.arange(len(loud)) / 5)[:, None]
    made = {}
    for name, uv in (("quiet", quiet), ("loud", loud)):
        recording = _recording(uv, AP_HZ)
        made[name] = filtered(recording, AP, _labels(recording, out=TOP)).get_traces()
    brain = [c for c in range(N) if c not in TOP]
    np.testing.assert_array_equal(made["loud"][:, brain], made["quiet"][:, brain])
    assert made["loud"][:, TOP].std() > 1000


def test_a_dead_and_a_noisy_channel_become_what_their_neighbours_say():
    """Before the median, so a noisy one is out of that too."""
    uv = _planted(AP_HZ, 1, top=[])
    recording = _recording(uv, AP_HZ, shifts=np.zeros(N))
    params = AP.model_copy(update={"reference_mode": "none"})
    whole = filtered(recording, params, _labels(recording, dead=DEAD, noise=NOISY)).get_traces()
    as_it_was = filtered(recording, params, _labels(recording)).get_traces()
    for channel in DEAD + NOISY:
        around = as_it_was[:, [channel - 2, channel + 2]].mean(axis=1)
        assert np.corrcoef(whole[:, channel], around)[0, 1] > 0.9
        assert np.corrcoef(as_it_was[:, channel], around)[0, 1] < 0.5
    good = [c for c in range(N) if c not in DEAD + NOISY]
    np.testing.assert_array_equal(whole[:, good], as_it_was[:, good])


def test_a_dead_channel_is_replaced_by_those_beside_it_and_not_by_others():
    """In a field that changes along the probe, which a shared signal would not show."""
    wave = 100 * np.sin(2 * np.pi * 10 * np.arange(4 * LF_HZ) / LF_HZ)[:, None]
    uv = wave * np.linspace(-1, 1, N)
    uv[:, 20] = 0
    recording = _recording(uv, LF_HZ, shifts=np.zeros(N))
    made = filtered(recording, LF, _labels(recording, dead=[20])).get_traces()
    expected = wave[:, 0] * np.linspace(-1, 1, N)[20]
    np.testing.assert_allclose(made[LF_HZ:-LF_HZ, 20], expected[LF_HZ:-LF_HZ], atol=2)


def test_the_median_is_over_every_channel_but_those_outside():
    """An interpolated channel has its part in it, as it was replaced before."""
    recording = _recording(_planted(AP_HZ, 1), AP_HZ)
    labels = _labels(recording, dead=DEAD, noise=NOISY, out=TOP)
    before = filtered(recording, AP.model_copy(update={"reference_mode": "none"}), labels).get_traces()
    inside = [c for c in range(N) if c not in TOP]
    expected = before - np.median(before[:, inside], axis=1, keepdims=True)
    np.testing.assert_allclose(filtered(recording, AP, labels).get_traces(), expected, atol=1e-3)


def test_a_bad_channel_with_no_live_one_near_it_is_not_called_interpolated():
    """SpikeInterface writes noughts there, which would pass for a signal. It keeps its samples, out of the median."""
    dead = list(range(30, 60))
    uv = _brain(AP_HZ, 3)
    uv[:, dead] = np.random.default_rng(1).normal(0, 1, (len(uv), len(dead)))
    recording = _recording(uv, AP_HZ)
    labels = find_labels(recording, AP.model_copy(update={"labels": {c: "dead" for c in dead}}))
    made = {channel: labels.interpolated[channel] for channel in dead}
    assert made[30] and made[59] and not made[44] and not made[45]
    traces = filtered(recording, AP, labels).get_traces(end_frame=AP_HZ)
    assert np.all(traces.std(axis=0) > 0.3)
    loud = uv.copy()
    loud[:, [c for c in dead if not made[c]]] += 2000
    other = filtered(_recording(loud, AP_HZ), AP, labels).get_traces(end_frame=AP_HZ)
    good = [c for c in range(N) if c not in dead]
    np.testing.assert_array_equal(other[:, good], traces[:, good])


def _as_recorded(rate_hz: float, seconds: float) -> np.ndarray:
    """Offsets of 1 mV, up or down, a field ten times the noise, and noise as
    the probe's own low-pass leaves it, in whole steps."""
    rng = np.random.default_rng(6)
    n = round(rate_hz * seconds)
    corner = butter(1, 10_000 if rate_hz == AP_HZ else 500, fs=rate_hz, output="sos")
    noise = sosfilt(corner, rng.normal(0, 9, (n, 26)), axis=0)
    return np.rint((np.resize([1000, -1000, -1000, 1000], 26) + 60 * _slow(rng, n, 26, rate_hz) + noise) / AP_BIT_UV) * AP_BIT_UV


@BANDS
def test_any_stretch_read_alone_is_the_same_stretch_of_a_long_read(rate_hz, params):
    """To 0.1 uV, with offsets of 1 mV."""
    uv = _as_recorded(rate_hz, 4 if rate_hz == AP_HZ else 30)
    recording = _recording(uv, rate_hz)
    made = filtered(recording, params, _labels(recording, dead=[4], out=[24, 25]))
    whole, n = made.get_traces(), len(uv)
    for start, length in ((0, 100), (50, rate_hz), (n // 3, 37), (n // 2 + 1, rate_hz), (n - rate_hz, rate_hz)):
        alone = made.get_traces(start_frame=start, end_frame=start + length)
        np.testing.assert_allclose(alone, whole[start:start + length], atol=0.1, rtol=0)
        assert alone.dtype == np.float32


def test_a_filtered_recording_reads_only_what_it_is_asked_for():
    """No recording is held whole, so an hour takes no more memory than a second."""
    read = []
    recording = _recording(_brain(AP_HZ, 5), AP_HZ)
    segment = recording.segments[0]
    inner = segment.get_traces

    def watched(start_frame, end_frame, channel_indices):
        read.append((start_frame, end_frame))
        return inner(start_frame, end_frame, channel_indices)

    segment.get_traces = watched
    made = filtered(recording, AP, _labels(recording))
    assert read == []
    made.get_traces(start_frame=60_000, end_frame=61_000)
    ((start, end),) = read
    assert 60_000 - AP_HZ < start < 60_000 and 61_000 < end < 61_000 + AP_HZ


@pytest.mark.parametrize("mode", ["demux_cmr", "destripe", "local_cmr"])
def test_a_reference_that_is_not_built_is_named(mode):
    recording = _recording(_brain(LF_HZ, 1), LF_HZ)
    for params in (AP, LF):
        chosen = params.model_copy(update={"reference_mode": mode})
        for make in (functools.partial(find_labels, recording),
                     functools.partial(filtered, recording, labels=_labels(recording))):
            with pytest.raises(NotBuilt, match=mode):
                make(params=chosen)


def test_the_lf_chain_can_take_the_median_off_too():
    recording = _recording(_brain(LF_HZ, 4), LF_HZ, shifts=np.zeros(N))
    made = filtered(recording, LF.model_copy(update={"reference_mode": "global_cmr"}), _labels(recording))
    np.testing.assert_allclose(np.median(made.get_traces(), axis=1), 0, atol=1e-3)


def test_labels_of_another_recording_are_refused():
    recording = _recording(_brain(AP_HZ, 1), AP_HZ)
    labels = _labels(recording)
    other = Labels(labels.channel_ids[::-1], labels.label, labels.interpolated)
    with pytest.raises(ValueError, match="another recording"):
        filtered(recording, AP, other)


@pytest.mark.parametrize("band", ["ap", "lf"])
def test_a_probe_goes_from_its_file_to_the_filtered_signal(tmp_path, band):
    """With the reader in front: a saved part of the channels, some of them bad."""
    rate_hz, params = (AP_HZ, AP) if band == "ap" else (LF_HZ, LF)
    uv = _planted(rate_hz, 6)
    saved = np.arange(100, 100 + N)
    bits = np.rint(uv / (AP_BIT_UV if band == "ap" else 2 * AP_BIT_UV)).astype(int)
    nidq = write_run(tmp_path, bits, lf_bits=bits, saved=saved)
    recording = open_probe(nidq, "imec0", band)
    labels = find_labels(recording, params)
    assert _by_label(labels) == {"dead": [100 + c for c in DEAD], "noise": [160], "out": [100 + c for c in TOP]}
    made = filtered(recording, params, labels)
    assert made.channel_ids.tolist() == recording.channel_ids.tolist()
    assert made.get_property("electrode").tolist() == saved.tolist()
    np.testing.assert_array_equal(made.get_traces(end_frame=100, return_in_uV=True), made.get_traces(end_frame=100))
