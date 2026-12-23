# The wl-xeyes reader: a session recorded by wl-xeyes, from landing to the published file

wl-xeyes is the lab's own eye tracker. It writes each recording as `live.bin` (fixed-width rows) and `live.json`
(the rows' columns, by name), in a session's `xeyes/` folder beside `recordings.json` and `DONE`. This branch reads
that folder wherever the pipeline read OpenIris's `ohdpi/`: landing, timing, calibration, validity, detection, the
file and the listing. A session holds one tracker's data or the other's, never both.

- **Spec:** `docs/superpowers/specs/2026-12-19-xeyes-reader-design.md`. Its section 15 (amendments) overrides the
  sections before it.
- **Plan:** `docs/superpowers/plans/2026-12-19-xeyes-reader.md`, 17 tasks, subagent-driven, with a pre-flight of 21
  rulings (C1 to C21 below) carried into the tasks they bind.
- **Branch:** `feat/xeyes-reader`, from main at `6962b033`.
- **The merge waits on the whole suite after Task 17.** Task 17 reads wl-xeyes' files at their frozen version 1
  (`7660a04`) and no other version. It ran the tests it covers, not the whole suite: that run gates the merge.

## What was built

| Task | What | Commits |
|---|---|---|
| 1 | The system enums take `xeyes`, by a migration (`wlxpp schemas widen-systems`) proven on a copy of main's schema. Every writing command, the daemon and the watcher refuse a database that is behind. | `5e066a1d`, `8b8fe2f5` |
| 2 | wl-xeyes' version-0 goldens, copied byte for byte at its `176af7c` (replaced by Task 17's). | `fc914edd` |
| 3 | The reader, `eye/xeyes.py`: columns by name from `live.json`, `live.bin` through `np.memmap`, the recording split into pieces, the camera clock re-anchored at explained jumps (spec 15.10). | `8132192c`, `ccd924d4`, `46bb441f` |
| 4 | `xeyes` is a known system: its barcode stream, its pieces as recordings; `find_recordings` never raises. | `41e6504a`, `70a4ed41` |
| 5 | Landing: `DONE`, the four checks (`two_eye_trackers`, `xeyes_unreadable`, `xeyes_session_mismatch`, notes); the archive stores `live.bin` verbatim. | `f779d2d7`, `1286ff9c` |
| 6 | Synthetic sessions with `xeyes/`, at 500 and 1000 a second (`synth/xeyes.py`; recipes `xeyes`, `xeyes-1000`). | `3ce97490`, `949dbf62` |
| 7 | Timing: a piece is placed by its barcodes and by nothing else; a refused piece is a `RejectedSegment` in wl-xeyes' words. | `7c7d17c2` |
| 8 | `timebase.XeyesCrossCheck`: wl-xeyes' promised times against the barcode, bound one image period; a warning, never a refusal. | `3669eb57` |
| 9 | One eye interface (`eye_piece`); calibration and quality read the session's tracker; the carry-forward never crosses trackers. | `15d35b51`, `956213ed` |
| 10 | Validity from wl-xeyes' marks; every remaining `"ohdpi"` literal replaced by `contracts/paths.py`'s constants, held by the guardrail. | `02733f5c` |
| 11 | `coarse` (pupil minus P1): its own map (`CoarseCalibration`) and mask (`CoarseValidity`). | `128d6ac3`, `867aae1e` |
| 12 | Every rule that counts samples, in ms for wl-xeyes, in paramsets of its own; U'n'Eye kept to 500 Hz. | `7a1c12bf` |
| 13 | Several pieces in one session, for both trackers: each timed and detected alone, agreement scored per piece, overlapping pieces refused. | `a4ae8b7e`, `ccbea562`, `f56e0294` |
| 14 | The published file at layout 3: each eye's marks, `coarse` raw and calibrated, the pupil in mm, the pieces and gaps, the cross-check and notes; frozen as `docs/fixtures/nwb/v3/`'s `xeyes` case. | `032a4ccb`, `f1a53ae2`, `70eebf63`, `c7963b44`, `ef45ca73`, `409ac29d`, `fec7b2b3`, `7c21f3a8` |
| 15 | The listing names the session's eye tracker, from stored rows only. | `a95f7db5`, `0141169f` |
| 16 | A wl-xeyes session end to end, at 500 and 1000 a second (`tests/schema/test_nwb_xeyes_demo.py`); this handoff. | `bbc98f97`, `23666bee` |
| 17 | wl-xeyes' files at version 1, and only those: its goldens at `7660a04`, every waiting test run, and the reader taught what version 1 says of a camera's clock (spec 15.14 to 15.20). | `9cff9463` and the commits after it |
| final | main merged in; the final review's fixes (below). | see "The final fix pass" |

