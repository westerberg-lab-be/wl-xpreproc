# Storage Part 1: The Tape Record, Writing and Checking — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `wlxsf tape write` puts every verified archive and published NWB file on a pair of cartridges, reads each back,
and records it, against a drive made of folders.

**Architecture:** A new package `wl_xsavefile/tape/`. `sets.py` says what waits; `drive.py` is the one interface that
touches a cartridge, with a folder drive; `cartridge.py` holds a cartridge's label and index; `write.py` writes and
checks; `rebuild.py` makes the tables again. Tables are in a new `wl_xsavefile/schema/tape.py`. Nothing here deletes
from the NAS or reads the video setting: those are parts 3 and 7.

**Tech Stack:** Python 3.13, DataJoint 2.3 / MySQL, BLAKE3, pytest. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-25-storage-and-tape-design.md`, sections 6, 10, 13 and 14 (part 1).

## Global Constraints

- **Nothing on the NAS or scratch is changed or deleted by any code in this plan.**
- **Two copies:** cartridges come in pairs, sides `A` and `B`, labels `WL0001A` and `WL0001B`. One pair is open at a time.
- **A set is never split across pairs.** One larger than an empty cartridge is refused by name, and the others go on.
- **A copy counts only after** the cartridge was unmounted, mounted again, and every file read and compared by BLAKE3.
- **A copy is of one exact version**, named by its digest. No tape table references `ArchiveArtifact` or `NwbPlacement`:
  both rows are replaced by a new version, and deleting one must not take the tape's record with it.
- **An unknown or foreign cartridge is never written.** So is one whose label and partner disagree with the record.
- **No person's name** in any table, index or message. Reasons and places are codes, never free text: what is on a cartridge
  cannot be cleaned.
- **No stored verdict** ("on tape", "safe"): computed from the rows, as `schema/archive.py` says.
- `tests/schema/test_guardrails.py` is in every task's covering run. Database tests set `TC_MAX_TRIES=600`.
- `wlxsf tape-manifest` stays until part 8 brings the real drive.

## Review Focus

1. **The power goes between writing files and writing the index.** The next run neither trusts the half-written set nor
   writes over it: it writes the set again under a new number (Task 4).
2. **Side A written, side B never.** The set still waits, for B, on the same pair, even if the pair has filled since
   (Task 5).
3. **The archive is replaced between A and B** (a correction). A holds version 1. B must not get version 2 and be called
   A's partner: version 2 is a new set, and version 1 is recorded as overtaken (Task 5).
4. **The NAS copy is damaged before it is written.** It is refused before a byte goes to tape (Task 4).
5. **A cartridge of another pair, or the wrong side, is loaded.** The command names the one it wants and writes nothing
   (Task 6).

---

### Task 1: The tables

**Files:**
- Create: `wl_xsavefile/schema/tape.py`
- Modify: `wl_xsavefile/cli/main.py` and `wl_xsavefile/daemon.py`, only where the list of schemas to activate is written
- Test: `tests/schema/test_tape_tables.py`

**Interfaces (produces):** `activate(prefix)` as `schema/archive.py::activate`, binding `{prefix}tape`, and `dj.Manual`
tables:

| Table | Key | Other columns |
|---|---|---|
| `Cartridge` | `label : char(7)` | `pair : int unsigned`, `side : enum('A','B','C','D','E','F')`, `kind : varchar(16)`, `capacity_bytes : bigint unsigned`, `made_at : datetime`, `ours : tinyint` |
| `CartridgeChange` | `-> Cartridge`, `changed_at : datetime(6)` | `state : enum('open','full','lost','damaged','retired')`, `place : enum('lab','offsite','elsewhere')`, `reason : enum('made','no_room','moved','missing','found','unreadable','replaced','worn')`, `request_id = '' : varchar(64)` |
| `TapeSet` | `set_id : int unsigned auto_increment` | `kind : enum('archive','kiosk_leftovers','nwb')`, `owner : varchar(255)`, `version : varchar(64)`, `digest : varchar(64)`, `n_bytes : bigint unsigned`, `n_files : int unsigned`, `pair : int unsigned`, `chosen_at : datetime` |
| `TapeSet.File` (part) | `-> master`, `relative_path : varchar(512)` | `n_bytes : bigint unsigned`, `blake3 : char(64)` |
| `TapeCopy` | `-> TapeSet`, `-> Cartridge`, `attempt : tinyint unsigned` | `written_at : datetime`, `folder : varchar(64)` |
| `TapeCheck` | `-> TapeCopy`, `checked_at : datetime(6)` | `good : tinyint`, `reason = '' : varchar(255)` (which file and what was wrong, written by the code only) |

`owner` is `subject @ session_datetime` for an archive, the kiosk folder's session id for its leftovers, and the
activation's four key values joined by `/` for an NWB file. It is text, not a foreign key, for the constraint above.

- [ ] **Failing tests:** each table is made; `CartridgeChange` with a sentence for its `reason` is refused; deleting an
  `ArchiveArtifact` row leaves a `TapeSet` for the same owner in place; the schema sweep in `test_guardrails.py` finds
  `wl_xsavefile.schema.tape`.
- [ ] **Run:** `pytest tests/schema/test_tape_tables.py tests/schema/test_guardrails.py -q`. Expected: fails, no module.
- [ ] **Implement**, run again (passes), commit `feat(tape): the tables for cartridges, sets, copies and checks`.

### Task 2: The drive, and the folder drive

**Files:** Create `wl_xsavefile/tape/__init__.py`, `wl_xsavefile/tape/drive.py`. Test: `tests/tape/test_drive.py`.

**Interfaces (produces):**
```python
class DriveError(Exception): ...          # its text says what a person should do
class NoCartridge(DriveError): ...

