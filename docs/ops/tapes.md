# Writing tapes

**State, 2026-12-25:** the record, the writing and the checking are built and tested on folders that stand in for a drive.
The real drive, restoring, and freeing the NAS are later parts
([design](../superpowers/specs/2026-12-25-storage-and-tape-design.md), section 14). **Nothing here deletes anything from
the NAS.**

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
| Read a cartridge again | `wlxsf tape check` |
| Replace a lost cartridge | Mark it `lost`. Then `wlxsf tape copy WL0001B --staging /disk/folder`, once for each cartridge it asks for |
| Get a lost record back | **Before anything else is written or labelled:** `wlxsf tape rebuild` with a cartridge loaded, the newest first, then those it names |

Until the real drive, every command that touches a cartridge also takes `--drive-folder DIR --capacity-bytes N
--cartridge NAME`: a folder of cartridge folders, and which one is loaded.

**The end of a command:** 0 done; 1 something failed, named in a line; 2 not checked, because no NAS was given, or a
command typed wrong; 3 another cartridge is wanted, named in the line `next:`.

**What you may see**

| Line | What to do |
|---|---|
| `has changed since it was recorded` | The copy on the NAS is damaged, or was changed. It is not written. Look at it before anything else |
| `not what the first tape copy was made from` | The same, found before the second copy. The first tape copy may be the good one |
| `failed one set too often` | The cartridge is bad, and nothing more goes on it. Mark it `damaged`, and make its replacement |
| `fewer than two good copies` | Do what the line `next:` says. With `not found on the NAS`, the copy named is the only one there is |
| `is not in the record, and is not empty` | An older cartridge of ours. The record was lost: `wlxsf tape rebuild` |
| `more than an empty cartridge takes` | That session cannot go on this kind of cartridge |
| `does not name` a share | Give `--nwb-share` for it, or its files are not looked at |
| `has no label of ours and is not blank` | Somebody else's cartridge. It is never written |

**After a rebuild, look at the cartridges and the holds.** It knows nothing that happened after the cartridge's index
was written, so mark again what was lost or damaged since. A cartridge says which sessions were held, but not by whom or why, so a person
enters them again; `rebuild` lists them.
