# Neural Signals 2: Reading and Filtering — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a landed session's recordings open as microvolts with the right sites, filtered the same way every time, and the
database says which channels were bad and what was done about them.

**Architecture:** `ephys/reader.py` opens one recording per probe and segment through SpikeInterface and refuses a probe whose
sites disagree with the database. `ephys/chain.py` builds the filtered recording, lazily, from a parameter set.
`ephys.Preprocessing` stores the labels. Nothing filtered is written to disk here.

**Tech Stack:** Python 3.13, SpikeInterface 0.105, numpy, DataJoint 2.3 / MySQL, pytest.

**Spec:** `docs/superpowers/specs/2026-12-25-neural-signals-design.md`, sections 2 and 3; and
`docs/superpowers/specs/2026-08-26-phase-2b2-reader-and-chain-design.md`, sections 4, 5 and 8, which it leaves standing.
Follows plan 1 (probe clocks). Plan 3 is LFP and MUA; plan 4 the data file.

## Global Constraints

- **Microvolts always.** Every threshold is in µV.
- **The order:** align the channels' sample times, high-pass 300 Hz, bad channels, interpolate `dead` and `noise`, subtract
  the median over the live channels. `out` channels keep their samples and stay out of the median.
- **AP and LF are two chains.** LF gets no high-pass and no median. A probe with one wide band makes both from it.
- **The same input gives the same labels:** the stretches are evenly spaced, and nothing is drawn at random.
- **A disagreement about sites is a fault with a name, never reconciled.** It stops that probe only.
- **No recording is loaded whole.** Memory stays below 4 GB for any length.
- **A stimulated Intan session gets no row** and says why, until artifacts are removed (piece 2b-4).
- `tests/schema/test_guardrails.py` and `tests/test_cli_guardrails.py` are in every task's covering run. Database tests set
  `TC_MAX_TRIES=600`. Runs over a minute go through `labrun`.

## Review Focus

- A recording that saved fewer than 384 channels, or in another order: labels land on the right electrodes.
- A probe with no contact outside the brain, and one mostly outside: `out` is found at the top only.
- A segment shorter than the ten stretches: what there is, is used; under 1 s it is a named fault.
- A channel dead for half the session: the label comes from the majority of the stretches.
- SpikeInterface upgraded: the version is in the row, since its algorithm may change under the same parameters.

---

### Task 1: The reader

**Files:** Create `wl_xsavefile/ephys/reader.py`; modify `pyproject.toml` (SpikeInterface moves from `dev` to the package's
dependencies, floor `>=0.105`), `wl.yaml` (its `why`); test `tests/ephys/test_reader.py`.

**Interfaces — produces:**
- `class SitesDisagree(ValueError)`, `class Unreadable(ValueError)`
- `open_probe(nidq_bin: Path, stream: str, band: Literal["ap", "lf"]) -> BaseRecording`: µV as float32, without the SY
  channel. `band="lf"` on a probe with no LF file returns the wide band.
- `open_intan(rhs_dir: Path) -> BaseRecording`
- `check_sites(recording, electrodes: list[dict]) -> None`, against `ElectrodeConfig.Electrode`'s rows: same channels, same
  shank, column and row. Raises `SitesDisagree`, naming the first channel that differs and how many do.

- [ ] Failing tests on synthetic files: a planted 100 µV step reads as 100 µV ± one bit; 383 of 384 saved channels keep their
  electrodes; a changed `~imroTbl` raises and names the channel; Neuropixels 2.0 gives the wide band for `lf`; a truncated
  `.bin` is `Unreadable`.
- [ ] Implement, pass; measure how long importing the package takes now, and import SpikeInterface inside functions if
  `wlxsf --help` gets slower by more than 0.2 s. Commit `feat(ephys): open recordings in microvolts, with their sites checked`.

### Task 2: Parameters that can't be mistyped

**Files:** Create `wl_xsavefile/ephys/params.py`; modify `wl_xsavefile/schema/paramset.py`, `wl_xsavefile/ingest/params.py`; test
`tests/schema/test_paramset.py`, `tests/ephys/test_params.py`.