## The final fix pass

The final whole-branch review said "ready with fixes" (0 Critical, 4 Important, 9 Minor). Main was merged in first,
then each fix went in test first, one commit each.

- **main merged** (`7733878c`, main at `42462ecd`: the empty-rig, torch 2.16, kiosk drinker and blake3 merges).
  `wl.yaml` and `docs/learnings.md` conflicted: both sides' learnings kept, main's `describes` and blake3 entry kept.
  `uneye.py`'s `weights_only=False` and `timebase.py`'s `task_file_agreement` merged by themselves. `wl-check`
  clean.
- **I1, an empty `xeyes/` beside OpenIris data held the session at D.** Landing gives such a folder an
  `AcquisitionSystem` row, so `SystemTimebase` wrote `no_recording` for it and the tier was D, with no file. Ruled:
  a stray `xeyes/` beside OpenIris data is no failure: the session's tracker is OpenIris (`eye.eye_system`, by
  `has_eye_data`), so `TimingProvenance` leaves wl-xeyes out and the tier comes from the other systems. A
  **declared** wl-xeyes that recorded nothing, with no other eye tracker, stays D, as any declared device that
  recorded nothing does; the waiver branch makes it waivable. Tests: `test_xeyes_calibration.py`'s
  `empty_xeyes` session (now under the sync box alone, its trials in one run) is not D and its file builds;
  `declared_empty_xeyes` is D. `65fc4666`.
- **I2, one missed pulse placed a row apart by the two eyes refused the piece.** Each eye put the hole before its
  own first image of the new level, so a one-eye miss (`came` 0 in one eye) or a late first image put it a row
  apart, and `piece_holes`' equality refused. Now each eye's holes are known at the rows it took onto a level; the
  counts must agree at rows both took and never fall over the rows either took; the hole goes before the first
  row of the new level either eye took. A real disagreement still refuses. Tested on `shifted()` and a property
  test against the design's body (`_reference_camera_holes`) with one eye's images missing or late, 30 seeds,
  both ways round. `piece_holes` stays pure; Task 17's per-eye `camera_clock_set` rows go beside `came`.
  `9153e093`.
- **I3, the suite's two errors.** `test_vigor_report.py` now deletes its folder-less detection pair once its line
  is read, and `coarsened_rows` populates its own session only. `test_vigor_report.py` then
  `test_consensus_populate.py`: 2 errors before on 3.11 and 3.13, 25 passed after on each. `81cade5e`.
- **I4, the tier D test.** A wl-xeyes session whose only piece the reader refuses is a `RejectedSegment`
  `xeyes_refused`, tier D, and `build` refuses it "timing tier D: no trustworthy session time"
  (`tests/nwb/test_nwb_xeyes.py`); a mutation that never fails the timing check turns it to C and the test fails.
  `cb780269`.
- **M1, several notes of one kind in one place kept only the first.** `eye/xeyes.py::joined_notes` joins them into
  one row within `note_text`'s 1024 characters, and says how many more there were when they do not fit. Both
  writers use it; the table's key is unchanged. `d93c0e0c`.
- **M2, U'n'Eye's halving is wl-xeyes' alone.** `detect_uneye` takes `eye_system` (OpenIris by default);
  `registry.Detector.takes_eye_system` marks U'n'Eye and `EyeDetection` passes the piece's. An OpenIris recording
  at 1000 runs as it always did, unhalved. `detect_uneye` raises `rate_refusal`'s words itself. `6fbd1e7b`.
- **M3, the cross-check's memory.** The line is fitted in closed form over centred data: 3 copies of the rows at
  the peak against `np.polyfit`'s 9 (about 1 GB against 3 GB at 43 million rows), residuals equal to 1e-9.
  `c37f33b0`.
