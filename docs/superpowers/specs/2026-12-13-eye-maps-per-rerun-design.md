# One eye map per calibration: a rerun of the dots starts a new one

**Status:** approved by the requester, 2026-12-13.

## Why

wl-xcon's calibration block (its branch `calibration-block` at `8f597d80`, design
`2026-12-12-eye-calibration-block-design.md`) lets a person rerun the eye-calibration dots in the middle of a
session, or shift the eye map. This repository fits one map per eye for the whole session, so once the
tracker or the animal's head moves, gaze is wrong on one side of the move.

**The requester's ruling, 2026-12-13:** when the dots are rerun and the new map is put in use, gaze after that
point uses a new map fitted from those dots. Drift shifts are recorded in the file and not applied, because a
shift measured only at the center can't tell drift from the animal looking slightly off-center.

## Goals

- Gaze after a rerun uses the rerun's own map.
- Every map, shift and choice made at the rig can be read in the published file.
- **A session with one calibration gives exactly the numbers it gives today.**

## Not goals

- Applying drift shifts, or correcting drift any other way.
- Changing how the first map is fitted, or choosing the kind of map by held-out error (wl-xcon's ask 4).
- Sessions with several animals (the kiosk).

## What happens

**1. Where a new map starts.** A session is cut into stretches. A new stretch starts at the first task trial
that ran on a different calibration from the task trial before it. The rig's record says so:
`xcon/trials.jsonl` gives each trial's `mapping_version`, and `xcon/eye_maps.jsonl` says which versions are new
maps (`row: "map"`) and which only shift one (`row: "shift"`).
- A task trial is one with no `interlude`, outside a calibration block (task code 101).
- A shift starts no stretch. Nor does a rerun after which the old map was kept.
- Several maps made one after another, with no task trial between, count as one calibration.
- The cut is that trial's `TRIAL_START` on the recording's clock. Both eyes are cut at the same places.

**2. Which dots belong to which stretch.** Dots shown between two stretches belong to the later one, since its
map came from them. Every other fixation belongs to the stretch it was made in.
*Corrected 2026-12-24, on wl-xcon's sample session with a rerun:* the rig goes on with the task on the old map while a
person looks at the new one, so task trials can lie between a rerun's dots and the stretch they are for. A stretch's
dots therefore start at the first dot its own map names (each `map` row's `holds` give their `trial_number`), where that
is earlier than the end of the last task trial before the stretch. Before this, one such trial gave every dot of the
rerun to the stretch before, and the new one had none. The cut itself does not move: those task trials keep the old map.

**3. How each stretch gets its map.**
- **The first stretch** is computed as today, from its own fixations.
- **A later stretch** is fitted from its calibration dots alone. If those can't support a map, all the
  stretch's fixations are used.
- **If neither gives a map,** the stretch borrows one, in this order. As today, a borrowed map must come
  within 3° of the stretch's own fixations (`MAX_VALIDATION_ERROR_DEG`; see Amendment 2):
  1. the rig's own map for that stretch;
  2. the map fitted to the nearest other stretch of this session (new);
  3. one from another session the same day.
- **If none fits,** gaze in that stretch is missing, with the reason written. The rest of the session keeps its
  gaze.

**4. A borrowed rig map** is taken as it stood at the stretch's first task trial, with any shift made by then.
On a usual day the rig starts from the last session's map and moves it to the day's first central dot. Without
that move, a day with no calibration would have no gaze. Shifts made later in the stretch are not applied.
*Amended 2026-12-13, by the PI's ruling relayed from wl-xcon:* on an ordinary day the rig uses last session's
matching map from the session's first task trial, **unshifted** and with a warning, until the calibration block runs.
So a borrowed rig map for the stretch before the block carries no shift, and it is still taken only if it comes
within 3° of the stretch's own fixations. Our own fit for that stretch still comes first, as the ruling on
amendment 1.3 already says: the rig's choice is recorded, not applied over our fit.

**5. Saccades at a cut.** Gaze can jump where the map changes, and that jump is not an eye movement. Glitch
repair, speed, the validity mask and every detector run on each stretch separately, so no event crosses a cut.

**6. In the database.** `EyeCalibration` keeps its one row per eye, which is the first stretch's map. Later
maps go in a new part table with the same columns, plus where each starts. Every reader gets its maps through
one function, so none can use the first map by mistake. Each fixation's per-block residual is measured under
its own stretch's map.

**7. In the published file.**
- `eye_calibration` gains one row per eye for each later map, and columns for the map's number and start.
  These columns appear only when there is more than one map.
- A new table, `eye_map_log`, holds every row of `eye_maps.jsonl`: the map, shift or choice, its version, the
  trial, the scores, and whether a person or the rig did it. **Names are left out**, as in the other tables.
- `trials` gains `mapping_version` and `interlude`, where the record has them.
- The file's description says in words when a session has more than one map.

**8. Rerun trials inside a task's block.** They stay in `trials`, marked by `interlude`, and are left out of
the block's condition counts and settings. Our check of the rig's `presentations` count also passes over them.
Today it would count one too many and print a false note.

**9. A damaged record is never guessed from.** If `eye_maps.jsonl` is missing, the session has one map, as
today. If a version on a trial can't be traced to a map, the session also keeps one map, and the file says why.

## Approaches

- **Stretches from the trials' own map version (chosen).** It needs no clock conversion, and it cuts exactly
  where the rig changed maps for a task.
- **Cut at the time written in `eye_maps.jsonl`.** Turned down: that time is on the rig's clock, which would
  have to be matched to the recording's for no gain.
- **Re-key `EyeCalibration` by stretch.** Turned down: it changes a table that every eye stage depends on, for
  sessions that mostly have one map.

## Calls made here, to check

1. A later map is fitted from its dots alone, where the first map also uses ordinary task fixations, as today.
   Task fixations then give an independent check of the later map.
2. The new map starts at the first task trial after the rerun. The rerun's own trials keep the old map, which
   is what the rig ran them on.
3. Point 4 above: a shift made before a stretch's first task trial counts, but only for a borrowed rig map.

## How it is proved

- Synthetic sessions with a known true map that changes partway: gaze matches the truth on both sides of the
  cut, and no saccade is detected at it. The same data through today's code must fail this test.
- A rerun whose old map was kept, a shift, and two maps with no task trial between: no extra stretch.
- One eye, or one stretch, with no usable map: only that part is missing.
- A one-calibration session gives the same stored rows and the same file as before.
- wl-xcon's demo, when it comes: the fitted maps against its simulated eye's true ones.

**Building can start now. Merging waits** for wl-xcon's `calibration-block` to write real `mapping_version`,
`interlude` and `holds`, so our reader is tested on its real output.

## Left to the builder

Names of the part table, its columns and the one function; the wording of notes; how the stages run per
stretch beside the sync box's covered span, which already limits them to a slice of rows.

## Amendment 1 (2026-12-13, while planning)

1. **The published file becomes layout 3.** The reader's own rule (`2026-12-08-nwb-reader-design.md` section 4)
   is that any change to what the builder writes is a new number, with its own reading branch and a small frozen
   set. Layout 1 and layout 2 files read as before. *(Planned and built as layout 2. The kiosk intake took layout 2
   on main first, and by the rule agreed for the two branches the second to merge renumbers: on 2026-12-16 this
   became layout 3, layout 2 with this design's additions.)*
2. **wl-xcon's answers, the same day.**
   - `mapping_version` is the version in force when the trial started. It is null in a session with no gaze.
   - Version 0 always means no map. A resumed session whose last map can't be read back says 0 until the next
     map. Neither 0 nor null starts a stretch: losing a file is no sign that the tracker moved.
   - The map a session starts from has its own row, and the block at session start writes a map at the end of
     each pass. All of those come before the first task trial, so they start no stretch.
   - The word a "kept the old one" row uses is not settled, so nothing here reads it.
   - A hold accepted by key may carry no 256/257, so it is not one of our points.
3. **A person may choose last session's map after a poor result** (a whole block, not a rerun). Our map is still
   fitted from the dots, as today, and the choice is recorded in `eye_map_log`. The requester confirmed this on
   2026-12-13: our fit from the dots, the person's choice recorded and not applied.
4. **A map borrowed from another stretch** is stored as `carried_forward`, carried from this same session, with
   the map's number in `reason`. The database's list of sources stays as it is.

## Amendment 2 (2026-12-13, while building)

Point 3 said a borrowed map must come within 1° "as today". Today's limit is 3°, RMS over the fixations
(`eye/calibration.py::MAX_VALIDATION_ERROR_DEG`). The limit stays at 3°; only this text was wrong. The requester
approved the design with the wrong number in it, so it is said at the merge.

## Amendment 3 (2026-12-24, before bringing this onto main)

Main has since learned to read an eye recording in several files, wl-xeyes' files, and wl-xeyes' second signal,
`coarse` (`2026-12-19-xeyes-reader-design.md`). What this design decided holds; this says how the two combine.

1. **One list of parts.** Main computes everything across samples file by file and cuts every run at a file's end.
   A change of map is one more cut: a part is the rows of one file under one map. The stages loop over parts where
   they loop over files today, and there is no second mechanism.
   - The first row after a change of map inside a file is withheld, as point 1 of "What happens" has it. The first
     row of a file is not, as on main.
   - A map that changes in the gap between two files cuts nothing: the next file starts under the new map.
   - A part under no map, or too short to read, is withheld. The mask still tiles every row.
2. **The stretches are the session's**, found once from the rig's record. They apply to every file, to both eyes,
   and to `fine` and `coarse` alike.
3. **`coarse` has later maps too**, in a part table of `CoarseCalibration` declared by the same text, fitted from the
   same dots by the same steps. The file's `calibration_coarse` gets the columns `eye_calibration` gets.
4. **The rig's own map is borrowed only where main tries one at all**: `fine`, in an OpenIris session. wl-xcon has not
   said that its map is of wl-xeyes' `fine` in camera pixels. A later stretch of any other goes from its own fit to
   the nearest other stretch's map, then to another session's, each of the same signal.
5. **The published file is layout 6**, layout 5 with this design's additions. The case frozen here as layout 3 was
   never published, and is frozen again as layout 6. Main's layout 3 is another thing (wl-xeyes' files).
6. **A session calibrated once**, in one file or several, stores the rows it stores today.

Proved, beside the list above, by: a map that changes inside the second of two files; one that changes in the gap
between them; a wl-xeyes session whose `fine` and `coarse` both change, with no rig map borrowed for either; and
wl-xcon's sample from its main (67fae89a), fitted maps against its simulated eye's true ones.

## Amendment 4 (2026-12-24, after the independent review)

1. **A map put back is the map it was.** wl-xcon's main (67fae89a, `wl_xcon/eyemaps.py::put_back`) writes a row this
   design did not know, `unused`: a calibration block stopped before its result was chosen leaves the new map out and
   puts the earlier one back, as a new version, whole and with its shift. It starts no stretch. The earlier map is
   known by its numbers, not by the version before, since a block can make several maps first. Read as a row that
   changes nothing, it left every session with one, rerun or not, a single map.
2. **Where the rig's maps cannot be followed, the file's notes say so**, not `eye_calibration`'s `reason` alone.
3. **A blink's pad reaches across a change of map.** Amendment 3 cut every rule at a part's end. The eye's signal
   goes on across the change, unlike across two files, so the 50 ms before a blink and the 80 ms after are withheld
   on both sides of it.
4. **A rerun's trials have no block and no condition**: wl-xcon writes both null, which was read as the word "None".
5. **The sample tells the two maps apart after the rerun only**: 0.06 degrees under its own map against 0.34 under
   the first. Before the drift they differ by less than the simulated eye scatters.
