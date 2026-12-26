# Storage part 2: restoring from tape

Branch `feat/tape-restore`. Design: `docs/superpowers/specs/2026-12-25-storage-and-tape-design.md`, section 8; plan:
`docs/superpowers/plans/2026-12-25-storage-part-2-restore.md`; how to use it: `docs/ops/tapes.md`.

| Where | What |
|---|---|
| `schema/tape.py` | `RestoreRequest`, and `RestoreEvent`: what happened to it, never written over |
| `tape/restore.py` | `ask`, `states`, and `restore_loaded`, which serves what the loaded cartridge can |
| `tape/sources.py` | `place_of`: where a set belongs on the NAS, and whether another version belongs there now |
| `tape/run.py` | `wants` puts what somebody waits for before any writing |

**How it behaves**
- Which cartridge a request waits for is worked out each time, so it changes by itself when one is lost or fails.
- A failure while restoring is the cartridge's only if the cartridge doesn't read back. Otherwise the request waits, with
  a code.
- `states` can say `no_copy` without an event for it: a cartridge that is found makes the request wait again.
- The place is looked at before the copy and again just before the files are moved. What changed meanwhile stays.
- An NWB file is newer than the tape when it is as the database records it and no version of it on tape is the same. A
  taped copy from before a correction is not put back, as the database no longer describes it.
- A doubtful NWB file is read by a process of its own with a time limit: on a damaged one HDF5 can fail in any way, or
  never return. `wlxsf tape write` proves its files that way too.

**Found by the independent review, and fixed:** 2 serious faults (an archive or annotation made while the tape was read was
moved aside for the older copy; an older NWB version could be put back as the newest) and 6 important ones.
`tests/tape/test_restore.py` has a test for each.

**Left for later**
- Between the second look and the rename lies a moment without a lock. What is written then is moved aside, not lost.
  Closing it needs a lock that `archive_session` and the NWB stages take too.
- A run cut short whose request then ends as `no_copy` leaves its `.wlxsf-restoring-…` folder on the NAS.
- Two drives at once would share that folder's name (part 8, with the lock for each machine).
- `states` reads every request ever made: restrict it before wl.works sends many (part 4).

**For the next parts**
- `keep_until` (two weeks) is recorded and shown. Part 3 acts on it.
- The design's `wlxsf restore <session>` is `wlxsf tape ask`, then `wlxsf tape restore`: the person who asks is often not
  the one who loads the cartridge.
- Part 4 calls `ask(..., request_id=, asked_by="wl_works")` and lists `states`.
- On a rebuild, requests are gone: no cartridge holds them. They have to be asked again.
