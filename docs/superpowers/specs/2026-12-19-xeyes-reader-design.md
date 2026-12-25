# Reading wl-xeyes' eye files — design

**Status:** approved by the requester, 2026-12-19, with pupil − P1 calibrated too (§11). The approach was chosen in
conversation that day (§4).

**Sources.** wl-xeyes is read at its `main` 176af7c (build-1 merged). Citations use these short names:
- `X:<line>` is `docs/contracts/xeyes-files.md`.
- `A:<line>` is `docs/asks/wl-xpreproc.md`.
- `T:<line>` is `docs/contracts/time-messages.md`.
- `I:<line>` is `docs/contracts/improved.md`.
- `P:<line>` is `wl_xeyes/files.py`.

Every line number is at that commit. Section 15.14 on read version 1, at `7660a04`, by section name. Every claim about this repository is at `main` 321ade0, with paths under
`wl_xpreproc/`. The only exception is the eye-maps work (`feat/eye-maps-per-rerun`, NWB layout 3), which is not merged; this build starts from `main`, and its layout number is set by merge order (§9).

## 1. Why

The lab is replacing OpenIris with its own dual-Purkinje tracker, wl-xeyes. Its first build is merged without hardware,
and the PI chose its cameras on 2026-12-19: a Blackfly S pair at 500 images a second. That choice was relayed by wl-xcon the same day; wl-xeyes' own `docs/decisions.md:51` still says no camera is chosen. From then on a session's eye data
arrives as a `<session>/xeyes/` folder, not as OpenIris text in `<session>/ohdpi/`. wl-xeyes and this repository agreed
on 2026-12-12 that no real session may name `xeyes` in a manifest or a `DONE` until this reader is merged, because it
would be refused as unknown (A:7-9). So until this reader exists, no session with the new tracker can be processed at
all.

The requester's two decisions:
- **Approach** (§4): wl-xeyes is a second tracker behind one eye interface, timed by the barcode like every other
  system, with wl-xeyes' own rig-clock times used as a cross-check.
- **OpenIris is kept for old sessions only.** wl-xeyes replaces it on the rig, and the sessions OpenIris already
  recorded stay readable.

## 2. What wl-xeyes writes

The folder is `<session>/xeyes/`, with one numbered folder per recording, always: `1/`, `2/`, ... (X:42-45). A session
gets a second recording when somebody closes and reopens it, or when the program is killed and started again. Each
numbered folder holds:

- **`live.json`** describes the recording: each column of `live.bin` by name, offset and type, `rate_hz`, `session`,
  `animal`, `marks`, `blink_pad`, `barcode`, `clocks`, and `closed`. `closed` is null for a recording whose program was
  killed (X:472-477).
- **`live.bin`** has one row per camera pulse, **440 bytes**, little-endian (X:153). A pulse that brought no image still
  has a row: its `came` is 0 and its marks are 7 (X:155-157). Pulses rise by 1 from row to row. Only two things break
  the rise: the pulse count starting over (`restarts` rises), and `absent`, when both cameras were silent for more than
  10 s, which leaves no rows and one event (X:155-161).
- **`events.jsonl`** has, among others: `lab_clock`, `restarted`, `absent`, `session_over`, and the loss and drop events
  (X:422-457).
- **`settings.jsonl`** and **`exchanges.bin`**. `exchanges.bin` is every exchange of times with the rig (X:281-298).

At the top of `xeyes/` are `recordings.json`, `DONE` (our DoneMarker v1, BLAKE3, written last and once by `xeyes-copy`,
X:489-537), and seldom `session_over.json`. Video, patches and re-read measurements (`improved/<n>/`) live under a
storage root **outside** the session folder. `DONE` does not list them (A:26-30).

What a row says, per eye:
- **The two signals** wl-xeyes sends:
  - `fine_x/y` is P1 − P4, the dual-Purkinje vector OpenIris's P1 − P4 (`eye/gaze.py`) also is.
  - `coarse_x/y` is pupil − P1.
  - Both are in camera pixels, x to the image's right and y down (X:71-73).
- **Each signal's mark:** 0 good, 1 blink, 2 P1 lost, 3 P4 lost, 4 pupil lost, 5 late, 6 not believable, 7 no image
  (X:71).
  - A number is there exactly where its mark is 0 (X:61-62).
  - `*_mark` is what was sent live. `*_judged_*_mark` is what the image said, also when it came too late to send. A late
    image that was good has its number in `refused_fine_*` (X:68, A:52-54).
