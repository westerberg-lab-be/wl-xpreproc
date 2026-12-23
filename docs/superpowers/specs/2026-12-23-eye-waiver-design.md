# Waiving a refused eye recording

Date: 2026-12-23. Status: draft for review; nothing is built.

## 1. The ruling, and what is mine

The requester ruled on refused eye recordings: **hold the session, but allow a waiver**, built like `LandedWithout`
(the same people, recorded the same way). The final review of the wl-xeyes reader added that a declared wl-xeyes that
recorded nothing can be waived too.

Everything marked **(choice)** below is the designer's, not the requester's.

## 2. What happens today

- wl-xeyes' folder holds pieces, one per recording and restart, named `n/r`. A piece the reader refuses becomes a
  `core.RejectedSegment` row with reason `xeyes_refused`, and a `core.EyeRecordingNote` `piece_refused` with the words.
- Any rejected piece makes the session timing tier D (`TimingProvenance.make`). So does a declared wl-xeyes that
  recorded nothing, where no OpenIris data stands in for it. At tier D no NWB file is made.
- If the folder as a whole can't be read (`xeyes_unreadable`), the session is quarantined and never lands.
- `wlxpp land-without` can't help with any of these. It refuses a session that has landed, and a system whose transfer
  finished.

So one bad eye piece holds good neural data, with no way to release it.

## 3. What is waived

A waiver says: *publish this session without this eye data*. It covers exactly the faults that exist when it is given:

| Fault | What the waiver leaves out |
|---|---|
| a refused piece (`xeyes_refused`) | that piece; the accepted pieces stay |
| a declared wl-xeyes that recorded nothing | the eye tracker |
| a folder that can't be read (`xeyes_unreadable`) | the eye tracker; the session then lands |

- One command waives all the session's current eye faults, and stores one row for each **(choice)**. Naming pieces one by
  one adds nothing: a single unwaived piece still holds the session.
- Each row keeps the piece and the reader's words. The waiver covers that piece only while it is refused in the same
  words **(choice)**. Another piece, or another fault in the same piece, holds the session again.

Not covered **(choice)**:

- **Eye pieces rejected for their timing** (no barcode, too short, an unfitted clock), from wl-xeyes or OpenIris. Those
  are timing failures, not refusals of the recording.
- **`two_eye_trackers`**. A waiver would have to choose which tracker is the real one.
- **`xeyes_session_mismatch`**. The folder names another session, so it may be that session's data. Move it to where it
  belongs.

## 4. Who, and how

    wlxpp waive-eye --session <folder> --actor <name> --reason "<why>" [--prefix <prefix>]

As with `land-without`, whoever can run the command on the server can give a waiver, and `--actor` and `--reason` are
required. There is no role check there, and none here.

The command:

1. checks that the database is up to date, as every writing command does;
2. finds the session's eye faults, and prints each with the reader's words;
3. stores the waiver;
4. for a landed session, works the timing out again (section 5); for a quarantined one, evaluates it once so it lands.

It refuses, and stores nothing, when:

- there is no eye fault to waive;
- the session has landed but its timing is not worked out yet, so its faults are not all known;
- the session's files are not on scratch. Timing is worked out from the files, and an absent folder would be stored as a
  false tier D. Rehydrate first.

**The table**, `ingest.EyeWaiver`, is typed by a person and never computed:

| Field | |
|---|---|
| `subject`, `session_datetime`, `system`, `piece` | the key; `piece` is empty for a fault of the whole tracker |
| `fault` | `piece_refused`, `no_recording` or `folder_unreadable` |
| `words` | what the reader said when it was waived |
| `actor`, `reason`, `recorded_at`, `session_dir` | as in `LandedWithout`, same types and lengths |

- It names no parent, because it can be written before the session lands, and `delete --from-stage` must not remove a
  person's decision.
- It is separate from `LandedWithout` **(choice)**. That table means "this system's files never arrived", and the
  archive leaves such a system out of its checks. Here the files did arrive, and must still be archived and verified.