class Drive(Protocol):
    def mount(self) -> Path: ...          # the loaded cartridge's folder; NoCartridge when none
    def unmount(self) -> None: ...        # everything written is on the medium after this
    def free_bytes(self) -> int: ...      # mounted only
    def capacity_bytes(self) -> int: ...

class FolderDrive:                        # a shelf of folders, one of them "loaded"
    def __init__(self, shelf: Path, capacity_bytes: int): ...
    def load(self, name: str) -> None: ...        # what a person's hands do
    def eject(self) -> None: ...
```
`FolderDrive.free_bytes` counts what lies in the folder, deleted files included, as tape does: it keeps a high-water
count in `<shelf>/.state.json`. `mount` hands out a new path each time (a link made anew), so that a handle kept across
an unmount fails in tests.

- [ ] **Failing tests:** `test_an_empty_drive_says_so`; `test_a_path_kept_across_an_unmount_no_longer_works`;
  `test_deleting_a_file_gives_no_room_back`; `test_writing_past_the_capacity_fails`, through a helper
  `FolderDrive.charge(n_bytes)` that raises `OSError(errno.ENOSPC)` and that Task 4's copying calls.
- [ ] **Implement, run, commit** `feat(tape): the drive's interface, and one made of folders`.

### Task 3: A cartridge's label and index

**Files:** Create `wl_xsavefile/tape/cartridge.py`. Test: `tests/tape/test_cartridge.py`.

**Interfaces:**
- Consumes: a mounted folder (`Path`).
- Produces:
```python
LABEL_NAME = "wlxsf-cartridge.json"; INDEX_DIR = "index"; SETS_DIR = "sets"

@dataclass(frozen=True, slots=True)
class Label: label: str; pair: int; side: str; partner: str; made_at: str

def label_for(pair: int, side: str) -> Label          # WL0001A; pair 1 to 9999, else ValueError
def read_label(root: Path) -> Label | None            # None: blank (no entry at all). Foreign: raises ForeignCartridge
def write_label(root: Path, label: Label) -> None     # refuses unless blank
def write_index(root: Path, index: dict) -> Path      # index/<8 digits>.json, always the next number, never over one
def latest_index(root: Path) -> dict | None           # the highest-numbered that parses and whose own digest holds
```
The index is JSON: `{"schema": "wlxsf-tape-index/1", "label", "written_at", "sets": [...], "elsewhere": [...],
"changes": [...], "blake3"}`. `sets` lists this cartridge's with every file and its checksum; `elsewhere` the same for
earlier cartridges; `changes` every `CartridgeChange`. `blake3` is over the canonical JSON of the rest. Later parts add
deletions and video settings as further keys, and a reader ignores a key it does not know.

- [ ] **Failing tests:** the round trip of a label; a folder with any other file and no label raises `ForeignCartridge`;
  writing a label over one is refused; a truncated newest index falls back to the one before it, and a changed byte in it
  does too; `label_for(10000, "A")` raises.
- [ ] **Implement, run, commit** `feat(tape): what a cartridge says about itself`.

### Task 4: Writing one set, and reading it back