- **Blinks** are marked without pads. The mark starts when the lid begins to close, which is earlier than OpenIris's
  loss of the pupil (X:75-77, A:10-14).
- **`pupil_mm`** is the pupil's long axis.
- **The barcode line** is read both per eye and combined in the row's header, where 2 means unknown or that the cameras
  differ (X:182).
- **Times:**
  - `mid_ns` is the middle of the exposure on the rig's clock. It is right within `mid_error_ns` only where `promised`
    holds, by a two-step rule (X:246-254).
  - `lab_ns` is on the lab's clock. It is an arrival time where `sample_flags` bit 2 is set (X:269-274).

## 3. Goals, non-goals, anti-goals

**Goals**
- A session holding `xeyes/` is landed, verified, archived, timed, calibrated, detected and published like an OpenIris
  session, at both 500 and 1000 images a second.
- wl-xeyes' own marks decide which samples are usable. Its reasons are kept in the published file, so an analyst can
  see why a sample is missing.
- A session with several recordings, or with a pulse count that started over, is processed whole, with the gaps
  between the pieces named. Today one restart is refused (`nwb/gather.py:719-723`).
- The barcode places every piece. Where wl-xeyes promises a time, the two are compared, and the comparison is published.
- Version 1 of the format is agreed with wl-xeyes: the folder name `xeyes`, the row read by name from `live.json`, and
  the version number (A:42).

**Non-goals**
- Video, patches and `improved/<n>/` are not read. Nothing here needs the storage root, whose place in the lab is
  undecided (X:51-52). A re-read is a later piece, chosen by number by the analyst, as wl-xeyes suggests (A:122-123).
- Saccade detection on `coarse` (pupil − P1). It is calibrated and published (§8), but detection stays on `fine`.
- A lab-time session (no sync box, no NI) is not placed by `lab_ns`. It stays tier D, as a session with any eye tracker
  is today (`timebase/clock.py:250-259`). Placing by `lab_ns` is a named follow-up (§10).
- The behaviour cameras (wl-xcamacq) and the eye box's own outputs are out of scope.

**Anti-goals**, which would make this a failure even if it ran:
- Treating a sample wl-xeyes marked as unusable as usable, or the reverse.
- Letting a restart or a gap shift samples in time. A sample's time comes only from its own piece's barcode fit.
- Changing what an OpenIris session produces. Its frozen NWB files and every OpenIris test stay as they are.
- Reading wl-xeyes' columns by fixed offsets. They are taken by name from `live.json`, so a later row size, or
  `improved/`'s 448 bytes, reads the same (A:120-121).

## 4. Approaches (decided)

1. **A second tracker behind one eye interface (chosen).** `xeyes` becomes a known system with its own reader, and
   both trackers feed one interface. The barcode times it, and wl-xeyes' promised times are a cross-check. It is the
   most work. It keeps the lab's rule that the barcode aligns every system, and it keeps wl-xeyes' per-sample reasons.
2. **Timed by wl-xeyes' own clock.** The same reader, with `mid_ns` taken as the time and no barcode alignment. Its
   timing would rest wholly on the rig's clock and the lab clock's synchronization, with nothing independent to check
   them.
3. **Converted to OpenIris's shape at intake.** This is fastest, but it throws away the marks, `promised` and the late
   numbers, and carries OpenIris's "0 means not found" quirks forward.

## 5. The eye interface

The detectors, the consensus and the main sequence already take only gaze in degrees, a mask of usable samples, and the
rate (`eye/detect/registry.py`, `validity.py:205-345`). The tracker-specific part sits above them. It is read in ~39
places that name `"ohdpi"`, among them `schema/eye.py`, `schema/detect.py`, `schema/main_sequence.py`, `nwb/gather.py`,
`timebase/bridges.py` and `schema/timebase.py:64,668`.

