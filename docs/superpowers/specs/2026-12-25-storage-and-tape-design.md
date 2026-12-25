# Storage and tape: what is kept, for how long, and where

**Status:** written 2026-12-25 from the brainstorm of the same day; awaiting the owner's approval. Nothing is built or
ordered.
**Replaces:** sections 0 and 7 of `2026-08-27-archival-and-compression-design.md` where they say that this repository
writes no tape and records none. Freeing scratch (that design's section 5, and the rehydration and auto-reclaim
designs) is unchanged.
**Names:** wl-xgameover is wl-xeval's coming name (agreed, not yet changed). wl-xgaze was wl-xeyes, wl-xspectator was
wl-xcamacq.

## 1. Why

The eye cameras make about 1 TB an hour. Keeping every kept image forever would fill about 280 cartridges a year for
two copies, before any neural data. The owner reconsidered video for that reason, and wants what is kept to be rich
enough for measures nobody has thought of yet.

**Goals**
- Everything kept forever is on two checked tapes, and the record says which.
- Raw data leaves the lab storage (the NAS) by itself, and never before the copies are proven.
- Whatever was moved to tape can be asked for and comes back checked.
- The cost can be cut by a setting, without losing the measurements.

**Not goals:** sorting, pose or any analysis; buying anything; a tape library's robot (the design leaves room for one).

**Must never happen**
- A file deleted because a setting, a marker or a record was missing, damaged or not understood.
- Video that was not kept reading as video that was lost.
- The knowledge of what is on which tape lost together with the NAS or the database.

## 2. The owner's decisions

| | Decision | When |
|---|---|---|
| D1 | Plan for 20 recorded hours a week a rig: two recording rigs, one training rig | 2026-12-25 |
| D2 | A typical recording session has 3 to 4 Neuropixels | 2026-12-25 |
| D3 | Eye originals: two weeks, then deleted. Forever: a small, lossy copy of the whole session at 250 images a second, and about three full-quality sessions an animal | 2026-12-25 |
| D4 | Behavior video: as recorded, forever | 2026-12-25 |
| D5 | A setting to save no full video, for the eyes and for behavior; the lists in section 4 are kept regardless | 2026-12-25 |
| D6 | The very small video of every camera is kept even then | 2026-12-25 |
| D7 | Raw sound and the shaking sensor are kept forever, always | 2026-12-25 |
| D8 | Two tape copies of everything kept | 2026-12-25 |
| D9 | Data may leave the NAS once both tapes are checked, wherever they are. The owner was told that a fire before the second tape leaves the building could destroy both | 2026-12-25 |
| D10 | With the eye setting at its lowest, images may lie on the rig's drive until the very small video is made and checked | 2026-12-25 |
| D11 | The small eye copy: pupil size within 1%, eye position within 0.1 degrees of the original | 2026-12-25 |
| D12 | The software suggests the full-quality sessions; the person running the animal confirms | 2026-12-25 |
| D13 | Any lab member may ask for data back; agents only suggest | 2026-12-25 |
| D14 | Leaving the NAS is automatic and listed a week ahead; anyone can hold a session. This replaces the points of wl.works' Plan 25 in section 10 | 2026-12-25 |
| D15 | wl-xgameover does the offline work on behavior video, with its own design | 2026-12-25 |
| D16 | The margin around blinks stays 0.5 s until real recordings are measured | 2026-12-25 |
| D17 | A session never spans cartridges. Tapes are kept forever. Whoever asked loads the tape; for automatic restores, named staff | 2026-12-20 |
| D18 | Raw data other than video stays on the NAS one month | 2026-12-19 |

## 3. Approaches

- **Chosen: one record here, and tapes written in pairs.** This software writes the tapes, so it keeps the record.
  Cartridges come in pairs, A and B, with the same contents. One pair is open at a time. Simple to explain, and a lost
  A is replaced by copying its B.
- **Two independent sets, each packed on its own.** Slightly fuller tapes. But a lost tape's contents are then spread
  over several others, and "is this session safe" needs two lookups that can disagree.
- **An off-the-shelf backup program** (Bacula, Bareos). Mature with libraries. But it would hold a second record of the
  same tapes, and it knows nothing of tiers, holds, videos' settings or who asked.

## 4. What is kept

`config.json` in wl-xcon's session record holds the setting, fixed when the session opens:
`"video": {"eye_video": "original" | "small" | "minimal", "behavior_video": "original" | "minimal"}`.
The usual values are `small` and `original`.