- **M7, the listing contract docs** say what the code does: the tracker both tables' rows name together, and two
  different trackers anywhere in them is `eye_system_unknown`. `571cbe92`.
- **Small:** U'n'Eye's halved-against-native bound is `< 2.0` ms; `daemon.py`'s "none today" comments name
  `systems_enum`. `a0f54371`.

**For the waiver branch (the reviewer's note):** a wl-xeyes piece that is short or carries no barcode, from any
reopen of the recorder, is a `RejectedSegment` and so holds the session at tier D, with no file, until the waiver
exists. That is the owner's 2026-12-20 rule working as ruled, and it will happen to real sessions.

## Task 1's proof on a live schema

No pipeline database exists yet (the requester's answer of 2026-12-19: DataJoint has never touched the real server).
The plan's step 6, a production schema dump, was therefore dropped. The migration is proven on the code-built
schema, for any database made before this branch lands.

- **Setup.** A dedicated `mysql:8.0` container, MySQL 8.0.46. Main's schema was declared by main's own code (`git
  archive` of the branch base) under prefix `m0_`. Its enum was `enum('syncbox','spikeglx','rhs','ohdpi','bcam')`.
  One `AcquisitionSystem` row and one `Quarantine` row were inserted first.
- **The CLI, three runs, each exit 0:**
  1. `wlxpp schemas widen-systems --prefix m0_` printed 14 statements: foreign-key checks off, 12 ALTERs, checks on.
     Ten are `system` columns (core 3, coverage 2, ephys 3, timebase 2); the others are `landed_without.system` and
     `quarantine.reason`.
  2. `--apply` printed `widened 12 columns; restart every process that holds the pipeline open: ...`.
  3. Run again without `--apply`, it printed `nothing to widen`.
- **The schema after widening is the one the branch declares.** The branch's code declared a fresh `b0_` schema on the
  same server: 189 tables under each prefix, the same names, and 0 tables whose `SHOW CREATE TABLE` differs (prefix
  and `AUTO_INCREMENT` normalised). Both rows survived; an `xeyes` row and a `two_eye_trackers` row then inserted
  cleanly.
- **What DataJoint 2.3.3 actually does** (a lesson in `docs/learnings.md`): only a declaring table's column carries
  `:enum(...):` in its comment. A key-copied child's comment is empty, so the ALTERs rewrite the enum comment only
  where it is present.
- **Only the pipeline's own databases** are read and altered (`systems_enum.DATABASES`, held to the declared set by a
  test), so a co-hosted deployment whose prefix extends this one is left alone.

## Task 12's ruling and its numbers: U'n'Eye at 1000 a second

U'n'Eye's network was trained at 500 Hz. At 1000 a second each piece is halved to 500 (`resample_poly` with
decimate's own filter, padded by the line through the piece's ends), the network runs at 500, and each run `[s, e)`
is placed back at `[2s, min(2e, n))`. Any other wl-xeyes rate is refused in words. OpenIris is never refused.

The measurement: the Andersson set (34 recordings at 500 Hz), upsampled to 1000 by linear interpolation.

| | MN recall | RA recall | median onset / offset vs the coders |
|---|---|---|---|
| (a) native, 500 Hz | 533/541 = 0.985 | 541/548 = 0.987 | 2 / 12 ms |
| (b) halved, network at 500, runs doubled | 535/541 = 0.989 | 544/548 = 0.993 | 2 / 12 ms |
| (c) network told 1000 (recorded only) | 537/541 = 0.993 | 545/548 = 0.995 | 1 / 19 ms |

Against (a)'s own events, (b) finds 1103 of (a)'s 1112, with a median onset and offset difference of 0 / 0 ms.