- **One module per tracker, one shape out.** `eye/ohdpi.py` stays as OpenIris's reader. A new `eye/xeyes.py` reads
  wl-xeyes. Each gives an `EyePiece` for each stretch of contiguous pulses:
  - `segment_id`;
  - `fs_hz`;
  - the sample offsets, with any holes;
  - the barcode bits;
  - per eye, the raw P1 − P4 vector in pixels;
  - per eye, a loss record: blink, feature lost, unreadable, the three `TrackerLoss` already has (`eye/ohdpi.py:274-300`);
  - per eye, the NWB pupil columns.

  xeyes adds four more:
  - per eye, the marks as wl-xeyes wrote them;
  - per eye, `coarse` (pupil − P1);
  - the `promised` mask and `mid_ns`;
  - `lab_ns` and `lab_error_ns`.
- **The session's tracker.** A session's eye system is `xeyes` if that folder has data, else `ohdpi`. A session with
  data in both is refused at landing with a named quarantine reason. The pipeline cannot choose between two eye
  records, and since wl-xeyes replaces OpenIris on the rig (the requester's ruling), a session with both is a mistake.
- **The ~39 `"ohdpi"` sites** read the session's eye system instead of the literal. A site that only OpenIris can feed
  says so by name: the analog copy (§7.3) and the OpenIris file-name stamp.

## 6. Landing, verifying, archiving

- **`xeyes` joins `SYSTEMS`** (`contracts/paths.py:14`). The manifest and DONE validators, the topology scan and the
  archive's digest map follow from that tuple.
- **The database migration is the largest single risk.** `system` is in `core.AcquisitionSystem`'s primary key
  (`schema/core.py:601`), and its enum is copied by foreign key into the tables below it: `core.py:617` and `:967`,
  `coverage.py:32` and `:82`, `timebase.py:475`, `ephys.py:242` and `:284`, and their part tables. `schema/ingest.py:140`
  has a second enum. The existing enum migration (`schema/detect.py:1251`) changes a column outside any key, so it is not
  enough. Widening an enum is only additive, but every key-copied column must be widened together, with the key checks
  handled. The plan's first task writes and proves this migration on a copy of a live schema.
- **DONE** is ours, version 1, and is verified like any system's. Its `files` cover `recordings.json`,
  `session_over.json` and every file of each numbered folder (X:532-534). `live.json`'s CRC-32 sums (X:473) are not
  ours to verify: BLAKE3 at landing already proves every byte.
- **The format version.** Today wl-xeyes writes version 0, which may still change (X:6), and its golden sessions are
  version 0. The build reads version 0 while it is built and tested. When the requester agrees version 1 (§11), wl-xeyes
  re-makes its goldens at version 1. The fixtures are re-copied at that commit, and the merged reader accepts version 1
  only. The merge waits for that.
- **Before a session lands, the reader checks four things.** Any failure quarantines the session with the reason in
  words, never an exception:
  - wl-xeyes' `format` is `xeyes-files` at a version we read;
  - `session` in each `live.json` is the manifest's session, or null for a recording started by hand. A null is taken,
    with a warning on the session.
  - every numbered folder that `recordings.json` calls `whole` has a `live.json`;
  - the folders `recordings.json` calls `missing` or `empty` are noted, not refused (X:45).
- **The archive stops treating every `*.bin` as SpikeGLX.** `archive/layout.py:168` takes `*.bin` only under
  `spikeglx/`, beside its `.meta`. `xeyes/*/live.bin` and `exchanges.bin` are stored verbatim like any other file, and
  their bytes are proven against DONE by the existing reconstruction. This fixes wl-xeyes' settled item 4 (A:16-17).
- **Size.** At 500/s a 12-hour session's `live.bin` is about 9.5 GB (440 B × 500 × 43,200). At 1000/s it is 19 GB.
  Verbatim storage is accepted for now. A typed, compressed store for `live.bin` is a follow-up (§10).

## 7. Timing

### 7.1 Pieces

A piece is one recording's run of rows with one value of `restarts`: the pulse count rises without a restart inside it
(X:155-161). `segment_id` is `<n>/<restarts>`, for example `1/0` or `2/0`, and is stored on `core.Segment` as OpenIris's
file path is today.
- Within a piece, an `absent` jump in the pulse count is a hole of that many samples.
- A row with `came` 0 is a dropped image at its own place, carried as `FrameGap` already carries a hole
  (`eye/ohdpi.py:62-74`).
- A piece's samples are counted by pulse, so its `n_samples` is the pulse span. That is what `core.Segment.n_samples`
  means today (`schema/eye.py`, the true frame span).

- **The pulse count is checked against the cameras' own clocks.** Until wl-xeyes' eye box exists, a pulse that no camera
  saw has no row and is not counted (X:141-143). Every later row would then sit one image early, with no hole to show it.
  So within a piece, each eye's `camera_ns` (the start of its exposure, on that camera's own clock) must step by one image
  period, give or take half a period, wherever the pulse steps by 1.
  - A step of k periods is a hole of k − 1 samples, and is counted as such.
  - A step that fits no whole number of periods, or where the two eyes disagree, refuses the piece with a named reason.
  - wl-xeyes is asked to confirm this reading of X:141-143 against X:155.