| Data | GB an hour | `original` | `small` | `minimal` |
|---|---|---|---|---|
| Eye originals: 0.5 s around blinks and losses, regular checks, start and end | 1050 | forever | two weeks | not kept |
| Eye, small copy of the whole session, every 4th image | 9 to 18 **assumed** | forever | forever | not kept |
| Behavior video as recorded, five cameras | 110 **assumed** | forever | | until the offline pass is done |

Kept forever whatever the setting:

| Data | GB an hour |
|---|---|
| Eye measurements at 1000 a second, each with its reason when not good (`live.bin`) | 1.6 |
| 24 x 24 pixels around both reflections in every image (`patches.bin`) | 8.4 |
| The pupil's outline, 64 distances an image | 0.9 |
| A strip of the iris at 250 a second, only once an hour of a real eye shows enough texture | 10 |
| One whole eye image a second an eye | 4.1 |
| Very small video of all seven cameras, 25 to 50 images a second | 1.6 **assumed** |
| Body points with likelihoods, live and offline; 3D points; head position and angles with errors; named signals; sound features | 1 |
| Movement of each face and body region in every image, with lamp mode and bitrate beside it | under 1 |
| A general description of images by a network, about 10 a second a camera | 0.3 |
| One full-size image a camera every 10 s, fit for labeling | 4 **assumed** |
| The recording card's file: raw sound of both microphones, the shaking sensor, photodiodes and the rest | 7 |
| The camera computer's own copy of the sound, with the barcode | 1.4 |
| Per-frame records, settings, events, calibrations and their errors, head shape and its marks, model versions | small |

- **Missing, damaged or unknown setting: nothing is deleted.** The tracker records `original` with "not given". The
  session is flagged and listed until a person decides.
- **A closed session can be raised**, never lowered: `small` to `original` while the originals exist. The choice is ours,
  beside the holds; wl-xcon's record stays as written.
- **Only a deletion that was meant is published as one.** The NWB file and the listing say "not kept by choice", with
  the setting's value and where it came from. Anything else missing is "lost" or "not received", as today.
- **What cannot be recovered**, said once more: with an original gone, pupil size cannot be measured again beyond what
  the small copy allows, and new body points cannot be added to a session recorded at `minimal`.

**Full-quality sessions.** The software suggests, for each animal, an early, a middle and a late session, and one after
a change of eye camera, lens or position. The person running the animal confirms, or picks another. A suggested
session's originals wait for the answer; the daily report repeats the question.

**The test of the small copy (D11)** is made on real images before the first original is deleted: pupil size and center
and both reflections, measured in the original and in the copy. Until it has passed, every eye original is kept.

## 5. The path

1. **At the rig.** wl-xgaze writes the originals and every 4th image as they come. After the session it makes the small
   and the very small copy, reads them back, and only then removes the 4th images. They are not sent to the NAS. The two
   sets do not hold an image twice.
2. **To scratch and the NAS.** Everything arrives with a DONE marker and checksums, as today. Video sits beside the
   session, is proven against its checksums, and is not recompressed.
3. **The offline pass** over the behavior video (section 9) writes its products to the session on the NAS.
4. **To tape**, section 6. **Off the NAS**, section 7. **Back**, section 8.

## 6. Writing tapes

- **The drive is on the NAS machine.** A service there, `wlxsf tape`, writes what waits to the cartridge that is loaded,
  and otherwise says which one it needs. Every step that touches a cartridge (load, label, eject, which one is in) goes
  through one small interface. Its first form asks a person; a library's robot can be a second form.
- **Format: LTFS**, an open standard: a cartridge reads as a folder on any machine with a drive, without this software.
- **What goes on together:** all of a session's kept files that are ready. Those that come later (the offline pass's
  products, or originals raised to be kept) go on as an addition, on the pair then open.
- **A session's files are never split across pairs in one writing.** A set larger than a cartridge is refused by name.
  The largest expected is an 8-hour session kept in full, about 11 TB of 18.
- **Checked by reading back.** After writing, the cartridge is unmounted and mounted again, so that nothing is
  answered from memory, and every file is read and compared with its BLAKE3 checksum. Only then is it a copy. A failed check marks the copy bad and writes it again.
- **Each cartridge carries its own index**: its label, its partner, every session and file on it with checksum, and the
  same for all earlier cartridges.
