# Tapes: writing, and getting data back

**State, 2026-12-25:** the record, writing, checking, restoring and leaving the NAS are built and tested on folders that
stand in for a drive. The real drive and requests from wl.works are later parts
([design](../superpowers/specs/2026-12-25-storage-and-tape-design.md), section 14). **Nothing is deleted from the NAS
until a person switches that on**, and it cannot be switched on before real cartridges are in the record.

Every session goes on two cartridges, `WL0001A` and `WL0001B`, that hold the same. A session counts as **on tape** only
when both copies were read back whole.

| You want to | Command |
|---|---|
| See what waits, and which cartridge to load | `wlxsf tape status --nas-root /mnt/nas --nwb-share hdd=/mnt/hdd` |
| Make a pair ready | Load a blank cartridge, `wlxsf tape new-pair`; load another, the same again |
| Write | `wlxsf tape write --nas-root … --nwb-share …`. It says which cartridge to load next |
| Say that a cartridge moved | `wlxsf tape mark WL0001B --reason moved --place offsite` |
| Say that it is lost, or bad | `wlxsf tape mark WL0001B lost --reason missing`, or `damaged --reason unreadable` |
| Say that a lost one was found | `wlxsf tape mark WL0001B full --reason found`. What it holds counts again only once it was read: load it, `wlxsf tape write` |
| Get a session back on the NAS | `wlxsf tape ask SUBJECT 2027-05-01T09:00:00`. It names the cartridge and where it is. Load it, `wlxsf tape restore --nas-root … --nwb-share …` |
| Get an NWB file back, or a kiosk session's leftovers | `wlxsf tape ask SUBJECT START --nwb MONTAGE/ACTIVATION`, or `wlxsf tape ask --kiosk ID` |
| Stop waiting for something | `wlxsf tape withdraw REQUEST`, as `wlxsf tape status` names it |
| Read a cartridge again | `wlxsf tape check` |
| Replace a lost cartridge | Mark it `lost`. Then `wlxsf tape copy WL0001B --staging /disk/folder`, once for each cartridge it asks for |
| Get a lost record back | **Before anything else is written or labelled:** `wlxsf tape rebuild` with a cartridge loaded, the newest first, then those it names |

Until the real drive, every command that touches a cartridge also takes `--drive-folder DIR --capacity-bytes N
--cartridge NAME`: a folder of cartridge folders, and which one is loaded.

**The end of a command:** 0 done; 1 something failed, named in a line; 2 not checked, because no NAS was given, or a
command typed wrong; 3 another cartridge is wanted, named in the line `next:`.

**Getting data back.** A restored copy is compared with what was written to tape before it takes its place. Nothing on
the NAS is written over: what is in the way is moved aside, as `….aside-…`, and named. It is damaged or an older version,
but compare it with what came back before you delete it by hand. Whatever is newer than the tape stays where it is. A session that was freed from scratch comes back in two steps: `tape restore` to the NAS, then `wlxsf rehydrate`.

## Leaving the NAS

A session's raw archive leaves the NAS by itself when it is a month old, two checked tapes hold exactly that version,
its scratch copy is freed, its timing is resolved, its NWB file is published and on tape, nobody holds it or asked for
it, and it was on the list for a week. NWB files stay, and so do a kiosk folder's leftovers. The daemon looks on every
pass, and removes at most five sessions.

| You want to | Command |
|---|---|
| See what leaves this week, and what is stuck and why | `wlxsf nas status --nas-root … --nwb-share …`, or the daily report |
| Keep a session | `wlxsf hold`, as for scratch |
| Switch it on, or off | `wlxsf nas switch on --confirm on`, `wlxsf nas switch off`. On, everything first waits a week |
| Let one go although its timing is tier D, it will never have an NWB file, or it is younger than a month | `wlxsf nas release SUBJECT START --line timing`, or `nwb`, or `age`; `--take-back` undoes it |

One whose removal was refused (its files are not what is on tape, or something lies in the way) is tried again a day
later, and is in the daily report until it is settled. The report also names what is off the NAS with fewer than two
good tapes: copy that one first.

**After an ordinary database backup was restored**, run `wlxsf nas switch off` before anything else: the backup knows
no hold, release or lost tape since it was made.

A `force` for scratch is no release here. What was restored stays two weeks, and then leaves again. After
`wlxsf tape rebuild` it is off. A line `its deletion was cut short` names a folder to remove by hand: that session is on
tape, and the record says so.

**Before it is switched on the first time**, send one session all the way on the real drive, and read a cartridge on
another machine without this software (the design's section 13).

**For agents:** never run `nas switch on` or `nas release`; only a lab member decides that. Do not run `tape ask` or
`tape restore` unless a lab member asked for it. Prepare the command, and let them decide. Who asked is not in this record: until wl.works sends the requests, it is known only as "by command".

**What you may see**

| Line | What to do |
|---|---|
| `has changed since it was recorded` | The copy on the NAS is damaged, or was changed. It is not written. Look at it before anything else |
| `not what the first tape copy was made from` | The same, found before the second copy. The first tape copy may be the good one |
| `failed one set too often` | The cartridge is bad, and nothing more goes on it. Mark it `damaged`, and make its replacement |
| `fewer than two good copies` | Do what the line `next:` says. With `not found on the NAS`, the copy named is the only one there is |
| `is not in the record, and is not empty` | An older cartridge of ours. The record was lost: `wlxsf tape rebuild` |
| `(no_copy)` | No cartridge in a good state holds it. If one is `lost`, find it and mark it `found` |
| `(no_room)` | The NAS is full. The request waits: make room, then `wlxsf tape restore` again |
| `(nas_failed)` | The cartridge is good, but the NAS could not take the files. The request waits; look at the NAS |
| `(overtaken)` | A newer version belongs there: ask for that one. An NWB file corrected after it went on tape cannot come back as it was: build it again |
| `(changed)` | Somebody or the daemon wrote there while the tape was read. Nothing was put there: run `restore` again |
| `(no_place)` | Its place is not known: a `--nwb-share` is missing, or the session is just being archived again |
| `cannot be judged` | The NWB file there could not be read in time. If it is damaged, move it away by hand and run `restore` again |
| `more than an empty cartridge takes` | That session cannot go on this kind of cartridge |
| `does not name` a share | Give `--nwb-share` for it, or its files are not looked at |
| `has no label of ours and is not blank` | Somebody else's cartridge. It is never written |

**After a rebuild, look at the cartridges and the holds.** It knows nothing that happened after the cartridge's index
was written, so mark again what was lost or damaged since. A cartridge says which sessions were held, but not by whom or why, so a person
enters them again; `rebuild` lists them. Requests are gone too: ask again. And `restore` needs the main database's own
records of the archives. Without those, copy a session by hand: on a cartridge it is an ordinary folder under `sets/`, and
the cartridge's index says which.
