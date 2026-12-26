# What this repository paid to learn

Lessons other lab sessions would otherwise pay for again. Each names what it cost and how it was found.
Entries written before 2026-12-24 call this package wl-xpreproc and its command `wlxpp`: today wl-xsavefile and `wlxsf`.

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

A neural network's output needs a wider limit than a time does: U'n'Eye computes in float32, and one score in a frozen
file moved by 1.2e-6 on Linux, past a limit of 1e-6 (2026-12-23). The full suite had passed on macOS, and the fourth
red `main` of this kind followed.
- **Rule:** before merging a new frozen file or fixture with computed floats, run its test on Linux: a pull request does.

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
- **What a value means, too, not only its name.** Two column texts for layout 7 were written from wl-xcon's notes and were
  wrong: its notes said what a count leaves out in the pop-out, and the text said it of every task, the first animal task
  among them, where a miss does count. Both samples passed, since neither holds the case. Read the function that computes
  the value before publishing a sentence about it (the branch's review, 2026-12-25, before the merge).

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

## A key-copied enum column has no comment

DataJoint 2.3 keeps a core type's declared type in the column's comment, as `:enum(...):<the attribute's comment>`,
but only on the table that declares the attribute. A child that takes the column through a foreign key gets an
empty comment, not its parent's: on a declared schema, `core.AcquisitionSystem.system` carries `:enum(...):` and
`core.Segment.system` carries nothing.

- **Cost:** the xeyes reader's enum migration was planned to rewrite every copy's comment; the first run of its
  copy test showed nine of the twelve columns it widens, every key-copied `system`, with empty comments (Task 1,
  2026-12-19).
- **Rule:** a migration rewrites `:enum(...):` only where a comment has it and leaves an empty one empty, and is
  proven by comparing every table's `SHOW CREATE TABLE` with a freshly declared schema
  (`tests/schema/test_systems_enum.py`).

## `system` is a reserved word in MySQL 8

`SYSTEM` is a reserved word in MySQL 8 (the suite's 8.0 server). A hand-written statement that names the `system`
column bare fails with error 1064; DataJoint quotes it, so only raw SQL meets this.

- **Cost:** a failed run of the enum migration's copy test, whose raw inserts named the column bare (Task 1,
  2026-12-19).
- **Rule:** backquote `system` in every raw SQL statement, as `schema/systems_enum.py` does.

## U'n'Eye at 1000 a second: halved, by a filter padded with the line

U'n'Eye's network was trained at 500 Hz. On the Andersson recordings, upsampled from 500 to 1000 Hz by linear
interpolation, halving each piece back to 500 Hz kept what the network finds: it found 535 of one coder's 541 saccades
and 544 of the other's 548, where the network on the recordings as recorded found 533 and 541; 1103 of the native
run's 1112 saccades, with a median onset and offset 0 ms from them. Told 1000 Hz instead, the network ended each
saccade a median 7 ms further from the coders. So wl-xeyes at 1000 a second is halved, and at any rate but 500 or
1000 refused (2026-12-20; `tests/eye/detect/test_uneye_rate.py`). Real 1000 a second recordings will re-measure it:
these are a 500 Hz video tracker's data, upsampled.

- **`scipy.signal.decimate` pads with zeros.** Each piece's edges then ring by up to a quarter of where the eye
  points, so what the network finds there depends on the eye's position: the same recordings 30 deg to the right lost
  3 and 4 of the coders' saccades. `resample_poly` with decimate's own filter and `padtype="line"` does not
  (`uneye.py::_halved`); halving `x + c` is halving `x`, plus `c`, and a test says so.
- **A bound against the coders measures the detector, not the resampling.** The plan's rule bounded the median onset
  and offset error against the coders at 2 ms. The network's own offset error at its own rate is 12 ms (the coders
  code a glissade apart, and it does not), so read that way the rule refuses U'n'Eye at 500 Hz too. What resampling
  changes is the halved run against the native one; compare that.
- **Cost:** two measurement runs and a ruling to record (xeyes reader Task 12, 2026-12-20).

## `dj.U` cannot be restricted by a list

In DataJoint 2.3, `dj.U(...) & [query_a, query_b]` raises `Set U can only be restricted with a QueryExpression`: a
list is an OR of conditions, which a universal set does not take. A table restricted by the same list is fine.

- **Cost:** a daemon pass whose `DetectionQuality` stage errored, found by the xeyes paramset test (Task 12,
  2026-12-20).