- **What wl-xeyes' own `check()` finds** (P:472-535) is treated by its kind. A killed recording's last row cut mid-row,
  and rows the recorder reported lost, are holes, with a warning on the session. A mark and its number that disagree, or
  pulses that go backward, mean the file contradicts itself: the piece is refused, with wl-xeyes' words as the reason.

### 7.2 The barcode

- The barcode bit is the row header's `barcode`. A value of 2 (unknown, or the cameras differ) is a hole in the bit
  stream, like a dropped frame.
- `live.json`'s `barcode.inverted` inverts the bits. `line_bit` and `protocol` are recorded and not otherwise used.
- `barcode.read_at`, the point in the exposure where the line is read, shifts the piece's times by that offset once it
  is known. Today it is null in every real file (A:101-102). Null means no shift, and the piece's timing precision is
  stated as one image period, as it is for OpenIris (`schema/timebase.py:31-36`).
- `extract.py` gains `extract_xeyes`. `EXTRACTORS` and its equality test (`tests/timebase/test_extract.py:254-258`)
  include it. `SystemTimebase` then fits the rate over the barcodes and the offset per piece, exactly as for OpenIris.
  The nominal rate is `live.json`'s `rate_hz`, and the fitted rate must agree with it within the existing bound.
- Under the NI clock, `xeyes` joins `_BY_THE_NIS_BARCODES` (`schema/timebase.py:64`).

### 7.3 Not the analog copy

The analog copy places an OpenIris file by its voltage output on the NI (`timebase/analog_copy.py`). wl-xeyes'
voltage copy comes later (A:73). A wl-xeyes piece is placed only by barcode. Under the NI clock, a piece with no
decodable barcode is rejected with the existing reason, never placed by copy.

### 7.4 The cross-check

- Where a piece's rows are promised, their `mid_ns` (the rig's clock) is compared with the barcode-placed session time
  of the same rows. The comparison fits one offset and rate between the two clocks over the promised rows. It stores
  the largest residual, how many rows it covered, and whether the residual is within the larger of one image period
  and the rows' own `mid_error_ns`.
- It is stored per piece (`core.Segment` gains three nullable columns, or a side table: left to the plan) and
  published in the NWB notes.
- **It is a check, not a tier input**, until real recordings show what it catches. A piece outside the bound is a
  warning on the session, not a refusal. Reason: wl-xeyes says no two PCs have yet been measured (T:10), and its
  camera delays are unmeasured.

## 8. Usable samples

- **Gaze** is `fine` (P1 − P4), calibrated by the existing map from the dots (`eye/calibration.py`, the eye-maps work),
  as OpenIris's P1 − P4 is. Its sign and units do not matter to the fit, which is made per session.
- **The judged marks decide, throughout** (my call). They are what the image itself said, which is what an offline
  analysis wants. As each eye's `TrackerLoss`, from `judged_fine_mark`:
  - **blink** is mark 1;
  - **feature lost** is marks 2, 3, 4 and 6;
  - **unreadable** is mark 7, and mark 5 (an image that came but was never looked at, X:68), plus any non-finite number
    where the mark is 0.
- **Late images are used** (my call): live mark 5 with judged mark 0. The image is good, and its number is in
  `refused_fine_*` with its true `mid_ns`. Lateness mattered only live (X:68). The usable number is therefore `fine_*`
  where the live mark is 0, else `refused_fine_*` where the judged mark is 0.