**Interfaces — produces** pydantic models with `extra="forbid"`, checked before hashing for these two types only:
- `PreprocessingApParams`: `highpass_hz=300.0`, `reference_mode: Literal["global_cmr", "demux_cmr", "destripe", "local_cmr", "none"]="global_cmr"`,
  `n_stretches=10`, `stretch_s=1.0`, `psd_hf_threshold=0.02`, `dead=-0.5`, `noisy=1.0`, `outside=-0.75`,
  `labels: dict[int, Literal["good", "dead", "noise", "out"]]={}`.
- `PreprocessingLfParams`: the same without `highpass_hz`, `reference_mode="none"`, `psd_hf_threshold=1.4`.
- `labels` is a person's override, by channel. Modes other than `global_cmr` and `none` register but raise `NotBuilt` when run.

- [ ] Failing tests: `refrence_mode` and an unknown mode are refused at registration; the defaults hash the same twice; other
  types still take any key, as `test_a_nested_unknown_key_inside_params_is_not_rejected` pins.
- [ ] Implement, pass, commit `feat(ephys): preprocessing parameters are checked where a person registers them`.

### Task 3: The chain

**Files:** Create `wl_xsavefile/ephys/chain.py`; test `tests/ephys/test_chain.py`.

**Interfaces — produces:**
- `Labels(channel_ids: list[str], label: list[str], interpolated: list[bool])`
- `find_labels(recording, params) -> Labels`: stretches at evenly spaced places, not random ones, one label each by
  `coherence+psd`, then the majority; a tie goes to `good`. Overrides last.
- `filtered(recording, params, labels: Labels) -> BaseRecording`, lazy.

- [ ] Failing tests: planted dead, noisy and outside channels are found, and no good one is; a channel dead for 60% of the
  file is `dead` and for 40% is not; a spike on channels sampled at different times lines up to 0.05 samples after the
  chain; a slow gradient along the probe survives the LF chain and a step common to all channels leaves the AP chain; an
  `out` channel with a large signal does not change the median; any stretch read alone equals the same stretch of a long read
  to within 0.1 µV; two runs give equal labels.
- [ ] Implement with SpikeInterface's own steps. Measure the seconds for each second of 384 channels on the workstation,
  against section 5's 0.33 s on four threads, and write it into the design.
- [ ] Pass, commit `feat(ephys): the filters, in the order the design fixed`.

### Task 4: `ephys.Preprocessing`

**Files:** Modify `wl_xsavefile/schema/ephys.py`, `wl_xsavefile/daemon.py`; test `tests/schema/test_preprocessing.py`,
`tests/schema/test_daemon.py`.

**Interfaces — produces** `ephys.Preprocessing(dj.Computed)`: `-> SegmentConfig`, `-> paramset.ParamSet`, `band : enum('ap','lf')`;
`problem='' : varchar(255)`, `software : varchar(64)` (SpikeInterface's version); part `Channel`: `-> master`,
`-> ElectrodeConfig.Electrode`, `label : enum('good','dead','noise','out')`, `interpolated : bool`, `overridden : bool`.
And `ephys.filtered_recording(key: dict) -> BaseRecording`, which later pieces call.

Its keys are the segments with the default parameter set of each band, plus any a person registers for a session. A
`SitesDisagree` or `Unreadable` is a row with a `problem` and no channels. A missing file raises, as `ProbeClock` does.

- [ ] Failing tests on landed synthetic sessions: two probes, two bands, labels on the planted electrodes; one probe with
  disagreeing sites has a `problem` and the other is complete; an override by a new parameter set gives a second row and leaves
  the first; a stimulated Intan session is named and has no channels; a freed session is skipped; a second pass adds nothing.
- [ ] Implement, run the covering tests, commit `feat(ephys): which channels were bad, and what was done`.

### Task 5: Whole branch

- [ ] Hardware check: the labels of the first real recording, looked at by a person beside its raw traces.
- [ ] Full suite once on the workstation; the reference-gated eye tests on the Mac; a fresh reviewer; merge by the standing
  approval.