- **Rule:** restrict a `dj.U` by one query; build the OR into that query (`schema/consensus.py::
  DetectionQuality.key_source`).

## Two OpenIris files of one session are not at one rate, to the last digit

An OpenIris file's `fs_hz` is measured off its own `Seconds` column, so the two files of one session, one setting,
differ in their last digits (both print as 500 Hz). A session's pieces compared for one rate by equality were refused
"at different rates" with each named at 500 Hz.

- **Cost:** a GREEN run of the multi-piece tests that refused every stage (xeyes reader Task 13, 2026-12-20).
- **Rule:** pieces share a rate when each lies within the rig clock's 1000 ppm of the first
  (`schema/eye.py::PIECE_RATE_TOLERANCE`), as U'n'Eye reads a stated rate. A refusal that names two equal-looking
  rates is this.

## `core.Segment.n_samples` is not an eye piece's row count

An eye piece's `core.Segment.n_samples` is its extracted trace's length, `offsets[-1] + 1`: a dropped OpenIris
frame, or a wl-xeyes absent pulse, is a sample there and no row in the file. `timebase.copy_identity`'s tuple, which
subtracts the missing frames, reads like it and is another thing. Pieces sized by `n_samples` made
`DetectorAgreement` refuse every session with a hole, one piece included, while a split session without one passed.

- **Cost:** a review round and a fix round (xeyes reader Task 13, 2026-12-20).
- **Rule:** an eye piece's rows come from `eye.session_pieces` (`PlacedPiece.rows`), the source every eye stage
  concatenated from. A multi-piece fixture without dropped frames cannot see this; give one a hole.

## CI installs the newest torch, and torch 2.16 refuses U'n'Eye's networks

CI installs torch unpinned from the CPU index (`.github/workflows/ci.yml`), so a torch release reaches CI the
day it ships, while the local interpreters stay on the torch they were built with (2.13 and 2.14). U'n'Eye's
networks were saved in 2020, before torch's zipfile format. Torch 2.13 and 2.14 read them under the default
`weights_only=True`; torch 2.16 refuses them with `UnpicklingError`. Every stage that runs U'n'Eye failed with it,
and with them the NWB builds that wait on detection: 133 tests across 15 files on 3.11, on a docs-only commit.

- **Cost:** a red main on two pointer commits and a merge (2026-12-19), found only on CI, because no local
  interpreter had torch 2.16.
- **Rule:** read the networks with `weights_only=False`; only the package's own files are read, and
  `test_uneye_copy.py` holds them to upstream's sha256. A test that calls upstream's `DNN.predict` directly wraps
  it in `tests/eye/detect/_upstream_load.py::upstream_loads`, because the copied classifier stays upstream's
  byte for byte. When CI fails in U'n'Eye or torch alone, compare CI's torch (the install step's log) with the
  local one before anything else, and reproduce in a scratch venv holding CI's version.

## A kiosk opens with an empty roster

wl-xcon opens a kiosk with an empty `roster` unless the console names animals; an empty roster means any face the
group enrolls may work (`identity.Group.may_work`, wl-xcon b4aae09e). The synthetic kiosk wrote the roster equal to
`enrolled`, so `archive/kiosk.py::drinker_folders`, which read the roster alone, passed every test while recognising
no drinker at a real kiosk: each drinker's folder would have kept its kiosk folder from ever being freed.

- **Cost:** wl-xcon's XC-790, found by its session reading our code (2026-12-20); no test of ours could see it.
- **Rule:** the synthetic kiosk writes the roster empty, as wl-xcon's console does. A kiosk's group is its `opened`
  row's `enrolled` together with its `roster`; never read the roster alone.

## The words of a disk fault name the file in full

`str()` of an `OSError` ends with the file's whole path. A reader that puts it in its own message ("no live.json that
can be read: [Errno 13] Permission denied: '/...'") sends the lab host's folders wherever those words go: a refused eye
piece's went to `GET /sessions` and the notes published beside an NWB file.

- **Cost:** found by the eye waiver's whole-branch review (2026-12-23). Every test refused a piece in words with no path.
- **Rule:** cut the session's folder out where the words are stored (`eye/waiver.py::stored_words`), not where they are
  shown, so everything that compares or repeats them has the same words. Test with a file that cannot be read.

## A command that repairs a landed session must list everything worked out from what it changes