- **`coarse` (pupil − P1) is calibrated too** (the requester's decision, 2026-12-19; wl-xeyes' ask, A:72). Its own map
  is fitted from the same dots, by the same model and the same per-rerun rule as `fine`'s, from the dots where both
  `coarse` marks are 0. Its usable samples follow the judged `coarse` mark, by the same table as `fine`'s. Its calibrated
  gaze is published beside `fine`'s, with its own validity and its own calibration table. Detection, the consensus and
  the main sequence stay on `fine`.
- **wl-xcon's on-screen eye map** (`xcon/eye_calibration.yaml`, applied at `schema/eye.py:733`) is used for a wl-xeyes
  session only once wl-xcon states that it is fitted to `fine` in camera pixels, per eye. wl-xcon is asked. Until then,
  the map is our own fit from the dots. A map is never carried forward across trackers: the carry-forward at
  `schema/eye.py:1082` also requires the same eye system.
- **Blink pads.** We apply our own pads, not `blink_padded` (settled, A:10-14). wl-xeyes' blink starts earlier than
  OpenIris's, so the 50 and 80 ms (`validity.py:136-137`) were measured on the wrong onset. They stay the defaults
  until the first real recordings are measured, and that measurement is named in §10. Because they are measured from a
  later onset, they cover more than needed, not less.
- **Every rule that counts samples** is checked at 1000/s one by one, not only rescaled (settled, A:18). The audit list
  is in the intake map: U'n'Eye's network trained at 500 Hz, `min_isi_samples`, REMoDNaV's odd windows, the 400 Hz
  decode floor, and `OVERLAP_SAMPLES`.
  - A rule stated in samples becomes a rule in ms where its meaning is a duration.
  - U'n'Eye at 1000/s runs on data resampled to its network's 500 Hz, or is refused at a rate it was not trained on.
    Which of the two is left to the plan, after a measurement. It is never run silently at a rate it was not trained on.

## 9. What is published

- **The NWB file takes a new layout number**, the next free one when it merges. Eye maps holds 3 on its unmerged branch,
  and whichever of the two merges second renumbers and refreezes, as the kiosk intake and eye maps did. For a wl-xeyes session:
  - `pupil_{eye}` is `pupil_mm`;
  - each eye's marks (live and judged) are a column beside its validity table;
  - `coarse` is published raw and calibrated (`gaze_coarse_{eye}`), with its own validity and calibration tables;
  - the cross-check is in the notes;
  - the pieces and the gaps between them are an interval table.
  An OpenIris file changes only in its layout number. Its frozen cases still read.
- **The listing** names the session's eye system. wl.works is told what changes, by an open amendment
  (`docs/pending-wl-works-amendments.md`), at the merge.
- **The several pieces of one session** go into one NWB file, on one timestamps array of session seconds, as the eye
  series already are (`nwb/eye.py`), with the gaps empty. The single-segment refusals at `nwb/gather.py:719-723`,
  `schema/detect.py:340,714` and `schema/main_sequence.py:151` are lifted for both trackers. Detection runs per piece,
  and no event crosses a gap.

## 10. Follow-ups named here, not built

- Placing a lab-time session's eye data by `lab_ns` while the lab clock is synchronized (the clock spec's part 4c, "the
  eye tracker awaits its host stamps").
- Measuring the blink pads again on wl-xeyes' earlier onset, from the first real recordings.
- Reading `improved/<n>/`, chosen by number by whoever starts the analysis.
- A typed, compressed archive store for `live.bin`.
- Whether the cross-check becomes a tier input.

## 11. Questions the requester holds

Both were answered on 2026-12-19.

1. **`coarse` (pupil − P1).** wl-xeyes asks that we take it as a second raw definition beside P1 − P4 (A:72).
   **Answer: calibrate it too** (§8). Detection stays on `fine`.
2. **Replying to wl-xeyes for version 1.** **Answer: send it.** The reply says:
   - we read the row by name from `live.json`, so 440 bytes, or any later size, is fine;
   - the folder name is `xeyes`;
   - we agree to version 1;
   - for `improved/`, none by itself: the analyst names the number;
   - we use late numbers.

   It is sent through Xcon with the design's other asks (§13, §7.1, §8).

## 12. Constraints

- The repository is public: no home paths, people's names or usernames in committed files.
- Both interpreters (3.11 and 3.13) and the reference recordings: the OpenIris reference recording must still give
  every result it gives today.
