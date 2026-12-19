# Taking in a kiosk session, one pipeline session per animal per lab day (design, 2026-12-13)

- **Status:** approved by the requester, 2026-12-13 ("Approve, write the plan", in the UI). wl-xcon's three answers
  (2026-12-13) are folded in (§10).
- **Answers:** wl-xcon's XC-678, "the smallest change that would take in a kiosk session", the last section of its
  `docs/pending-wl-preproc-amendments.md` on its branch `session-manifest` (`998e5378`), read 2026-12-13.
- **Rests on:** wl-xcon's kiosk design, `docs/superpowers/specs/2026-12-06-kiosk-several-animals-design.md` on its
  branch `kiosk-design` (`1615f976`), approved by the PI 2026-12-06; the section "What a kiosk's record adds, beside a
  rig's" of the same amendments file; and wl-xcon's kiosk code at `1615f976` (`wl_xcon/kiosk.py`, `codes.py`).

## 1. Why

The lab is building a touch-screen kiosk on a group cage (its hardware is wl-touchtrain's). The PI chose one kiosk
session in which several animals work, each with its own task, welfare account and record (wl-xcon's kiosk design,
§2). The records are split per animal; there is one sync-box session number for the kiosk. As wl-xcon built it,
wl.works files one notebook session per (kiosk session, animal, lab day), from wl-xcon's listing (its §5.8).

Today this pipeline takes in only a session that is one animal from open to close, so wl-xcon writes no manifest for a
kiosk session, and its open form says the pipeline cannot take it in. No animal works at a kiosk until wl-xcon's
redesign is built (the PI's D18), so this is wanted before the first real kiosk session, not now for data.

## 2. What a kiosk session holds

From wl-xcon's kiosk design, its amendments section and its code:

- **One sync-box session** (`<sid>/syncbox/`), from the kiosk's reduced sync module: one stream of event codes for all
  animals. **Codes carry no subject.**
- **No neural recording, no eye tracker, no continuous video** (the kiosk design's non-goals; camera frames are kept
  only for unknown faces, bounded in count and bytes, under `kiosk/faces/`). No eye-calibration code is ever strobed.
- **Per animal, `<sid>/<animal>/xcon/`**: that animal's lane record in a rig's shapes (trials, trial starts, runs,
  config), with these additions: `trial_in_animal`, `identity_source`, `asserted_by` and `lab_day` on each trial line;
  rig outcomes `left` and `animal_changed`, **both strobed as `TRIAL_ABORT`** (`wl_xcon/codes.py`); `gap` rows in
  `trials.jsonl`; `at`, `at_local` and `lab_day` on trial starts; `doses.jsonl`.
- **Shared, `<sid>/kiosk/`**: `session.jsonl` (the session log, including the `numbered` rows that map each animal's
  own run and block numbers to the session-wide numbers on the wire, and `lane_row` rows carrying rows an animal's own
  file refused), `words.jsonl` and `clock.jsonl`, `dose_intents.jsonl`, `faces/`, and, on a kiosk with the USB bridge,
  `bridge.jsonl` and `scale-YYYY-MM-DD.jsonl`.
- **Trial numbers are unique across the kiosk session**, one counter, equal to the stream's `TRIAL_NUMBER`. **Run and
  block numbers on the wire are session-wide**, with one of each skipped at each restart of `wlx taskd`.
- **Every animal's run is open on the wire at once**: a lane's run starts when the lane opens and is parked between its
  turns (`kiosk.py`'s module note). `RUN_END` and `BLOCK_END` carry no number, and a run's end or a block advance is
  sent at that lane's next turn, so it can fall after other animals' trials (wl-xcon, 2026-12-13). Run through this
  pipeline's assembler as it is, such a stream closes one animal's run when another's starts and gives one animal's
  ends to another's run and block (wl-xcon's probe on our `main` at `2bf19f91`).

## 3. Goals, non-goals, anti-goals

**Goals**
- A kiosk session is taken in as one pipeline session **per animal per lab day** that animal worked (the requester,
  2026-12-13, matching wl.works' notebook one to one). Each is keyed `(subject, session_datetime)` like every
  session, and published as that animal's own file for that day.
- Each such session holds that animal's trials, runs and blocks of that day, and no other animal's or day's.
- Each is a self-contained folder, so every stage after landing (verify, events, archive, free, rehydrate, build,
  listing) works on it as on a rig's session, unchanged where this design does not name a change.
- Its listing entry names the kiosk session and lab day it came from, so wl.works can match its notebook session.

**Non-goals**
- Water: earned, received and attributed doses are wl.works' to account (wl-xcon files them; the PI chose track
  only). `doses.jsonl` is carried in the copy and not read here.
- Face identity: carried as recorded (`identity_source`), never judged here.
- Eye, saccades, neural units: a kiosk has none.
- An animal that drank with no lane: wl-xcon writes it no manifest, so it is no session here.

**Anti-goals.** Any of these makes the design a failure even if it runs:
- one animal's trial, run, block or event code in another animal's session or published file;
- freeing, archiving or rehydrating one animal's session touching another's data, or the kiosk folder freed while any
  animal in it has not landed;
- a shared file changed between the kiosk folder and a copy without the copy refusing to land;
- a staff member's name (`asserted_by`, `by`) reaching a published file;
- a trial silently left out (today `TRIAL_ID_MAX = 32767` drops larger trial ids without a word).

## 4. Approaches

- **A. Self-contained copies (chosen by the requester, 2026-12-13).** At landing, each animal-day session is built as a
  complete folder of its own: the animal's `xcon/`, a manifest, and copies of the kiosk's shared folders. Every later
  stage sees an ordinary one-animal session. Costs: the shared files are copied once per animal-day (they are small:
  a sync-box log, the kiosk's logs, the scale's samples, a bounded set of camera frames), and landing writes folders
  instead of only reading them.
- **B. Shared folders in place.** Each animal's session points at the one kiosk folder. Nothing is copied, but every
  stage that takes one session to be one folder learns about shared parts, and archiving and freeing need a rule for
  when a shared part may go. A mistake there deletes data another animal still needs. Not chosen.
- **C. One pipeline session per kiosk session.** Rejected: it breaks one record per animal, the one-subject file this
  pipeline publishes, and wl.works' notebook sessions per animal.

## 5. The contract with wl-xcon (XC-678, items 1, 2 and 4 accepted; item 3 not taken)

1. `SessionManifest` gains `animal_folder: str | None = None`: one folder name, no slash. Its default leaves every
   manifest as it is. wl-xcon writes one manifest per animal, at `<sid>/<animal>/session_manifest.yaml`, with the
   kiosk's one `session_id`, that animal as `subject`, and `animal_folder` naming its folder.
2. The scan looks one folder deeper in a session folder that has a `kiosk/` and no manifest of its own. There
   `session_id` must equal the parent folder's name (else quarantined as `session_id_mismatch`, as today) and
   `animal_folder` the folder's own (else `manifest_invalid`).
3. **Not taken:** `SessionLayout` does not learn `animal_folder`. The copy (§6.3) puts the animal's `xcon/` where a
   rig's is, so `SessionLayout` stays as it is. Told to wl-xcon 2026-12-13, since its `tests/test_handoff.py` runs our
   `scan_once`.
4. With `expects_rig_record`, an animal's session waits for its own `xcon/DONE` **and** one `kiosk/DONE`
   (`system: kiosk`, listing every file under `kiosk/` with its size and BLAKE3), as well as every listed system's
   marker. `expected_systems` lists `syncbox` when the reduced sync module runs, as on a rig.
5. **Every end word on a kiosk is in the record** (wl-xcon's fix before its kiosk merges, no codec change): each
   `RUN_END` and `BLOCK_END` it sends gets a `kiosk/session.jsonl` row naming its lane and animal and its place in
   `kiosk/words.jsonl`; and an End or an interrupt sends the ends of every lane still running (today it sends none).
6. **A restart's killed block is in the record** (wl-xcon's fix): `_restore` records the numbers it skipped and writes
   the killed block's `numbered` row, so a `BLOCK_START` that reached the wire before its process was killed has an
   owner.
7. **An animal's `xcon/DONE` is written once, and only when nothing of that animal's is behind** (my call, which
   wl-xcon left to this design): when an End leaves an animal's files short, its `DONE` waits for the mend by its next
   kiosk lane, or for **a staff member to declare the shortfall final from wl-xcon's console** (the requester,
   2026-12-13; the console action is wl-xcon's to design, under its XC-660), and is never written again afterward. A
   record declared final lands here with its missing part named in the session's notes, from the session log's
   `closed` row's `behind`. A
   `DONE` that changed after landing would be refused here as a checksum mismatch, and the mended rows would be lost.

## 6. What happens

1. **Found.** The scan finds each `<sid>/<animal>/session_manifest.yaml` under a kiosk folder (§5.2). The kiosk
   folder itself is never a candidate.
2. **Complete and verified, in place.** An animal is complete when its `xcon/DONE`, `kiosk/DONE` and each listed
   system's marker are there. Its files and the shared ones are verified against those markers where they lie, before
   anything is copied. A file in the kiosk folder that no marker lists is named in the report and blocks freeing
   (§6.11), never copied silently.
3. **Split by lab day, then copied.** The animal's lab days are the `lab_day` values on its trial lines. For each, a
   session folder is built at `<root>/kiosk-animals/<animal>/<lab_day>/<sid>/` (my call: a root per animal-day, so
   the folder is named by its `session_id` and `SessionLayout(root, session_id)` holds unchanged; the scan of `<root>`
   does not enter `kiosk-animals/`, whose name no session id can take). It holds:
   - a day manifest, written by this pipeline from wl-xcon's: the same fields, but `started_at` is the day's start
     within the session (the session's own `started_at` on its first day, Brussels midnight on each later one), so
     each day has its own key; wl-xcon's manifest is kept beside it, byte for byte;
   - the animal's whole `xcon/` (its `DONE` included), and `kiosk/` and every listed system's folder, copied whole with
     their markers.
   The copy is written beside its final place and moved there only once each copied file's BLAKE3 matches its
   marker's, so a half-built copy is never a session.
4. **Landed.** Each copy is landed as any session (`Ingestion.session_dir` its path). A new row records where it came
   from (`ingest.KioskCopy`, my call: `subject`, `session_datetime`, `kiosk_dir`, `animal_folder`, `lab_day`,
   `copied_at`).
5. **This animal's day from the shared stream.** The stream is cut down to this animal's day **before** assembly, so
   `Event`, the assembled trials, runs and blocks, and the published events table hold nothing of another animal's or
   day's. A trial's codes are kept when its `TRIAL_NUMBER` is on one of this animal's trial lines of that day. Runs and
   blocks are this animal's own, through `kiosk/session.jsonl`'s `numbered` rows (wire to own, the killed block's
   included, §5.6). **An end word is this animal's when its session-log row (§5.5) names it**, joined to the stream by
   its place in `kiosk/words.jsonl`; the join is checked word for word, and a session whose words and stream disagree
   refuses to build with that reason. An end or start with no row naming it is dropped and counted in the session's
   notes, never given to an animal by guessing. The assembler takes the animal's words, with its own ends, as one
   animal's stream, so it needs no change for several open runs.
6. **Its trial lines.** `rigtrials` reads a `gap` row as a break, never a trial or a problem; keeps `left` and
   `animal_changed` as rig outcomes; carries `trial_in_animal`, `identity_source` and `lab_day`; and reads
   `asserted_by` only to say a staff member asserted the identity, never who. A trial ended `animal_changed` is in no
   condition's count: since its code is `TRIAL_ABORT`, the condition counts read the rig outcome for it. A row an
   animal's own file refused is read back from `kiosk/session.jsonl`'s `lane_row` rows by wl-xcon's rule
   (`record.whole_lines`), checked against its code at build.
7. **Trial ids.** `trial_id` stays the wire's `TRIAL_NUMBER`, so the record and the codes join as on a rig;
   `trial_in_animal` is published beside it. A trial number above `TRIAL_ID_MAX` (32767) makes the session refuse to
   build with that reason, never drop the trial (my call; a kiosk session that long is told to wl-xcon as a limit).
8. **Its clock.** With the sync box, as any session. Without it, lab time reads `kiosk/words.jsonl` and
   `kiosk/clock.jsonl` where a kiosk folder is present, instead of `xcon/`'s.
9. **Published.** One file per animal per day. Its trials gain `trial_in_animal`, `identity_source` and `lab_day`;
   `rig_outcome`'s description names `left` and `animal_changed` (the coded `outcome` column stays as it is and reads
   `abort` for both); the file names its kiosk session and lab day. These change what the builder writes, so they are
   the next layout number when this is built (my call: after the eye maps' layout 2 if that has merged, else 2), with
   its own declaration, reader branch and frozen case.
10. **Listed.** The animal-day's listing entry gains `kiosk`: the kiosk session's `session_id`, the `lab_day`, and the
    other animals' subjects in that session (my call; told to wl.works before the build).
11. **The kiosk folder afterward.** It is freed only when **every animal folder under it that has a manifest** has
    every lab day landed, archived and verified, and no file in it is outside a marker. An animal that never lands
    (quarantined, say) keeps the whole kiosk folder, and the report names it as what the folder waits on. Its freeing
    is recorded in a new table keyed by the kiosk folder (`archive.KioskReclamation`, my call), since
    `ScratchReclamation` is keyed by a pipeline session and a kiosk folder has none; the freeing itself goes through
    the same checks as `archive/scratch.py`.

## 7. Constraints

- The repository is public: no person's name from `asserted_by` or `by` in any committed file or published file;
  fixtures are read through before they are committed.
- Element-animal's `subject` is `varchar(8)`; a kiosk animal's ID longer than that is refused with a reason, as today.
- A change to what the builder writes is a new layout; files already published keep theirs.
- Nothing here may change how a rig's session is found, landed or built: every existing test passes unchanged.

## 8. How it is proved

- A synthetic kiosk session: two animals interleaved over two lab days, a third that only drank, a restart (holes in
  the wire's run and block numbers), a `gap` row, a trial ended `animal_changed`, a lane stopped by staff, and a row
  carried by `lane_row`. Each animal lands as one session per day with exactly its own trials, runs and blocks of that
  day, and its published events table holds no other animal's code; the drinker lands nothing.
- A changed byte in a shared file after its marker: no copy lands.
- A file in `kiosk/` that no marker lists: named in the report, and the kiosk folder is not freed.
- Freeing one animal-day leaves the others and the kiosk folder intact; the kiosk folder goes only after every
  animal-day is archived, and never while an animal is quarantined.
- A real wl-xcon kiosk folder (simulated hardware), asked of wl-xcon, end to end, as its demos are.

## 9. Left to the builder

- Where in `ingest/watcher.py` the deeper look, the day split and the copy sit, and how `scan_once` reports a kiosk
  folder (one outcome per animal-day).
- How a copy is moved into place atomically on the scratch filesystem.
- How the events stage receives the animal's trial numbers of the day and the `numbered` map.
- Where in the copy wl-xcon's own manifest is kept beside the day manifest.

## 10. What wl-xcon answered (2026-12-13)

From its `kiosk-design` at `1615f976` and `session-manifest` at `998e5378`, with citations in its own notes:

1. **Ends on the shared wire.** A staff Stop sends `BLOCK_END`, `RUN_END` and the stop code at once; a run's own end
   or a block advance goes at the lane's next turn; an End or interrupt sends no ends for lanes still running (a bug).
   wl-xcon fixes the last and records every end word with its lane and animal (§5.5). It proposes no number after
   the ends, which would amend the frozen event codec; this design needs none.
2. **`DONE` and mended records.** Today a kiosk writes no manifest or `DONE` at all (its hand-over refuses a folder
   holding `kiosk/`). A later lane's mend appends rows to a closed session's animal files and rewrites its
   `config.json`, and a record can stay behind for good (XC-660). Settled by §5.7.
3. **Restart holes.** A skipped run number never reaches the wire; a skipped block number can (its `BLOCK_START`
   goes out with the block's first trial, its `numbered` row only at that trial's end). wl-xcon fixes it (§5.6) and
   corrects its amendments text, which said skipped numbers never reach the wire.

**Before this is built:** wl-xcon's three fixes on its `kiosk-design`, with the row shapes; its `kiosk/DONE`; a
simulated kiosk folder to test against; and wl.works told of the listing's `kiosk` field.

## 11. Calls I made (for the requester to check)

- The copy's place, `<root>/kiosk-animals/<animal>/<lab_day>/<sid>/`, and the day manifest's `started_at`.
- `ingest.KioskCopy` and `archive.KioskReclamation`, new tables.
- The stream cut down before assembly; ends attributed from wl-xcon's rows, the rest dropped and counted, not guessed.
- An animal's `DONE` written once, only when nothing of it is behind (§5.7).
- `trial_id` stays the wire number; a session past 32767 refuses to build, with its reason.
- The kiosk folder is kept while any animal with a manifest has not landed, and while any file is outside a marker.
- The layout number is the next free one at build.
- The listing's `kiosk` field: session, lab day, and the other animals in it.

## 12. Amendments after review (2026-12-13)

The whole-branch review (`final-review.md` in the plan's workspace) raised four questions and three minors. Each
change below is marked as the requester's decision or a controller ruling, as the plan's ledger records it.

1. **The share layout** (the requester's decision). A kiosk animal's lab day is archived at
   `<subject>/<lab_day>/<sid>.zarr` under the share. Every day copy of an animal is named by the kiosk session's id,
   so `<subject>/<sid>.zarr` would put the second day over the first. A rig session's path is unchanged,
   `<subject>/<sid>.zarr`.
2. **The leftovers archive** (the requester's decision, "Archive it apart"). Files no day copy carries are a
   drinker's `xcon/` and any other folder that is neither the kiosk's shared folders nor an animal's. They go into
   one small archive per kiosk session folder, in the archive's own format (`write_store`), verified file by file
   as a session's is. It is published at `_kiosk/<kiosk_session>.zarr` under the share. `archive.KioskLeftoverArtifact`
   and `archive.KioskLeftoverVerification` record it, keyed by the kiosk folder, each file by path and BLAKE3.
   - **Who makes it:** the daemon, once every animal-day copied from the folder is archived.
   - **What freeing checks:** a leftover file is accepted only by its row and its bytes now. `free_kiosk` proves
     the archive on the share before deleting.
   - **What still blocks:** a file no marker lists, archived or not.
   - **Who is a drinker** (a controller ruling, the re-review's N1). A folder is archived apart only when it is a
     drinker by wl-xcon's own record:
     - the session log's `opened` row names it on its `roster`;
     - no `lane_opened` row names it;
     - it holds no manifest, and nothing but `xcon/doses.jsonl` (and a marker beside it).

     wl-xcon writes both rows (3cbac978). Any other folder with an `xcon/` and no manifest is an animal whose days
     cannot land. It keeps the kiosk folder, named, and nothing of it is archived apart.
   - **A path owned by another record** (a controller ruling, the re-review's N2). `_kiosk/` shares the share with
     `<subject>/`.
     - Neither writer deletes what is at its path when another record owns that path: `archive_session` refuses
       when another session's `ArchiveArtifact` row does, and `archive_leftovers` refuses when any
       `ArchiveArtifact` row or another kiosk folder's leftovers row does. Each refuses before writing anything.
     - A subject whose name begins with `_` is quarantined at landing as `subject_unrepresentable`, saying such
       names are the share's own.
3. **Edge gaps allowed** (the requester's decision, "Allow edge gaps"; amends §6.5). The sync box may miss words
   wl-xcon logged in three places: before its first decoded word, after its last, and inside a downtime the bridged
   session records (an unfilled downtime or a gap, `SyncBoxSession.losses`). Such words have no place.
   - **Counting:** they are counted in `events.KioskCut.unrecorded_words`. The animal's ends among them are no
     one's, counted in `unattributed`.
   - **Any other disagreement** between the stream and `kiosk/words.jsonl` still refuses the whole kiosk session.
4. **Decode errors confined to their day** (the requester's decision, "Only its own day"; amends §6.5). A decode
   error goes with the trial it falls in, and only that trial's animal-day keeps it.
   - **Outside every trial,** or in a trial whose number was lost, a decode error is kept by no day. It is counted
     as the kiosk session's, the same number on each of its days (`KioskCut.stray_decode_errors`).
   - **Inside a numbered trial that no day keeps,** a decode error is dropped with that trial and counted nowhere
     as a decode error. This departs from the decision's "outside any kept trial ... counted at the kiosk
     session": one day copy holds only its own animal's trial lines, so it cannot know that no other day keeps
     the trial. The trial itself is counted: as another animal's or day's (`other_trials`), or, when it is the
     animal's own trial with a start row and no trial line (a kill cutting it), as `own_unlined`.
   - **Timing provenance** counts a kiosk day's decode errors over the day's cut stream, so one lost word no longer
     puts every animal-day at tier D.
5. **The tier-C cross-check** (a controller ruling, Task 8). A kiosk has no task file and no second recorder. On a
   kiosk day the trial-count cross-check reads the animal's trial lines for the day as the task file: agreeing
   codes earn C, and a disagreement D. Rig sessions are unchanged.
6. **The notes** (a controller ruling, building §5.7's and §6.5's "counted in the session's notes"). A kiosk day's
   description notes (the NWB file's notes, published beside it) say what the cut left out, one plain sentence each:
   - kept events, other animals' or days' trials, the animal's own unlined trials, and codes given to no animal;
   - decode errors no day holds;
   - words the box never recorded;
   - a shortfall the kiosk's End declared final, naming its files.

   The listing's `kiosk` field carries the same counts and `behind`. The animal's own trial of the day with a start
   row and no trial line is counted as its own (`own_unlined`), not as another animal's or day's. The layout stays
   2: the notes are not in the file's tables.
7. **A quarantine read as history** (a controller ruling). A quarantine row on a kiosk animal is never deleted. It
   keeps the kiosk folder only while it is the animal's latest outcome: every lab day landed, the last of them after
   it, supersedes it.
8. **Freeing by hand** (the final review's minor, fixed before merge). `wlxpp reclaim-kiosk --kiosk <folder>` frees one
   kiosk folder with `wlxpp reclaim`'s guardrail: a dry run unless `--no-dry-run`, `--confirm` repeating the folder,
   and `--nas-root`. The daemon frees one only with `--auto-reclaim`.
9. **Every copy must agree** (a controller ruling, the deferred kiosk minors' R1; amends §6.11). A kiosk-folder file
   that more than one archived day copy holds must match every one of those copies, not only the first. This covers
   the shared `kiosk/` files and an animal's manifest, which each of its day copies holds. Files a marker names are
   compared by their recorded digests (`kiosk_blockers`). Files no marker names are compared with each copy's
   archived file, rebuilt (`free_kiosk`).
   - **It matches no copy:** the folder changed after it was copied, and freeing would lose the change. The folder
     is not freed, and the reason says so.
   - **It matches some copies and not others:** the copies disagree. The folder is not freed, and the reason names
     each copy that differs. It also says that waiting will not clear this: a person must find out why the copies
     differ.
   - A file is counted once, however many copies hold it.
10. **What the tier-C cross-check compares** (a controller ruling, the deferred kiosk minors' B7 and B8 and the
    review's M1; amends item 5).
    - **Sets, not counts:** the distinct trial numbers on the day's trial lines are compared with the day's coded
      trials. A line written twice is one trial. The same count of different numbers is a disagreement, so D.
    - **No trial, no C:** a kiosk day whose lines hold no numbered trial has nothing to cross-check and earns nothing
      from it. Its agreement is null, as a rig session's with no task file is. With one recorder and no witness, the
      day is D.
