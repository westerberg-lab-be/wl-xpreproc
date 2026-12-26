# Storage part 3: leaving the NAS

Branch `feat/nas-leaving`. Design: `docs/superpowers/specs/2026-12-25-storage-and-tape-design.md`, section 7; plan:
`docs/superpowers/plans/2026-12-25-storage-part-3-leaving-the-nas.md`; how to use it: `docs/ops/tapes.md`.

**It is off**, and `wlxsf nas switch on` is refused until a pair of real cartridges is in the record.

| Where | What |
|---|---|
| `tape/leaving.py` | `assess`: every condition of one archive, worked out now. `leave`: one pass. The switch and the releases |
| `schema/tape.py` | `NasSwitch`, `NasListing`, `NasRelease`, `NasRemoval`: histories, never written over |
| `cli/nas.py` | `wlxsf nas status`, `leave`, `switch`, `release` |
| `daemon.py::_leave_nas_stage` | A pass after scratch was freed |

**How it behaves**
- A condition that cannot be looked at is not met, and does not take a session off the list either.
- Everything is worked out again directly before the removal, after the archive was read and compared with the digest
  that is on tape.
- The index of a cartridge has removals and releases too: its format is `wlxsf-tape-index/2`. No real cartridge has the
  first.
- A cartridge of kind `folder` never counts for a deletion. The real drive (part 8) records another kind.

**Decided here, and not in the design before:** a kiosk folder's leftovers stay on the NAS, because they are tiny and
belong to no one session.

**For the next parts**
- Part 4 lists `standings`, and calls `release(..., request_id=)`.
- Parts 5 to 7 add their kinds to `KINDS` and to the tables' `kind`, each with a switch of its own.