- **Labels**: `WL0001A` and `WL0001B`, printed and checked against the one stored on the tape when loaded. An unknown
  or foreign tape is refused, never written. Tapes made elsewhere can be entered by hand, marked "not written by us".
- **What may go to tape first:** a session whose archive is verified (`archive/reclaim.py`). Tape does not wait for the
  NWB file; the file follows as an addition.

## 7. Leaving the NAS

A file set is deleted from the NAS only when **every** line holds, checked again at that moment, not read from an old
record:

| Condition | Neural and other raw data | Behavior, `original` | Behavior, `minimal` | Eye originals |
|---|---|---|---|---|
| Age since recording | one month | one month | two weeks | two weeks |
| Both tapes checked | of itself | of itself | of every product | of the small copy and measurements (`original`: of itself) |
| Timing resolved, not tier D | yes | yes | yes | yes |
| The NWB file is published and on tape | yes | yes | yes | yes, with this eye's data accepted |
| The offline pass's marker, its products checked again | | | yes | |
| The setting was read and allows it | | | yes | yes |
| No hold, and no unanswered suggestion | yes | yes | yes | yes |
| Listed for a week | yes | yes | yes | yes |

- **Behavior video at `original`** does not wait for the offline pass, because it is on two tapes. If the pass comes
  later, the video is restored for it. **[my call]** The ruling of 2026-12-20 had it wait. Until wl-xgameover can do the
  pass, waiting would add about 340 TB a year to the NAS.
- **What stays on the NAS for good:** the NWB files, eye measurements and outlines, body points and movement, and the
  very small video: about 20 TB a year, NWB files not counted. **[my call]**
- **At most five sessions a pass**, the oldest first, as scratch is freed today.
- **Nothing is deleted to make room.** If the NAS fills, landing pauses with a warning, as scratch does today.
- **When something stays too long** (a mark missing for a week after it was due), the daily report and wl.works name the
  session and the condition.
- **Each deletion is recorded** with its reason: age, or a person, with the request's id.

## 8. Getting data back

- **Three ways in, one path:** `wlxsf restore <session>`, a request from wl.works, and a job that needs the data.
- **What the asker is told:** the cartridge, where it is, and whether it is A or B. The state is then listed: asked,
  waiting for a cartridge, restoring, restored until a date, or failed with a code.
- **Checked** file by file before it is offered, then put where it was on the NAS. If A fails, B is asked for, and A is
  marked for replacement.
- **It leaves again after two weeks** **[my call]** unless a job still uses it, with no new tape.
- **Agents** can prepare a request; a member confirms it in wl.works, which keeps who. The command is for a person at
  the machine and is recorded as "by command"; the instructions for agents in this repository say not to run it unasked.
- **A second copy or a replacement** is made from the partner: `wlxsf tape copy WL0001B`.

## 9. The offline pass over the behavior video

wl-xgameover owns it (D15), in its own design. This design fixes only the edge between the two:
- We start the job, one at a time on a machine, as the behavior job is started.
- It writes the products of section 4, then **one marker, last and in one step**, `offline.json`: each product with its
  size and checksum read back from its final place, and the versions of the pose model and the description network.
- A failed or partial pass leaves no marker and raises an alert.
- **Early sessions keep their video** whatever the setting: no pose model is trained yet, so no marker can exist, and
  those sessions are the training material.
- Which network describes the images, and its license, is the owner's choice in that design.

## 10. The record, and wl.works

New tables, all here. No name of a person in any of them: a request carries wl.works' id, and wl.works keeps who asked.

| Table | Holds |
|---|---|
| `Cartridge` | label, partner, kind, capacity, free space, state (open, full, lost, damaged, retired), place |
| `CartridgeChange` | each change of place or state, when, and its reason |
| `TapeCopy` | what set of which session, on which cartridge, size, written, last checked, result |
| `TapeFile` | each file of a copy with its checksum |
| `NasRemoval` | what left the NAS, when, why |
| `RestoreRequest` | id, session, set, state, code, until when |
| `VideoLevel` | the setting as read, where from, and a later raise |

- **The record survives** the NAS and the database: on every cartridge (section 6), and in wl.works' dated copy.
  `wlxsf tape rebuild` makes the tables again from cartridges.
- **wl.works reads** through the listing, with a change cursor as `GET /nwb` has. For each session, raw data and video
  apart: on the NAS only; on the NAS and tape; tape only; asked; waiting for a cartridge; restoring; restored until;
  failed; **unknown**, which is a state of its own. Also: each copy, why it left, and what is on each cartridge.
