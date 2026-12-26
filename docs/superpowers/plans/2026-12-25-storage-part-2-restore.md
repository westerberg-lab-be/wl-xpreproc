# Storage part 2: restoring from tape

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** What is on tape comes back to its place on the NAS, whole, on a person's request, and the record says where each request stands.

**Architecture:** A request is a row, and what happens to it is a history of events, never a column written over. `tape/restore.py` asks, works out each request's state, and serves the requests that the loaded cartridge can. It reuses part 1's drive, record and checks; `run.wants` puts restores before writing.

**Tech Stack:** Python 3.13, DataJoint 2.3, MySQL, BLAKE3.

**Spec:** `docs/superpowers/specs/2026-12-25-storage-and-tape-design.md`, sections 8 and 10.

## Global Constraints

- Nothing is written over or deleted on the NAS. A damaged copy in the way is moved aside, under a name of its own, and reported.
- Files are proven against the set's digest **on the NAS**, before they get their final name.
- No person's name, no sentence and no path in any table: reasons are codes (section 10). Who asked stays with wl.works.
- A restored copy is kept two weeks (`KEEP_DAYS = 14`); its end is recorded here and acted on in part 3.
- An agent may prepare a request but does not run the command unasked (section 8): `docs/ops/tapes.md` says so.
- What failed on a cartridge is a failed check there (part 1), so that A is no copy any more and B is asked for.

## Review Focus

1. A run cut short in the middle of a restore: the next one starts it anew, and nothing half-restored has the final name.
2. The archive was made again after the request: the version asked for is not put in the newer one's place.
3. The NAS has no room: the request waits with its code and other requests go on; the cartridge is not blamed.
4. The same request twice, or two requests for one session: one restore, both answered.
5. Both copies bad: the request fails for good with a code, and `status` names the session.

---

### Task 1: The requests' tables and their states

**Files:** Modify `wl_xsavefile/schema/tape.py`, `wl_xsavefile/tape/rebuild.py` (its text: requests are on no cartridge). Create `wl_xsavefile/tape/restore.py`, `tests/tape/test_restore.py`. Modify `tests/tape/conftest.py` (cleaning).

**Interfaces — Produces:**
- `RestoreRequest`: `request_id varchar(64)` | `asked_at`, `asked_by enum('command','wl_works','job')`, `kind`, `owner`, `version` as in `TapeSet`.
- `RestoreEvent`: `-> RestoreRequest`, `happened_at datetime(6)` | `what enum('begun','restored','failed','waits')`, `code enum('','no_copy','unreadable','nas_full','overtaken','not_on_tape')`, `label = null`, `keep_until = null : datetime`.
- `ask(kind, owner, version, *, request_id=None, asked_by="command", prefix) -> str`: the request's id. The same id again returns it and adds nothing; the same id for something else raises `ValueError`.
- `states(record, prefix) -> list[State]`; `State(request_id, kind, owner, version, state, code, label, place, keep_until)`, `state` one of `waiting_for_cartridge`, `restoring`, `restored`, `failed`.

- [ ] Tests first: a request for a set with two good copies waits for the cartridge in the lab before one offsite; one whose copies are all gone is `failed`/`no_copy`; a version never put on tape is refused with `not_on_tape`; the same id twice is one row.
- [ ] Implement; `pytest tests/tape/test_restore.py` passes; commit.

### Task 2: Serving the loaded cartridge

**Files:** Modify `wl_xsavefile/tape/restore.py`, `wl_xsavefile/tape/sources.py`. Test `tests/tape/test_restore.py`.

**Interfaces — Consumes:** `run._loaded`, `run._checked`, `run._read_again`, `write.read_back`, `write.digest_of`, `write.entries_of`.
**Produces:** `sources.place_of(kind, owner, version, nas_root, nwb_shares, prefix) -> Place | None` (`Place(root, files, sentinel)`; None when this version is not the present one) and `restore_loaded(drive, nas_root, nwb_shares, *, prefix) -> RunResult`.

The order for one request: event `begun`; copy to `.wlxsf-restoring-<set_id>` beside the final place; compare with the set's digest; move what is in the way aside to `<name>.damaged-<set_id>-<n>`; rename; write the completion sentinel last; event `restored` with `keep_until`.

- [ ] Tests first, one each: an archive that is missing from the NAS comes back byte for byte, with its sentinel, and `sources` finds it proven; a damaged one is replaced and the old one is still there under its other name; a whole one is left alone and the request is answered at once; an NWB file and its description come back; Review Focus 1 to 5.
- [ ] Implement; tests pass; commit.

### Task 3: The commands

**Files:** Modify `wl_xsavefile/cli/tape.py`, `wl_xsavefile/tape/run.py` (`wants` takes the requests that wait), `wl_xsavefile/cli/main.py` (`rehydrate` names the command when the archive is not on the NAS). Tests `tests/tape/test_tape_cli.py`, `tests/cli/test_reclaim_and_rehydrate.py`.

- `wlxsf tape ask SUBJECT DATETIME [--kind archive|nwb]`, `wlxsf tape ask --kiosk ID`: the request, and which cartridge, where.
- `wlxsf tape restore` with a drive: serves what the loaded cartridge can. `write` does not.
- `wlxsf tape status` lists every request that is not done, and `next:` asks for its cartridge first.

- [ ] Tests first: from `ask` to `restore` as typed, with exit codes 0, 1 and 3 as in part 1; `rehydrate` of a session whose archive is gone prints `wlxsf tape ask`.
- [ ] Implement; tests pass; commit.

### Task 4: End to end, and the documents

**Files:** Modify `tests/cli/test_tape_end_to_end.py`, `docs/ops/tapes.md`, `docs/handoffs/2026-12-25-tape-record.md`, `wl.yaml` if a lesson was paid for. Create `docs/handoffs/2026-12-25-tape-restore.md`.

- [ ] The end-to-end test goes on: the NAS copy is deleted, asked for, restored, and `wlxsf rehydrate` brings the session back to scratch byte for byte the same.
- [ ] Documents; `wl-check`; privacy search; whole-branch review on the most capable model; one fix pass; draft pull request.
