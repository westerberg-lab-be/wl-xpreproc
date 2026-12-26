# Neural Signals 1: Probe Clocks — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** every Neuropixels sample can be given its session time, to within 0.1 ms after 8 hours, or the software says that
it can't.

**Architecture:** The probes and the NI card record one 1 Hz square wave. `timebase/sync_wave.py` pairs its edges and makes
a piecewise-linear map, in numbers only. `ephys.ProbeClock` stores one map per probe and segment. The NI card's own map to
session time is untouched, and the two are composed. The synthetic recording learns to give each probe a clock of its own.

**Tech Stack:** Python 3.13, numpy, DataJoint 2.3 / MySQL, pytest. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-25-neural-signals-design.md`, sections 1, 6 (points 1 and 2) and 7. Section 1.1 (the
Intan) is a plan of its own. Pieces 2 (reading and filtering), 3 (LFP and MUA) and 4 (the data file) follow.

## Global Constraints

- The wave is on **P0.7** of the NI card (`WAVE_LINE = 7`) and on **bit 6** of a probe's SY word, its last saved channel.
- Period 1 s, half high. Rising and falling edges both count, each only against its own kind.
- **Edges are paired by time, within 0.25 of a period, from the files' own start. Never by order.**
- A recipe without a wave writes the bytes it writes today (`tests/synth/test_eye_copy.py`'s hashes stay).
- Files are read through `timebase/channels.py`, in chunks, never whole.
- A probe without a usable wave is placed by the headers alone, `method = 'header'`, and never silently.
- One probe's fault is named and never stops another probe or the session.
- `tests/schema/test_guardrails.py` and `tests/test_cli_guardrails.py` are in every task's covering run. Database tests set
  `TC_MAX_TRIES=600`. Runs over a minute go through `labrun`.

## Review Focus

- The wave starts some seconds into the files (sync switched on late): what comes before the first edge is placed by the
  first stretch's rate, and the row says how many seconds were.
- The wave drops out for minutes and comes back: paired again after it; the gap is counted, not refused.
- A probe whose clock is far off (200 ppm): still paired, since the running offset is followed.
- A stuck line (always high or low) on one side: no edges, `header`, and the side is named.
- SpikeGLX stopped and started: each segment has its own map; the second file's edges never pair with the first's.

---

### Task 1: The wave and probe drift in the synthetic recording

**Files:** Modify `wl_xsavefile/synth/recipe.py`, `wl_xsavefile/synth/spikeglx.py`, `wl_xsavefile/timebase/ni_lines.py`;
test `tests/synth/test_sync_wave.py`.

**Interfaces — produces:**
- `ni_lines.WAVE_LINE = 7`
- `recipe.SyncWaveSpec(phase_s: float = 0.35, probe_drift_ppm: tuple[float, ...] = (0.0,), lost_s: tuple[tuple[str, float, float], ...] = (), dead: tuple[str, ...] = ())`.
  `probe_drift_ppm` is each probe's clock against the NI card's, by stream number. `lost_s` holds `(stream, from, to)`, where a
  stream is `"ni"` or `"imec<n>"` and the times are NI-file seconds. `dead` names streams whose line stays low.
- `SessionRecipe.sync_wave: SyncWaveSpec | None = None`. A validator refuses a stream that the session doesn't have, and a
  `probe_drift_ppm` whose length is not the number of probes.
- With it set: `niXDChans1=7:31`; the wave on NI bit 7 and SY bit 6; planted spikes and the LF sine on the probe's clock.

- [ ] Write the failing tests: `test_without_a_wave_the_files_are_what_they_were` (existing hashes), `test_the_wave_is_on_both_sides`
  (edge `k` at `phase_s + k / 2` NI seconds within a sample, at `(1 + ppm * 1e-6)` times that on the probe),
  `test_a_planted_spike_moves_with_its_probes_clock` (40 ppm, 60 s: the trough is 2.4 ms late, ± 1 sample),
  `test_a_lost_stretch_and_a_dead_line_have_no_edges`, `test_a_stream_the_session_lacks_is_refused`.
- [ ] Run them, see them fail for the missing field.
- [ ] Implement. The probe's drift multiplies the session drift that `write_spikeglx` already has.
- [ ] Run `tests/synth tests/timebase/test_ni_lines.py`; all pass. Commit `feat(synth): probes on clocks of their own, and the wave`.

### Task 2: Pairing the edges

**Files:** Create `wl_xsavefile/timebase/sync_wave.py`; test `tests/timebase/test_sync_wave.py`. No I/O and no DataJoint in it.

**Interfaces — produces:**
- `Edges(rising_s: np.ndarray, falling_s: np.ndarray)`, in seconds of that file at its header's rate.
- `Paired(probe_s: np.ndarray, ni_s: np.ndarray, n_unpaired_probe: int, n_unpaired_ni: int, longest_gap_s: float)`
- `pair(probe: Edges, ni: Edges, period_s: float = 1.0) -> Paired`
- `class NoWave(ValueError)`, whose text names the side: "the probe", "the NI card", or "both".

The pairing walks in time and carries the last pair's offset. An edge pairs with the nearest of its kind within
`0.25 * period_s` of its predicted place. Fewer than 10 pairs is `NoWave`.

- [ ] Failing tests: 8 h at 10, -10 and 200 ppm pairs every edge; one edge missing on either side leaves its neighbours
  paired rightly; a doubled edge (5 ms apart) pairs once and counts one unpaired; a 10-minute gap on one side; a start 0.2 s
  apart; a dead side raises `NoWave` naming it; an edge halfway between two (0.5 s off) pairs with neither.
- [ ] Implement with arrays, not a Python loop over edges: 57,600 edges in under 0.1 s, asserted at 1 s in the test.
- [ ] Pass, then commit `feat(timebase): pair the shared wave's edges by time`.

