# Neural Signals 3: LFP and MUA — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** each probe of each segment has its LFP and MUA worked out once, on scratch, every kept sample with its session
time, and nothing in it that was not recorded.

**Architecture:** `ephys/signals.py` filters and thins one recording in pieces, in numbers only. `ephys/signal_file.py` writes
and reads the result as one HDF5 file per probe, segment and signal. `ephys.Signal` is its row. Plan 4 copies the parts that an
activation needs into the NWB file.

**Tech Stack:** Python 3.13, numpy, scipy, h5py, DataJoint 2.3 / MySQL, pytest. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-25-neural-signals-design.md`, sections 4, 5, 7 and 9. Follows plans 1 and 2.

## Global Constraints

| | LFP | MUA |
|---|---|---|
| From | `filtered_recording` of band `lf` | `filtered_recording` of band `ap`, after the median |
| Steps | low-pass 200 Hz | band 500 to 5000 Hz, absolute value, low-pass 400 Hz |
| Filters | Butterworth, order 4, forward and backward | the band-pass of order 3, the low-pass of order 4, both ways |
| Kept | one sample in n, nearest to 500 Hz | one in n, nearest to 1000 Hz |

- **The grid starts at the file's sample 0** and never depends on a piece. Any two ways of cutting the work give the same
  numbers to within half a stored step.
- **Nothing is interpolated in time.** A sample's time is `probe_session_s` of its AP sample. An LF sample k is AP sample
  12 k on Neuropixels 1.0, by the two headers' rates and never by a constant.
- **What was not recorded is not kept.** Where a file was filled with zeros, the samples there, and those that the filters
  smear it into, are left out, and the gap is listed.
- Stored as 16-bit whole numbers with one scale per file; no sample may clip.
- Memory below 4 GB for any length. One probe's fault is named and stops nothing else.
- `tests/schema/test_guardrails.py` and `tests/test_cli_guardrails.py` are in every task's covering run. Database tests set
  `TC_MAX_TRIES=600`. Runs over a minute go to the workstation or through `labrun`.

## Review Focus

- A piece's border: no step in LFP or MUA there, at any piece size.
- A gap at the start, at the end, shorter than the filters' width, and two close together.
- A held `Preprocessing` row with a problem, or one that is replaced later by a person's choice: the old signal must not
  pass for the new one.
- A `ProbeClock` that is `header`: the signals are worked out, and the uncertainty goes with them.
- Scratch full while writing: no half file is ever taken for a whole one.

---

### Task 1: Gaps

**Files:** Create `wl_xsavefile/ephys/gaps.py`; modify `wl_xsavefile/ephys/chain.py`, `wl_xsavefile/synth/recipe.py`,
`wl_xsavefile/synth/spikeglx.py`; tests `tests/ephys/test_gaps.py`, `tests/ephys/test_chain.py`.

**Interfaces — produces:**
- `filled(recording, min_samples: int = 3) -> np.ndarray` of shape `(n, 2)`: the runs `[first, last)` of samples at which every
  channel holds exactly the stored zero. It reads the stored numbers, before scale and offset, and the neural channels only.
- The synthetic recording can fill stretches with zeros on a probe (`SessionRecipe.probe_fills`), its SY word included.
- `chain.find_labels` moves a stretch that meets a gap to the nearest place without one, and drops it if there is none.

- [ ] Failing tests: planted runs of 3, 300 and 30,000 samples are found to the sample, on AP and LF; one silent channel, or
  all but one, is no gap; a recording with 40 gaps keeps its labels; a recording without `probe_fills` is byte for byte what
  it was.
- [ ] Look up how SpikeGLX marks missed samples (`docs/hardware-checks.md`, row 44, has the links), and say in the docstring
  what it writes. Implement, pass, commit `feat(ephys): what a probe did not record is found`.

### Task 2: The two signals, as numbers

**Files:** Create `wl_xsavefile/ephys/signals.py`; test `tests/ephys/test_signals.py`.

**Interfaces — produces:**
- `SignalParams` (pydantic, `extra="forbid"`): `lfp_lowpass_hz=200.0`, `mua_band_hz=(500.0, 5000.0)`, `mua_lowpass_hz=400.0`,
  `lfp_rate_hz=500.0`, `mua_rate_hz=1000.0`; registered as types `lfp` and `mua` in `ephys/params.py::MODELS`, each with its own
  fields only.
- `Kept(sample: np.ndarray, gaps: np.ndarray, edge_ms: float)`: the recording's sample number of each kept one.
- `plan(n_samples, rate_hz, kind: Literal["lfp", "mua"], params, gaps) -> Kept`
- `pieces(recording, kind, params, kept) -> Iterator[tuple[slice, np.ndarray]]`: float32 in µV, in order.
- `edge_ms(kind, params) -> float` and `early_ms(kind, params) -> float`: how far a start, an end or a gap reaches into the
  values, to 1% of a step; and how far before a sudden step 10% of it is reached. Both worked out from the filters as built.

- [ ] Failing tests: 40 Hz passes the LFP to 1% in height and 0.1 ms in time; 400 Hz does not appear below 200 Hz; MUA of
  planted units follows their rate, and its half height is within 0.1 ms of the spikes' onset; a step at a piece's border
  leaves no trace; three piece sizes agree; a gap leaves no value within `edge_ms` of it; `early_ms` agrees with the
  design's table (1.1 and 0.6 ms) to 0.1 ms.
- [ ] Implement, pass, commit `feat(ephys): LFP and MUA, worked out in pieces`.

### Task 3: The file on scratch

**Files:** Create `wl_xsavefile/ephys/signal_file.py`; test `tests/ephys/test_signal_file.py`.

**Interfaces — produces:**
- `write(path, pieces, kept, session_s, electrodes, attrs) -> str`: returns the BLAKE3 of the file. Written under a temporary name,
  synced, checked, and then renamed.
- `open_signal(path) -> Signal` with `.times(slice)`, `.read(channels, slice) -> µV`, `.gaps`, `.attrs`; loads nothing at opening.
- Chunks of one second by 32 channels, shuffled bytes, gzip 4. The scale comes from a first look at the largest value of the
  whole signal, so nothing clips.

- [ ] Failing tests: read equals written to half a step; a cut-off write leaves no file under the real name; opening an hour's
  file reads less than 1 MB; a file whose digest differs is refused.
- [ ] Implement, pass, commit `feat(ephys): a signal's file, whole or not there`.