**Files:** Create `wl_xsavefile/tape/write.py`. Test: `tests/tape/test_write.py`.

**Interfaces:**
- Consumes: Tasks 2 and 3; `archive/store.py::manifest_digest`; `archive/proof.py::prove_artifact`;
  `nwb/publish.py::mismatches` and `description_path`.
- Produces:
```python
@dataclass(frozen=True, slots=True)
class Source:
    kind: str; owner: str; version: str
    root: Path                       # the store's folder, or the folder an NWB file lies in
    files: tuple[str, ...] | None    # None: every file under root but the archive's sentinel
    prove: Callable[[], str | None]  # None when proven, else the reason

@dataclass(frozen=True, slots=True)
class FileEntry: relative_path: str; n_bytes: int; blake3: str

class SourceNotProven(Exception): ...
def entries_of(source: Source) -> tuple[FileEntry, ...]                       # sorted by path
def digest_of(entries: Iterable[FileEntry]) -> str     # equals manifest_digest() for the same tree
def write_set(drive, source, entries, folder: str) -> None     # sets/<folder>/<relative_path>
def check_set(drive, folder: str, entries) -> str | None       # None when every file is there, whole, and nothing else
```
`write_set` proves the source first, copies to `sets/.writing-<folder>`, comparing each file's BLAKE3 as it is read with
its entry, then renames. `check_set` unmounts and mounts before it reads. A folder is `<set_id>-<attempt>`, so a failed or
half-written one is never reused.

- [ ] **Failing tests:**
  - `digest_of(entries_of(source))` equals `manifest_digest(store, exclude={SENTINEL_NAME})` for a real small store;
  - a store with one byte changed raises `SourceNotProven`, and the cartridge holds no `sets/` entry;
  - a file that changes between `entries_of` and the copy fails the write, and `.writing-` is left, never the final name;
  - `check_set` names a missing file, an extra file, a changed byte and a short file, one test each;
  - `check_set` reads through a fresh mount: a drive whose `unmount` drops the last file (a test drive) is caught;
  - a full cartridge partway raises `OSError`, and the final name does not exist.
- [ ] **Implement, run, commit** `feat(tape): a set written to a cartridge and read back`.

### Task 5: What waits, and on which pair

**Files:** Create `wl_xsavefile/tape/sets.py`. Test: `tests/tape/test_sets.py`.

**Interfaces:**
- Consumes: the tables; `cli/report.py::_verified_archives` and `_verified_leftover_archives` (None without a NAS root:
  passed on, never an empty list); `nwb/publish.py::placement_history` for published files, leaving out any with an
  `NwbCorrecting` row.
- Produces:
```python
def sources(prefix, nas_root, nwb_shares: dict[str, Path]) -> list[Source] | None   # oldest recording first
def copies(set_id: int) -> dict[str, bool]      # side -> whether its latest attempt's latest check is good
def on_tape(kind, owner, version) -> bool       # both sides good, and both cartridges' latest state open or full
def next_for(pair: int, side: str, free_bytes: int, sources) -> list[tuple[int, Source]]   # what to write now
def choose_pair(n_bytes: int) -> int | None     # the open pair if the set fits BOTH sides, else None: a new pair is due
```
Room on a pair is counted from the record, for the side with less: `capacity_bytes` less 2% for the medium's own use,
less every attempt written. A set is chosen onto a pair once (`TapeSet`), and that never changes. A waiting set that does
not fit closes the pair (`CartridgeChange` `full` for both, reason `no_room`) only when no smaller waiting set
fits either.

- [ ] **Failing tests:** a new version of the same owner is a new set, and `on_tape` is False until both sides have it; A
  good and B missing waits for B, also after the pair was closed as full; A good and B bad gives B a second attempt; a
  cartridge marked `lost` makes `on_tape` False for all it holds; a set larger than an empty cartridge is left out and
  named; None from the archive's check is None here; the oldest recording goes first; a session whose archive was replaced
  after side A gives a new set, and the old one no longer waits.
- [ ] **Implement, run, commit** `feat(tape): what waits for tape, and which pair takes it`.

### Task 6: The command

**Files:** Create `wl_xsavefile/tape/run.py`. Modify `wl_xsavefile/cli/main.py`. Test: `tests/tape/test_tape_run.py`,
`tests/cli/test_tape_cli.py`.