- The golden wl-xeyes sessions (`tests/golden/files-v1/` at 1000, 500 and `killed`, and `deeper-v1` for `DONE`) are
  copied as fixtures, with their source commit declared in `wl.yaml`. They are tested as wl-xeyes wrote them, never
  edited to fit (the requester's rule on fixtures).
- Memory: a 12-hour session at 1000/s is 43 million rows. The reader maps `live.bin` and takes the columns it needs.
  It never holds the whole file decoded. The existing budget (48 GB, shared with Kilosort) holds.

## 13. How it is proved

- **The goldens do not yet test the pieces.** `killed`'s barcode is 0 in every row, and its two recordings (168 and 400
  rows) are each shorter than the 2 s a segment needs (`timebase/segments.py:54`). No golden has an `absent`, a
  `restarts` above 0, a barcode of 2, or a `session_over`. By the requester's rule, the fixture is fixed, not the spec:
  - wl-xeyes is asked for goldens that have these, with a barcode, and pieces long enough to be timed;
  - nothing is faked here in their place;
  - the multi-piece timing tests wait for those goldens.
- With them, `killed` (or its successor) proves that two recordings become two pieces with a named gap, and that nothing
  is shifted.
- Each golden session's `what.json` names where each blink, loss, dropped and late image is. Tests check that the
  validity mask has exactly those, and that a late image is used.
- The 1000 and 500 sessions decode their barcodes (305419896 at 500 ms, 305419897 at 1500 ms) and pass the
  cross-check. A test that moves `mid_ns` by more than the bound gets the warning.
- An OpenIris session's results are unchanged, by the existing frozen NWB cases and the reference recording.
- An end-to-end synthetic session with `xeyes/` replaces `ohdpi/` in a copy of the demo test: landed, timed, detected,
  published.

## 14. Left to the builder

- Whether the cross-check lives on `core.Segment` or in a side table.
- How U'n'Eye meets 1000/s (resample, or refuse), after measuring.
- The order of the work. A suggested order: the archive fix and `SYSTEMS`; the reader and the pieces; timing; validity;
  multi-piece detection; NWB.

## 15. Amendments while planning (2026-12-19)

The plan's author checked this design against the code and wl-xeyes' files. Where they disagreed, the design is amended
here, and the plan follows these.

