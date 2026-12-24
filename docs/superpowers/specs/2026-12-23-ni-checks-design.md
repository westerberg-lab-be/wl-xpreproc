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
`core.AcquisitionSystem` and `timebase.SystemTimebase`, so the flag goes by itself once a file is found.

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

Before landing nothing is needed: a declared SpikeGLX holds the session until its `DONE` is there. After landing
nothing looked again: a folder that was not there when the session landed has no `core.AcquisitionSystem` row, and one
that held no NI file has a stored `no_recording`. One command adds it:

    wlxpp add-nidq --session <folder> --actor <who> --reason <why>

It checks the files against `spikeglx/DONE`, records who and why in `ingest.LateNidq`, times the file and works the
session's tier out again. The archive made without the file is forgotten, so it cannot be used to free scratch, and the
daemon archives the session again. A `land-without` of SpikeGLX is undone, its words kept in `ingest.LateNidq`. A run
that stopped partway is finished by running the command again.

It refuses, saying why: a session not landed, a kiosk day, files not on scratch, no NI file, a `DONE` that is missing,
lists no NI file or does not match, and a session that already has its nidq. **Three more are left for a later piece:**
one timed by lab time, one whose sync box restarted (what follows the restart was placed without the NI), and one with
an accepted request, whose montages and NWB files are fixed.

## 5. A session whose SpikeGLX recorded no probe

`positions_status` is `not_needed`, as for a session with no ephys, when it has SpikeGLX and no Intan, its census is
complete with at least one segment read, every segment holds 0 probes, no SpikeGLX file was rejected, and no position
is stored (none sent, or an empty list). Until the census is complete it is `waiting`. Stored positions go the
ordinary way. This amends `2026-11-24-montages-design.md` section 4.1.