`wlxpp add-nidq` gave a landed session a system it had landed without. It timed the file and worked the tier out again,
and its tests passed. The review found the coverage rows, which hang from the same `core.AcquisitionSystem` row, still
`absent`; an archive running at that moment recorded as complete without the file; and a run during a daemon pass
leaving tier D for good. The daemon never computes a row twice, so what is not remade by hand stays wrong in silence.

- **Cost:** a command built, reviewed and taken out (the NI checks, 2026-12-23).
- **Rule:** before writing such a command, list every table below what it changes (`Table.descendants()`), every lock
  its readers take, and every copy already made (archive, tape, NWB file). Compare that list with landing the session
  again from nothing. Test it against a daemon pass already running, not only between passes.

## No probe read is not no probe recorded

SpikeGLX's probes are found by their `.ap.meta`, whose name must have the NI file's stem. A folder with an `.ap.bin`
and no `.ap.meta` gave 0 probes, the same as a session with none, and a rule that acted on 0 would have published it as
having none.

- **Cost:** found by the NI checks' whole-branch review (2026-12-23), run on a folder made by hand.
- **Rule:** before acting on an absence, look for what the reader passed over (`ProbeCensus.Unmatched`), and test with
  a folder that is damaged, not only one that is empty.

## A rename must not touch the words inside a quotation

The rename of 2026-12-06 changed this package's name everywhere by rule, quotations included. Nine passages then said
that another repository's document or commit title read "wl-xpreproc ...", where it had said "wl-preproc ...".

- **Cost:** nine false quotations on `main` for 18 days, found while checking the next rename (2026-12-24).
- **Rule:** after a rename by script, list the changed lines that hold a quotation mark and read each: text quoted from
  elsewhere keeps the name it had. So does a path or a command given for an old commit.

## An import alias does not cover everything another repository does with a name

A renamed package kept its old name as an import alias, handing back the same modules. wl-xcon's tests still failed on the
branch: some read the package's source by its folder, and some put stand-ins in `sys.modules` under the old name, which
the real modules never look up.

- **Cost:** none on `main`: wl-xcon ran its tests on the branch before the merge (2026-12-24), and this package's own
  suite could not have shown it.
- **Rule:** before landing a rename, have every repository that uses the package run its tests on the branch. Search
  them for the name as text (paths, `sys.modules`, `monkeypatch`), not only for imports.
- **Before removing an alias, search for the bare name, not for imports.** `pytest.importorskip("wl_xpreproc.events.rigtrials")`
  was left in wl-xcon's tests after two searches for import lines, by two sessions, had found nothing. Without the alias it
  would have skipped, silently (2026-12-25). Use `git grep -w`; `git grep -E` has no `\b` and finds nothing.

## A name is also in the sentences

The NWB file names no one who acted, by a rule from 2026-10: each actor's mapping was cut to its kind. wl-xcon also writes
who acted into sentences: a run's `stopped_because` is "stopped by <name>", and a pay-out's `reason` "paid out by
<name>". The runs table and wl.works' listing published the first. The tests that search a built file for its actors'
names passed: no actor of theirs had stopped a run.

- **Cost:** a name in every file whose run a person stopped; only synthetic and demo files existed (found 2026-12-24,
  while adding pay-outs).
- **Rule:** to keep a name out, collect the names from the record and search every text of the built file for them
  (`tests/schema/test_nwb_rewards.py`), with a session where each writer that puts a name in a sentence has run. Search
  the writer's source for `{by}`, not only its fields.