### Task 4: `ephys.Signal`

**Files:** Modify `wl_xsavefile/schema/ephys.py` (the unused `LFP` and `MUA` go), `wl_xsavefile/daemon.py`,
`wl_xsavefile/archive/reclaim.py`, `wl_xsavefile/cli/report.py`; tests `tests/schema/test_signal.py`, `tests/schema/test_daemon.py`.

**Interfaces — produces** `ephys.Signal(dj.Computed)`, keyed on `Preprocessing` and a `ParamSet` of type `lfp` or `mua`: `kind`,
`problem`, `path` relative to the session's scratch folder, `digest`, `rate_hz`, `n_samples`, `scale_uv`, `edge_ms`, `early_ms`,
`clock_method`; part `Gap` with `start_s` and `stop_s` in session time.

Its keys are the `Preprocessing` rows that hold (`held_preprocessing`), of band `lf` for LFP and `ap` for MUA. Only the lab's
default set of each type for now. A row on a `Preprocessing` row that no longer holds stays, and `held_signal(key, kind)` never
names it.

- [ ] First check with `git grep` that nothing reads `ephys.LFP` or `ephys.MUA`, and that no live database exists yet
  (`docs/CHECKPOINT.md`). If either is not so, stop and report.
- [ ] Failing tests on landed synthetic sessions: two probes on their own clocks (400 ppm), planted events at the right session
  time within 0.5 ms in both signals; one with a gap; a person's choice makes a second signal and `held_signal` names it; a
  `problem` below gives a `problem` here; a missing file raises; a full disk leaves neither a row nor a file; freeing scratch
  takes the files with it, and restoring has them made again.
- [ ] Implement; the reclaim condition and the report name it as they do `Preprocessing`. Run the covering tests, commit
  `feat(ephys): LFP and MUA of every probe, on scratch`.

### Task 5: Whole branch

- [ ] Time and size for an hour of four probes of 384 channels on the workstation, beside the design's section 5.
- [ ] Full suite once on the workstation; the reference-gated eye tests on the Mac; a fresh reviewer; merge by the standing
  approval.

## State on 2026-12-26, and what Task 1 found for the rest

Task 1 is done (`10d8d820`; 629 passed on its covering files; its tests were written beside the code, and 25 mutations stand in
for seeing them fail). Tasks 2 to 5 are open. No single-process run was made yet.

Rulings of Task 1: callers use `gaps.shortest(n_channels)`, 96 zero values in all, since three zero samples are ordinary noise
on few channels. In a fill SpikeGLX sets bit 11 of the SY word and carries the neighbouring flags, and the synthetic files do so.

**Task 2:**
- Measured on scratch at 30 kHz, 10% of a step early / 1% reached at / half height: LFP 1.10 ms / 6.03 ms / on time; the whole
  MUA chain 0.73 ms / 3.10 ms / on time for sparse spikes and 0.11 ms early for dense noise. Store the whole chain's figure.
- SpikeGLX's zeros are a step as large as a channel's offset: at 1 mV, 11 uV (LFP) and 7 uV (MUA) are left just outside
  `edge_ms`. So `gaps.bridged(recording, gaps)` draws a line across each gap in the raw samples before the chain, and the gap and
  `edge_ms` on each side are still left out. `filtered_recording` needs a small split for it.
- Check how `ingest/params.py` uses `MODELS` before registering `lfp` and `mua`: it refuses every type listed there.
- Margins to try first: 10 periods of the lowest corner; 2 to 5 s of AP a piece; up to 4 threads. Speed and memory unmeasured.

**Task 3:** `write` takes a function from sample to session time, so that gaps get times too. The pieces go to a temporary
float32 file first, since the scale needs the largest value.

**Task 4:**
- `free_session` refuses a file in the session folder that is not in the archive, and archiving copies the whole folder. So the
  signals go beside it and are removed when the session is freed.
- After a restore the old rows would stand without files: freeing must remove the `Signal` rows too. `_forget_preprocessing` uses
  `delete_quick`, so it removes `Signal` rows first.
- Times go stale when a probe's clock is made again: a nullable foreign key to `ProbeClock` is untried.
- By grep only `tests/schema/test_ephys.py` (lines 122 to 142) names `ephys.LFP` or `ephys.MUA`. Confirm that no live database
  exists.
