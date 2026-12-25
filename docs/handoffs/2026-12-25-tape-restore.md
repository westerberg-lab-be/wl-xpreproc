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
- An NWB file that was annotated since is newer than what was asked for, and is never replaced.

**For the next parts**
- `keep_until` (two weeks) is recorded and shown. Part 3 acts on it.
- The design's `wlxsf restore <session>` is `wlxsf tape ask`, then `wlxsf tape restore`: the person who asks is often not
  the one who loads the cartridge.
- Part 4 calls `ask(..., request_id=, asked_by="wl_works")` and lists `states`.
- On a rebuild, requests are gone: no cartridge holds them. They have to be asked again.