- **The person may be in none of the session's records.** A color added at a console says who added it in its set's
  `source`, and every later session carries that. Collecting names from the record missed it, and so did the search,
  whose names came from the same record. Read the writer's own sentence, and put someone in the test session whom no
  other row names (the branch's review, 2026-12-24).
- **Do not clean fields that hold the task's own words.** A box name typed as `easy` turned the reward size `easy` into
  `box`, with nothing said.

## A sampling detector does not give the same events on two computers

The eye maps' frozen file was made on macOS. CI's Linux built it again and one BMD event started two samples earlier. The
recording was the same byte for byte, and BMD on the same numbers gave the same events on both. The calibration's fit
differed in its last digits (3e-13 degrees), and BMD's random chain can take another way from that. Six other detectors
gave the same rows.

- **Cost:** one full CI run, 3.5 hours (2026-12-25).
- **Rule:** never compare BMD's rows across computers in a new frozen case (`BMD_SAMPLED_APART` in
  `tests/schema/test_nwb_frozen_rebuild.py`); compare the rest. To find where two platforms part, build the case in a
  Linux container (`docker run --platform linux/amd64`, the Docker socket mounted for the suite's MySQL, 2 minutes) and
  compare the two files value by value.
- **An allowance in one test must move with the case.** The next layout made that file "an earlier file", which another
  test compares, without the allowance: a second red run of 3 hours, the same day. On every new layout, run
  `tests/schema/test_nwb_frozen_rebuild.py` in the Linux container before the push.
- **A watcher that waits on two runs in a loop ends with the last command's exit code.** This one ended 0 with a failed
  run in it. Read each run's conclusion.

## MySQL calls `Notes.txt` and `notes.txt` the same

The default collation compares text without case or accents, also in a primary key. Two files of one folder whose names
differ only so cannot both be rows.

- **Cost:** none yet; the independent review of the tape record found it (2026-12-25).
- **Rule:** never key a table on a path or a name somebody else chose. Number the rows (`TapeSet.File.file_no`).

## A record of "good" needs to know since when

The tape record took a cartridge's checks as good again as soon as somebody marked it found, without reading it. The test
for "a lost cartridge" even asserted that.

- **Cost:** none; found by the review before the merge (2026-12-25). It would have allowed the only copy to be deleted.
- **Rule:** when something can leave and come back, only what was checked after its return counts.

## What was true before a long copy is not true after it

Restoring from tape looked at the place on the NAS, copied for what can be hours, and then moved the copy in. An archive
made again meanwhile, or an annotation, was moved aside as "damaged" for the older copy, and the request said `restored`.

- **Cost:** none; the independent review found it before the merge (2026-12-25).
- **Rule:** look again directly before the step that replaces something, at the files and at the database. "A different
  file is there" doesn't say which one is newer: ask the record.

## HDF5 on a damaged file fails in any way, or never returns

Of 300 NWB files with 512 bytes zeroed somewhere, h5py read 236, raised `RuntimeError` for 57 and `OSError` for 2, and
didn't come back from 5. Code that caught only `OSError` crashed on just the file it was there to replace.

- **Cost:** none; found by the same review.
- **Rule:** read a file that may be damaged in a process of its own, with a time limit
  (`nwb/checksums.py::checksums_of_a_doubtful_file`). Out of time is not the same as damaged.

## Code that reads a whole table meets every earlier test's rows

The suite has one database for the whole run. The tape code asks for every published file, archive and hold there is, so
its tests passed alone and failed after the modules that publish files: about 50 files nobody had asked for were waiting
for a cartridge. The same run found the new `tape` database missing from `systems_enum.DATABASES`, which only
`tests/schema/test_systems_enum.py` checks.

- **Cost:** one full CI run, 3.5 hours (2026-12-25).
- **Rule:** when code reads a table without naming a session, its fixture empties that table first (`tests/tape/conftest.py`),
  and its tests are run once behind a module that fills it (`tests/schema/test_nwb_correct.py`) before the push. A new
  schema module also needs `tests/schema/test_systems_enum.py` run.

## Installing a package from its folder leaves `build/` in it

`uv pip install <folder>` and `pip install <folder>` build a setuptools package inside that folder and leave `build/`
there. Where a clean-tree check follows, the first install makes every later one refuse; and the next build takes up files
from the old `build/lib` that the package no longer has.

- **Cost:** none on a live host, by luck. The behaviour job would have refused every job after its first. The unit tests
  replaced the build by a stand-in, so only a rehearsal with the real `uv` and the real wl-xgameover showed it
  (2026-12-25). The first test written for it passed without the fix, because git does not see an empty folder.
- **Rule:** install from a copy made for the build and thrown away, by `git archive` of the commit that is recorded
  (`behaviour/code.py::uv_env`); `git clone` of a source that another user owns wants one more `safe.directory`. And
  rehearse a job once with the real tools before a host runs it.

## A fixture and its reader agreed on wires that do not exist

From August the synthetic NI recording put the barcode on bit 0, the strobe on bit 1 and the event codes in the second
digital word, and the reader looked for them there. The breakout board, designed in the same weeks, puts the codes on
P0.8 to P0.23, the strobe on P0.24 and the barcode on P0.25. Every test passed for four months, because the one who
wrote the reader wrote the file it reads.

- **Cost:** none yet, by luck: no real recording exists. The first one would have had no barcode and no codes. It came to
  light on 2026-12-25 because the session that owns the board corrected a line number in a message.
- **Rule:** a constant about another repository's hardware cites the file and commit that decides it (here wl-sync's
  netlist), and is checked against that file when it is written. A fixture may not be its only source. The same check
  found that the board no longer sends the Intan a strobe (`docs/hardware-checks.md`, row 43).