**Interfaces (produces):**
- `wlxsf tape new-pair --drive-folder DIR --capacity-bytes N`: labels the blank cartridge that is loaded as the next pair's A,
  and asks for its B. Run again with a blank one loaded, it labels the B.
- `wlxsf tape write --nas-root P --nwb-share NAME=PATH ...`: writes and checks all that waits for the loaded cartridge, then
  writes its index, then the records. One at a time on a machine, by a lock file as the behavior job's.
- `wlxsf tape status`: what waits, how much, which cartridge to load, every pair with its room and place.
- `wlxsf tape mark LABEL STATE --reason CODE [--place CODE]`, the codes of Task 1.
- `tape/run.py::write_loaded(drive, prefix, nas_root, nwb_shares, now) -> RunResult(written, failed, wants: str | None)`.

Exit codes: 0 done or nothing waits; 1 a set failed its proof or check, named; 3 another cartridge is wanted, named.
Order for each set: `TapeSet` with its files (if new), write, check, then `TapeCopy` and `TapeCheck` in one transaction. The
index is written after the last set and also counts as unwritten until it reads back.

- [ ] **Failing tests:** a session, a kiosk folder's leftovers and an NWB file go to A, then to B, and `on_tape` is True for
  each only then; the wrong side, another pair's cartridge, a blank one and a foreign one each write nothing, exit 3 (the
  foreign one 1) and name what is wanted; a run killed after `write_set` and before the records (raise in a wrapped
  drive) leaves a run after it that writes the set under a new attempt and ends good; a failed check records `good = 0`, exits
  1, and the next run tries again; with nothing waiting, exit 0 and the cartridge is untouched; `--nas-root` missing says
  "not checked".
- [ ] **Implement, run with** `pytest tests/tape tests/cli/test_tape_cli.py tests/cli/test_archive_cli.py tests/schema/test_guardrails.py -q`,
  commit `feat(tape): wlxsf tape writes, checks and says which cartridge it needs`.

### Task 7: The record from cartridges, and a new partner

**Files:** Create `wl_xsavefile/tape/rebuild.py`. Modify `wl_xsavefile/cli/main.py`, `wl_xsavefile/tape/run.py`. Test:
`tests/tape/test_rebuild.py`.

**Interfaces (produces):**
- `wlxsf tape rebuild`: reads the loaded cartridge's latest index into empty tables. Into tables with rows it adds what is
  missing, and refuses, changing nothing, when a row it holds disagrees. It says that part 3's switch must be looked at; part 3
  makes a rebuild turn that switch off.
- `wlxsf tape copy LABEL`: with `LABEL` loaded and then a blank one, makes LABEL's new partner; the old partner must be marked
  `lost`, `damaged` or `retired` first. With one drive, the sets pass through a staging folder (`--staging DIR`), one at a time,
  each checked there against its checksums. The new cartridge takes the old label with a letter after it (`WL0001A` becomes
  `WL0001C`, then `D`), so that two cartridges never carry one label.

- [ ] Sides C to F are in Task 1's table for this; "both sides good" becomes "two good copies on two
  cartridges in a good state".
- [ ] **Failing tests:** tables dropped and rebuilt from the last cartridge of each pair equal the ones before, row for row,
  `TapeCheck` included; a disagreeing digest refuses and changes nothing; an index of an unknown schema version refuses;
  a copy made after A was marked lost brings `on_tape` back; copying from a cartridge with a bad file refuses that set and
  names it.
- [ ] **Implement, run, commit** `feat(tape): the record rebuilt from cartridges, and a lost cartridge replaced`.

### Task 8: End to end, and the documents

**Files:** Test: `tests/tape/test_end_to_end.py`. Modify: `docs/ops/lab-host-protocol.md`, `docs/CHECKPOINT.md`,
`wl.yaml` (`status`), `docs/learnings.md` if a lesson was paid for. Create: `docs/handoffs/2026-12-25-tape-record.md`.

- [ ] **Failing test:** a synthetic session through landing, `archive_session` and publishing, then both sides, then every
  file read off each folder cartridge **without this package's code** (`shutil`, `blake3`) equals the NAS copy; then with
  `drive.charge` failing at each of its calls in turn, no run ever makes `on_tape` True for a set that is not whole on both.
- [ ] **Run** the covering tests, `wl-check`, and a privacy search of the new files. Commit
  `docs(tape): how to write tapes, and where the storage work stands`.
- [ ] **Whole-branch review** on the most capable model, one fix pass, then a draft pull request for the full run on GitHub.