**Ruling: resample.** The plan's bound, "median onset and offset error <= 2 ms", is read as the change halving makes
against (a), not as error against the coders. The network's own median offset error is 12 ms at its trained 500 Hz
(it ends a saccade where the coders' separate glissade ends), so the literal reading would refuse U'n'Eye at 500 Hz
too, for a cause resampling does not introduce. Cost if wrong: one line in `uneye.rate_refusal` refuses 1000 instead,
and the refusal path exists. Real 1000-a-second recordings will re-measure it.

`scipy.signal.decimate` was not used: it pads with zeros, so a piece's edges ring by up to a quarter of the gaze
offset, and what the network found depended on where the eye pointed (a 30 deg shift lost 3 MN and 4 RA saccades).

## The end-to-end test (Task 16)

`tests/schema/test_nwb_xeyes_demo.py` takes the `xeyes` and `xeyes-1000` recipes, their trials in runs and their gaze
held on four dots their record names, through the watcher (`scan_once`), one daemon pass, positions, a canonical and
`build`. For each rate it holds that the session:
- lands `INGESTED` with `xeyes` among its systems, and the pass reports no error for it;
- is timed `fitted` by its barcodes at its nominal rate, in one piece, `1/0`;
- is cross-checked within one image period;
- is calibrated from its dots (`fitted`, both eyes), and `coarse` is calibrated for both eyes;
- is masked (`EyeValidity` and `CoarseValidity`) and detected (`EyeDetection` for left, right and conjunction) with
  every row computed, none refused, at 1000 too;
- is built at layout 3, matching layout 3's declaration;
- is listed with `eye_system` `xeyes`.

**One finding about the fixture, not the code.** The watcher dates every synthetic session at `SYNTH_EPOCH`
(2027-03-14), which is in the future, and nwbinspector calls a future `session_start_time` critical, so `build` marks
the file `invalid`. That is the file's only blocking finding at both rates, and the test holds it to exactly that.
Every hand-landed test avoids it by landing on a past day; a landing through the watcher cannot. The test passes the
moment the date is past. No code was changed and the fixture was not touched.

## Version 1 (Task 17)

`tests/fixtures/xeyes/v1/` replaces `v0/`. `V1_CASES` (`tests/xeyes_goldens.py`) says which golden holds each case, and
the 9 tests that waited on version 1 all run; the helper that skipped them is gone.

| Case | Golden | Tests |
|---|---|---|
| `absent` | `absent` (11 s with no rows) | `tests/test_xeyes_fixtures.py`, `tests/eye/test_xeyes_reader.py`, `tests/timebase/test_xeyes_pieces_v1.py` |
| `restarts` | `pieces` (recording 1) | `tests/eye/test_xeyes_reader.py`, `tests/timebase/test_xeyes_pieces_v1.py` |
| `barcode_unknown` | `pieces` | `tests/eye/test_xeyes_reader.py`, `tests/timebase/test_xeyes_extraction.py` |
| `two_long_pieces` | `pieces` | `tests/schema/test_multi_piece.py`, `tests/timebase/test_xeyes_pieces_v1.py` |
| `session_over` | `pieces` (recording 2) | `tests/eye/test_xeyes_reader.py` |

What the reader learned, each in the spec's section 15: `pulse` is the trigger as wl-xeyes placed it, and our own check of
the cameras' clocks stays as a check on that (15.14); a clock that was set, or a silence, starts that eye's comparison
again (15.15, 15.16); the eyes' arrivals are compared wherever a comparison begins, so an eye a trigger off there refuses
the piece, and so does a camera that missed its first triggers (15.17); both events are notes (15.18); a row with
no image promises no time (15.19); the eyes are compared from footing to footing, with what that hides (15.20).

On every golden the largest deviation of a camera's step from a whole number of periods is 0, so the tolerances of the
check are untested by them. The synthetic tests hold them.

## The layout number, and who renumbers

This branch's file is **layout 3** (`wl_xpreproc/nwb/layout.py`). The unmerged eye-maps branch
(`feat/eye-maps-per-rerun`, NWB layout 3 too) also claims 3. **Whichever merges second renumbers to 4 and refreezes
its frozen files**: `LAYOUT`, `docs/fixtures/nwb/layout-3.json` and `v3/` (to `layout-4.json` and `v4/`),
`read_layouts/v3.py` (to `v4.py`), and every test that names the number.

## Rulings a reader of the code needs

From the pre-flight (each binds the task it names, from the spec):
- C1: T1 rewrites each enum column's COMMENT with its new members (DataJoint keeps `:enum(...):` there), as
  detect.py does; spec section 6.
- C2: T4 updates `test_every_system_can_find_its_own_recordings` for xeyes itself (T2's goldens), and a nonexistent
  test name is corrected to the real one.
- C3: no exemptions. A constant (`contracts/paths.OPENIRIS_SYSTEM` / `XEYES_SYSTEM` / `EYE_SYSTEMS`) replaces every
  literal the plan prescribes; the guardrail bans the literal outside `contracts/paths.py`; spec section 5.
- C4: `eye_system` is decided by which eye folder has data (`has_eye_data`), never by `AcquisitionSystem` row
  count; an empty `xeyes/` beside `ohdpi/` data is OpenIris; data in both quarantines `two_eye_trackers`; section 5.
- C5: `CoarseValidity`/`CoarseCalibration` are in T12 (ms paramsets, `at_rate`) and T13 (per piece); sections 8,
  15.3, 9.
- C6: T8 adds `XeyesCrossCheck` to `daemon._computed_tables()` and its test.
- C7: three test defects fixed (`DoneMarker.from_yaml`; `s.path.name`; iterate the two eye rows).
- C8: T6's writer states every column: `refused_*` NaN where its mark is good, `sent` 1 where an image came,
  `sent_pc_ns` and `run` consistent; the zero-row memory test builds rows the reader accepts.
- C9: `write_xeyes` gains `session_in_live`; the mismatch test calls `check_xeyes` on a written session.
- C10: tests that alter `live.bin` do so before the writer writes `DONE` (DONE last), never after.
- C11: `XeyesPiece` has `system = "xeyes"`; `pupil_columns(eye)` returns unprefixed keys for both adapters.
- C12: `NOTE_CODES` gains `piece_refused`.
- C13: losses, dropped and late match `what.json` exactly; blinks contain the shut interval; section 15.5.
- C14: `camera_holes` keeps its last-5 level in a `deque(maxlen=5)`; section 12 memory.
- C15: T16 runs the full suite once (the final review's gate); T17 changes fixtures and the accepted version, so the
  merge-gating full suite runs after T17.
- C16: the note says "the session's record says it is over", naming no author.
- C17: T17 updates `WHAT`/`V0` and removes the v0 size test.
- C18: a refused piece gets no `RecordingScan`; its `RejectedSegment` row (`xeyes_refused`) is written apart;
  `nominal_rate_hz` comes from the first accepted scan, or `live.json`'s `rate_hz`.
- C19: T5 adds the xeyes case to `test_discover.py`.
- C20: `check_xeyes` runs only when `xeyes/` has data.
- C21: marks are columns beside each eye's validity table, as section 9 says.

From the tasks and their reviews:
- No live pipeline database exists (the requester, 2026-12-19); Task 1's step 6 is proven on a code-built schema
  only. Cost if wrong: an unknown hand-made database would meet an unproven ALTER, but none exists.
- T1: a real gap ("refused before any ingest touches it", section 6): the land-without, kiosk, request and reclaim
  CLI paths were unguarded; fixed. M1 (the widening swept every database starting with the prefix, so it would ALTER
  a co-hosted deployment) re-graded Important by effect; fixed. Two paid lessons recorded.
- T3: the camera rule drifted across long explained jumps: re-anchor the offset and restart the level after each
  `absent`/`rows_lost`-explained jump (15.10); tested on the pure function. Cost if wrong: a pulse missed exactly at
  an explained jump goes unseen.
- T3: section 13 was wrong: deeper has `session_over`; the plain case is ungated (15.11). The `after` rule follows
  wl-xeyes' format.
- T3: re-graded Important and fixed: a frozen dataclass holding a slice (hash differs 3.11 vs 3.13); `came` 0 with
  finite numbers (mask and numbers disagree, 15.12); `_breaks` building 43M objects on a broken file; `notes()`
  uncached, rescanning 19 GB; damaged events lines silent (note `events_damaged`, 15.13).
- T4: `find_recordings(xeyes)` never raises: an unreadable recording is listed as one path the extractor then
  refuses (Task 7 turns that into a rejection).
- T5: the three tests needing Task 6's writer were written skipped; Task 6 removed the skips and ran them.
- T6: `said_by` 1 and `torsion_deg` NaN, as wl-xeyes' format and the goldens hold; the format is the authority on
  each column. The xeyes recipes have session ids of their own. The rig clock drifts at `drift_ppm`.
- T6: `DONE` without `session_over` is plan-mandated (the writer may not write `session_over`); no task treats it as
  wl-xeyes' behaviour.
- T6: `mid_ns`/`mid_pc_ns`/`lab_ns` date the exposure's middle, as wl-xeyes says, not its start; fixed before the
  cross-check was built on it.
- T7: `scan_system_and_refusals` catches `XeyesUnreadable` as well as `PieceRefused`.
- T7: **a refused xeyes piece holds the session at tier D**, the existing rule for any `RejectedSegment` of any
  system. The requester ruled 2026-12-20: keep it.
- T9: a candidate's tracker in the carry-forward is decided from `core.Segment` rows, not the disk: the database
  answer is stable and cannot raise.
- T10: layout 3 declares the xeyes pupil in mm; the pupil is NaN where `came` is 0 (no image measured it).
- T11: coarse is silent where fine refuses for no alignment; the publisher reads a missing coarse row in an xeyes
  session as "see fine's refusal", not an error. The coarse tables' first definition line names coarse, not
  "Purkinje geometry".
- T12: the 1000-a-second ruling above. Beyond the brief and accepted: halving pads by the line; `DetectionQuality`
  picks paramsets by eye system (else xeyes was never scored).
- T13: pieces within `RIG_CLOCK_DRIFT_LIMIT_PPM` (1000 ppm) of the first share one rate: real OpenIris splits differ
  in the last digits, so equality refused every real split. Cost: at most 0.1% on later pieces' velocities and
  durations.
- T13: `DetectorAgreement` scores per piece, its piece rows taken from `session_pieces`, the same source the
  concatenation came from (a first ruling, from `core.Segment.n_samples`, was wrong: that is the expanded trace
  length, which raised for any session with dropped frames).
- T14: the frozen xeyes case was noise (median 0.54 deg a sample, half the gaze "lost"): a fixture defect, fixed in
  the fixture (`synth/xeyes.py` `PIXEL_SCALE` 0.02, a realistic dual-Purkinje level), never by tuning validity or
  detection.
- T14: multi-piece publication end to end (marks and coarse across a real gap) is done in Task 17 on the `pieces` golden,
  the first real multi-piece recording: `eye_marks` is as long as the gaze, row for row (`tests/schema/test_multi_piece.py`).
- T14: the wl-xeyes notes are gated on the session's `core.Segment` rows. A refused piece is tier D, and `gather`
  refuses every tier D file, so no file exists to carry its notes; revisit if tier D ever publishes.
- T15: the listing names the tracker from stored rows only, the union of `core.Segment`'s and
  `core.RejectedSegment`'s eye streams, never the disk: the listing is a published contract and must not move with
  scratch state. Rows of both trackers is the `two_eye_trackers` fault, named as `eye_system_unknown`.

## Deferred minors

- **T1:** ~~stale "none today" comments in `daemon.py`~~ (fixed in the final pass); `systems_enum` poses as a schema module with a no-op
  `activate`; `test_core`'s message says `SYSTEMS` while printing `SCHEMA_SYSTEMS`; `behind` queried twice; the CLI
  prints a raw traceback on `SchemaBehind`/`ValueError`; the docstring overstates why foreign-key checks are off;
  `reclaim-kiosk` is guarded though its default is a dry run.
- **T2:** the fixture privacy test checks only `/Users/` and `/home/` (add `C:\Users`, `/root/`); ~~the placeholder
  gate test is always one skip until Task 17~~ (gone with it).
- **T3:** ~~`V1_CASES["session_over"]` is used by no test~~ (Task 17 tests it); `camera_holes` makes an extra int64 temporary (~344 MB an
  eye at 43M rows); a missing `events.jsonl` gives no note; a parsed non-object line counts as damaged.
- **T4:** a test name overstates (`inverted_inverts_and_two_stays_unknown`); a stale `BitStream.gaps` comment; a
  wrong line citation on `read_at_us`; the `read_at` shift test does not check gaps/unknown spans shift;
  `edges_from_samples(list(bits))` makes ~43M numpy scalars at 12 h and 1000 Hz, with an O(barcodes x spans) overlap
  (mirrors `extract_ohdpi`, plan-mandated); `_xeyes_pieces` imports a private `_numbered`.
- **T5:** `str(number)` accepts `"2"` and duplicate entries drop notes silently; a test `mkdir` of `ohdpi/` without
  `exist_ok`; the idempotence test calls `record_eye_notes` directly; a `live.json` `is_file` fault is worded as
  "folder cannot be listed"; confirm the check's `RECORDING_NAME` and `read_xeyes` use one folder rule.
- **T6:** derived values read after edits; edit values not checked against column dtype; the `opened` event lacks
  `hours_left`; no test pins cross-clock relations; lamp/settings/video_kept rows differ from the template
  (brief-mandated); a clock test hard-codes 500_000 for `EXPOSURE_NS/2`.
- **T7:** ~~tier D for a refused piece is unpinned by a test~~ (pinned in the final pass, I4); `insert_eye_notes` duplicates `landing.record_eye_notes`, with an upward import;
  `EyeRecordingNote`'s "written once at landing" comment is now false; a `rate_off` note can outlive a re-fit;
  `bridges` imports a private `_numbered`; notes of an all-refused recording are not stored (spec 7.1 wants session
  warnings); an all-refused system is re-extracted and re-warned every pass.
- **T8:** ~~`np.polyfit` on 43M rows~~ (closed form in the final pass, M3); a comment overstates the rig clock's ns magnitude; no long-piece precision test; the daemon test's error check is
  weak.
- **T9:** the `eye_system` docstring says a raise retries next pass (it parks the job); xeyes wording branches
  untested; `eye_piece` reopens the recording per piece; `OhdpiPiece` properties re-call `read_ohdpi`.
- **T10:** "uncalibrated" misdescribed `pupil_mm` (`nwb/eye.py`); the guardrail misses path fragments like
  `"ohdpi/x"` (none today); the marked-session test compares two `frac_` columns only; a stale `gather.py` comment;
  `main_sequence` imports a private `detect._session_piece`; one disk check per make in three stages.
- **T11:** coarse refusal words call late images "tracking loss or blinks"; a docstring says mark 3 is lost P1 (it
  is `P4_LOST`); untested: coarse other-tracker raise, coarse gone-folder raise, a refused coarse map giving a
  refused `CoarseValidity`; `_mask`/`_repaired_gaze` signal typed `str`, not `gaze.Signal`; a test module imports
  another.
- **T12:** ~~the own-run bound `<= 2.0 ms`~~ and ~~`detect_uneye`'s own guard~~ (both fixed in the final pass);
  per-axis paramsets are OpenIris
  only and the CLI agreement report doesn't tell systems apart; the refused-U'n'Eye test must stay last;
  `gather` imports a private `detect._at_piece_rate`; `test_rate_rules`' mask comparison is tautological.
- **T13:** no test proves `make()` runs each step per piece; a two-piece file test duplicates a multi-piece test at
  full daemon cost; the first piece's rate is used beyond where one number is needed (bounded by the ruling);
  `_event_tolerance` takes the xeyes rate as expanded length over span; `_piece_rows` reads the disk (documented).
- **T14:** a wrong pynwb-version comment in the rebuild test; nanosecond gaps listed (strict `>` against a
  half-sample tolerance); a row-deleting test relies on running last; v3 `KindWrong` names only the OpenIris form;
  `getpass.getuser()` as a bare substring could false-fail as root in a container; `_as_frozen_serials` rewrites
  serials in all strings; the root `@nwb_version` exclusion could pin to the installed pynwb's version; the hold
  fixture's instantaneous jumps give 8 lost stretches (ramp them); freeze layout 3 only under 3.11 (core stamp
  differs); `_montages` probe serial from a per-process counter.
- **T15:** ~~both docs say "placed pieces, else refused"~~ (fixed in the final pass, M7); `entry.py:294` is over 100 characters; `SessionEntry.eye_system` carries
  `type: ignore[valid-type]`.

- **Final review, deferred:** M5, each stage re-validates `live.bin` (`_holes`, the marks check) on its own pass:
  **measure one 43-million-row synthetic pass before the first real 12-hour session**, and cache `_holes` per file
  if it dominates. (Task 17 timed the comparison of the cameras' clocks alone, on arrays in memory: 43 million rows,
  13 s, once.) M9, **a hole within the last 4 images of a stretch is unseen**: `SETTLE_IMAGES` (5) images must
  hold the new level, so a pulse missed in a stretch's last 4 images, before a jump or the piece's end, is no hole.
  `extract_xeyes`' `ValueError` is not caught (unreachable today).

## Open, for the requester

1. **The whole suite after Task 17**, on 3.13, then the merge.
2. **The layout number**: whichever of this branch and the eye-maps branch merges second renumbers to 4.
3. **The waiver** of a refused or empty eye recording (the owner's 2026-12-20 ruling) is a follow-up branch; until
   it exists, a refused wl-xeyes piece, and a declared wl-xeyes that recorded nothing, hold the session at D.

## The suite (Task 16, the final review's gate)

Run once on each interpreter, one after the other, with every reference set (OpenIris, NSLR, BMD and Boost,
Andersson) and `TC_MAX_TRIES=600`, at `bbc98f97` (this branch with the end-to-end test).

| | Passed | Errors | Skipped | Other |
|---|---|---|---|---|
| 3.11 | 4950 | 2 | 12 | 1 xfailed, 1 deselected (`slow`); 3 h 13 min |
| 3.13 | 4950 | 2 | 13 | 1 xfailed; 2 h 59 min |

**Skips.** 9 on each were the tests that waited on wl-xeyes' version 1; they run since Task 17. The rest are this machine's environment, as before this
branch: `tests/schema/test_nwb_freeze.py` (run by the freeze tool only) and `tests/eye/test_bhv2.py` (no
`WLXPP_BHV2_SAMPLE`) on both; on 3.11 `tests/eye/detect/test_uneye.py:172` (numba cannot load OpenMP here); on 3.13
the two kilosort tests (`kilosort` is not installed in that interpreter).

**The two errors are one finding, the same on both interpreters, and this branch's.** Both are at setup of
`tests/schema/test_consensus_populate.py`'s `coarsened_rows` fixture
(`test_the_shared_vocabulary_follows_the_declaration_not_the_stored_labels`,
`test_coarsening_changes_the_score_and_not_the_sample_count`):

    ValueError: /synthetic/zz000015: the session's 0 eye pieces hold 0 rows, the detection 100: the pieces' rows cannot be told apart

- `tests/cli/test_vigor_report.py` plants Engbert-Kliegl and BMD detections of a session that has no folder
  (`session_dir` `/synthetic/<subject>`) and no `core.Segment`, and leaves the pair for a later daemon pass to score,
  as its `_detect` docstring says.
- Since Task 13 (`ccbea562`, then `f56e0294`), `DetectorAgreement.make` reads the session's eye pieces from the disk
  (`consensus._piece_rows` through `eye.session_pieces`) and raises where they do not hold the detection's rows. A
  folder-less planted session has none.
- `coarsened_rows` calls `consensus.DetectorAgreement.populate()` with no restriction, so it meets that other
  module's key and raises. In a daemon pass the same key is one more entry in `errors` on every later pass.
- **Reproduced:** `test_vigor_report.py` then `test_consensus_populate.py` gives the same 2 errors on 3.11;
  `test_consensus_populate.py` alone passes 14 of 14, and after `test_quality_report.py` (one detector, no pair)
  22 of 22.
- The code is doing what Task 13's ruling says (a session's agreement needs its pieces). What is wrong is the
  fixtures: a planted, folder-less detection pair no longer gets an agreement row, and a populate that is not
  restricted to its own session reaches other modules' leftovers. For the final fix pass: restrict
  `coarsened_rows`' populate to its own session, and have `test_vigor_report.py` plant its pair's
  `DetectorAgreement` row (as `tests/cli/test_consensus_report.py`'s `_plant_pair` requires of its callers) or leave
  no pair. Then rerun both files in suite order on each interpreter.

Every other test passed on both, the end-to-end test and the guardrails included. The known order-dependent
guardrails flakes did not appear.
