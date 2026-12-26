# Every probe's own clock

Branch `feat/probe-clocks`. Design: `docs/superpowers/specs/2026-12-25-neural-signals-design.md`, section 1; plan:
`docs/superpowers/plans/2026-12-25-neural-signals-1-probe-clocks.md`.

| Where | What |
|---|---|
| `synth/recipe.py::SyncWaveSpec` | A synthetic probe on a clock of its own, and the wave, with its losses |
| `timebase/sync_wave.py` | `pair`, `build`, `ClockMap`, `from_headers`: numbers only, no file |
| `ephys/spikeglx_probes.py::fit_probe_clock` | One probe's files read, and its clock or the reason there is none |
| `ephys.ProbeClock` | One row for each probe of each segment |
| `ephys.probe_clock`, `ephys.probe_session_s` | **What the later parts call** for a sample's NI time and its session time |
| `timebase/ni_checks.py::probe_clock_problem` | The two warnings, in the listing and in the daily report |

**How it behaves**
- `wave`: the map follows the paired edges, a knot every 10 s. `header`: the files' common start and the headers' rates,
  with the reason.
- The finished map must put the probe's first sample within a quarter of a second of the NI file's. A wave that is paired
  a whole second off is found by nothing else, and is `header`.
- What a file holds never raises: an unreadable `.meta`, a missing or cut `.ap.bin` or a list without P0.7 is that probe's
  reason. A folder, NI file or `.ap.meta` that is gone raises and records nothing, since a session is freed and restored
  whole. The key then stands in `error` until a person clears it, as every stage's does.
- An NWB file waits for the clock of every probe, and freeing scratch waits for the published file.
- `longest_gap_s` counts the wait before the first pair and the stretch after the last, to the shorter file's end.

**Left for later**
- The stage reads every page of each AP file for one channel: about 83 GB an hour for a probe of 384 channels. The filters
  of part 3 read the same bytes; whether one pass can do both is theirs to decide.
- No code outside the tests calls `probe_session_s` yet, and no NWB file says how its probes were placed. That comes with
  the first signal in the file (part 5).
- A run of less than about five seconds has too few edges for the wave, and is `header`.
- **Row 44 of `docs/hardware-checks.md`:** the wave has never been seen in a real recording.
