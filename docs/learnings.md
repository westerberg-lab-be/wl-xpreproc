# What this repository paid to learn

Lessons other lab sessions would otherwise pay for again. Each names what it cost and how it was found.

## `ps` cuts command lines to `$COLUMNS` on Linux

`ps -o command= -p PID` on Linux (procps) cuts its line to `$COLUMNS` whenever that variable is set, terminal or not.
GitHub Actions sets it. macOS `ps` ignores it, so a suite green on macOS can fail only on CI.

- **Cost:** a red `main` after `f1f5a62` (CI run 48017936435, 2026-12-08). The same cut would have stopped
  `behaviour/run.py::kill_left` from finding a crashed daemon's `wlxe` on serv, whose name sits deep in a long
  environment path.
- **Rule:** read command lines with `ps -ww`.
- **Proving such a fix:** macOS cannot show the failure. Install the package in `python:3.11-slim` (with `procps` and
  `build-essential`), set `COLUMNS=40`, and call the real function from `main`'s copy and from the fix's. Fixed in
  `5e4ec99`.

## Floats through trigonometry differ on Linux

Numbers computed through `sin`, `cos`, `atan2` or `hypot` on macOS can differ in their last digits on CI's Linux
runners; this failed `main` three times (2026-10-20, 2026-11-06, 2026-11-07). Compare such numbers to a tolerance,
never exactly or as text, and rebuild fixtures field by field.

## A wl-xcon subject name may not fit the subject table

element-animal's `subject` is `varchar(8)`. wl-xcon names a session's animal by its folder (`config.json` `subject`),
and `wlx demo` wrote `REFERENCE`, nine characters: such a session cannot be landed at all.

- **Cost:** the planned `popout-standard` frozen case was dropped (2026-12-08); wl-xcon made a `testmonk` reference in
  its place and filed a fix for `wlx demo`.
- **Rule:** before building a fixture from another repository's session, check its subject fits eight characters.

## A session dated in the future cannot be written as NWB

nwbinspector's `check_session_start_time_future_date` is CRITICAL, so the builder refuses (`invalid`) a session that
starts after today. wl-xcon's fuzzed sessions carry 2027 dates.

- **Cost:** a failed freeze of the frozen files (2026-12-08).
- **Rule:** a fixture's session day is in the past; a grafted session's day is ours to choose, since nothing reads the
  record's own.

## The guardrail scan flags `importlib`

`tests/test_cli_guardrails.py::test_nothing_in_wl_xpreproc_opens_an_outbound_connection` scans all source and flags
`importlib`, so a dispatch table of module names fails it.

- **Cost:** the reader's Tasks 4 and 5 went unrecorded until a later task's run showed the failure (2026-12-08).
- **Rule:** dispatch by a plain lazy `import` inside a function, and run both guardrail files with every task.

## `git add` skips an ignored file without a word, and local tests still read it

`.gitignore`'s `*.nwb` kept every frozen NWB file out of the commit that published them. `git add <folder>`
added the JSON beside them and said nothing about the rest. Every local run read the files from the working tree,
so the branch's suite, its review and its merge all passed. CI's fresh checkout had none of them.

- **Cost:** a red `main` after `f2cec1a` (CI run 48154852358, 2026-12-08), all 27 frozen-file tests failing on both
  interpreters.
- **Rule:** fixtures meant to ship get a test that they are in `git ls-files`
  (`tests/nwb/test_frozen_files.py::test_every_frozen_file_is_committed`). Before pushing new fixtures, run
  `git status --short --ignored <folder>`.

## A file name another repository writes comes from its code, not a message

The plan pinned wl-xcon's online calibration map as `gaze_calibration.yaml`, taken from a peer session's message.
wl-xcon's writer (`wl_xcon/gaze.py`) and its contract test both use `eye_calibration.yaml`, and the message's name
came from a class name. With that pin, every real session's online map would have been silently ignored.

- **Cost:** a Critical in the final review of `fix/calibration-valid-frames` (2026-12-08), caught before merge.
- **Rule:** before pinning a name, path or code another repository writes, read the line in its code that writes
  it, and the test that holds it, and cite both in the constant's comment.

## A scaling ratio timed with the collector on can cross its bound

`tests/scaling/_bounds.py` bounds the time ratio of `n` against `4n` at 6, where linear reads about 4. The
conjunction's timing at `n` is 1.6 ms. On CI's 3.13 it read 6.02 once, from a merge that changed only tests, while
it reads 4.05-4.12 locally: the `4n` run allocates four times the objects, which can draw a collection into its
timing.

- **Cost:** a red `main` after `7dc04bd` (CI run 48648506378, 2026-12-11), and a rerun.
- **Rule:** time an algorithm the way `timeit` does, with the cyclic collector off, and restore it after. Memory has
  its own bound (`peak_ratio`), so this hides nothing a scaling test is for.

## A test clock read when the file loads goes stale in a slow suite

`tests/ingest/test_land_without.py` held `LATER = now + 3 h` as a module constant. Pytest reads it when it loads the
files, before any test runs, and the code under test calls a session stalled after 2 h. So both tests using it failed
once the suite reached them over an hour after loading. On the same day, `tests/responder/test_http.py`'s 5 s client
timeout failed three correct requests. The machine's load average was 34, and the suite took 3 h 44 min, not 90 min.

- **Cost:** a full-suite run on both interpreters, 2026-12-12: two failures on 3.11 and six on 3.13, all in the tests.
- **Rule:** read the clock inside the test or a function it calls, never at module level. Give a client waiting for an
  answer it expects a minute, not a few seconds, unless the wait is what the test measures.

## A target computed from a noisy fixation is never the same target twice

