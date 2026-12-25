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
- An NWB file's version is its last published or corrected change and its size, since annotations leave no record.
- A cartridge's index lists files for its own sets only, others by digest.
- A set is copied to a replacement only when it has fewer than two good copies.

**For the next parts**
- Part 3 must read `Record.on_tape` for the exact version on the NAS, and turn itself off after `rebuild`.
- Video becomes another `kind` of set, from another source in `sources.py`.
- `tape-manifest` and `archive/tape.py` go when the real drive comes (part 8).
