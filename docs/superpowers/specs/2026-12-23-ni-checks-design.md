# NI checks, and sessions with no probe

Approved by the requester on 2026-12-23: the two header checks, "land, flag, keep going" for a session with no nidq
file, and "yes, don't wait" for a session whose SpikeGLX recorded no probe.

## 1. What is checked

Every session has a SpikeGLX nidq file, recorded at 50 kS/s with its analog inputs on NRSE. Three checks say when one
does not. **None refuses a session, holds it, or changes its timing tier.**

| Listing flag | When | `segment_id` |
|---|---|---|
| `ni_termination_not_nrse` | the `.meta`'s `niAiTermination` is another value | the NI file |
| `ni_termination_not_stated` | the `.meta` has no `niAiTermination` | the NI file |
| `ni_rate_unexpected` | `niSampRate` is more than 50 Hz from 50 000 Hz | the NI file |
| `nidq_missing` | the session was timed and no nidq file was found | null |

SpikeGLX (source at `f1128a1f`) writes `niAiTermination` as exactly `RSE`, `NRSE`, `Differential`, `PseudoDifferential`
or `Default` (`Src-datafile/DataFileNI.cpp`, `CniCfg::termConfigToString`).

**The rate's tolerance is 0.1 %, 50 Hz: an engineering default.** `niSampRate` is the calibrated rate where the card
was calibrated (`Metadata_Help.md`), so it is not exactly 50 000. A crystal or a calibration is off by tens of parts per
million, a few Hz; a rate someone chose by mistake is off by far more than 50 Hz. Nothing was measured on the lab's
card, which is not here yet.

## 2. What is stored

`core.NidqHeader`, one row per NI file: `sample_rate_hz` and `ai_termination` (null where not stated). `core.Segment`
writes it as it scans the file, whatever clock keeps time and whether or not the file is placed. The listing and the
report read only the row, since scratch is freed. A missing nidq stores nothing: it is read from
`core.AcquisitionSystem` and `timebase.SystemTimebase`, so the flag would go by itself once a file were found (section 4: none is looked
for today).

## 3. When `nidq_missing` is given

The session has its timing tier, and either has no `spikeglx` system or its `spikeglx` recorded no NI file
(`fit_status` `no_recording`). A session not timed yet is not flagged. One on lab time or without the sync box is.

**Exceptions to all three checks:**
- a demo (`core.SessionDemo`);
- a synthetic session. Nothing marked one before, so the manifest gains `synthetic: bool = false`, which only this
  package's own generator sets, and landing stores it in `ingest.Ingestion.synthetic`. The generator could not write
  valid values instead: its NI rate is 30 kHz, and changing it would move every frozen file;
- for `nidq_missing` alone, a kiosk animal-day (`ingest.KioskCopy`), whose kiosk has no SpikeGLX by design.

**Daily report:** "Sessions with no nidq file" and "NI card settings to check", for sessions landed in the last seven
days. The listing keeps the flags for good.

**The NWB file** carries none of this: it has no place for such a note without a new layout.

## 4. A nidq file that arrives late

Before landing nothing is needed: a declared SpikeGLX holds the session until its `DONE` is there. **After landing
nothing looks again**, and nothing adds the file: a folder that was not there when the session landed has no
`core.AcquisitionSystem` row, and one that held no NI file has a stored `no_recording`. Until section 6's piece exists,
the file is kept with the session and `nidq_missing` stays.

## 5. A session whose SpikeGLX recorded no probe

`positions_status` is `not_needed`, as for a session with no ephys, when it has SpikeGLX and no Intan, its census is
complete with at least one segment read, every segment holds 0 probes, no SpikeGLX file was rejected, and no position
is stored (none sent, or an empty list). Until the census is complete it is `waiting`. Stored positions go the
ordinary way. This amends `2026-11-24-montages-design.md` section 4.1.

**A probe is read only where its `.ap.meta` has exactly the NI file's stem**, so 0 probes can also mean probe files
nobody could read: an `.ap.bin` whose `.ap.meta` is lost, LF files alone, another run's name. `ephys.ProbeCensus`
therefore records every `*imec*` file or folder of the session's `spikeglx/` that belongs to no probe it read
(`ProbeCensus.Unmatched`). One such row and the session is not `not_needed`: it waits for positions, as before. The
listing flags it, `probe_files_unread`, once, for any session, demos and synthetic ones too.

## 6. Left

**A session no clock can time gets no `nidq_missing`:** it has no tier and is not listed, and the daily report has no
section for such sessions to say it in. The daemon's pass reports its clock refusal, which says when there is no NI
recording.

**Adding a nidq file after landing.** A command that did it by repairing the landed session in place (`wlxpp
add-nidq`) was built with this piece and taken out after its review. **Weigh this first: land the whole session again
from nothing**, so no row worked out without the file is left to find. A repair in place must meet all of these:

- `coverage.RunCoverage` and `coverage.TrialCoverage` hang from `core.AcquisitionSystem` and were computed without the
  file: they stay `absent` unless they are made again.
- An archive in progress is recorded as complete without the file, after which scratch can be freed: it needs an
  archive lock, or `record_archive_outcome` to check again what it archived.
- Run during a daemon pass it leaves the session at tier D for good: it needs a finished mark, and a daemon that
  completes what has none.
- A wrong or unreadable file must be refused before the first write, and be replaceable afterwards.
- A second late file must be possible; and running it again must neither skip the refusals nor forget a good archive.
- An accepted request must be checked again under the derivation's lock, and `retime` and `discard_tier_d` run under
  the NWB lock.
- The old archive may already have a copy on tape.
- The daemon archives only a session whose integrity is `verified`, so any other's forgotten archive is never made
  again.
- What the withdrawn command refused is still unsolved: a session timed by lab time, one whose sync box restarted, and
  one with an accepted request.