1. **A missed pulse is a lasting shift, not a single step** (amends §7.1; a controller ruling). The goldens' late images
   step their `camera_ns` by 1.5 and then 0.5 periods (the 1000 golden's left eye, rows 439 to 441). A rule judged step by
   step sits exactly on its own edge there. Instead:
   - Each eye's camera clock is compared with the pulse count, against the piece's own period. That period is the median
     single step, so a camera running slightly off its nominal rate is no problem.
   - A hole is where the offset between the two steps up by a whole number of periods and stays there for at least 5
     images. A shift that comes back within 5 images is jitter, not a hole.
   - A lasting downward shift, a lasting step more than a quarter period from a whole number, or the two eyes
     disagreeing, refuses the piece.
   - Rows whose image did not come (`came` 0) have no `camera_ns` and are skipped.
2. **A row whose image did not come is a row** (amends §7.1). wl-xeyes wrote it, so it is a counted sample, unusable as
   mark 7. It is not a `FrameGap`: the pulse span already counts it.
3. **OpenIris keeps its settings** (amends §8; a controller ruling from §3's anti-goal). Rules in milliseconds apply to
   wl-xeyes sessions through paramsets of their own. OpenIris sessions keep today's paramsets in samples, so nothing they
   produced is recomputed. A new default for OpenIris would have made the production daemon redo eye validity and
   detection for every stored session.
4. **No rate bound exists to agree "within"** (amends §7.2). `timebase/fit.py` has none. The fitted rate and
   `live.json`'s `rate_hz` are both recorded. A difference beyond 1000 ppm, the rig clock's limit
   (`events/rigtiming.py:55`), is a warning.
5. **Blinks** (amends §13). The marks start when the lid begins to close, so they contain `what.json`'s shut interval and
   are wider than it. Losses, dropped images and late images match `what.json` exactly.
6. **Fixtures' provenance** (amends §12). `wl.yaml` has no fixture field. The source commit goes in
   `tests/fixtures/xeyes/PROVENANCE.md`, as the xcon fixtures' does, and in a `consumes: xeyes-files` entry's `why`.
   `.gitignore`'s `*.bin` gets an exception for these fixtures.
7. **The new quarantine reasons** are values of `Quarantine.reason`, a MySQL enum (`schema/ingest.py:74,85`). They are
   widened by the same migration as the `system` enums (§6).
8. **Per-rerun maps** (amends §8). The eye-maps work is not on `main`: there `EyeCalibration` keeps one map per eye per
   session. `coarse` follows whatever `fine` does, so it is one map per eye per session on `main`, and one per rerun once
   eye maps merges.
9. **DONE in the goldens.** Only `deeper-v1` has a `DONE` and a `recordings.json`. Landing tests use it, and synthetic
   sessions. Its `recordings.json` names a temporary folder of the machine that wrote it (X:549, not a person). It is
   copied as written.
10. **The camera clock re-anchors at every explained jump** (amends §15.1; found in review of the reader). The period is a
    median of whole-nanosecond steps, so it can be off by about half a nanosecond, about 0.5 ppm at 1000/s. Following the
    level absorbs that slowly, but a jump of Δ pulses that `absent` or `rows_lost` explains moves the offset by Δ times
    the error at once. About 500 000 pulses, roughly 8 minutes at 1000/s, would cross a quarter period and invent a hole or
    a refusal. So the offset is judged only between explained jumps: after each one it is anchored again at the first seen
    row, and the level starts again. A pulse missed exactly at an explained jump goes unseen. The barcode's own residuals
    still show any timing it would have shifted.
11. **`session_over` in the goldens** (amends §13). `deeper-v1` has a `session_over` line in its `events.jsonl`. It is
    tested on that golden now; only the case of a session that recorded past it waits on version 1.
12. **A row whose image did not come has no numbers** (amends §15.2). Where `came` is 0, `fine` and `coarse` are NaN
    whatever the row holds, so the mask and the numbers never disagree.
13. **Damaged lines in `events.jsonl`** are a note (`events_damaged`), as wl-xeyes' own `check()` reports them. They are
    never silently passed over.

### Version 1 (Task 17, 2026-12-23)

wl-xeyes froze version 1 at `7660a049f72deb92f1192e6775c30e1d0941f5c9`. Its goldens and its contract are read at that commit,
by section name, never by line: the names are frozen with the version and the lines are not. The amendments below follow the
contract's "Which pulse an image is", its events table, and "The rig's time, and what it promises".

14. **`pulse` is the trigger, as wl-xeyes placed it** (amends §7.1, whose reading of a missed pulse no longer holds).
    wl-xeyes now places every image at its trigger by its camera's clock. A trigger no camera saw therefore has a row,
    with `came` 0 in both eyes, and is a counted sample without an image, never a hole. This reader accepts version 1 and
    refuses every other. Its own comparison of the cameras' clocks with the pulses (15.1) stays as a check on that
    placement, and still finds the misses the tracker could not place: in a count's first 32 images, and in the 32 after
    a clock set or a long silence. On every golden it finds no hole.
15. **A camera's clock that was set starts its comparison again** (`camera_clock_set`). That eye is compared from the image
    the event names, or from the last of its `count` images in a row. The other eye goes on. The steps onto and between
    those images measure no period. An image whose `|camera_ns|` is 2^61 or more has no time of its own, and enters neither the
    period nor a level.
    - *One timestamp that is off* is told as a clock set too, and the contract promises that it moves nothing after it. So where
      an image within 5 of the named one is back on the level the eye had, nearer to it than to the named image, the
      comparison does not start again. Starting there would read the way back as a missed pulse.
16. **An image whose trigger the clock could not say** (`trigger_unsure`), by its `why`:
    - *The back end's count was taken.* A lasting shift up by a whole number of periods is still a hole there: the
      count cannot see a trigger the camera missed. Any other lasting shift that begins at an image the line names is no
      fault of the file: the comparison starts again there. A lasting shift the file does not speak of still refuses the
      piece.
    - *After more than 250 periods without an image,* the arrivals or the clock's place were taken: the comparison starts again
      at that image. The same holds where the count was taken after such a silence, which the line's `value`
      (its step in periods) says: the clock agreed with neither the count nor the arrivals there, so what it shows across the
      silence is no count of missed pulses.
    - *The image may stand a trigger late:* nothing to start again, and 15.17 compares the eyes.
    - *A `why` this reader does not know,* of either event, is noted and changes nothing: no guess is made, and a piece it would
      have explained is refused.
17. **The two eyes' arrivals are compared wherever a comparison of the clocks begins:** from the piece's first row, after each
    explained jump, after each image where either eye's comparison starts again (15.15, 15.16), and after each silence a
    `trigger_unsure` speaks of. The clocks cannot say there which trigger an image is, and `left_arrived_ns` and
    `right_arrived_ns` can. They are compared over the next 32 rows that hold both eyes' images. An image that starts a
    comparison again, or follows a silence, is left out, since it is the one that may have come late; where the event speaks of
    several images in a row, the rows after the last of them are compared. The least absolute difference must be within half a
    period, else the piece is refused, and the refusal says where. Where another footing begins sooner, the rows end there.
    Fewer than 32 rows are used as they are, but **with fewer than 5 nothing is judged**: one image that comes late would
    then refuse a sound recording. A silence's note says so where its own rows were too few. What this leaves unseen is an
    eye on another trigger where a comparison begins and the next one begins, or the piece ends, before 5 such rows. If
    it lasts into the next comparison's rows, that one shows it. The least is taken because
    an image can come late and never early; so where one eye stands a trigger off, a single image of the other among
    those rows that comes late by nearly a whole period lets it pass.
    - **A camera that misses its first triggers** is refused by this. Its count starts at its first image, so
      its images stand on the piece's first pulses, all of them that many triggers too early, and neither clock says so.
18. **Both events are notes**, `camera_clock_set` and `trigger_unsure`, one for each line, with the eye, the pulse, the count and
    wl-xeyes' `why`. A line's image is found by its `run`'s piece and then its `pulse`. A line whose image is not found is
    noted as such and changes nothing. A line that carries the `run` of the count before its own names an image of the wrong
    piece where both hold that pulse; the piece whose clock moved is then unexplained and refused, never read wrong. The note
    says what wl-xeyes reported, and that the comparison starts anew only where 15.15 says so. `EyeRecordingNote.note_code` is a `varchar(32)`, so no table changes.
19. **A row with no image in either eye promises no time**, and nothing is gated for it. wl-xeyes writes it with
    `sent` 0, `mid_ns` 0, `sample_flags` 0, `lab_ns` 0, both errors at their largest value, and `barcode` 2. The clock's
    trusted bit is what `promised` starts from, and it is set only where an exposure's middle is known. A test pins
    this on the `missed` golden.
20. **The eyes are compared from footing to footing** (amends §7.1 and 15.10). An eye's *footing* is a stretch of rows through
    which its own comparison ran unbroken. It begins at the piece's first image, after each explained jump, and where 15.15 or
    15.16 starts it again. Within a footing, the holes up to a row are what the eye's camera shows. Before it they are unknown to
    that eye, so they cannot be compared from the piece's first row.
    - A footing's count is set equal to the other eye's at the first row both eyes took, if the other eye's footing ran on
      through its beginning. A hole that falls between one eye's two footings therefore comes from the eye that kept its own.
    - Where both eyes start again, as at an explained jump, the count goes on from where it stood.
    - While both eyes are on their footings they must agree, and a lasting disagreement refuses the piece, as before.
    - **What the clocks do not show, the arrivals do.** A pulse missed between an eye's last image on one footing and its first
      on the next is not seen by that eye's clock. If the other eye also started again before the two met, neither
      clock sees it; and where one eye's pulses are wrong from the image where its clock was set, the new baseline
      takes them as they are. The eyes then stand on different triggers. Their arrivals show it, and the piece is
      refused, unless there are fewer than 5 rows to judge by or an image that came late hides it (15.17). **What stays hidden:** a pulse both eyes missed exactly where both start again, since both then stand
      on the same wrong trigger. It is counted by nobody, and only the barcodes' residuals can show it.
      Also hidden is a clock set, forward or back, where wl-xeyes wrote no event: one set forward by a whole number of
      periods that it took for missed triggers, or one set back a period at a trigger the camera also missed. No comparison
      begins there, so no arrivals are compared, though they would show the eyes apart from there on.
    - A clock set forward by a whole number of periods within a count's first 32 images, or that many after another set,
      looks exactly like missed pulses. If the other eye does not show them, the piece is refused.
