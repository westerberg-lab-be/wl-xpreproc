# Eye Waiver Implementation Plan

> **For agentic workers:** executed natively, task by task, test first (superpowers:executing-plans). One review of the
> whole branch follows.

**Goal:** a person can publish a session without the eye data that holds it, by one recorded command.

**Architecture:** `ingest.EyeWaiver` stores each waived fault in the words it was refused in. `eye/waiver.py` says what
a session's eye faults are and which are covered. `TimingProvenance` leaves covered faults out, as it already leaves
other things out. `ingest/waive_eye.py` stores the waiver, then lands the session or works its timing out again.

**Tech Stack:** Python 3.13, DataJoint 2.3, MySQL, pytest.

**Spec:** `docs/superpowers/specs/2026-12-23-eye-waiver-design.md`

## Global Constraints

- Only the eye trackers' rows are read or excused (`EYE_SYSTEMS`), never another system's.
- A fault is covered only in the same words.
- Actor and reason are in the database and the daily report alone: never the NWB file, its description or the listing.
- `archive/` does not change: a waived tracker's files are archived, verified and counted.
- A session with no waiver gives every result it gives today.
- The repository is public: no home paths, names or usernames in committed files.
- Covering tests only, each run with `tests/schema/test_guardrails.py`. No full suite.

## Review Focus

- A waiver given while the transfer is unfinished: refused, never landed on a partial folder (Task 4).
- The command run on a relative path: the stored folder is absolute (Task 4).
- The words name the session's own folder (a disk fault does): the path is cut out before it is stored (Task 1).
- A session whose timing row says D for two reasons: the command names the one left (Task 3).
- The command killed after the waiver is stored: the report still lists the session, and a second run finishes (Tasks 3, 6).

---

### Task 1: The table and the faults

**Files:** modify `wl_xpreproc/schema/ingest.py`; create `wl_xpreproc/eye/waiver.py`; test `tests/schema/test_eye_waiver.py`.

**Produces:**
- `ingest.EyeWaiver` (Manual), key `(subject, session_datetime, system, piece, recorded_at)`, then `fault varchar(32)`,
  `words varchar(1024)`, `actor varchar(64)`, `reason varchar(512)`, `session_dir varchar(255)`. Names no parent.
- `Fault(system: str, piece: str, fault: str, words: str)`; `PIECE_REFUSED`, `TIMING_REJECTED`, `NO_RECORDING`,
  `FOLDER_UNREADABLE`.
- `piece_faults(rejected: list[dict], notes: list[dict]) -> list[Fault]`, of the eye trackers' rows alone.
- `stored_words(words: str, session_dir) -> str`: the folder's own path cut out, clipped to the column.
- `covered(session_key: dict, faults: list[Fault]) -> list[Fault]`.
- `in_force(keys: list[dict]) -> dict[(subject, session_datetime), list[dict]]`: the waivers that cover something stored
  now, read from the database and never the disk.

- [ ] Tests: `piece_faults` of an xeyes refusal, a too-short OpenIris file and a SpikeGLX rejection gives two faults;
  other words, another piece and another fault are not covered; the table's widths equal `LandedWithout`'s.
- [ ] See them fail; write the code; see them pass; commit.

### Task 2: An unreadable folder lands without its tracker

**Files:** modify `ingest/watcher.py`, `schema/eye.py::eye_system`, `schema/timebase.py::SystemTimebase.make`; test
`tests/ingest/test_waive_eye.py`.

**Produces:** `waiver.folder_refusal(session_key, session_dir) -> str | None`: why the folder is refused now, only where
a `folder_unreadable` waiver exists; both stages then read it as no data.

- [ ] Tests: with a waiver in the folder's words the scan lands the session; in other words it quarantines; its
  `SystemTimebase` row is `no_recording` although a piece could be read, and `eye_system` is None.
- [ ] See them fail; write the code; see them pass; commit.

### Task 3: The tier

**Files:** modify `schema/timebase.py`; test `tests/schema/test_eye_waiver.py`.

**Produces:**
- `eye_faults(session_key, session_dir, fits, rejected, source) -> list[Fault]` and `stored_eye_faults(session_key)`.
- `TimingProvenance.retime(key) -> tuple[str, list[str]]`: the row updated in place, its tier, and what still holds it.

- [ ] Tests: a refused, a too-short and an unfitted eye piece, and an empty tracker, are each D and then the tier of the
  same session without them; `n_rejected_segments` unchanged; a second system's rejected file still D and named; a
  piece refused in other words D again.
- [ ] See them fail; write the code; see them pass; commit.

### Task 4: The command

**Files:** create `ingest/waive_eye.py`; modify `ingest/without.py` (share its manifest checks), `cli/main.py`,
`nwb/gather.py` (`TIER_D_REFUSAL`); test `tests/ingest/test_waive_eye.py`, `tests/schema/test_eye_waiver.py`.

**Produces:** `waive_eye(session_dir, *, actor, reason, prefix, now) -> Waived(faults, outcome, tier, holds)`; raises
`without.Refused`.

- [ ] Tests: each refusal in spec section 4, `two_eye_trackers`, `xeyes_session_mismatch`, an unfinished transfer; a
  second run adds no row; a crash after the waiver is stored is finished by a second run; only the NWB row refused for
  tier D is removed.
- [ ] See them fail; write the code; see them pass; commit.

### Task 5: The NWB file

**Files:** modify `nwb/gather.py`; test `tests/schema/test_nwb_eye_waiver.py`.

- [ ] Tests, on sessions landed by the watcher: refused for D, waived, then written; the notes name the piece, the words
  and the date; no eye data, and the description says why; actor and reason are nowhere in the file or its row.
- [ ] See them fail; write the code; see them pass; commit.

### Task 6: The listing, the report, the documents

**Files:** modify `contracts/protocol.py`, `listing/entry.py`, `cli/report.py`, `docs/schemas/session_listing.json`,
`docs/ops/lab-host-protocol.md`, `docs/pending-wl-works-amendments.md`, `docs/CHECKPOINT.md`, `docs/hardware-checks.md`;
test `tests/listing/test_eye_system_listing.py`, `tests/cli/test_report.py`, `tests/schema/test_eye_waiver.py`.

- [ ] Tests: one `eye_recording_waived` flag for each waiver in force, with no name; the report's two sections; the
  exported schema is current.
- [ ] See them fail; write the code; see them pass; commit. The wl-xcamacq mentions are their own commit.
