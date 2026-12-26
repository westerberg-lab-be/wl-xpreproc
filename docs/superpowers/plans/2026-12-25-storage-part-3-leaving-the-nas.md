# Storage part 3: leaving the NAS

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A session's raw archive leaves the NAS by itself once two checked tapes hold it and every other line of the design's section 7 is met, a week after it was listed. It is built switched off.

**Architecture:** `tape/leaving.py` works out every line for one archive from the record, the database and the NAS, never from a stored verdict. A pass lists what is due, and removes at most five of what was listed for a week, through the same move-aside-then-delete as scratch. The switch, listings, releases and removals are histories in `schema/tape.py`; what decides a deletion is on every cartridge's index.

**Tech Stack:** Python 3.13, DataJoint 2.3, MySQL, BLAKE3.

**Spec:** `docs/superpowers/specs/2026-12-25-storage-and-tape-design.md`, sections 7, 8 and 10.

## Global Constraints

- **Off until a person switches it on.** No row, a lost database and a rebuild all mean off. Switching on starts the week anew for everything.
- A line whose fact is missing, unreadable or not understood is **not met**. Nothing is removed on an error.
- Only an `archive` leaves in this part. NWB files stay for good. **Kiosk leftovers stay too [my call]:** they are tiny, and belong to no one session. Video comes with parts 5 to 7, each kind with a switch of its own.
- A cartridge of kind `folder` stands in for a real one and never counts for leaving; `wlxsf tape new-pair --drive-folder` always records that kind.
- A person can release exactly three lines: `age`, `timing` (tier D) and `nwb`. A release is for one version of one session. A scratch `force` is no release.
- No person's name, no sentence and no path in any table. Reasons are codes.
- At most five a pass, the oldest recording first. A session that is refused does not hold up the others.
- An agent never runs `wlxsf nas switch` or `wlxsf nas release`: `docs/ops/tapes.md` says so.

## The lines (`CONDITIONS`, in this order)

| Name | Met when | Can be released |
|---|---|---|
| `on_nas` | the archive's sentinel is there | |
| `on_tape` | `Record.on_tape` for the recorded digest, on two cartridges that are no folders | |
| `scratch_freed` | the session is in `currently_freed`, and its kiosk folder, if it came from one, is in `KioskReclamation` | |
| `timing_resolved` | as `reclaim_conditions` has it | |
| `timing` | not tier D | yes |
| `nwb` | `_canonical_nwb` passes, and each canonical's present file is on tape | yes |
| `no_hold` | the latest `ReclamationHold` verdict is not `hold` | |
| `not_wanted` | no open `RestoreRequest` for it | |
| `age` | 30 days since the recording | yes |
| `kept` | the latest `keep_until` of its restores is past | |
| `listed` | listed 7 days ago or more, and the switch on as long | |

A session is **listed** when every line but the last three is met and those three will be within 7 days. It is unlisted as soon as that is not so.

## Review Focus

1. A hold placed, or a tape marked lost, between the listing and the removal: the removal works everything out again and refuses.
2. The archive on the NAS is not what the tape holds (made again, damaged, a file added): it is not removed, and the report names it.
3. The power goes between the move and the deletion: the record says removed, the leftover folder is named, and a restore still works.
4. The share is not mounted: the pass does nothing at all, and nothing is unlisted.
5. A session removed, restored, and due again: `kept` holds it two weeks, and it leaves a second time with a second row.

---

### Task 1: The tables, the switch, and the cartridge's index

**Files:** Modify `wl_xsavefile/schema/tape.py`, `wl_xsavefile/tape/run.py` (`_index`), `wl_xsavefile/tape/cartridge.py` (`INDEX_SCHEMA = "wlxsf-tape-index/2"`: no real cartridge has the first), `wl_xsavefile/tape/rebuild.py`, `wl_xsavefile/cli/tape.py` (`new-pair` loses `--kind`), `tests/tape/conftest.py` and `tests/cli/test_tape_end_to_end.py` (cleaning). Create `wl_xsavefile/tape/leaving.py`, `tests/tape/test_leaving.py`. Test also `tests/tape/test_rebuild.py`.

**Interfaces — Produces:**
- `NasSwitch`: `kind enum('archive')`, `changed_at datetime(6)` | `is_on tinyint`, `reason enum('person','rebuilt')`.
- `NasListing`: `kind enum('archive')`, `owner varchar(255)`, `version varchar(64)`, `happened_at datetime(6)` | `listed tinyint`.
- `NasRelease`: the same key | `line enum('age','timing','nwb')`, `released tinyint` (0: taken back), `request_id = '' varchar(64)`.
- `NasRemoval`: the same key | `n_bytes bigint unsigned`, `released = '' varchar(64)`: the lines a person had released, joined by commas; '' is age alone.
- `leaving.switch(kind, on, *, reason="person", prefix) -> None`, `leaving.on_since(kind, *, prefix) -> datetime | None` (None: off).
- The index gains `removals` and `releases`, rows with moments as text. `rebuild` enters both and switches every kind off.

