"""U'n'Eye kept to the rate its network was trained at (design spec `2026-12-19-xeyes-reader-design.md` section 8):
a wl-xeyes recording at 1000 a second is halved to 500 before the network reads it, and its runs are placed back at
1000; at any other rate but 500 it is refused. A wl-xeyes recording never reaches a network told 1000 a second.
OpenIris runs as it always did, at whatever rate it records.

**The measurement that decided it** (`test_halving_a_1000_recording_keeps_what_the_network_finds_at_500`), on the
Andersson et al. (2017) recordings, 500 Hz, each coded by two people (MN and RA), upsampled to 1000 Hz by linear
interpolation, measured 2026-12-20 (scipy 1.17, torch on the CPU):

| | recall MN | recall RA | median onset / offset error against the coders |
|---|---|---|---|
| (a) the network at 500 Hz, on the recordings as recorded | 533/541, 0.985 | 541/548, 0.987 | 2 ms / 12 ms |
| (b) halved, the network at 500 Hz, runs placed at 1000 | 535/541, 0.989 | 544/548, 0.993 | 2 ms / 12 ms |
| (c) the network told 1000 Hz (recorded only) | 537/541, 0.993 | 545/548, 0.995 | 1 ms / 19 ms |

(b) against (a)'s own saccades, each placed at 1000: it finds 1103 of (a)'s 1112, and their median onset and offset
differ by 0 ms and 0 ms. (a) found 1112 saccades in all, (b) 1125 and (c) 1124.

**The rule** was: resample if (b)'s recall is at least (a)'s less 0.01, and its median onset and offset error at most
2 ms. Both hold where the error is what halving changes: (b) against (a)'s own saccades, 0 and 0 ms, and against the
coders exactly (a)'s own 2 and 12 ms. Read against the coders alone, the offset bound fails for (a) as well as (b):
the network at its own rate ends a saccade a median 12 ms from where the coders do (they code the glissade apart,
and it does not), so that reading would refuse U'n'Eye at 500 Hz too. **Ruled: resample.** (c) would end each
saccade 7 ms later still, which is why the network is never told 1000.

**Halved by decimate's own filter, padded by the line through each piece's ends.** `scipy.signal.decimate(x, 2,
ftype="fir", zero_phase=True)` pads each piece with zeros, so a piece's edges ring by up to a quarter of where the eye
points, and what the network finds there changes with the eye's position: the same recordings 30 deg further right
lost 3 of MN's and 4 of RA's coded saccades that way. Padded by the line, they are found identically wherever the eye
points.

Real 1000 a second recordings will re-measure it: none was coded when it was decided, and these are a 500 Hz video
tracker's data upsampled, not a 1000 Hz dual-Purkinje tracker's.
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from tests.eye.detect._uneye_traces import all_usable, planted
from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM
from wl_xsavefile.eye.detect.labels import Label, Run, true_runs
from wl_xsavefile.eye.detect.uneye import DEFAULT_UNEYE_PARAMS, detect_uneye, rate_refusal

AMPLITUDES_DEG = (0.5, 2.0, 5.0, 10.0) * 6


class _Network:
    """Stands in for U'n'Eye's network: records the rate each is built at and each piece's length, and calls a
    saccade wherever `saccades` (half-open, in the piece's own samples) says."""

    def __init__(self, saccades=()):
        self.rates, self.lengths, self.saccades = [], [], saccades

    def install(self, monkeypatch):
        from wl_xsavefile.eye.detect import uneye

        def network(params, fs_hz):
            self.rates.append(fs_hz)
            return self

        def predict(_network, x, _y):
            self.lengths.append(len(x))
            prediction = np.zeros(len(x))
            for start, stop in self.saccades:
                prediction[start:stop] = 1
            return prediction, np.vstack([1 - prediction, prediction])

        monkeypatch.setattr(uneye, "_network", network)
        monkeypatch.setattr(uneye, "_predict_windowed", predict)
        return self


def test_uneye_at_1000_is_resampled_or_refused_never_run(monkeypatch):
    """Step 1 ruled resample: each usable piece at 1000 a second is halved, the network is built at 500, and never
    at 1000."""
    network = _Network().install(monkeypatch)
    gaze = np.zeros((1001, 2))
    available = all_usable(len(gaze))
    available[400:500] = Label.BLINK
    detect_uneye(gaze, np.zeros_like(gaze), available, 1000.0, DEFAULT_UNEYE_PARAMS,
                 eye_system=XEYES_SYSTEM)
    assert network.rates == [500.0]
    assert network.lengths == [200, 251]


def test_a_run_found_at_500_is_placed_at_1000_and_kept_inside_its_piece(monkeypatch):
    """A run `[start, stop)` of the halved piece is `[2 start, 2 stop)` of the piece, cut at the piece's end."""
    _Network(saccades=((10, 20), (95, 101))).install(monkeypatch)
    gaze = np.zeros((1001, 2))
    available = all_usable(len(gaze))
    available[:799] = Label.INVALID
    runs = detect_uneye(gaze, np.zeros_like(gaze), available, 1000.0, DEFAULT_UNEYE_PARAMS,
                        eye_system=XEYES_SYSTEM)
    assert [(run.start, run.stop) for run in runs] == [(799 + 20, 799 + 40), (799 + 190, 1001)]


def test_a_piece_too_short_once_halved_is_left_unlabelled(monkeypatch):
    """U'n'Eye's shortest input, 25 samples, is counted at the rate the network reads: 49 rows at 1000 a second
    halve to 25, and 48 to 24."""
    network = _Network().install(monkeypatch)
    available = np.full(300, Label.INVALID, dtype=object)
    available[100:148] = None
    available[200:249] = None
    detect_uneye(np.zeros((300, 2)), np.zeros((300, 2)), available, 1000.0, DEFAULT_UNEYE_PARAMS,
                 eye_system=XEYES_SYSTEM)
    assert network.lengths == [25]


def test_at_openiris_rate_the_network_reads_every_sample(monkeypatch):
    """OpenIris, and wl-xeyes at 500 a second, run as they did."""
    network = _Network().install(monkeypatch)
    for fs_hz in (498.55, 500.0):
        detect_uneye(np.zeros((300, 2)), np.zeros((300, 2)), all_usable(300), fs_hz, DEFAULT_UNEYE_PARAMS)
    assert network.rates == [498.55, 500.0]
    assert network.lengths == [300, 300]


def test_an_openiris_recording_at_1000_is_not_halved(monkeypatch):
    """The final review's M2: halving is wl-xeyes' alone. An OpenIris recording at 1000 a second runs as it
    always did, the network told its own rate and reading every sample (the design's anti-goal)."""
    network = _Network().install(monkeypatch)
    detect_uneye(np.zeros((300, 2)), np.zeros((300, 2)), all_usable(300), 1000.0, DEFAULT_UNEYE_PARAMS,
                 eye_system=OPENIRIS_SYSTEM)
    detect_uneye(np.zeros((300, 2)), np.zeros((300, 2)), all_usable(300), 1000.0, DEFAULT_UNEYE_PARAMS)
    assert network.rates == [1000.0, 1000.0]
    assert network.lengths == [300, 300]


def test_the_registered_detector_is_told_the_pieces_eye_system(monkeypatch):
    """`registry.Detector.detect` hands U'n'Eye the eye system it is given, and no other detector any."""
    from wl_xsavefile.eye.detect.registry import DETECTORS

    network = _Network().install(monkeypatch)
    gaze = np.zeros((300, 2))
    for eye_system in (XEYES_SYSTEM, OPENIRIS_SYSTEM):
        DETECTORS["uneye"].detect(gaze, gaze, all_usable(300), 1000.0, DEFAULT_UNEYE_PARAMS, eye_system=eye_system)
    assert network.rates == [500.0, 1000.0]
    assert [name for name, detector in DETECTORS.items() if detector.takes_eye_system] == ["uneye"]


def test_a_wl_xeyes_recording_at_a_refused_rate_is_never_run(monkeypatch):
    """`rate_refusal` is asked before the detector runs (`EyeDetection.make`); `detect_uneye` asks it again,
    so a wl-xeyes recording at 750 a second never reaches the network, whoever calls it."""
    network = _Network().install(monkeypatch)
    with pytest.raises(ValueError, match="^U'n'Eye's network was trained at 500 Hz; this recording is 750 Hz$"):
        detect_uneye(np.zeros((300, 2)), np.zeros((300, 2)), all_usable(300), 750.0, DEFAULT_UNEYE_PARAMS,
                     eye_system=XEYES_SYSTEM)
    assert network.rates == []


def test_uneye_at_750_is_refused_with_its_reason():
    """At any rate but 500 and 1000 a wl-xeyes recording is refused, in these words (the brief's). OpenIris runs
    as it always did."""
    from wl_xsavefile.eye.detect.registry import DETECTORS

    assert rate_refusal(XEYES_SYSTEM, 750.0) == "U'n'Eye's network was trained at 500 Hz; this recording is 750 Hz"
    assert rate_refusal(XEYES_SYSTEM, 250.0) == "U'n'Eye's network was trained at 500 Hz; this recording is 250 Hz"
    assert rate_refusal(XEYES_SYSTEM, 500.0) is None
    assert rate_refusal(XEYES_SYSTEM, 1000.0) is None
    assert rate_refusal(OPENIRIS_SYSTEM, 498.55) is None
    assert DETECTORS["uneye"].refuses_rate is rate_refusal
    assert all(detector.refuses_rate is None for name, detector in DETECTORS.items() if name != "uneye")


def test_halving_is_decimates_filter_and_does_not_depend_on_where_the_eye_points():
    """`_halved` is `scipy.signal.decimate(x, 2, ftype="fir", zero_phase=True)` away from a piece's edges, and at
    them its result moves with the gaze: halving `x + c` is halving `x`, plus `c`."""
    from scipy.signal import decimate

    from wl_xsavefile.eye.detect.uneye import _halved

    gaze, _onsets = planted(AMPLITUDES_DEG[:4], fs_hz=1000.0)
    halved = _halved(gaze)
    assert halved.shape == ((len(gaze) + 1) // 2, 2)
    interior = slice(25, -25)
    assert np.allclose(halved[interior], decimate(gaze, 2, ftype="fir", zero_phase=True, axis=0)[interior])
    assert np.allclose(_halved(gaze + [30.0, -12.0]), halved + [30.0, -12.0])


def test_the_network_finds_planted_saccades_at_1000_where_they_are():
    """The real network, on saccades planted at 1000 a second: each found once, starting within 10 ms of its
    planted onset, the tolerance `test_uneye.py` holds it to at 500."""
    from wl_xsavefile.eye.detect.uneye import unavailable

    if reason := unavailable():
        pytest.skip(f"U'n'Eye cannot run here: {reason}")
    gaze, onsets = planted(AMPLITUDES_DEG, fs_hz=1000.0)
    runs = detect_uneye(gaze, np.zeros_like(gaze), all_usable(len(gaze)), 1000.0, DEFAULT_UNEYE_PARAMS,
                        eye_system=XEYES_SYSTEM)
    assert [run.label for run in runs] == [Label.SACCADE] * len(onsets)
    assert all(abs(run.start - onset) <= 10 for run, onset in zip(runs, onsets, strict=True))


# --- Step 1: the measurement, on the Andersson recordings -------------------------------------------------------

SACCADE_CODE = 2


def _available(gaze: np.ndarray, fs_hz: float) -> np.ndarray:
    """Missing samples withheld, dilated by the validity mask's 10 ms at `fs_hz`, as the pipeline's mask dilates
    them (`test_uneye_validation.py`, there at 500 Hz alone)."""
    from wl_xsavefile.eye.detect.durations import samples_from_ms
    from wl_xsavefile.eye.detect.remodnav import _dilate

    unusable = _dilate(np.isnan(gaze).any(axis=1), samples_from_ms(10, fs_hz))
    return np.array([Label.INVALID if bad else None for bad in unusable], dtype=object)


def _upsampled(gaze: np.ndarray) -> np.ndarray:
    """`gaze` at twice its rate, by linear interpolation: each recorded sample kept at row `2 i`, and the mean of
    two neighbours between them. A sample beside a missing one is missing."""
    out = np.empty((2 * len(gaze) - 1, 2))
    out[0::2] = gaze
    out[1::2] = (gaze[:-1] + gaze[1:]) / 2
    return out


@pytest.fixture(scope="module")
def measured():
    """Each recording's (a), (b) and (c) runs, with its coders' saccades at 500 and at 1000 (indices x2)."""
    root = os.environ.get("WLXSF_ANDERSSON_DATA")
    if not root:
        pytest.skip("WLXSF_ANDERSSON_DATA is not set")
    from wl_xsavefile.eye.detect.uneye import MIN_PIECE_SAMPLES, unavailable

    if reason := unavailable():
        pytest.skip(f"U'n'Eye cannot run here: {reason}")
    from tests.eye.detect._andersson import ANDERSSON_FILES, load_andersson

    out = {"a": [], "b": [], "c": [], "coded_500": {"MN": [], "RA": []}, "coded_1000": {"MN": [], "RA": []}}
    told_1000 = _told(1000.0)
    for stim, names in ANDERSSON_FILES.items():
        for name in names:
            _xy, mn, _p, _f = load_andersson(Path(root), stim, name.format("MN"))
            xy_px, ra, px2deg, fs = load_andersson(Path(root), stim, name.format("RA"))
            assert fs == 500.0
            gaze = xy_px * px2deg
            up = _upsampled(gaze)
            out["a"].append(detect_uneye(gaze, np.zeros_like(gaze), _available(gaze, fs), fs, DEFAULT_UNEYE_PARAMS))
            out["b"].append(detect_uneye(up, np.zeros_like(up), _available(up, 2 * fs), 2 * fs,
                                         DEFAULT_UNEYE_PARAMS,
                                         eye_system=XEYES_SYSTEM))
            out["c"].append(told_1000(up, _available(up, 2 * fs), MIN_PIECE_SAMPLES))
            for coder, labels in (("MN", mn), ("RA", ra)):
                coded = true_runs(np.asarray(labels) == SACCADE_CODE)
                out["coded_500"][coder].append(coded)
                out["coded_1000"][coder].append([(2 * start, 2 * stop) for start, stop in coded])
    return out


def _told(fs_hz: float):
    """U'n'Eye's network built as its authors' `DNN` is, told `fs_hz`, run over each usable piece: (c), which
    production never does for wl-xeyes (`detect_uneye` halves it first), so built here from the copied class directly."""
    from wl_xsavefile.eye.detect.labels import may_label
    from wl_xsavefile.eye.detect.uneye import _TRAINING, _predict_windowed
    from wl_xsavefile.eye.vendor.uneye.classifier import DNN

    params = DEFAULT_UNEYE_PARAMS
    network = DNN(weights_name=str(_TRAINING / params.weights), sampfreq=fs_hz,
                  min_sacc_dist=params.min_saccade_gap_ms, min_sacc_dur=params.min_saccade_duration_ms)
    network.use_gpu = False

    def run(gaze, available, min_piece):
        usable = may_label(available) & np.isfinite(gaze).all(axis=1)
        runs = []
        for offset, stop in true_runs(usable):
            if stop - offset < min_piece:
                continue
            prediction, _probability = _predict_windowed(network, gaze[offset:stop, 0], gaze[offset:stop, 1])
            runs += [Run(offset + int(a), offset + int(b), Label.SACCADE) for a, b in true_runs(prediction == 1)]
        return runs

    return run


def _against(detected, coded, fs_hz: float) -> dict:
    """Recall of `coded` (one list of `(start, stop)` per recording), and the median onset and offset error in ms
    of the detected run overlapping each found one most."""
    found = missed = 0
    onset, offset = [], []
    for runs, events in zip(detected, coded, strict=True):
        for start, stop in events:
            overlaps = [(min(run.stop, stop) - max(run.start, start), run) for run in runs
                        if run.start < stop and run.stop > start]
            if not overlaps:
                missed += 1
                continue
            found += 1
            best = max(overlaps, key=lambda pair: pair[0])[1]
            onset.append(abs(best.start - start) * 1000.0 / fs_hz)
            offset.append(abs(best.stop - stop) * 1000.0 / fs_hz)
    return {"found": found, "of": found + missed, "recall": found / (found + missed),
            "onset_ms": float(np.median(onset)), "offset_ms": float(np.median(offset))}


def test_halving_a_1000_recording_keeps_what_the_network_finds_at_500(measured):
    """Step 1's rule, as the module docstring reads it: (b) finds the coders' saccades as (a) does, less 0.01 at
    most, with the same median timing against them to 2 ms; and (b) against (a)'s own saccades, placed at 1000,
    finds 0.98 of them at least and times them to a median under 2 ms: under one sample of the network's, so a
    halved run a whole network sample off (a)'s, at the median, fails."""
    for coder in ("MN", "RA"):
        native = _against(measured["a"], measured["coded_500"][coder], 500.0)
        halved = _against(measured["b"], measured["coded_1000"][coder], 1000.0)
        assert halved["recall"] >= native["recall"] - 0.01, (coder, native, halved)
        assert abs(halved["onset_ms"] - native["onset_ms"]) <= 2.0, (coder, native, halved)
        assert abs(halved["offset_ms"] - native["offset_ms"]) <= 2.0, (coder, native, halved)
    own = [[(2 * run.start, 2 * run.stop) for run in runs] for runs in measured["a"]]
    kept = _against(measured["b"], own, 1000.0)
    assert kept["recall"] >= 0.98, kept
    assert kept["onset_ms"] < 2.0 and kept["offset_ms"] < 2.0, kept


def test_the_network_told_1000_ends_saccades_later_and_is_never_used(measured):
    """(c), recorded: told 1000 a second, the network ends a coded saccade a median 7 ms further from where the
    coders do than it does at 500, which is why production never tells it 1000."""
    for coder in ("MN", "RA"):
        native = _against(measured["a"], measured["coded_500"][coder], 500.0)
        told = _against(measured["c"], measured["coded_1000"][coder], 1000.0)
        assert told["offset_ms"] >= native["offset_ms"] + 4.0, (coder, native, told)
