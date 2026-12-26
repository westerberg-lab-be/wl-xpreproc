# Storage part 1: the tape record

Branch `feat/tape-record`. Design: `docs/superpowers/specs/2026-12-25-storage-and-tape-design.md`; plan:
`docs/superpowers/plans/2026-12-25-storage-part-1-tape-record.md`; how to use it: `docs/ops/tapes.md`.

| Where | What |
|---|---|
| `schema/tape.py` | `Cartridge`, `CartridgeChange`, `TapeSet` (with `File`), `TapeCopy`, `TapeCheck` |
| `tape/drive.py` | The one interface that touches a cartridge, and the folder drive |
| `tape/cartridge.py` | A cartridge's label and index |
| `tape/write.py` | One set proven, written, read back |
| `tape/record.py` | What is safe, what a cartridge lacks, what fits where, without a database |
| `tape/sources.py` | What the NAS holds that belongs on tape |
| `tape/run.py` | One loading of a cartridge, start to end; a lost cartridge's replacement |
| `tape/rebuild.py` | The record from cartridges |

**Where the build differs from its plan**
- `TapeCopy` is an attempt, recorded before its first byte. Without a check it is no copy, but its room is counted.
- A set moves to a later pair when its own has no room left for it.
- An NWB file's version is its content, since annotations leave no record. `NwbContent` keeps the digest, so that only
  files that were touched are read again.
- A check counts only from after a cartridge's last return from `lost`, `damaged` or `retired`: until then its copies are
  unread, and the next `write` with it loaded reads them.
- A cartridge found to take less than its maker says has that recorded (`usable_bytes`).
- A cartridge's index lists files for its own sets only, others by digest.
- A set is copied to a replacement only when it has fewer than two good copies.

**Found by the independent review, and fixed:** 2 serious faults (a cartridge marked good again counted unread; a changed
NWB file of the same size stayed "on tape") and 9 important ones. `tests/tape` has a test for each.

**Left for later**
- The lock is one for each drive folder, not for each machine (part 8, with the real drive).
- The folder drive does not count the room its indexes take.
- The test that cuts the power does not cut inside a pair's labelling or a replacement; two tests cut each of those once.
- A session that moved to a later pair and lost one copy, when the NAS no longer has it, is named by `status`.
  Restored to the NAS (part 2, `2026-12-25-tape-restore.md`), it is written again.

**For the next parts**
- Part 3 must read `Record.on_tape` for the version on the NAS worked out then, and turn itself off after `rebuild`.
- Video becomes another `kind` of set, from another source in `sources.py`.
- `tape-manifest` and `archive/tape.py` go when the real drive comes (part 8).