### Task 3: The map

**Files:** Modify `wl_xsavefile/timebase/sync_wave.py`; test the same file.

**Interfaces — produces:**
- `KNOT_S = 10.0`
- `ClockMap(probe_s: np.ndarray, ni_s: np.ndarray)`, strictly increasing knots, with `to_ni(probe_s) -> np.ndarray` and
  `to_probe(ni_s) -> np.ndarray`. Outside the knots the nearest stretch's rate goes on.
- `build(paired: Paired, duration_s: float) -> tuple[ClockMap, float, float]`: the map, the mean rate as ppm against the NI card,
  and the largest residual in microseconds.
- `from_headers(duration_s: float) -> ClockMap`: the identity, two knots.

Each knot is a least-squares line over the pairs within `KNOT_S` of it, since one edge is known only to a sample (33 us).

- [ ] Failing tests: 8 h at 10 ppm with edges rounded to samples on both sides maps any time to within 50 us; the identity
  map in the same test is out by more than 0.25 s; a rate that swings ± 2 ppm over 4 hours is followed to 50 us, and one
  straight line is not; `to_probe(to_ni(t)) == t` within 1 ns; times before the first knot and after the last.
- [ ] Implement, pass, commit `feat(timebase): the probe's clock as a map that follows it`.

### Task 4: `ephys.ProbeClock`

**Files:** Modify `wl_xsavefile/schema/ephys.py`, `wl_xsavefile/daemon.py` (after `ProbeCensus` in `_computed_tables`),
`wl_xsavefile/ephys/spikeglx_probes.py`; test `tests/schema/test_probe_clock.py`, `tests/schema/test_daemon.py`.

**Interfaces:**
- Consumes `spikeglx_probes._metas(nidq_bin)`, `ni_lines.place(meta, WAVE_LINE, path)`, `channels.bit_edges`, tasks 2 and 3.
- Produces `spikeglx_probes.wave_edges(ap_meta: Path) -> Edges` and `ni_lines.wave_edges(nidq_bin: Path) -> Edges`.
- Produces `ephys.ProbeClock(dj.Computed)`, keyed on `ProbeCensus.Probe`:
  `method : enum('wave','header')`, `reason : varchar(255)` (empty for `wave`), `n_pairs : int unsigned`,
  `n_unpaired_probe`, `n_unpaired_ni : int unsigned`, `longest_gap_s = null : double`, `drift_ppm = null : double`,
  `residual_us_max = null : double`, `knots_probe_s : <blob>`, `knots_ni_s : <blob>`.
- Produces `ephys.probe_clock(key: dict) -> ClockMap`, and `ephys.probe_session_s(key: dict, sample: np.ndarray, rate_hz: float) -> np.ndarray`,
  which goes through the segment's own map (`core.Segment`, `timebase.SystemTimebase`) after it.

A recording made without P0.7 is `header`, with `ni_lines`' sentence as the reason. The AP file is read, not the LF one: its
SY word has twelve times the resolution, and Neuropixels 2.0 has no LF file.

- [ ] Failing tests, on landed synthetic sessions: a wave gives `wave` and a planted spike's session time within 0.1 ms;
  **the same assertion fails with `from_headers`' map**, at a drift that makes 60 s enough (400 ppm); a dead probe line, a dead
  NI line and a list without P0.7 each give `header` with their own reason; two probes, one dead, and the other still `wave`;
  a restart gives two rows; a pass run twice adds nothing.
- [ ] Implement; register the table where `tests/schema/test_daemon.py` counts the computed tables.
- [ ] Run `tests/schema/test_probe_clock.py tests/schema/test_daemon.py tests/schema/test_nwb_probes.py` and the guardrails; commit
  `feat(ephys): every probe's own clock`.

### Task 5: Saying so

**Files:** Modify `wl_xsavefile/listing/entry.py`, `wl_xsavefile/cli/report.py`, `wl_xsavefile/timebase/ni_checks.py`; tests
`tests/listing/`, `tests/cli/test_report.py`; docs `docs/hardware-checks.md`, `docs/pending-wl-works-amendments.md`,
`docs/superpowers/specs/2026-08-12-wl-preproc-design.md` section 4.5, `docs/handoffs/2026-12-25-probe-clocks.md`.

**Interfaces — produces** the warning code `probe_clock_uncertain`, one for each segment and probe placed by `header`, with
the probe's stream and the reason. It is in the listing's warnings and in the daily report's NI section.

- [ ] Failing tests: the listing and the report name the stream and the reason for a `header` row, and say nothing for `wave`.
- [ ] Implement. Correct section 4.5's "SpikeGLX handles imec-NI sync internally", dated. Add the hardware check: record ten
  minutes with the wave on the real rig, and compare the drift with SpikeGLX's own TPrime.
- [ ] Run the covering tests; `wl-check`; commit `feat: a probe placed without the wave is named`.

### Task 6: Whole branch

- [ ] Full suite once, on the workstation, and the reference-gated eye tests on the Mac.
- [ ] A fresh reviewer on the whole branch. Fix what matters, then merge by the standing approval.