- **wl.works writes** three things: a restore request with its own id, so that a repeated one is not a second; a hold;
  and a cartridge's change of place or state, with a reason.
- **An activation** waiting for data on tape says so.
- **This replaces, in wl.works' Plan 25** (never built, approved by the owner as D14): that a person moves the data and
  gives a reason (its section 2), that wl.works never asks for data back (5), and that video is not archived (11).

## 11. Sizes and cost

All arithmetic, on D1 and D2, with the assumed figures of section 4 at their upper end. Neuropixels: 90 GB an hour a
probe, four probes, compressed 3.59 times (the archival design's figure). Tape: 18 TB, $92 to $129 (listings,
2026-12-24).

| A week, three rigs | TB |
|---|---|
| Neural data, two rigs, 40 h | 4.0 |
| Behavior video, 60 h | 6.6 |
| Eye, small copy | 1.1 |
| Everything else in section 4 | 2.5 |
| **To each tape copy** | **14.2** |

| | Usual settings | Both `minimal` |
|---|---|---|
| Tapes a year, both copies | about 82 | about 37 |
| Cost a year | $7,500 to $10,600 | $3,400 to $4,800 |
| Drive hours a week, writing and checking both, at 300 MB/s | 52 | 24 |

- **Full-quality sessions** add about 4 TB for a 4-hour session to each copy: a quarter of a cartridge.
- **One drive is enough** in both cases. A 24-slot library with one drive lists at about the price of a desktop drive
  ($8,300 to $10,200 against $9,000 to $17,500), and saves the swaps.
- **The NAS** needs about 235 TB in the first year: 126 for two weeks of eye originals, 61 for a month of the rest, 28 for
  two weeks without a working tape drive, 20 for what stays. NWB files are not counted. Until the test of the small copy
  has passed, originals add 63 TB a week at full use.
- **The eye computer** needs an 8 TB drive an eye. An 8-hour session fills 7.3 TB, so a day like that is copied off
  before the next long one. If blinks and losses take 35% of the time instead of the assumed 21%, it does not fit.
- **To be measured before anything is bought:** the camera's real picture size, blinks an hour, the three assumed
  bitrates, and the drive's speed from its maker's sheet.

## 12. One question left for the owner

**How long is each eye recording kept in full at its end?** It is 2 minutes today. All images are then written to the
drive first, which wears an 8 TB drive out in about 2.4 years (an assumed rating). At 30 seconds they can wait in 26 GB
of memory, and the drive lasts about 5.5 years. A crash then loses up to 30 seconds of images, not of measurements.
**Suggested: 30 seconds.**

## 13. Testing

- **A drive made of folders** stands in for the real one, with full, wrong, foreign, unreadable and half-written
  cartridges, and a power cut at each step.
- **Every condition of section 7, alone, blocks a deletion**, one test each; also a missing, damaged and unknown setting,
  a marker whose product has changed, and a partner that fails its check.
- **End to end**, on synthetic sessions: to both tapes, off the NAS, asked for, back, byte for byte the same.
- **The record rebuilt** from cartridges equals the one that was lost.
- **On the real drive**, before any deletion is switched on: one session through all of it, and a cartridge read on
  another machine without this software.
- **Deleting is off until switched on**, for each kind of data apart, as freeing scratch was.

## 14. Order of building

Each is its own plan, merged by itself:
1. The record, the choice of what goes on which pair, and writing and checking on the folder drive.
2. Restoring.
3. Leaving the NAS, switched off, with the list a week ahead.
4. The listing and requests for wl.works.
5. Eye video, with wl-xgaze's version 2 files (their reader also lines up the two eyes).
6. wl-xspectator's files, with the sound copy; the old `bcam` system is retired (the owner, 2026-12-20).
7. The setting, raising, suggestions, and the edge to the offline pass.
8. The real drive.

Parts 1 to 4 need no other repository and no hardware. **The microphones** are named in no document of this repository
today; part 6 adds their channels to the recording card's checks.

## 15. What others do, after approval

| Who | What |
|---|---|
| wl-xcon | holds the setting, a lab default, sends it to wl-xgaze, and shows plainly what will be deleted |
| wl-xgaze | version 2 files: small and very small video with a table to `live.bin`, outline, iris strip, the setting |
| wl-xspectator | records the setting and keeps its own copy of the sound |
| wl-xgameover | the offline pass, training and model versions, in its own design |
| wl.works | the dated copy, restore and hold forms, Plan 25 amended |