- [ ] Tests first: no row is off; on gives since when; on twice keeps the first moment; the index holds removals and releases, and a rebuild into an empty database has them back and is off although it was on before.
- [ ] Implement; `pytest tests/tape tests/schema/test_guardrails.py` passes; commit.

### Task 2: The lines

**Files:** Modify `wl_xsavefile/tape/leaving.py`, `wl_xsavefile/tape/sources.py` (`_nwb_files(..., keys=None)`: only these activations). Test `tests/tape/test_leaving.py`.

**Interfaces — Produces:**
- `Line(name, met, detail, from_=None)`: `detail` is the code's own words, `from_` the day a line of time will be met.
- `Leaving(key, owner, version, recorded_at, lines, released)`, with `.blocks -> list[str]` (not met and not released) and `.leaves_on -> datetime | None` (None while anything but time blocks).
- `assess(row: dict, facts: Facts) -> Leaving` for one `ArchiveArtifact` row; `Facts.read(nas_root, nwb_shares, now, prefix)` holds what is the same for all of a pass.
- `release(owner, version, line, *, released=True, request_id="", prefix)`; any other line raises `ValueError`.

- [ ] Tests first: one session that meets every line; then **each line alone blocks**, one test each, parametrized; each of the three released passes and no other can be; a release of an older version does not count; a scratch `force` does not count; a folder's cartridge does not count.
- [ ] Implement; tests pass; commit.

### Task 3: The pass

**Files:** Modify `wl_xsavefile/tape/leaving.py`. Test `tests/tape/test_leaving.py`.

**Interfaces — Consumes:** `archive.scratch.remove_through_staging`, `refuse_leftovers`; `archive.stage.share_unreachable`; `archive.proof.prove_artifact`.
**Produces:** `leave(nas_root, nwb_shares, *, now=None, limit=PER_PASS, prefix) -> Pass`; `Pass(listed, unlisted, removed, problems)`, lists of lines.

The order for one removal: `assess` again with facts read anew; the path is inside the share and no link; no leftover folder; `prove_artifact` against the recorded digest, which is the tapes' too, so that it is the very version on tape; then `remove_through_staging`, its record step looking once more at the hold, the switch and the files' sizes and times.

- [ ] Tests first: listed, and not removed for a week; removed after it, with its row, and nothing else in the folder touched; switched off it lists and removes nothing; on for less than a week removes nothing; six due, five go, the oldest first; one refused does not hold up the rest; Review Focus 1 to 5.
- [ ] Implement; tests pass; commit.

### Task 4: The commands

**Files:** Create `wl_xsavefile/cli/nas.py`. Modify `wl_xsavefile/cli/main.py`. Test `tests/tape/test_nas_cli.py`.

- `wlxsf nas status`: on or off since when; what leaves in the coming week and on which day; what is more than a week over its age and stays, with the lines that keep it.
- `wlxsf nas switch on|off`; `on` needs `--confirm on`, and is refused while no pair of real cartridges is in the record.
- `wlxsf nas release SUBJECT START --line age|timing|nwb [--take-back]`, for the version recorded now.
- `wlxsf nas leave`: one pass by hand. Exit codes as `wlxsf tape`.

- [ ] Tests first, as typed; implement; tests pass; commit.

### Task 5: The daemon and the daily report

**Files:** Modify `wl_xsavefile/daemon.py`, `wl_xsavefile/cli/main.py` (what it prints), `wl_xsavefile/cli/report.py`. Tests `tests/daemon`' and `tests/cli`' files for each.

- The daemon runs `leave` after `_auto_reclaim_stage` when it has `nas_root`; an error is a line, never an exception out of the pass. It reads nothing while the record has no cartridge.
- The report: `## Leaving the NAS`: off, or what left in the last day, what leaves in the coming week with its day, and what is stuck with its lines. While no cartridge is recorded it is the one line "off".
- `## Sessions whose rig may clear its copy` keeps a session that left the NAS while two good tapes hold it.

- [ ] Tests first; implement; tests pass; commit.

### Task 6: End to end, and the documents

- [ ] `tests/cli/test_tape_end_to_end.py`: archived, on two tapes, freed from scratch, listed, a week later gone from the NAS, asked for, restored, rehydrated, byte for byte the same.
- [ ] `docs/ops/tapes.md`, `docs/handoffs/2026-12-25-leaving-the-nas.md`, the design's section 7 (kiosk leftovers stay; folders never count), `wl.yaml`; `wl-check`; privacy search; whole-branch review on the most capable model; one fix pass; draft pull request.