- If a waived piece later fails in other words, a second waiver is a new decision. The first must stay readable, so the
  key also needs `recorded_at` or a number. The builder chooses which.

## 5. The tier

Waived pieces and a waived tracker join the things `TimingProvenance.make` already leaves out and names. The tier then
comes from the rest of the session's evidence, by the rules that exist.

- A waiver never sets a tier. A session with another failure is still D, and the command says so and names it.
- `n_rejected_segments` still counts the waived pieces, and their `RejectedSegment` and `EyeRecordingNote` rows stay.
- The timing row is stored once, so the command replaces it. The old row must never be missing on its own: whether a
  session "has been timed" is read from it (`timebase/clock.py`). So the old row goes and the new one arrives in one
  transaction.
- An NWB row that was refused **for tier D** is removed, so the daemon builds the file on its next pass. A row refused
  for any other reason is left alone, and so is a written file.
- The waiver is stored first. If the command dies after that, running it again finishes the work and adds no second row.

## 6. What the NWB file says

- Each waived fault is named in the file's notes: the piece, the reader's words, and that it was left out by a person's
  waiver, with the date.
- With no accepted eye piece, the file has no eye data and says why. This needs its own code: today's wl-xeyes notes are
  written only when a piece was accepted (`gather._xeyes_notes`), so the file would otherwise be silent.
- **The person's name and typed reason are not in the file (choice).** Files are shared outside the lab, and a positions
  reopen already keeps its reason out of them.
- The tier in the file is the one worked out in section 5.

## 7. What the listing and the daily report show

- The listing gets one new flag, `eye_recording_waived`, for each waived fault, naming the piece and the words but not the
  person. The tier, `rejected_segments` and the existing eye warnings stay as they are.
- wl.works must be told of the new flag code before it is sent.
- The daily report names each waiver with who, when and why, beside the sessions landed without a system.
- A held session's line in the daily report names the command, so the way out can be found.

## 8. If things change later

| Change | Result |
|---|---|
| A newer reader accepts the piece | The waiver covers nothing and stays as history. The piece is used once the session's eye stages are run again. |
| The files change and the piece is refused in other words | Not covered; the session holds when its timing is next worked out. |
| Another piece is refused | The same. |
| A file is already published | It is not rewritten or withdrawn because of either. |

A waiver starts no reprocessing by itself. There is no command to withdraw one **(choice)**, as `LandedWithout` has
none.

## 9. What it must never do

- Let any sample of a refused piece be used, for gaze, calibration, detection or the cross-check.
- Excuse another system's failure, lost code words, a failed eye-copy check, or lab time's hold for unplaced devices.
- Be given by the pipeline, by a setting, or for sessions to come.
- Leave the refused files out of the archive. They are raw data: archived, verified and counted before scratch is freed.
- Change or delete a raw file.

## 10. How it is proved

1. One refused piece among good ones: D and no file before; after the waiver, the tier the same session has without that
   piece, and a file holding only the good pieces.
2. Every piece refused, and a tracker that recorded nothing: a file with no eye data that says why.
3. An unreadable folder: quarantined, then landed, timed and published without eye data.
4. The same waiver with a second fault (a rejected SpikeGLX file, lost code words, an unplaced lab-time device): still D.
5. A piece rejected for its timing: the command refuses.
6. `two_eye_trackers` and `xeyes_session_mismatch`: the command refuses, and says what to do.
7. A second piece refused later, and the same piece refused in other words: held again.
8. A piece accepted later: used, with the waiver row still there.
9. Killed after each step and run again: the same end state, one waiver, and never a session without a timing row.
10. Files not on scratch: refused, nothing stored, the timing row unchanged.
11. The refused files are in the archive's checks and count towards freeing scratch.
12. Neither the actor nor the reason is anywhere in the NWB file, its description or the listing.
13. An NWB row refused for another reason, and a written file, are untouched.
14. A session with no waiver gives every result it gives today, with the frozen NWB cases and the reference recording.