`tests/schema/eye_maps_session.py` first gave each trial's target as the true map of that trial's own raw position.
Four trials at the center then named four slightly different targets. `eye/calibration.py::_conditioning`
scales each axis by its own spread, so it measures a layout's shape, not its size: that noise scored as a good
layout. "Only the center was shown" was fitted instead of refused, and four tests meant to see a borrowed map failed.

- **Cost:** two test runs of half an hour each on a loaded machine, 2026-12-13, caught before any commit.
- **Rule:** compute a target from the position the recipe asks for, never from the recording. A real target is
  strobed, so it is exact, and the fitter is right to trust its layout. Averaging the recording per position is not
  enough: three positions on a line then make a thin triangle, which is fitted too (the second run's failure).
- **And:** the synthetic recording's jitter is a fixed 6 px. Hold positions tens of pixels apart under a gain of
  0.2 deg/px made it 1.2 deg of noise, ten times a real tracker's, and a frozen file seven times v1's. Place holds
  hundreds of pixels apart, under a gain near 0.02 deg/px.

## A module fixture runs before the suite's healthy-scratch patch

`tests/conftest.py`'s `_healthy_scratch_by_default` patches `watcher.scratch_headroom` for each test, and is autouse.
A module-scoped fixture runs before any function-scoped one, so a `scan_once` inside a module fixture read the real
disk. On a machine with less than the 800 GiB floor free, every session was refused as "scratch is low". The error
looked like an intake fault, not a test one.

- **Cost:** a debugging detour while building the kiosk's NWB test (`tests/nwb/test_nwb_kiosk.py`, 2026-12-13).
- **Rule:** a module or session fixture that scans patches `watcher.scratch_headroom` itself
  (`tests/schema/frozen_cases.py::land_kiosk`).

## A session with only the sync box as its record lands at tier D

`events/agreement.py::resolve_tier` gives C to one full-code record only when something else corroborates it: a
strobe witness, or a trial count that agrees. A group-cage kiosk records only through its sync box, and writes no
task file. So every real kiosk day was tier D, and the NWB builder refuses tier D. The kiosk's first test hid this
with a stand-in `syncbox/task.json` that no kiosk writes.

- **Cost:** a Critical finding in the kiosk intake's Task 8 review (2026-12-13), and a frozen case rebuilt.
- **Rule:** a fixture never supplies a record the real source does not write. A kiosk day's trial count is now
  cross-checked against the animal's trial lines for the day (`schema/timebase.py`): codes that agree earn C, and
  a disagreement gives D.

## A kiosk animal's lab days share one folder name

Each animal-day copy is `kiosk-animals/<animal>/<lab_day>/<sid>/`, named by the kiosk session's id so that
`SessionLayout(root, session_id)` holds. The archive named its artifact by the session folder's name alone
(`<share>/<subject>/<sid>.zarr`), so an animal's second day was published over its first. The first day's
`ArchiveArtifact` row then described the second day's bytes, while the report still read it as verified.

- **Cost:** found while building the kiosk folder's freeing (kiosk intake Task 10, 2026-12-13), whose test archives
  both of an animal's days. No real kiosk session had been archived yet.
- **Rule:** anything named by a session folder's name alone must be checked against kiosk day copies. A kiosk day is
  now published under its lab day (`archive/stage.py::archive_session`, from the copy's `kiosk-day.json`).

## A wire-corrupted payload never reaches a kiosk day's cut

A kiosk day's stream is joined to `kiosk/words.jsonl` word for word (`events/kiosk.py::join_places`), and the log
holds what wl-xcon sent. A payload the wire corrupted differs from its logged words, so the join refuses the day
before the cut ever sees the `DecodeError`. A lost word is a gap in the stream, which the join also refuses
outside the box's edges and its recorded downtimes. So the only decode error a kiosk day's cut can hold is one
wl-xcon sent malformed, with the log and the card agreeing.

- **Cost:** a first test of the final review's I4 that corrupted only the sync box and was refused for the wrong
  reason (kiosk intake final fixes, 2026-12-13).
- **Rule:** a kiosk test of decode errors writes the malformed payload into both the card and the word log
  (`synth/kiosk.py`'s `garbled`). A resume at a recorded downtime is matched only up to the next one
  (`_taken_up`), because the stream after it is again not the log's.

## The NWB file's notes are its description's, not the file's

The notes every builder adds (`trial_notes`, `span_notes`, and the kiosk day's) go into the description that
`nwb/describe.py` builds. That description is stored as `NwbFile.description` and published by `GET /nwb` beside the
file; nothing writes it into the `.nwb`. A change to the notes therefore moves no frozen file and needs no new
layout. Guard test 4 (`tests/schema/test_nwb_frozen_rebuild.py`) compares the tables and the identity only.

- **Cost:** an investigation of whether the kiosk notes forced a re-freeze of `v2/kiosk-day` (kiosk intake final
  fixes, 2026-12-13).
- **Rule:** before re-freezing for a notes change, check whether the change reaches the `.nwb` at all. A notes-only
  change reaches the description alone.

## A digest pinned over every field breaks when another branch adds one

The kiosk's `test_a_rig_session_reads_exactly_as_before` pins a sha256 of everything the rig readers return, leaving
out by name only the fields the kiosk adds. Eye maps, built on its own branch at the same time, added two fields to a
trial line (`mapping_version`, `interlude`), both None on a rig. Merging main into eye maps raised no conflict in that
test and the review of the merge did not open it; the full suite failed it on both interpreters.

- **Cost:** a 2.5 h full suite on the eye maps branch brought onto main as layout 3 (2026-12-16).
- **Rule:** when two branches each add fields to a shared record, search the other branch's tests for digests or
  field lists pinned over that record before merging, and leave the new fields out by name, asserting their empty
  value on the old input.