- **And:** SpikeGLX packs a digital line at the bit of its own number, however few lines are recorded. Both we and
  wl-sync had guessed that it packs from the first line recorded. Its source settles it in a minute.

## `monkeypatch.undo()` took the suite's own patches away

`tests/conftest.py` patches the free-disk checks for every test, through the same `monkeypatch` a test is handed. The
tape's end-to-end test called `monkeypatch.undo()` to give the clock back, and with it the restore after it read the real
disk. It passed on the workstation, which has more than the 800 GiB floor free, and failed on GitHub's runner.

- **Cost:** a failed 2.5-hour run on 2026-12-26, with the merge of the test already on `main`.
- **Rule:** patch for part of a test with `with monkeypatch.context() as patch:`, never with `undo()`. A new test that
  passes on the workstation alone has not shown that it doesn't need the workstation's disk.

## A wave paired a whole period off looks perfect

A probe and the NI card share a 1 Hz wave, and its edges are paired by time. When the wave first came 83 minutes into a
recording, on clocks 200 ppm apart, the two were already a second out, so every edge was paired with its neighbour: every
edge had a partner, the residual was below a sample, the rate was right, and the probe was a second off throughout.

The first fix held the map against the files' common start, and that settles only an error that is already there at
sample 0. A file that loses a second of samples partway is paired rightly up to the loss and a second off after it: the
start is right, the residual is below a sample, and the rest of the file is wrong.

- **Cost:** none; both were found in review before the merge (2026-12-25 and 2026-12-26), and then shown by tests.
- **Rule:** a fit to something periodic needs facts from outside the period, and one at each end: here that both files
  start together (`timebase/sync_wave.py::build`) and end together (`end_difference_s`). A small residual says nothing
  about which period it is, and a check at one end says nothing about the other.

## A test run that waits for its turn tests what is there when it starts

`labrun` can hold a run back for an hour, and it then reads the folder as it is at that moment: with the next task half
written, or with a line that a mutation check has changed for a minute.

- **Cost:** one queued run, stopped and started again (2026-12-25).
- **Rule:** queue the run on a copy (`git clone` of the worktree, the uncommitted files laid over it), and run mutations
  on another copy.

## A library's default margin is not our tolerance

SpikeInterface filters a recording piece by piece, and reads a margin on each side so that a piece's edge does not show.
Its margins (40 ms to align the channels, 17 ms for a 300 Hz high-pass, in 0.105.4) left differences of up to 1.7 uV in
the LF band between a stretch read alone and the same stretch of a longer read. Nothing warns of it, and a file would
hold different numbers when it is cut up differently.

- **Cost:** none; a test that reads one stretch both ways found it before anything was stored (2026-12-26).
- **Rule:** anything filtered in pieces has a test that compares pieces with the whole, on a signal with an offset, a slow
  field and noise of the probe's own bandwidth. White noise is harder than any recording, and a pure tone far easier.

## Two numberings that agree in the test are never told apart

The first tests of `ephys.Preprocessing` recorded electrodes 0 to 95 on channels 0 to 95, and planted the same bad
channels in every probe. Labels on the wrong electrode, or from the wrong probe, passed all 26 of them. Five such faults
put in on purpose were caught by none, and the author's own 31 had tried no exchange of one number for the other.

- **Cost:** none; a review found it before the merge (2026-12-26). It would have been wrong electrodes in every file.
- **Rule:** where code maps one numbering to another (channel, electrode, stream, insertion), the fixture makes them
  differ in value and in order, and gives each probe its own planted data. A mutation check swaps each number for the
  one it could be mistaken for.

## A synthetic file's header and its samples can disagree

The synthetic LF file was scaled by the AP band's gain while its header named the LF one, so what was planted at 120 uV
read back as 240 uV, for four months. Every earlier test compared the file with itself or looked only at its shape.

- **Cost:** one hash of the synthetic files, now taken at the old scale (2026-12-26).
- **Rule:** what a generator plants in a unit is read back in that unit once, through the header, by a reader that is not
  the generator's.
