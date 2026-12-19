# Reading wl-xeyes' eye files: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A session holding `<session>/xeyes/` is landed, verified, archived, timed, calibrated, detected and published like an OpenIris session, at 500 and 1000 images a second, while every OpenIris result stays as it is.

**Architecture:** `xeyes` becomes the sixth member of `SYSTEMS`. A new reader, `eye/xeyes.py`, reads `live.bin` by column name from `live.json` and cuts each recording into pieces, one per value of `restarts`. Both trackers feed one `EyePiece` interface (`eye/piece.py`), which the calibration, validity, detection, main sequence and NWB stages read instead of the literal `"ohdpi"`. The barcode places every piece. wl-xeyes' promised `mid_ns` is a published cross-check, not a tier input. The database's `system` enums are widened by a proven migration before any of it.

**Tech Stack:** Python 3.11 and 3.13, DataJoint 2.x on MySQL 8.0 (testcontainers in tests), numpy memmap, pynwb, BLAKE3, `wl_sync.barcode`.

**Spec:** `docs/superpowers/specs/2026-12-19-xeyes-reader-design.md`. Cited below as "spec §n". wl-xeyes is cited at its `main` 176af7ced526856ef5a28cbd8c8d86a5fcfc27ce: `X:` is its `docs/contracts/xeyes-files.md`, `P:` is its `wl_xeyes/files.py`.

## Gates

- **Base.** Branch `feat/xeyes-reader` from `main` at the time of starting (321ade0 or later).
- **Sent before Task 1, not by a task.** The reply to wl-xeyes for version 1 (spec §11) and the design's asks (spec §7.1 `camera_ns`, §8 wl-xcon's map, §13 the version-1 goldens) go through Xcon. The controller sends them.
- **Task 1, step 6** needs a schema-only dump of the production database, or leave to make one. Ask the user with the question dialog.
- **Task 12, step 1** needs the Andersson reference set (`WLXPP_ANDERSSON_DATA`).
- **Task 14** takes the next free NWB layout. Eye maps (`feat/eye-maps-per-rerun`) holds 3 on its unmerged branch. Whichever of the two merges second renumbers its layout and re-freezes its cases.
- **Task 17 waits on wl-xeyes** re-making its goldens at version 1. The branch does not merge before Task 17 is done (spec §6, "the format version").

## Global Constraints

- The repository is public: no home paths, people's names or usernames in committed files, fixtures included. Read every copied fixture through before committing it.
- Both interpreters, 3.11 and 3.13.
- The OpenIris reference recording (`WLXPP_OHDPI_REFERENCE`) gives every result it gives today. Every frozen NWB case under `docs/fixtures/nwb/v1/` and `v2/` still reads and rebuilds (`tests/schema/test_nwb_frozen_rebuild.py`, `tests/nwb/test_frozen_files.py`).
- `tests/schema/test_guardrails.py` is in every task's covering run.
- During a task, run only that task's targeted tests on 3.11, plus the guardrails. The full suite runs on both interpreters with every reference set (`WLXPP_OHDPI_REFERENCE`, `WLXPP_NSLR_REFERENCE`, `WLXPP_BMD_REFERENCE`, `WLXPP_BMD_BOOST_INCLUDE`, `WLXPP_ANDERSSON_DATA`) twice:
  - once in Task 16, as the final review's gate;
  - once after Task 17, because Task 17 changes the fixtures and the accepted version. That run gates the merge.
- **wl-xeyes' goldens are tested as wl-xeyes wrote them, never edited to fit** (spec §12). Never write a synthetic stand-in for a golden that does not exist yet.
  - Our synthetic writer (Task 6) writes one recording, `restarts` 0, no `absent`, no header barcode of 2, no `session_over`. These are things version 0's goldens already prove we read.
  - Every test that needs an `absent`, a `restarts` above 0, a header barcode of 2, a `session_over`, or two pieces of 2 s or more with a barcode is written now and gated by `waits_on_v1(feature)` (Task 2). Task 17 un-gates it.
- Columns are read by name from `live.json`, never by fixed offsets (spec §3, anti-goals).
- Memory: `live.bin` is opened with `np.memmap`, and only the named columns are taken. It is never held decoded whole (spec §12).
- Commits end with exactly these two lines:
  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: https://claude.ai/code/session_01HzkMmyRJjEdUVX8QLBwJom
  ```
- A lesson paid for goes into `docs/learnings.md` and into `wl.yaml`'s `learnings:` entry's `what:`, in the same commit. Run `wl-check` after any `wl.yaml` change. Quote an all-digit SHA in `wl.yaml`.
- `git add` files by name. Never add `.superpowers/`.

## Review Focus

1. **A late image whose `camera_ns` is half a period off for one image.** wl-xeyes' goldens put the late image's exposure 1.5 periods after the row before it and 0.5 periods before the row after it. A shift that returns within 5 images is jitter (spec §15.1). A reasonable person expects no hole and no refusal. Test: `test_the_goldens_late_image_is_no_hole` (Task 3).
2. **An `xeyes/` folder that holds nothing.** For example, a `recordings.json` with only `empty` and `missing` entries, beside an OpenIris folder with data. This is not two eye trackers, and not an unreadable session. Test: `test_an_xeyes_folder_with_only_empty_recordings_is_not_a_second_tracker` (Task 5).
3. **A validity run or a detected event at the boundary between two pieces.** None may cross it. Test: `test_no_run_or_event_crosses_a_piece_boundary` (Task 13).
4. **A literal `"ohdpi"` coming back into the code.** Every eye stage asks the session's eye system. Every other site names `OPENIRIS_SYSTEM` (Task 1). Test: `test_no_eye_stage_names_ohdpi` (Task 10). It allows the literal in `contracts/paths.py` only.
5. **A golden `.bin` file kept out of git.** `.gitignore` ignores `*.bin`, so `live.bin` and `exchanges.bin` would be left out of the commit without a word, as the frozen `.nwb` files once were (`docs/learnings.md`). Test: `test_every_xeyes_fixture_file_is_committed` (Task 2).

---

### Task 1: The database accepts `xeyes`: a proven enum migration

Spec §6: "the database migration is the largest single risk". `system` is in `core.AcquisitionSystem`'s primary key (`schema/core.py:595-602`) and is copied by foreign key into every table below it. `ingest.LandedWithout.system` (`schema/ingest.py:140,155`) and `ingest.Quarantine.reason` (`schema/ingest.py:74,85`) are enums too. The database is widened first, so it accepts `xeyes` before any code writes it. `SYSTEMS` itself gains `xeyes` in Task 4, when `EXTRACTORS` and `find_recordings` can serve it.

**Files:**
- Modify:
  - `wl_xpreproc/contracts/paths.py` (add `SCHEMA_SYSTEMS` and the eye-system constants)
  - `wl_xpreproc/schema/core.py:26` (`_SYSTEM_ENUM` from `SCHEMA_SYSTEMS`)
  - `wl_xpreproc/schema/ingest.py` (`_WAIVABLE_ENUM` from `SCHEMA_SYSTEMS`; three reasons added to `QUARANTINE_REASONS`)
  - `wl_xpreproc/daemon.py` (`run_once` calls the guard)
  - `wl_xpreproc/ingest/watcher.py` (`scan_once` calls the guard)
  - `wl_xpreproc/cli/main.py` (`schemas widen-systems`)
  - `tests/schema/test_core.py:184-199` (the enum matches `SCHEMA_SYSTEMS`)
- Create: `wl_xpreproc/schema/systems_enum.py`
- Test: `tests/schema/test_systems_enum.py`

**Interfaces:**
- Produces:
  - The eye-system constants, in `contracts/paths.py`, defined above `SYSTEMS`. Every later task names a tracker by these, never by the string:
    - `OPENIRIS_SYSTEM = "ohdpi"`;
    - `XEYES_SYSTEM = "xeyes"`;
    - `EYE_SYSTEMS: tuple[str, ...] = (OPENIRIS_SYSTEM, XEYES_SYSTEM)`.

    `SYSTEMS` itself names `OPENIRIS_SYSTEM` in place of `"ohdpi"`. Its value does not change. `contracts/paths.py` is the one file where the string `"ohdpi"` is written (Task 10's guardrail).
  - `contracts.paths.SCHEMA_SYSTEMS: tuple[str, ...] = (*SYSTEMS, XEYES_SYSTEM)`. Task 4 deletes it once `SYSTEMS` ends in `XEYES_SYSTEM`, so the enum's order does not change.
  - Three new `QUARANTINE_REASONS`, each with a comment saying why, in the module's style:
    - `"two_eye_trackers"`;
    - `"xeyes_unreadable"`;
    - `"xeyes_session_mismatch"`.
  - `@dataclass(frozen=True) class Widening: table: str; column: str; live: str; declared: str`. `table` is the backtick-quoted `` `db`.`tbl` ``.
  - `systems_enum.behind(prefix: str) -> list[Widening]`. It reads `information_schema.COLUMNS` under `prefix`:
    - every enum column named `system`, declared as `_SYSTEM_ENUM`, except `` `{prefix}ingest`.`landed_without` ``, which is declared as `_WAIVABLE_ENUM`;
    - `` `{prefix}ingest`.`quarantine` ``.`reason`, declared as `_REASON_ENUM`.

    It lists each column whose live type differs from its declared type, or whose COMMENT's `:enum(...):` names other members. Where the live enum has a member the declared one lacks, it raises `ValueError`, because this code never narrows.
  - `systems_enum.statements(prefix: str) -> list[str]` returns:
    - `SET FOREIGN_KEY_CHECKS=0`;
    - one `ALTER TABLE ... MODIFY COLUMN` per `Widening`. Each keeps the column's nullability and default as `information_schema` states them. Each **rewrites the column's COMMENT** with the new members:
      - DataJoint keeps a core type's declared type in the comment, as `:enum(...):<the attribute's own comment>`, and a foreign-key child copies its parent's comment;
      - a comment kept as it stands would go on naming main's members;
      - so write `:enum(<declared members>):` followed by the text after the old comment's second colon, each quote doubled inside the SQL literal, as `schema/detect.py:1246-1252` (`_label_statement`) does;
    - `SET FOREIGN_KEY_CHECKS=1`.
  - `systems_enum.widen(prefix: str) -> int` runs `statements(prefix)` in order on `dj.conn()`, one connection, and returns how many columns it widened.
  - `systems_enum.require_widened(prefix: str) -> None` raises `SchemaBehind(RuntimeError)` when `behind(prefix)` is not empty. The message names:
    - every statement;
    - the command `wlxpp schemas widen-systems --prefix <prefix> --apply`;
    - "then restart every process that holds the pipeline open: DataJoint reads a table's columns once per process".
  - `run_once` and `scan_once` call `require_widened(prefix)` first.
  - The CLI: `wlxpp schemas widen-systems --prefix P` prints the statements and exits 0, or prints "nothing to widen". With `--apply`, it runs them and prints the count.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_fresh_database_is_not_behind(core_and_ingest, prefix):
    assert systems_enum.behind(prefix) == []

def test_a_copy_of_mains_schema_is_widened_to_what_datajoint_declares(dj_conn, prefix):
    # Copy every table under `prefix` into `w0_*` by SHOW CREATE TABLE, with the
    # schema names replaced and FOREIGN_KEY_CHECKS=0, so the foreign keys come
    # too. Narrow the copies to main's shape: each `system` enum to main's five
    # SYSTEMS (and xcon on landed_without), and `reason` to main's eight, each
    # with main's COMMENT `:enum(<main's members>):<own comment>`, as main's
    # DataJoint declared it, so the copy holds main's stale comments.
    # Insert one Quarantine, one LandedWithout and one AcquisitionSystem row
    # (with its Session parents, as tests/schema/test_core.py inserts them).
    before = systems_enum.behind("w0_")
    assert {w.column for w in before} == {"system", "reason"}
    assert systems_enum.widen("w0_") == len(before)
    assert systems_enum.behind("w0_") == []
    for table in tables_under(prefix):       # the COMMENTs included: each names the new members
        assert create_statement(table, prefix) == create_statement(table.replace(prefix, "w0_"), "w0_")
    assert rows_inserted_before_are_all_there()
    insert_acquisition_system("w0_", system="xeyes")   # takes, and is read back

def test_a_database_with_a_member_this_code_lacks_is_refused(...):   # narrowing raises ValueError

def test_run_once_refuses_a_database_behind_and_names_the_command(monkeypatch, prefix):
    monkeypatch.setattr(systems_enum, "behind", lambda p: [Widening("`x`.`y`", "system", "enum('a')", "enum('a','b')")])
    with pytest.raises(systems_enum.SchemaBehind, match="widen-systems --prefix"):
        daemon.run_once(prefix=prefix)

def test_scan_once_refuses_a_database_behind(...): ...          # same, through watcher.scan_once

def test_the_cli_prints_and_applies(capsys, ...): ...           # exit 0; "nothing to widen" on the suite's prefix
```

Name the helpers `tables_under`, `create_statement` (which normalises the schema prefix and `AUTO_INCREMENT=`) and `insert_acquisition_system` inside the test file. Drop the `w0_*` databases in a `finally`.

- [ ] **Step 2: Run them and watch them fail.** Run `python -m pytest tests/schema/test_systems_enum.py tests/schema/test_guardrails.py -q`. Expect `ModuleNotFoundError: wl_xpreproc.schema.systems_enum`.

- [ ] **Step 3: Implement `systems_enum.py`, `SCHEMA_SYSTEMS`, the reasons, the guard calls and the CLI, as named.**
  - If MySQL refuses a `MODIFY` on a key-copied column with checks off (error 3780), the statements change for that column:
    - drop each foreign key that names it;
    - modify the column;
    - re-add the foreign key exactly as `SHOW CREATE TABLE` stated it.

    The copy test decides which form ships.
  - `_REASON_ENUM` stays sorted, so the new reasons sit mid-list. That is an ordinary `ALTER`, as `test_a_copy_of_mains_schema...` proves.

- [ ] **Step 4: Run the tests and watch them pass.** Run them with `tests/schema/test_core.py tests/ingest/test_watcher.py tests/schema/test_daemon.py`.

- [ ] **Step 5: Commit** as `feat(schema): the system enums take xeyes, by a migration proven on a copy of main's schema`.

- [ ] **Step 6: Prove it on the live schema.**
  - Ask the user, with the question dialog, for a schema-only dump of the production databases (`mysqldump --no-data` of every `<prefix>*` database), or for leave to make one.
  - Restore the dump into a local MySQL 8.0 container.
  - Run `wlxpp schemas widen-systems --prefix <prefix>`, then the same with `--apply`, then without it again. Expect: the statements, then the count, then "nothing to widen".
  - Record the counts and the MySQL version in the task's report. Commit nothing from the dump.

---

### Task 2: wl-xeyes' version-0 goldens, as fixtures

**Files:**
- Create:
  - `tests/fixtures/xeyes/v0/files/{1000,500,killed}/xeyes/...`, `tests/fixtures/xeyes/v0/files/what.json`;
  - `tests/fixtures/xeyes/v0/deeper/xeyes/...`, `tests/fixtures/xeyes/v0/deeper/what.json`.

  These are wl-xeyes' `tests/golden/files-v1/` and `tests/golden/deeper-v1/` at 176af7ced526856ef5a28cbd8c8d86a5fcfc27ce, byte for byte. The `storage/` folders are left out: nothing here reads video or patches (spec §3, non-goals).
- Create:
  - `tests/fixtures/xeyes/PROVENANCE.md`, in the shape of `tests/fixtures/xcon/PROVENANCE.md`;
  - `tests/xeyes_goldens.py`.
- Modify:
  - `.gitignore` (`!tests/fixtures/xeyes/**/*.bin`);
  - `wl.yaml` (`consumes:` gains `xeyes-files`).
- Test: `tests/test_xeyes_fixtures.py`

**Interfaces:**
- Produces, in `tests/xeyes_goldens.py`:
  - `XEYES_FIXTURES = Path(__file__).parent / "fixtures" / "xeyes"`;
  - `V0 = XEYES_FIXTURES / "v0"`;
  - `GOLDEN = {"1000": V0/"files"/"1000"/"xeyes", "500": V0/"files"/"500"/"xeyes", "killed": V0/"files"/"killed"/"xeyes", "deeper": V0/"deeper"/"xeyes"}`;
  - `WHAT = json.loads((V0/"files"/"what.json").read_text())`;
  - `V1_CASES: dict[str, Path | None]`, where each of `"absent"`, `"restarts"`, `"barcode_unknown"`, `"session_over"` and `"two_long_pieces"` is `None`. Task 17 fills them in;
  - `waits_on_v1(feature: str)`, which is `pytest.mark.skipif(V1_CASES[feature] is None, reason=f"waits on wl-xeyes' version-1 goldens: {feature}")`.
- `wl.yaml`'s `consumes:` gains `- name: xeyes-files` with a `why:` that:
  - names the format the reader reads, and the goldens copied at the full SHA above;
  - says the reader accepts version 0 until Task 17, then version 1 only.

- [ ] **Step 1: Write the failing tests**

```python
def test_every_xeyes_fixture_file_is_committed():
    tracked = set(git_ls_files("tests/fixtures/xeyes"))
    on_disk = {rel(p) for p in XEYES_FIXTURES.rglob("*") if p.is_file()}
    assert on_disk and on_disk - tracked == set()
    assert any(name.endswith("/live.bin") for name in tracked)

def test_the_goldens_are_the_sizes_wl_xeyes_wrote(): ...   # live.bin: 1000 880_000; 500 440_000; killed 73_920 and 176_000; deeper 660_000

def test_no_fixture_names_a_home_folder(): ...   # no "/Users/" or "/home/" in any text file under XEYES_FIXTURES
```

- [ ] **Step 2: Run them and watch them fail.** Copy with `git -C <wl-xeyes checkout> archive 176af7ced526856ef5a28cbd8c8d86a5fcfc27ce tests/golden | tar -x -C <scratch>`. Never check the other repository out. Then copy the folders named above into place.
- [ ] **Step 3: Write `PROVENANCE.md`.** It gives:
  - the source paths and the full SHA;
  - "never edited";
  - that deeper's `recordings.json` names a macOS temporary folder (`/private/var/folders/...`) and no person;
  - that `files/` has no `DONE` or `recordings.json`, and `deeper/` has both.

  Add the `.gitignore` exception and the `wl.yaml` entry, then run `wl-check`. Before committing, run `git status --short --ignored tests/fixtures/xeyes` and expect nothing ignored.
- [ ] **Step 4: Run** `python -m pytest tests/test_xeyes_fixtures.py tests/schema/test_guardrails.py -q` and watch it pass.
- [ ] **Step 5: Commit** as `test(fixtures): wl-xeyes' version-0 goldens, copied at 176af7c`.

---

### Task 3: The reader, `eye/xeyes.py`

Pure: no database. Every claim is tested on the goldens.

**Files:**
- Create: `wl_xpreproc/eye/xeyes.py`
- Test: `tests/eye/test_xeyes_reader.py`

**Interfaces:**
- Produces:
  - Constants:
    - `FORMAT = "xeyes-files"`, `RECORDINGS_FORMAT = "xeyes-recordings"`, `READ_VERSIONS = frozenset({0})`;
    - `CLOCK_TRUSTED = 2` and `LAB_IS_ARRIVAL = 4` (bits of `sample_flags`, X:269-274);
    - `DOUBTED_NS = 1_000_000_000`;
    - `class Mark(IntEnum)`: `GOOD=0, BLINK=1, P1_LOST=2, P4_LOST=3, PUPIL_LOST=4, LATE=5, NOT_BELIEVABLE=6, NO_IMAGE=7`;
    - `BARCODE_UNKNOWN = 2`;
    - `NOTE_CODES = frozenset({"session_null", "recording_missing", "recording_empty", "not_closed", "cut_row", "rows_lost", "lost_while_recording", "exposure_after_arrival", "rate_off", "piece_refused"})`. `piece_refused` is the note Task 7 writes for a refused piece.
  - `class XeyesUnreadable(ValueError)`: the file cannot be read (format, version, a missing column, no `live.json`).
  - `class PieceRefused(ValueError)`: the file contradicts itself. Its `str` is the reason in words.
  - `@dataclass(frozen=True) class Note: code: str; where: str; text: str`.
  - `Recording` is `open_recording(folder: Path) -> Recording`. It has:
    - `.number`, `.about` (the parsed `live.json`), `.rate_hz`, `.session: str | None`, `.closed: bool`;
    - `.rows`: an `np.memmap` with the dtype built from `about["rows"]["columns"]` by `name`/`type`/`offset`/`shape` and `itemsize = about["rows"]["bytes"]`; whole rows only;
    - `.cut_bytes: int`;
    - `.events: list[dict]`;
    - `.pieces() -> list[XeyesPiece]`, one per distinct `restarts` value, in order;
    - `.notes() -> list[Note]`.

    It raises `XeyesUnreadable` where `format != FORMAT` or `version not in READ_VERSIONS`, or a column in `REQUIRED_COLUMNS` is not named.
  - `REQUIRED_COLUMNS`:
    - header: `pulse`, `restarts`, `run`, `barcode`, `mid_ns`, `mid_error_ns`, `sent`, `sent_pc_ns`, `sample_flags`, `lab_ns`, `lab_error_ns`;
    - per eye `e` in `("left", "right")`: `{e}_frame`, `{e}_camera_ns`, `{e}_came`, `{e}_fine_x`, `{e}_fine_y`, `{e}_coarse_x`, `{e}_coarse_y`, `{e}_refused_fine_x`, `{e}_refused_fine_y`, `{e}_refused_coarse_x`, `{e}_refused_coarse_y`, `{e}_fine_mark`, `{e}_coarse_mark`, `{e}_judged_fine_mark`, `{e}_judged_coarse_mark`, `{e}_pupil_mm`.
  - `read_xeyes(xeyes_dir: Path) -> list[Recording]` reads every numbered folder (`[1-9]\d{0,8}`) that holds a `live.json`, in number order.
  - `session_over(xeyes_dir: Path) -> bool`: a `session_over` line in the highest recording's `events.jsonl`, or a `session_over.json`. Who said it is never read.
  - `XeyesPiece` (its frozen fields are `recording`, `restarts` and `rows: slice`, the piece's rows within its recording). It has:
    - `system = XEYES_SYSTEM`, a class attribute (`contracts.paths`, Task 1). Task 9's `EyePiece` protocol reads it;
    - `.segment_id -> str`, which is `f"{number}/{restarts}"`;
    - `.fs_hz -> float`, which is `rate_hz`;
    - `.n_rows`;
    - `.offsets() -> np.ndarray[int64]`: each row's sample index from the piece's first, with holes;
    - `.frame_gaps() -> tuple[FrameGap, ...]`, using `eye/ohdpi.py`'s `FrameGap`;
    - `.barcode_bits() -> np.ndarray[uint8]`: the header `barcode`, inverted where `about["barcode"]["inverted"]` is true, with 2 kept as 2;
    - `.fine(eye) -> np.ndarray` of shape `(n_rows, 2)`, float64 pixels;
    - `.coarse(eye)`;
    - `.loss(eye) -> TrackerLoss`;
    - `.coarse_loss(eye) -> TrackerLoss`;
    - `.marks(eye) -> np.ndarray` of shape `(n_rows, 4)`, uint8: live fine, judged fine, live coarse, judged coarse;
    - `.pupil(eye) -> dict[str, np.ndarray]`, which is `{"pupil_mm": ...}`. Its keys are unprefixed, as `pupil_columns(eye)` names them;
    - `.pupil_columns(eye) -> tuple[str, ...]`, which is `("pupil_mm",)` for either eye;
    - `.promised() -> np.ndarray[bool]`, `.mid_ns()`, `.mid_error_ns()`, `.lab_ns()`, `.lab_error_ns()`.

    Each method reads only the columns it needs from the memmap and returns float64 or int64 copies of those columns alone.
  - The rules each method follows (spec §8):
    - `fine(eye)` is `fine_*` where the live mark is 0, else `refused_fine_*` where the judged mark is 0, else NaN. `coarse` follows the same rule.
    - `loss(eye)` comes from `judged_fine_mark`:
      - `blink` is mark 1;
      - `feature_lost` is marks 2, 3, 4 and 6;
      - `unreadable` is marks 5 and 7, plus any row whose judged mark is 0 but whose `fine(eye)` is not finite.

      `coarse_loss` follows the same table on `judged_coarse_mark`.
  - Holes (spec §15.1): `camera_holes(pulse, came, camera_ns) -> np.ndarray[int64]` gives one eye's holes before each row, and raises `PieceRefused`. The body is given below. `SETTLE_IMAGES = 5`, `LEVEL_TOLERANCE = 0.25` (periods).
  - `piece_holes(rows) -> np.ndarray[int64]` computes each eye's array, then compares them. They must be equal, or it raises `PieceRefused("the two eyes' cameras disagree on how many pulses no camera saw")`. An eye that saw fewer than 2 images in the piece is left out of the comparison.
  - A row whose image did not come (`came` 0) is a counted row, unusable as mark 7 (`loss.unreadable`), never a `FrameGap` (spec §15.2).
  - Pulse jumps inside a piece (spec §7.1, P:497-506), where `Δpulse > 1`:
    - a hole of `Δpulse − 1` if an `absent` event names `(run, first, last)` exactly;
    - otherwise a hole, with a `rows_lost` note, while the recording's `rows_lost` counts cover all such jumps;
    - otherwise `PieceRefused` in wl-xeyes' words: "live.bin: no rows for pulses a to b of run r".

    A pulse that goes back, or a mark and its number that disagree, refuses the piece in wl-xeyes' words (P:502, P:526-533).
  - Notes for faults of their kind (spec §7.1):
    - `closed` null gives `not_closed`;
    - `cut_bytes > 0` gives `cut_row`;
    - `rows_lost` gives `rows_lost`;
    - `notes_lost`, `exchanges_lost` and `not_noted` give `lost_while_recording`;
    - P46, a middle after its images came, gives `exposure_after_arrival`.

    Each is a note, never a refusal.
  - `promised()` follows X:246-254's two steps, computed over the whole recording and then sliced to the piece.

`camera_holes` is the one algorithm the tests do not determine (spec §15.1).
- The level follows its own recent values, so a period estimate a few parts per million off does not add up to a hole over 43 million rows.
- `recent` is a `collections.deque(maxlen=SETTLE_IMAGES)`, because only the last 5 values are ever read. A list would grow to the piece's length: 43 million Python floats per eye in a 12-hour piece at 1000/s (spec §12, memory).

```python
def camera_holes(pulse, came, camera_ns):
    holes = np.zeros(len(pulse), dtype=np.int64)
    seen = np.flatnonzero(came == 1)                      # came-0 rows have no camera_ns
    if len(seen) < 2:
        return holes
    p, c = pulse[seen].astype(np.int64), camera_ns[seen].astype(np.int64)
    single = np.diff(p) == 1
    if not single.any():
        raise PieceRefused("no two images one pulse apart, to measure the camera's period")
    period = float(np.median(np.diff(c)[single]))
    r = (c - c[0]) / period - (p - p[0])                  # images ahead of the pulse count
    recent = deque([r[0]], maxlen=SETTLE_IMAGES)
    for i in range(1, len(r)):
        level = float(np.median(recent))
        if abs(r[i] - level) <= LEVEL_TOLERANCE:
            recent.append(r[i])
            continue
        window = r[i:i + SETTLE_IMAGES]
        if len(window) < SETTLE_IMAGES or np.abs(window - r[i]).max() > LEVEL_TOLERANCE:
            continue                                      # comes back within 5 images: jitter
        shift = float(np.median(window)) - level
        k = round(shift)
        if k < 1 or abs(shift - k) > LEVEL_TOLERANCE:
            raise PieceRefused(f"the camera's clock moves {shift:+.2f} periods against the pulses at row {int(seen[i])}, and stays")
        holes[seen[i]] = k                                # before the first row of the new level
        recent = deque(window, maxlen=SETTLE_IMAGES)
    return holes
```

- [ ] **Step 1: Write the failing tests**

```python
def test_columns_are_taken_by_name(): ...      # dtype fields == names in live.json; itemsize 440
def test_the_1000_golden_is_one_piece_of_2000_rows():
    (piece,) = open_recording(GOLDEN["1000"]/"1").pieces()
    assert (piece.segment_id, piece.n_rows, piece.fs_hz) == ("1/0", 2000, 1000.0)
    assert (piece.offsets() == np.arange(2000)).all() and piece.frame_gaps() == ()
def test_the_500_golden_is_one_piece_of_1000_rows(): ...          # "1/0", 1000, 500.0
def test_killed_is_two_recordings_and_the_first_is_noted_not_closed():
    first, second = read_xeyes(GOLDEN["killed"])
    assert [p.n_rows for p in first.pieces()] == [168] and [p.n_rows for p in second.pieces()] == [400]
    assert [n.code for n in first.notes()] == ["not_closed"] and second.notes() == []
@pytest.mark.parametrize("rate", ["1000", "500"])
def test_the_marks_are_where_what_json_says(rate):
    piece, r = ..., int(rate) / 1000
    for eye, what in WHAT["eyes"].items():
        loss = piece.loss(eye)
        # Losses, the dropped image and the late image match what.json EXACTLY (spec §15.5): no other row.
        a, b = what["p4_lost_ms"];  assert np.flatnonzero(loss.feature_lost & ~loss.blink).tolist() == list(range(round(a*r), round(b*r)))
        assert np.flatnonzero(loss.unreadable).tolist() == [round(what["dropped_ms"]*r)]
        # Blinks only CONTAIN the shut interval: the marks start at the lid's closing (spec §15.5).
        lo, hi = what["shut_ms"];   assert loss.blink[round(lo*r):round(hi*r)].all()
        late = round(what["late_ms"]*r)
        assert not loss.lost[late] and np.isfinite(piece.fine(eye)[late]).all()
        assert np.flatnonzero(piece.marks(eye)[:, 0] == Mark.LATE).tolist() == [late]
        assert piece.marks(eye)[late, 1] == Mark.GOOD
        assert piece.fine(eye)[late, 0] == piece.recording.rows[f"{eye}_refused_fine_x"][late]
def shifted(n, at, by, until=None): ...   # (pulse, came, camera_ns): n rows one period apart, camera_ns moved by `by` periods from row `at` (to `until`)
def test_the_goldens_late_image_is_no_hole(): ...                    # 1000 left eye: rows 439-441 step 1.5 then 0.5 periods
def test_a_lasting_shift_of_one_period_is_one_hole():
    assert camera_holes(*shifted(20, at=8, by=1)).tolist() == [0] * 8 + [1] + [0] * 11
def test_a_lasting_shift_of_two_periods_is_two_holes(): ...          # 2 at row 8
def test_a_shift_that_returns_after_three_images_is_no_hole(): ...   # by=1, until=11 -> zeros
def test_a_lasting_shift_down_refuses_the_piece(): ...               # by=-1
def test_a_lasting_shift_of_one_and_a_half_refuses_the_piece(): ...  # by=1.5
def test_a_period_off_nominal_is_no_hole(): ...                      # 2000 rows, camera_ns steps of 1.003 periods -> zeros
def test_the_two_eyes_disagreeing_refuses_the_piece(): ...           # left shifted by 1, right not
def test_a_came_zero_row_between_is_no_hole(): ...                   # came 0 at row 5, its camera_ns 0 -> zeros
def test_the_goldens_have_no_camera_holes(): ...                     # both rates, both eyes, killed too
def test_promised_is_wl_xeyes_rows():
    assert np.flatnonzero(piece_1000.promised()).tolist() == list(range(500, 800))
    assert np.flatnonzero(piece_500.promised()).tolist() == list(range(250, 400))
def test_another_format_or_version_is_unreadable(tmp_path): ...      # live.json dict with version 99, written to tmp_path
def test_a_missing_column_is_unreadable(tmp_path): ...
def test_whole_rows_and_the_cut_bytes(): ...                          # whole_rows(881, 440) == (2, 1)
def test_reading_a_column_never_decodes_the_file(tmp_path):
    # 200_000 rows in the 500 golden's dtype, beside a copy of its live.json,
    # that the reader accepts as one piece:
    #   - pulse rising by 1 from 0, restarts 0, run 1;
    #   - both eyes came 1, camera_ns stepping by 2 ms, every mark 0;
    #   - fine_*/coarse_* finite, refused_* NaN;
    #   - every other column 0.
    # Zero pulses would "go back" and refuse the piece (P:502), and a 0.0
    # refused_* beside a good mark contradicts it (P:526-533).
    # tracemalloc's peak across piece.fine("left") stays under 16 MB (the whole file is 88 MB)
@waits_on_v1("absent")
def test_absent_is_a_hole_of_its_pulses(): ...                       # frame_gaps has it; offsets jump by last-first+1
@waits_on_v1("restarts")
def test_a_restart_is_a_second_piece_of_the_same_recording(): ...    # segment_ids "n/0", "n/1"
@waits_on_v1("session_over")
def test_session_over_is_read(): ...
```

- [ ] **Step 2: Run them and watch them fail** (`python -m pytest tests/eye/test_xeyes_reader.py tests/schema/test_guardrails.py -q`).
- [ ] **Step 3: Implement `eye/xeyes.py` as named.** `whole_rows(size: int, row_bytes: int) -> tuple[int, int]` is a module function.
- [ ] **Step 4: Run them and watch them pass**, the gated ones skipped with their reason.
- [ ] **Step 5: Commit** as `feat(eye): read wl-xeyes' recordings by column name, in pieces`.

---

### Task 4: `xeyes` is a known system: its barcode stream and recordings

**Files:**
- Modify:
  - `wl_xpreproc/contracts/paths.py`: `SYSTEMS` ends in `XEYES_SYSTEM`; `SCHEMA_SYSTEMS` is deleted. `OPENIRIS_SYSTEM`, `XEYES_SYSTEM` and `EYE_SYSTEMS` stay as Task 1 defined them.
  - `wl_xpreproc/schema/core.py:26` and `schema/ingest.py:140` (back to `SYSTEMS`);
  - `wl_xpreproc/timebase/extract.py` (`extract_xeyes`; `EXTRACTORS`; `find_recordings`);
  - `wl_xpreproc/timebase/segments.py` (`scan_recording` keeps barcodes clear of `unknown_spans` too);
  - `tests/contracts/test_paths.py:34-35` (six systems);
  - `tests/schema/test_core.py` (back to `SYSTEMS`);
  - `tests/timebase/test_extract.py`. Both tests that loop over `SYSTEMS` get an `xeyes` case from Task 2's goldens here. Task 6 moves both to the `xeyes` recipe:
    - `test_decode_reliability_is_measured_on_every_system` (lines 368-414): `xeyes` is measured on `GOLDEN["1000"]/"1"/"0"` against what.json's two barcode values;
    - `test_every_system_can_find_its_own_recordings` (lines 417-430): it loops over `SYSTEMS` on the drift recipe, which has no `xeyes/`. Skip `xeyes` in that loop, and assert apart that `find_recordings(XEYES_SYSTEM, GOLDEN["1000"])` finds exactly one piece, which `extract_xeyes` opens with `n_samples > 0`.
- Test: `tests/timebase/test_xeyes_extraction.py`

**Interfaces:**
- Consumes: Task 3's `open_recording`, `XeyesPiece.barcode_bits()`, `.offsets()`, `.fs_hz`.
- Produces:
  - `BitStream` gains `unknown_spans: tuple[tuple[int, int], ...] = ()`. These are `(start_us, end_us)` spans where a row exists but the line's level is unknown (header barcode 2). They bracket from the last known sample to the next known one, as `gaps` do. They are not counted in `n_frames_missing`. `scan_recording` keeps a barcode only if it is clear of `stream.gaps + stream.unknown_spans`.
  - `find_recordings("xeyes", system_dir)` returns one virtual path per piece: `system_dir / str(number) / str(restarts)`, sorted by `(number, restarts)`, for every recording `read_xeyes` reads. `core.Segment.make`'s `relative_to(system_dir)` then gives `segment_id` `"1/0"` unchanged.
  - `extract_xeyes(path: Path) -> BitStream`:
    - it opens `path.parent`, takes the piece whose `restarts == int(path.name)`, and builds the bits at true length with `np.repeat` over `offsets()`, as `extract_ohdpi` does (`extract.py:280-282`);
    - holes go to `gaps` and `n_frames_missing`;
    - rows of value 2 hold the previous level and go to `unknown_spans`;
    - `fs_hz` is `rate_hz`;
    - edges are timed at `round(i / fs_hz * 1e6) + read_at_us`.
  - `read_at_us(barcode: dict) -> int` is `0` where `barcode["read_at"]` is null, else `round(barcode["read_at"]["ns"] / 1000)`. The line is read that long after the exposure starts (X:274), and `camera_ns` and a row's sample time are the exposure's start. `line_bit` and `protocol` are not read (spec §7.2).
  - `EXTRACTORS[XEYES_SYSTEM] = extract_xeyes`. The `EXTRACTORS`, `_RECORDING_GLOBS` and `_RECORDING_EXCLUDE_SUFFIXES` keys for OpenIris become `OPENIRIS_SYSTEM` (Task 10's guardrail).

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize(("rate", "period_us"), [("1000", 1000), ("500", 2000)])
def test_the_goldens_decode_both_barcodes_where_what_json_says(rate, period_us):
    stream = extract_xeyes(GOLDEN[rate] / "1" / "0")
    decoded = decode_edges(list(stream.edges))
    assert [b.value for b in decoded] == [305419896, 305419897]
    assert [abs(b.start_us - ms * 1000) <= period_us for b, ms in zip(decoded, (500, 1500))] == [True, True]
def test_find_recordings_lists_pieces():
    assert [p.relative_to(GOLDEN["killed"]).as_posix() for p in find_recordings(XEYES_SYSTEM, GOLDEN["killed"])] == ["1/0", "2/0"]
def test_killed_has_no_barcode(): ...                  # both pieces decode nothing
def test_inverted_inverts_and_two_stays_unknown(): ...  # bits_from([0,1,2,1], inverted=True) == [1,0,2,0]
def test_read_at_null_is_no_shift_and_a_value_shifts_the_edges():
    assert read_at_us({"read_at": None}) == 0 and read_at_us({"read_at": {"ns": 1_500_000, "error_ns": 1000}}) == 1500
def test_an_unknown_bit_drops_a_barcode_that_overlaps_it(): ...   # a pure stream: barcode_clear_of_gaps over unknown_spans
@waits_on_v1("barcode_unknown")
def test_a_golden_header_barcode_of_two_is_an_unknown_span(): ...
def test_every_system_has_an_extractor(): ...           # the existing test, now with xeyes, unchanged
```

- [ ] **Step 2: Run them and watch them fail.** Run `tests/timebase/test_xeyes_extraction.py tests/timebase/test_extract.py tests/contracts tests/schema/test_core.py tests/schema/test_guardrails.py`.
- [ ] **Step 3: Implement as named.**
  - `discover_topology`, the manifest's `_known`, DONE's `_known_system`, `SessionLayout.system_dir`, `archive/verify.py::_expected_digests`, `LandedWithout`'s enum and `timebase/clock.py::unplaced_devices` now take `xeyes` through `SYSTEMS`.
  - Check each with one assertion in `tests/contracts/test_paths.py` (`"xeyes" in SYSTEMS`).
  - Run `tests/ingest/test_discover.py`, which compares against `set(SYSTEMS)`. Add no `xeyes` case there here: Task 5 adds it.
- [ ] **Step 4: Run them and watch them pass**, with `tests/ingest tests/timebase tests/schema/test_systems_enum.py`. `behind(prefix)` must still be `[]` because the enum order is unchanged.
- [ ] **Step 5: Commit** as `feat(timebase): xeyes is a known system; its pieces and their barcodes`.

---

### Task 5: Landing a session with `xeyes/`: DONE, the four checks, the archive

**Files:**
- Create: `wl_xpreproc/ingest/xeyes.py`
- Modify:
  - `wl_xpreproc/ingest/watcher.py` (`_evaluate_session`, between the params registration and `land_session`, about line 537);
  - `wl_xpreproc/schema/core.py` (add `EyeRecordingNote`);
  - `wl_xpreproc/archive/layout.py:159-178` (`bulk_streams`).
- Test:
  - `tests/ingest/test_xeyes_landing.py`;
  - `tests/archive/test_layout.py` (add);
  - `tests/ingest/test_verify.py` (add);
  - `tests/ingest/test_discover.py` (add the `xeyes` case Task 4 left for here).

**Interfaces:**
- Consumes: Task 3's `read_xeyes`, `Recording.session`, `XeyesUnreadable`, `Note`, `READ_VERSIONS`.
- Produces:
  - `ingest.xeyes.Refusal = NamedTuple("Refusal", [("reason", str), ("words", str)])`.
  - `check_xeyes(xeyes_dir: Path, session_id: str) -> tuple[Refusal | None, list[Note]]`, which follows spec §6.
    - Each of these refuses with `xeyes_unreadable`:
      - `recordings.json` is absent, or its format is not `xeyes-recordings` at a version in `READ_VERSIONS`;
      - a state is not `whole`, `missing` or `empty`;
      - a `whole` folder has no `live.json`;
      - a `live.json` is unreadable (`XeyesUnreadable`'s words).
    - A `live.json` (or `recordings.json`) whose `session` is neither `session_id` nor null refuses with `xeyes_session_mismatch`.
    - A null session gives a `session_null` note, where `"recording <n>"`.
    - `missing` and `empty` give `recording_missing` and `recording_empty` notes.
  - `has_eye_data(session_dir: Path, system: str) -> bool`. It never raises. It is the one rule for which tracker a session has (spec §5). Task 9's `eye_system` is built on it, and it never counts `AcquisitionSystem` rows:
    - for `XEYES_SYSTEM`, some `xeyes/<n>/live.bin` (`n` matching `[1-9]\d{0,8}`) holds at least one whole row. That is a file size of at least `live.json`'s `rows.bytes`, or at least 1 byte where `live.json` is unreadable, so an unreadable recording with data still counts;
    - for `OPENIRIS_SYSTEM`, `find_recordings(OPENIRIS_SYSTEM, ...)` is not empty.
  - `_evaluate_session` makes three checks, in order:
    - `has_eye_data` true for both trackers quarantines with `two_eye_trackers`, with the words "a session with data from both eye trackers: the pipeline cannot choose between two eye records";
    - `check_xeyes` runs **only when `has_eye_data(session_dir, XEYES_SYSTEM)`**. A session without `xeyes/`, or whose `xeyes/` holds no data, is never checked, so it is never refused for a `recordings.json` it does not need. Its `Refusal` quarantines with its reason, and `detail={"words": words}`;
    - otherwise it lands, then inserts the notes as `EyeRecordingNote` rows with `skip_duplicates=True`.
  - An empty `xeyes/` beside OpenIris data is an OpenIris session (spec §5). It may still get an `xeyes` `AcquisitionSystem` row from `discover_topology`, but no stage reads that row to choose the tracker.
  - `core.EyeRecordingNote(dj.Manual)`:
    ```
    -> AcquisitionSystem
    note_code  : varchar(32)    # eye.xeyes.NOTE_CODES
    note_where : varchar(64)    # "recording 2", or a piece "1/0"
    ---
    note_text  : varchar(1024)
    ```
  - `bulk_streams` takes `*.bin` only under `spikeglx/` (`session_dir.glob("spikeglx/**/*.bin")`), beside its `.meta` as today. `xeyes/*/live.bin` and `exchanges.bin` are stored verbatim like any other file.

- [ ] **Step 1: Write the failing tests**

```python
def test_deepers_done_verifies(tmp_path):
    session = copy_into_session(GOLDEN["deeper"], tmp_path)   # a copy of the folder, unchanged, under <tmp>/<sid>/xeyes
    mismatches = []
    _check_files(XEYES_SYSTEM, session / "xeyes", DoneMarker.from_yaml((session / "xeyes/DONE").read_text()), mismatches)
    assert mismatches == []      # DONE is YAML (contracts/done.py::DoneMarker.from_yaml), never JSON
def test_deeper_is_taken_with_a_null_session_noted():
    refusal, notes = check_xeyes(GOLDEN["deeper"], "2027-01-14_01")
    assert refusal is None and [(n.code, n.where) for n in notes] == [("session_null", "recording 1")]   # one note: recordings.json's null session adds none
def test_another_sessions_files_are_refused(tmp_path): ...   # Task 6's writer, session_in_live="2027-01-14_02"; check_xeyes(<session>/xeyes, recipe.session_id) refuses xeyes_session_mismatch
def test_an_unknown_version_is_unreadable(tmp_path): ...     # a tmp_path copy of deeper's folder, live.json's version set to 99 in the copy (the fixture is never changed)
def test_a_whole_recording_without_live_json_is_unreadable(tmp_path): ...   # the same copy, 1/live.json removed
def test_an_xeyes_folder_with_only_empty_recordings_is_not_a_second_tracker(tmp_path): ...  # synthetic OpenIris session + recordings.json [missing, empty], landed; check_xeyes never runs (no data)
def test_a_session_without_xeyes_data_is_never_checked(...): ...            # an OpenIris session with no xeyes/ lands; no xeyes_unreadable
def test_has_eye_data_counts_rows_never_rows_of_acquisition_system(tmp_path): ...  # empty live.bin -> False; one whole row -> True
def test_both_trackers_with_data_quarantine_the_session(...): ...           # reason two_eye_trackers, the words in detail
def test_an_xeyes_session_lands_with_its_notes(...): ...                    # Task 6's synthetic session; core.AcquisitionSystem has xeyes
def test_live_bin_is_not_a_spikeglx_stream(tmp_path):
    # a session dir with spikeglx/run_g0_t0.nidq.{bin,meta} and xeyes/1/live.bin
    assert [s.path.name for s in bulk_streams(session_dir, exclude=frozenset())] == ["run_g0_t0.nidq.bin"]
# tests/ingest/test_discover.py:
def test_an_xeyes_folder_is_present_when_declared_and_undeclared_when_not(...): ...  # with its DONE: PRESENT; not in the manifest but holding files: UNDECLARED
def test_an_archived_xeyes_session_reconstructs_against_done(...): ...      # tests/archive/test_verify_reconstruction.py's helper, deeper's folder
```

Three tests use Task 6's writer: `test_another_sessions_files_are_refused`, `test_both_trackers_with_data_quarantine_the_session` and `test_an_xeyes_session_lands_with_its_notes`. Write them in this task, and run them after Task 6.

- [ ] **Step 2: Run them and watch them fail** (`tests/ingest/test_xeyes_landing.py tests/archive/test_layout.py tests/ingest/test_verify.py tests/ingest/test_discover.py tests/schema/test_guardrails.py`).
- [ ] **Step 3: Implement as named.**
- [ ] **Step 4: Run them and watch them pass**, all but those three, which wait on Task 6.
- [ ] **Step 5: Commit** as `feat(ingest): a session's xeyes folder is checked before it lands; the archive stores live.bin verbatim`.

---

### Task 6: Synthetic sessions with `xeyes/`

**Files:**
- Create: `wl_xpreproc/synth/xeyes.py`
- Modify:
  - `wl_xpreproc/synth/session.py:112` (write `xeyes/` where the recipe names it; the branch tests `XEYES_SYSTEM`);
  - `wl_xpreproc/synth/recipe.py`. It gains:
    - `xeyes_rate_hz: Literal[500, 1000] = 500`;
    - `xeyes_edits: tuple[tuple[str, int, int, float], ...] = ()`;
    - `XEYES_RECIPE` and `XEYES_1000_RECIPE`, which are `EYE_RECIPE` with `XEYES_SYSTEM` in place of `OPENIRIS_SYSTEM`, in `RECIPES` as `"xeyes"` and `"xeyes-1000"`.
- Create: `wl_xpreproc/synth/xeyes_live.json`. This is the 500 golden's `live.json`, copied from Task 2's fixture. It is the template for the row's columns, so the writer writes the format wl-xeyes wrote.
- Test: `tests/synth/test_xeyes_synth.py`

**Interfaces:**
- Consumes: `synth/ohdpi.py::eye_traces(recipe, drift_ppm) -> EyeTraces` (the same gaze truth OpenIris's writer uses); Task 3's reader.
- Produces: `write_xeyes(directory: Path, recipe: SessionRecipe, truth, drift_ppm: float, session_in_live: str | None = None) -> None`. It writes `xeyes/1/{live.json, live.bin, events.jsonl, settings.jsonl, exchanges.bin}` and `xeyes/recordings.json`. The writer's rules:
  - It writes one recording, `restarts` 0, pulses rising by 1, and no `absent` (Global Constraints).
  - **Every column is stated**, so the reader's self-contradiction checks (Task 3, P:502, P:526-533) and P46 all pass. With row `i`, `t_i` the pulse's true time in seconds, `period_ns = 1e9 / xeyes_rate_hz`, and `pc_ns = t_i·1e9 + 5e9` the PC's clock:
    - **Header:**
      - `pulse` = `box_pulse` = `i`; `restarts` 0; `run` 1; `settings` 0; `gap` 0; `box_apart_100ns` 0; `reserved` 0;
      - `sent` 1 on every row (every image came);
      - `sample_flags` = 1 | `CLOCK_TRUSTED` (both eyes in step; the clock trusted; never `LAB_IS_ARRIVAL`);
      - `barcode` is the session's barcode line at the pulse, 0 or 1;
      - `mid_ns` is the pulse's true time on a rig clock offset by 1 s, with the drift;
      - `sent_ns` = `mid_ns` + 2_000_000;
      - `mid_pc_ns` = `pc_ns`; `sent_pc_ns` = `pc_ns` + 2_000_000, rising;
      - `lab_ns` = `SYNTH_EPOCH` in ns + `t_i`·1e9;
      - `mid_error_ns` = `mid_pc_error_ns` = 300_000; `lab_error_ns` 1_000_000.
    - **Each eye:**
      - `frame` = `i`; `camera_ns` = `i·period_ns`, stepping by exactly one period; `exposure_ns` 1_000_000;
      - `arrived_ns` = `pc_ns` + 3_000_000, never before the exposure's middle (P46);
      - `came` 1; every mark (`fine_mark`, `coarse_mark`, both judged) 0;
      - `fine_*` is the truth's P1 − P4 in pixels;
      - `coarse_*` is the same gaze through a second, fixed linear map (scale 0.5, offset (3, −2) px), so coarse calibrates to the same degrees;
      - `refused_fine_*` and `refused_coarse_*` are NaN, because each mark is good;
      - `fine_confidence` and `coarse_confidence` 1.0;
      - `pupil_mm` 4.0; `p1_x`, `p1_y` (80.0, 60.0); `lid_upper_mm`, `lid_lower_mm`, `torsion_deg` 0.0;
      - every `found_*` float NaN; `found_rays` 0;
      - `said_by`, `lamp`, `blink_padded`, `reserved` 0;
      - the eye's own `barcode` equals the header's.
  - `session` is the recipe's `session_id`, or `session_in_live` when given. The mismatch test calls `write_xeyes` directly with it, then `check_xeyes`.
  - `live.json`'s `rate_hz` is `recipe.xeyes_rate_hz`. `closed` is filled in.
  - **`xeyes_edits`**, each `(column, start_row, stop_row, value)`, are written into `live.bin`'s rows `[start_row, stop_row)` after the rows, by the writer. They are how a test marks a row (Tasks 10 and 11).
    - `closed`'s byte counts and CRC-32 sums are taken after the edits.
    - `generate_session` writes the system's `DONE` last, after `write_xeyes` returns, as for every system.
    - So DONE always covers the edited bytes. No test edits a session's files after DONE is written (C10).

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("profile", ["xeyes", "xeyes-1000"])
def test_the_reader_reads_the_writers_session_back(tmp_path, profile):
    truth = generate_session(tmp_path, RECIPES[profile]); xeyes = next(tmp_path.iterdir()) / "xeyes"
    (piece,) = read_xeyes(xeyes)[0].pieces()
    assert piece.fs_hz == RECIPES[profile].xeyes_rate_hz and piece.frame_gaps() == ()
    assert {b.value for b in decode_edges(list(extract_xeyes(xeyes / "1" / "0").edges))} == {v for v, _ in truth.barcodes}
    assert check_xeyes(xeyes, RECIPES[profile].session_id) == (None, [])
def test_the_writers_columns_are_the_goldens():
    assert dtype_of_template() == open_recording(GOLDEN["500"] / "1").rows.dtype
def test_the_writer_states_every_column(tmp_path):
    # refused_* NaN wherever its mark is good, sent 1, sent_pc_ns rising, run constant;
    # wl-xeyes' own rules hold: no "a mark and its number disagree", no P46 row
def test_edits_are_written_before_done(tmp_path):
    recipe = RECIPES["xeyes"].model_copy(update={"xeyes_edits": (("left_judged_fine_mark", 100, 101, 3),)})
    generate_session(tmp_path, recipe)   # then the DONE verifies (_check_files: no mismatch) and row 100's mark is 3
```

- [ ] **Step 2: Run them and watch them fail** (`tests/synth/test_xeyes_synth.py tests/schema/test_guardrails.py`).
- [ ] **Step 3: Implement as named.**
- [ ] **Step 4: Run them and watch them pass.** Then run Task 5's three waiting landing tests and `tests/timebase/test_extract.py`, with `xeyes` moved from Task 4's golden cases to the `xeyes` recipe:
  - in `test_decode_reliability_is_measured_on_every_system`, `xeyes` is measured against `truth.barcodes`;
  - `test_every_system_can_find_its_own_recordings` uses the drift recipe (`RECIPES["drift"]`). Give it its own `xeyes` case from the `xeyes` recipe; do not add `xeyes` to the drift recipe, whose session would then hold two trackers.
- [ ] **Step 5: Commit** as `feat(synth): sessions with wl-xeyes' folder, at 500 and 1000 a second`.

---

### Task 7: Timing an `xeyes` session in the database

**Files:**
- Modify:
  - `wl_xpreproc/schema/timebase.py:64`: `_BY_THE_NIS_BARCODES = frozenset({"syncbox", OPENIRIS_SYSTEM, "bcam", XEYES_SYSTEM})`. The string `"ohdpi"` is gone from this file, as Task 10's guardrail requires;
  - `schema/timebase.py:668` (the analog copy branch tests `OPENIRIS_SYSTEM`);
  - `wl_xpreproc/timebase/bridges.py`:
    - lines 87-95: `THROUGH_OHDPI = OPENIRIS_SYSTEM`, `THROUGH_XEYES = XEYES_SYSTEM`, and `BRIDGE_SOURCES[THROUGH_XEYES] = "the eye tracker's barcodes"`;
    - line 533: `_DEVICE_SYSTEMS` names `(OPENIRIS_SYSTEM, THROUGH_OHDPI)` and gains `(XEYES_SYSTEM, THROUGH_XEYES)` after it;
    - line 637: `placement_inputs` stats each `xeyes/<n>/live.bin` and `live.json`, not the virtual piece paths. Its OpenIris line names `OPENIRIS_SYSTEM`;
  - `wl_xpreproc/timebase/segments.py`:
    - `XEYES_REFUSED = "xeyes_refused"` joins `REJECTION_REASONS`;
    - `RefusedPiece = NamedTuple("RefusedPiece", [("path", Path), ("words", str)])`;
    - `scan_system_and_refusals(system, system_dir) -> tuple[list[RecordingScan], list[RefusedPiece]]` catches `PieceRefused` from the extractor, for `XEYES_SYSTEM` only. **A refused piece gets no `RecordingScan`**: it goes to the second list, and `RecordingScan` is unchanged;
    - `scan_system(system, system_dir)` returns the first list;
  - `wl_xpreproc/schema/core.py` (`Segment.make`). For `XEYES_SYSTEM` it calls `scan_system_and_refusals`, and for each `RefusedPiece` it writes the following apart from the scans:
    - a `RejectedSegment` row with reason `xeyes_refused` and `file_path` the piece's `"n/r"`;
    - its words, logged;
    - an `EyeRecordingNote` with code `piece_refused` (Task 3's `NOTE_CODES`), where the piece's `"n/r"`, with skip_duplicates.

    Each `Note` of a recording whose pieces were scanned is inserted too, with skip_duplicates;
  - `schema/timebase.py` (`SystemTimebase.make`). For `XEYES_SYSTEM`, `nominal_rate_hz` is the first accepted scan's `stream.fs_hz`. Where every piece was refused, it is the first recording's `live.json` `rate_hz`.
- Test: `tests/schema/test_xeyes_timing.py`

**Interfaces:**
- Consumes: Tasks 4, 5 and 6.
- Produces:
  - A `core.Segment` row per piece, with `segment_id` `"1/0"` and `n_samples` equal to the pulse span plus holes.
  - `SystemTimebase` for `xeyes` with `time_source` `'barcode'` and `nominal_rate_hz` equal to `live.json`'s `rate_hz`: the first accepted scan's `stream.fs_hz`, or `live.json`'s `rate_hz` when none was accepted.
  - Under the NI's clock, a piece with no decodable barcode is rejected with the existing reasons. It is never placed by copy (spec §7.3).
  - The rate (spec §15.4): `SystemTimebase` already stores `nominal_rate_hz` (`rate_hz`) and `fitted_rate_hz` beside it. Where a fitted `xeyes` row has `abs(drift_ppm) > RIG_CLOCK_DRIFT_LIMIT_PPM` (1000, imported from `events/rigtiming.py:55`), `SystemTimebase.make` inserts an `EyeRecordingNote` `rate_off`, where `""`, with both rates and the difference in ppm. It is a warning, never a refusal.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("profile", ["xeyes", "xeyes-1000"])
def test_an_xeyes_session_is_placed_by_its_barcodes(profile, ...):
    seg = (core.Segment & key & {"system": "xeyes"}).fetch1()
    fit = (timebase.SystemTimebase & key & {"system": "xeyes"}).fetch1()
    assert seg["segment_id"] == "1/0" and fit["fit_status"] == "fitted" and fit["time_source"] == "barcode"
    assert fit["nominal_rate_hz"] == RECIPES[profile].xeyes_rate_hz
    assert abs(seg["offset_s"] - truth_offset) < 1 / RECIPES[profile].xeyes_rate_hz
def test_under_the_ni_an_xeyes_piece_is_fitted_by_the_nis_barcodes(...): ...   # NI_CLOCK_RECIPE with xeyes in place of ohdpi
def test_an_xeyes_piece_is_never_placed_by_an_analog_copy(...): ...            # no SystemTimebase.Copy row for xeyes
def test_a_refused_piece_is_a_rejected_segment_in_its_words(...): ...          # monkeypatch extract to raise PieceRefused("x"): no Segment, a RejectedSegment xeyes_refused, a piece_refused note "x"
def test_a_session_whose_pieces_are_all_refused_states_live_jsons_rate(...): ...   # nominal_rate_hz == rate_hz; no RecordingScan was made
def test_a_lab_time_session_with_xeyes_is_held_at_tier_d(...): ...             # timebase/clock.py:250-259
def test_placement_inputs_change_when_live_bin_changes(tmp_path): ...
def test_a_fitted_rate_off_by_more_than_1000_ppm_is_a_note_not_a_refusal(...): ...   # system_drift_ppm=[["xeyes", 1500.0]]: fitted, one rate_off note
def test_a_fitted_rate_within_1000_ppm_has_no_note(...): ...                         # 18 ppm
```

- [ ] **Step 2: Run them and watch them fail** (`tests/schema/test_xeyes_timing.py tests/schema/test_timebase.py tests/timebase tests/schema/test_guardrails.py`).
- [ ] **Step 3: Implement as named.**
- [ ] **Step 4: Run them and watch them pass**, with `tests/schema/test_segment_populate.py tests/schema/test_partial_sync_box.py`.
- [ ] **Step 5: Commit** as `feat(timebase): an xeyes piece is placed by its barcodes, and by nothing else`.

---

### Task 8: The cross-check: wl-xeyes' promised times against the barcode

Spec §7.4. The cross-check goes in a side table, so `core.Segment` is not altered.

**Files:**
- Create: `wl_xpreproc/timebase/cross_check.py`
- Modify:
  - `wl_xpreproc/schema/timebase.py` (add `XeyesCrossCheck`);
  - `wl_xpreproc/daemon.py`: `_computed_tables()` gains `timebase.XeyesCrossCheck` after `timebase.SystemTimebase` and `core.Segment`, so the daemon populates it and `tests/schema/test_daemon.py::test_every_computed_table_is_a_daemon_stage` holds.
- Test: `tests/timebase/test_cross_check.py`, `tests/schema/test_xeyes_cross_check.py`, `tests/schema/test_daemon.py`

**Interfaces:**
- Consumes: Task 3's `promised()`, `mid_ns()`, `mid_error_ns()`; `schema/eye.py::row_session_times(segment, offsets)`.
- Produces:
  - `CrossCheck = NamedTuple("CrossCheck", [("n_rows", int), ("max_residual_s", float | None), ("within", bool | None)])`.
  - `cross_check(session_s: np.ndarray, mid_ns: np.ndarray, mid_error_ns: np.ndarray, promised: np.ndarray, period_s: float) -> CrossCheck`.
    - It fits one offset and rate, `mid_ns·1e-9 ≈ a + b·session_s`, by least squares over the promised rows.
    - The residual is taken per row. `within` means every promised row's `|residual| ≤ max(period_s, mid_error_ns·1e-9)`.
    - With fewer than 2 promised rows it returns `(n, None, None)`.
  - `timebase.XeyesCrossCheck(dj.Computed)`, with `key_source = core.Segment & '`system` = "xeyes"'`:
    ```
    -> core.Segment
    ---
    n_rows               : int unsigned
    max_residual_us=null : double
    bound_us             : double     # one image period
    within=null          : bool
    ```
    A row outside the bound is a warning, never a refusal and never a tier input.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize(("rate", "n"), [("1000", 300), ("500", 150)])
def test_the_goldens_pass(rate, n):
    piece = ...; session_s = piece.offsets() / piece.fs_hz     # any affine placement: the fit absorbs it
    result = cross_check(session_s, piece.mid_ns(), piece.mid_error_ns(), piece.promised(), 1 / piece.fs_hz)
    assert (result.n_rows, result.within) == (n, True)
def test_moving_the_later_promised_rows_beyond_the_bound_is_outside():
    mid = piece.mid_ns().copy(); rows = np.flatnonzero(piece.promised())
    mid[rows[len(rows) // 2:]] += 5 * period_ns                # a constant shift of all rows would be absorbed
    assert cross_check(..., mid, ...).within is False
def test_no_promised_row_is_no_check(): ...                     # (0, None, None)
def test_a_synthetic_session_has_a_cross_check_row_within(...): ...   # Task 6's session, both rates
def test_the_daemon_populates_the_cross_check(...): ...                # daemon.run_once on Task 6's session leaves one XeyesCrossCheck row per piece
```

- [ ] **Step 2: Run them and watch them fail.** **Step 3: Implement as named.** **Step 4: Run them and watch them pass**, with `tests/schema/test_daemon.py` and the guardrails.
- [ ] **Step 5: Commit** as `feat(timebase): wl-xeyes' promised times, checked against the barcode`.

---

### Task 9: One eye interface; calibration and quality read the session's tracker

**Files:**
- Create: `wl_xpreproc/eye/piece.py`
- Modify:
  - `wl_xpreproc/eye/gaze.py` (`purkinje_vector` stays OpenIris's; `gaze_trace`, `tracking_loss_fraction` and `hold_inputs` take an `EyePiece`);
  - `wl_xpreproc/schema/eye.py`: the sites 434, 437, 474, 674, 749 (`EyeCalibration`); 1249, 1282, 1293 (`EyeQuality`); 733 (the online map); 1082 (`_best_carry_forward_candidate`). Line 434's comment is reworded so that it no longer quotes the string `"ohdpi"` (Task 10's guardrail scans comments too).
- Test:
  - `tests/eye/test_piece.py`;
  - `tests/schema/test_xeyes_calibration.py`;
  - the existing `tests/eye/*`, `tests/schema/test_eye_populate.py` and `tests/schema/test_eye_loss_populate.py` unchanged.

**Interfaces:**
- Consumes:
  - Task 3's `XeyesPiece`, with `system = XEYES_SYSTEM` and `pupil_columns(eye)`;
  - Task 5's `ingest.xeyes.has_eye_data`;
  - `OPENIRIS_SYSTEM`, `XEYES_SYSTEM` and `EYE_SYSTEMS` (Task 1);
  - `eye/ohdpi.py`, unchanged.
- Produces:
  - `eye.piece.EyePiece(Protocol)` has:
    - the attributes `system: str`, `segment_id: str`, `fs_hz: float` and `n_rows: int`;
    - the methods `offsets()`, `frame_gaps()`, `fine(eye)`, `loss(eye)`, `pupil(eye)` and `pupil_columns(eye) -> tuple[str, ...]`.

    `eye` is `"left"` or `"right"` throughout. `pupil(eye)`'s keys are exactly `pupil_columns(eye)`, **unprefixed**, for both adapters.
  - `OhdpiPiece(path: Path)`, with `system = OPENIRIS_SYSTEM`, adapts today's functions without changing them:
    - `fine` is `purkinje_vector(path, "Left"/"Right")`;
    - `loss` is `read_tracker_loss(path, "Left"/"Right")`;
    - `offsets` is `read_ohdpi(path).frame_numbers - frame_numbers[0]`;
    - `pupil_columns(eye)` is `nwb/eye.py`'s `PUPIL_COLUMNS` (`PupilX`, …), unprefixed;
    - `pupil(eye)` reads `read_columns(path, [f"{File}{c}" for c in PUPIL_COLUMNS])` and returns it keyed by the unprefixed `c`.
  - `eye_piece(session_dir: Path, system: str, segment_id: str) -> EyePiece`:
    - for `OPENIRIS_SYSTEM`, `OhdpiPiece(session_dir/OPENIRIS_SYSTEM/segment_id)`;
    - for `XEYES_SYSTEM`, it splits `"n/r"` and returns that piece of `open_recording(session_dir/XEYES_SYSTEM/n)`.
  - `schema.eye.eye_system(session_key: dict) -> str | None` is decided by **which eye folder has data**, never by counting `core.AcquisitionSystem` rows (spec §5). With `session_dir` from `ingest.Ingestion`:
    - `XEYES_SYSTEM` if `has_eye_data(session_dir, XEYES_SYSTEM)`;
    - else `OPENIRIS_SYSTEM` if `has_eye_data(session_dir, OPENIRIS_SYSTEM)`;
    - else `None`.

    An empty `xeyes/` beside OpenIris data is therefore OpenIris, even where landing gave `xeyes` an `AcquisitionSystem` row. Data in both never lands (Task 5, `two_eye_trackers`).
  - Changes in `schema/eye.py`:
    - `EyeCalibration.key_source` restricts by `core.AcquisitionSystem & [{"system": s} for s in EYE_SYSTEMS]`, with no `"ohdpi"` string in the file;
    - `make` reads `eye_system(...)` and `eye_piece(...)`;
    - `EyeQuality` follows the same rule.
  - The online map (spec §8) is read only when `eye_system == OPENIRIS_SYSTEM`. An `xeyes` session's fallback chain goes from its own fit straight to the carry-forward. Until wl-xcon states its map is fitted to `fine` in camera pixels, per eye, a map from wl-xcon is never applied to `xeyes`.
  - The carry-forward also requires the candidate session's `eye_system` to equal this one's.

- [ ] **Step 1: Write the failing tests**

```python
def test_an_openiris_piece_reads_what_the_file_reads(tmp_path):
    # synthetic eye session's ohdpi file: OhdpiPiece.fine/loss/offsets == purkinje_vector/read_tracker_loss/frame offsets
def test_eye_piece_opens_an_xeyes_piece_by_its_segment_id(): ...      # GOLDEN["500"]'s parent, "1/0"
@pytest.mark.parametrize("profile", ["xeyes", "xeyes-1000"])
def test_an_xeyes_session_calibrates_from_its_dots(profile, ...):
    row = (eye.EyeCalibration & key & {"eye": "left"}).fetch1()
    assert row["calibration_source"] == "fitted"
def test_an_xeyes_session_never_takes_wl_xcons_online_map(...): ...    # xcon/eye_calibration.yaml present, the fit refused -> calibration_source is not "online"
def test_a_map_is_never_carried_across_trackers(...): ...              # an OpenIris session the same day with a fit; the xeyes one refused -> no carry-forward
def test_an_empty_xeyes_folder_beside_openiris_data_is_openiris(...): ...   # Review Focus 2's session: eye_system == OPENIRIS_SYSTEM; it calibrates
def test_both_adapters_key_pupil_by_pupil_columns(tmp_path): ...       # set(piece.pupil(eye)) == set(piece.pupil_columns(eye)), unprefixed, for OhdpiPiece and XeyesPiece
def test_eye_quality_counts_an_xeyes_sessions_blinks(...): ...
```

- [ ] **Step 2: Run them and watch them fail.** **Step 3: Implement as named.**
- [ ] **Step 4: Run** `tests/eye tests/schema/test_eye_populate.py tests/schema/test_eye_loss_populate.py tests/schema/test_xeyes_calibration.py tests/schema/test_guardrails.py`, plus the OpenIris reference (`WLXPP_OHDPI_REFERENCE` set) on the reference-gated eye files, and watch them pass.
- [ ] **Step 5: Commit** as `refactor(eye): one eye interface; calibration and quality ask the session's tracker`.

---

### Task 10: Validity from wl-xeyes' marks; every remaining `"ohdpi"` site

**Files:**
- Modify:
  - `wl_xpreproc/schema/detect.py:272, 340-341, 714-715`. `_repaired_gaze` takes an `EyePiece` in place of `path, file_eye`, and `EyeValidity.make` and `EyeDetection.make` read through `eye_piece`.
  - `wl_xpreproc/schema/main_sequence.py:151-152`;
  - `wl_xpreproc/eye/span.py:74`;
  - `wl_xpreproc/cli/report.py:1657,1660` (the copy is OpenIris's: `OPENIRIS_SYSTEM`);
  - `wl_xpreproc/nwb/gather.py:588, 590, 629, 719, 725`;
  - `wl_xpreproc/nwb/eye.py` (`add_eye_series` takes `system` and names the tracker in its description);
  - the last `"ohdpi"` strings outside `contracts/paths.py`, each replaced by `OPENIRIS_SYSTEM` (Task 1):
    - `wl_xpreproc/synth/session.py:112`;
    - `wl_xpreproc/synth/spikeglx.py:466, 497`;
    - `wl_xpreproc/synth/recipe.py:621, 823, 840, 870`.

    Tasks 4, 6, 7 and 9 have already replaced theirs: `timebase/extract.py`, `timebase/bridges.py`, `schema/timebase.py:64`, and `schema/eye.py` with its line-434 comment.
- Test:
  - `tests/schema/test_xeyes_validity.py`;
  - `tests/schema/test_guardrails.py` (add `test_no_eye_stage_names_ohdpi`).

**Interfaces:**
- Consumes: Task 9's `eye_piece`, `eye_system`, `EyePiece`.
- Produces:
  - The validity mask of an `xeyes` piece comes from `piece.loss(eye)`. That is the judged marks (spec §8), plus Task 3's late numbers in `fine`.
  - The blink pads are ours: `ValidityParams.blink_pad_before_ms` and `blink_pad_after_ms`, 50 and 80 ms, unchanged. `blink_padded` is never read.
  - The single-piece refusals stay in this task, with tracker-neutral words: `f"{n} {SEGMENT_WORDS[system]}: the eye tables assume one (section 4.3)"`, where `eye.piece.SEGMENT_WORDS = {OPENIRIS_SYSTEM: "ohDPI segments", XEYES_SYSTEM: "wl-xeyes pieces"}`. `tests/schema/test_nwb_build.py:1827`'s `"2 ohDPI segments"` still passes. Task 13 lifts them.
  - `test_no_eye_stage_names_ohdpi` scans every `.py` file under `wl_xpreproc/` for a `"ohdpi"` or `'ohdpi'` literal:
    - comments and docstrings are included;
    - the one exception is `contracts/paths.py`, where `OPENIRIS_SYSTEM` is defined; there are no other exemptions;
    - it fails naming each file and line;
    - every later task runs it, so no later code may write the string either.

- [ ] **Step 1: Write the failing tests**

```python
def test_an_xeyes_session_is_masked_and_detected(...):    # the 500 a second recipe; 1000 a second is Task 12's
    assert (detect.EyeValidity & key).fetch("eye").tolist() == ["left", "right"]
    assert set((detect.EyeDetection & key).fetch("status")) == {"computed"}
def test_a_marked_row_is_not_usable_and_a_late_number_is(...):
    # the "xeyes" recipe with Task 6's xeyes_edits, written by the writer before generate_session
    # writes DONE (never an edit after DONE: the session would be quarantined checksum_mismatch):
    #   ("left_judged_fine_mark", k, k+1, 3)                                            -> row k unusable
    #   ("left_fine_mark", m, m+1, 5), ("left_fine_x", m, m+1, nan), ("left_fine_y", m, m+1, nan),
    #   ("left_refused_fine_x", m, m+1, x), ("left_refused_fine_y", m, m+1, y)          -> row m late but usable
    # (x, y the row's own fine values; our writer's session, not a golden)
def test_main_sequence_runs_on_an_xeyes_session(...): ...
def test_no_eye_stage_names_ohdpi(): ...
```

- [ ] **Step 2: Run them and watch them fail.** **Step 3: Implement as named.**
- [ ] **Step 4: Run** `tests/schema/test_detect_populate.py tests/schema/test_main_sequence_populate.py tests/schema/test_xeyes_validity.py tests/nwb tests/schema/test_nwb_build.py tests/schema/test_guardrails.py`, plus the reference-gated eye files with the OpenIris reference set, and watch them pass.
- [ ] **Step 5: Commit** as `refactor(eye): validity, detection, main sequence and the file ask the session's tracker`.

---

### Task 11: `coarse` (pupil − P1): its own map, validity and tables

Spec §8, the requester's decision of 2026-12-19. Detection, the consensus and the main sequence stay on `fine`.

**Files:**
- Modify:
  - `wl_xpreproc/schema/eye.py`: add `CoarseCalibration` and its `BlockResidual` part, with the same definition text as `EyeCalibration`'s. Factor `EyeCalibration.make`'s body into `_calibrate(key, signal: Literal["fine", "coarse"]) -> list[dict]`, shared by both.
  - `wl_xpreproc/schema/detect.py`: add `CoarseValidity` and its `Run` part, with `EyeValidity`'s definition, keyed on `CoarseCalibration`.
  - `wl_xpreproc/eye/gaze.py` (`hold_inputs(piece, eye, pad_before, pad_after, signal="fine")`).
  - `wl_xpreproc/daemon.py` (populate order: `CoarseCalibration` after `EyeCalibration`, `CoarseValidity` after `EyeValidity`).
- Test: `tests/schema/test_coarse_calibration.py`

**Interfaces:**
- Consumes: Task 3's `coarse(eye)` and `coarse_loss(eye)`; Task 9's interface.
- Produces:
  - `CoarseCalibration.key_source` is xeyes sessions only.
  - The dots are those where both of the row's `coarse` marks, live and judged, are 0 (spec §8).
  - The model, the dots' windows and the fallback chain are `fine`'s. There is no online map, and the carry-forward takes only a coarse map of the same tracker.
  - Coarse follows whatever `EyeCalibration` does on `main`: one map per eye per session (spec §15.8). If eye maps merges first, coarse follows its per-rerun rule, and bringing it over is part of the second-to-merge's renumbering work.
  - `CoarseValidity` follows `coarse_loss` by `fine`'s table, with the session's `eye_validity` paramset. Task 12 gives it the wl-xeyes paramsets and `at_rate`, and Task 13 makes it and `CoarseCalibration` work per piece.

- [ ] **Step 1: Write the failing tests**

```python
def test_coarse_calibrates_to_the_same_degrees_as_fine(...):
    # Task 6 writes coarse as a fixed linear map of the same gaze, so the two calibrated traces agree
    assert np.nanmax(np.abs(gaze_coarse - gaze_fine)) < 0.05
def test_an_openiris_session_has_no_coarse_rows(...): ...
def test_coarse_validity_follows_the_judged_coarse_mark(...): ...
def test_detection_reads_fine_only(...): ...      # two "xeyes" sessions, the second with xeyes_edits moving left_coarse_x by +50 px over rows [1000, 2000), written before DONE; EyeDetection rows equal
```

- [ ] **Step 2: Run them and watch them fail.** **Step 3: Implement as named.** **Step 4: Run them and watch them pass**, with `tests/schema/test_eye_populate.py tests/schema/test_guardrails.py`.
- [ ] **Step 5: Commit** as `feat(eye): pupil minus P1 calibrated and masked, beside P1 minus P4`.

---

### Task 12: Every rule that counts samples, checked at 1000 a second; U'n'Eye

Spec §8 and §15.3. Each rule is checked one by one. A rule whose meaning is a duration is stated in ms, **in paramsets of wl-xeyes' own**. OpenIris sessions keep today's paramsets in samples, and their hashes do not change, so nothing OpenIris produced is recomputed. A stage chooses a paramset by the session's eye system.

| Rule | Where | Today (OpenIris, unchanged) | wl-xeyes paramset |
|---|---|---|---|
| `ValidityParams.dilate_samples` | `eye/detect/validity.py:89,126` | 5 | `dilate_ms` 10 |
| `ValidityParams.min_epoch_samples` | `validity.py:90,127` | 10 | `min_epoch_ms` 20 |
| Engbert-Kliegl `min_duration_samples` | `engbert_kliegl.py:26` | 6 | `min_duration_ms` 12 |
| Otero-Millan `min_isi_samples` | `otero_millan.py:203` | 10 ("20 ms at 500 Hz") | `min_isi_ms` 20 |
| BMD `gate_min_duration_samples` | `bmd.py:134` | 6 | `gate_min_duration_ms` 12 |
| consensus `DEFAULT_EVENT_F1_TOLERANCE_SAMPLES` | `eye/detect/consensus.py:152`, read at `schema/consensus.py:475` | 10 | `EVENT_F1_TOLERANCE_MS = 20.0` |
| velocity `_HALF_WINDOW` | `velocity.py:23` | 2 | **stays** 2: EK's 5-point differentiator, which wl-xcon's contract fixtures pin |
| registry floor | `registry.py:199-232` | 2 | **stays**: a one-sample event has amplitude 0 |
| REMoDNaV `_odd_samples` | `remodnav.py:556` | ms | already ms |
| U'n'Eye `MIN_PIECE_SAMPLES`, `WINDOW_SAMPLES`, `OVERLAP_SAMPLES` | `uneye.py:42,172,173` | 25, 50 000, 500 | **stay**, at the network's 500 Hz input |
| U'n'Eye `sampfreq` | `uneye.py:117` | `fs_hz` | at 1000/s, resample to 500 Hz or refuse: step 1 decides |
| barcode decode floor | `extract.py::min_sample_rate_hz` | 400 Hz | **stays**: 1000 Hz passes |
| blink pads, `max_glitch_ms`, `max_lost_ms`, `BLINK_MERGE_S`, BMD `block_s` | | ms or s | already durations |

**Files:**
- Create: `wl_xpreproc/eye/detect/durations.py`
- Modify:
  - `schema/detect.py`: registration; the `key_source` and `make` of `EyeValidity`, `EyeDetection` and Task 11's `CoarseValidity`;
  - `schema/consensus.py:475`;
  - `eye/detect/uneye.py`;
  - `nwb/gather.py:203` (`_paramsets`, and its caller `readiness`);
  - `daemon.py` (registers both systems' defaults).
- Test: `tests/eye/detect/test_rate_rules.py`, `tests/eye/detect/test_uneye_rate.py`, `tests/schema/test_xeyes_paramsets.py`

**Interfaces:**
- Produces:
  - `durations.DURATION_FIELDS = {"dilate_samples": "dilate_ms", "min_epoch_samples": "min_epoch_ms", "min_duration_samples": "min_duration_ms", "min_isi_samples": "min_isi_ms", "gate_min_duration_samples": "gate_min_duration_ms"}`.
  - `samples_from_ms(ms: float, fs_hz: float) -> int` is `round(ms * fs_hz / 1000)`.
  - `at_rate(params: dict, fs_hz: float) -> dict` drops `"eye_system"` and replaces each `*_ms` key by its `*_samples` key at `fs_hz`. A dict in samples passes through unchanged. `ValidityParams` and every detector's params class do not change.
  - `paramset_eye_system(params: dict) -> str` is `params.get("eye_system", OPENIRIS_SYSTEM)`. The constants are Task 1's. No string `"ohdpi"` is written here (Task 10's guardrail).
  - `register_default_paramsets(eye_system: str = OPENIRIS_SYSTEM) -> dict[str, int]`:
    - for `OPENIRIS_SYSTEM`, exactly today's dicts;
    - for `XEYES_SYSTEM`, the same dicts with `"eye_system": XEYES_SYSTEM` and the table's ms fields in place of their samples fields.
  - `EyeValidity`, `EyeDetection` and `CoarseValidity` (Task 11) pair a session only with paramsets whose `paramset_eye_system` is the session's eye system (Task 9's `eye_system`). Each `make` builds `ValidityParams` or detector params from `at_rate(params, fs_hz)`. `CoarseValidity` is never paired with an OpenIris paramset in samples (spec §15.3). `nwb/gather.py::_paramsets(eye_system)` picks the same way, and `readiness` passes the session's eye system.
  - `event_f1_tolerance_samples(eye_system: str, fs_hz: float) -> int` is 10 for `OPENIRIS_SYSTEM`, and `samples_from_ms(EVENT_F1_TOLERANCE_MS, fs_hz)` for `XEYES_SYSTEM`.
  - U'n'Eye:
    - OpenIris sessions, and `xeyes` at 500 Hz, run as today;
    - `xeyes` at 1000 Hz, per step 1's ruling, either each usable piece is decimated by 2 (`scipy.signal.decimate(x, 2, ftype="fir", zero_phase=True)`), run at 500 Hz, and each event's `[start, stop)` mapped to `[2·start, 2·stop)` and clipped to the piece; or it is refused;
    - `xeyes` at any other rate is refused.

    A refusal is an `EyeDetection` row with `status` `refused` and the reason "U'n'Eye's network was trained at 500 Hz; this recording is {fs_hz:g} Hz".

- [ ] **Step 1: Measure, then rule.**
  - On the Andersson set (`tests/eye/detect/_andersson.py`, 500 Hz), upsample each recording to 1000 Hz by linear interpolation. Compare (a) U'n'Eye at 500 Hz on the original, (b) the resample path on the upsampled trace, and (c) U'n'Eye at `sampfreq=1000`, recorded only. Score each against the coders' saccades (indices ×2 at 1000 Hz), as `test_uneye_validation.py::_scores` does.
  - **Rule:** resample if (b)'s recall ≥ (a)'s − 0.01 and its median onset and offset error ≤ 2 ms. Otherwise refuse.
  - Write the numbers and the ruling into the test's docstring, `docs/learnings.md` and `wl.yaml`'s `what:`, noting that real 1000/s recordings re-measure it.
- [ ] **Step 2: Record main's hashes.** On `main`, compute `content_hash` of `asdict(DEFAULT_VALIDITY_PARAMS)` and of each `_eye_detection_params(detector)`. Paste them as literals into the test below.
- [ ] **Step 3: Write the failing tests**

```python
def test_openiris_default_paramset_hashes_are_unchanged():
    assert {name: content_hash(params) for name, params in ohdpi_defaults().items()} == MAINS_HASHES
def test_an_xeyes_session_gets_the_ms_paramsets(...):
    rows = (detect.EyeValidity & xeyes_key).fetch(as_dict=True)
    assert sorted(row["eye"] for row in rows) == ["left", "right"]           # one row per eye
    for params in (paramset_of(row) for row in rows):
        assert params["eye_system"] == XEYES_SYSTEM and params["dilate_ms"] == 10 and "dilate_samples" not in params
def test_coarse_validity_gets_the_ms_paramsets_at_rate(...): ...      # CoarseValidity rows of an xeyes session: only xeyes paramsets, masked through at_rate
def test_an_openiris_session_gets_only_its_own_paramsets(...): ...
@pytest.mark.parametrize(("ms", "fs", "n"), [(10, 500, 5), (10, 498.55, 5), (20, 498.55, 10), (12, 498.55, 6), (10, 1000, 10), (20, 1000, 20)])
def test_a_duration_counts_the_samples_it_did(ms, fs, n): assert samples_from_ms(ms, fs) == n
def test_the_ms_paramset_masks_the_reference_trace_as_today(...): ...  # validity_labels on the OpenIris reference trace: at_rate(xeyes defaults) == today's
def test_uneye_at_1000_is_resampled_or_refused_never_run(...): ...     # per step 1's ruling; `_network` never sees sampfreq 1000
def test_uneye_at_750_is_refused_with_its_reason(...): ...
```

- [ ] **Step 4: Run them and watch them fail.** **Step 5: Implement as named.**
- [ ] **Step 6: Run** `tests/eye/detect tests/schema/test_xeyes_paramsets.py tests/schema/test_detect_populate.py tests/schema/test_consensus_populate.py tests/schema/test_coarse_calibration.py tests/schema/test_guardrails.py` with the NSLR, BMD and OpenIris references set, and watch them pass. **Commit** as `feat(detect): wl-xeyes' durations in ms, in paramsets of its own; U'n'Eye kept to 500 Hz`.

---

### Task 13: Several pieces in one session, for both trackers

Spec §9: the single-segment refusals at `nwb/gather.py:719-723`, `schema/detect.py:340,714` and `schema/main_sequence.py:151` are lifted. Detection runs per piece. No run or event crosses a gap.

**Files:**
- Modify:
  - `wl_xpreproc/schema/eye.py` (add `session_pieces`);
  - `schema/detect.py` (`EyeValidity.make`, `EyeDetection.make`, Task 11's `CoarseValidity.make`, `_repaired_gaze`, `_inside`, `_gaps_inside`, `_loss_inside` over a list of piece slices);
  - `schema/eye.py`'s `_calibrate` (Task 11), which reads the dots' holds through `session_pieces` for both `EyeCalibration` and `CoarseCalibration`;
  - `schema/main_sequence.py:131-180`;
  - `nwb/gather.py::_eye` and `_edges`;
  - `eye/detect/validity.py` (`ValidityMask.concatenate`);
  - `synth/recipe.py` and `synth/ohdpi.py` (`eye_split_at_s: float | None = None`: OpenIris's recording written as two files, the second starting 1 s after the split. OpenIris is not under the goldens rule).
- Test: `tests/schema/test_multi_piece.py`; three of the `waits_on_v1` tests below (two xeyes recordings, a restart, an absent) live in `tests/timebase/test_xeyes_pieces_v1.py`, as they need no database. The coarse one needs the database and lives in `tests/schema/test_multi_piece.py`. `tests/schema/test_nwb_build.py::test_a_session_with_two_ohdpi_segments_is_refused` is replaced by `test_a_session_with_two_eye_pieces_is_one_file`.

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class PlacedPiece: segment: dict; piece: EyePiece; rows: slice`. `rows` is the piece's rows within the session's concatenation.
  - `session_pieces(session_key: dict, session_dir: Path) -> list[PlacedPiece]` gives the session's eye pieces in `start_s` order. The rows are concatenated in that order. If their `fs_hz` differ, it raises `ValueError("eye pieces at different rates: ...")`, and each stage refuses with those words.
  - Every per-sample computation runs per piece, over that piece's rows ∩ its covered span (today's `placed`):
    - glitch repair, velocity, `validity_labels`, `fill_lost` and each detector;
    - `CoarseValidity`'s mask, by the same per-piece path as `EyeValidity`'s;
    - its runs are offset by `rows.start` and concatenated.

    `EyeValidity`'s `span_row_start/stop`, and every `Run`'s `run_start/run_stop`, index the concatenation. The table definitions do not change.
  - `ValidityMask.concatenate(masks: Sequence[ValidityMask]) -> ValidityMask` joins the labels. Each fraction is weighted by the samples its piece's fraction was taken over.
  - The NWB file uses one timestamps array of session seconds, the pieces' times end to end, with the gaps empty (spec §9). `_edges` is per piece.
  - With one piece, every output is what it was. The frozen cases and the OpenIris reference prove it.

- [ ] **Step 1: Write the failing tests**

```python
def test_an_openiris_session_in_two_files_is_masked_detected_and_published(...):   # eye_split_at_s=6.0
    assert len(session_pieces(key, session_dir)) == 2
    assert result.status == "written"
def test_no_run_or_event_crosses_a_piece_boundary(...):
    bounds = [p.rows.stop for p in pieces[:-1]]
    for run in validity_runs + detection_runs:
        assert not any(run["run_start"] < b < run["run_stop"] for b in bounds)
def test_a_piece_keeps_its_own_times(...): ...           # session times of piece 2 == its own Segment's, never shifted by piece 1
def test_one_piece_is_what_it_was(...): ...              # the single-file synthetic eye session's rows, byte-equal before and after
def test_pieces_at_two_rates_are_refused_in_words(...): ...
@waits_on_v1("two_long_pieces")
def test_two_xeyes_recordings_are_two_pieces_with_a_named_gap_and_nothing_shifted(): ...
    # extract each piece of the v1 golden; each piece's first decoded barcode's start_us equals what.json's, within one period
@waits_on_v1("two_long_pieces")
def test_coarse_validity_and_calibration_run_per_piece(...): ...   # in tests/schema/test_multi_piece.py: no CoarseValidity run crosses a piece boundary
@waits_on_v1("restarts")
def test_a_restart_is_placed_as_its_own_piece(): ...
@waits_on_v1("absent")
def test_an_absent_hole_shifts_no_later_barcode(): ...
```

- [ ] **Step 2: Run them and watch them fail.** **Step 3: Implement as named.**
- [ ] **Step 4: Run** `tests/schema/test_multi_piece.py tests/schema/test_detect_populate.py tests/schema/test_main_sequence_populate.py tests/schema/test_nwb_build.py tests/nwb tests/schema/test_nwb_frozen_rebuild.py tests/schema/test_guardrails.py` with the OpenIris reference set, and watch them pass.
- [ ] **Step 5: Commit** as `feat(eye): a session's eye data in several pieces, each timed and detected alone`.

---

### Task 14: The published file, at the next free layout

`N` below is the next free layout: `LAYOUT + 1` on the branch's base (3 on 321ade0). Eye maps holds 3 on its unmerged branch, so whichever of the two merges second renumbers `N` and re-freezes (spec §9, Gates).

**Files:**
- Modify:
  - `wl_xpreproc/nwb/layout.py` (`LAYOUT = N`);
  - `wl_xpreproc/nwb/eye.py`;
  - `wl_xpreproc/nwb/gather.py`;
  - `wl_xpreproc/nwb/read_layouts/declared.py` and `expected.py`, as the layout-2 commits did;
  - `tests/schema/frozen_cases.py` (a kind `"xeyes"`: Task 6's `xeyes` recipe, landed and built like kind `"eye"`).
- Create:
  - `docs/fixtures/nwb/layout-N.json`;
  - `wl_xpreproc/nwb/read_layouts/vN.py`;
  - the frozen case `docs/fixtures/nwb/vN/xeyes/`.
- Modify: `wl.yaml` (`nwb-session` points at `layout-N.json`; run `wl-check`).
- Test: `tests/nwb/test_nwb_xeyes.py`, plus the layout tests in place.

**Interfaces:**
- Produces: for a wl-xeyes session (spec §9):
  - `pupil_{eye}` is `pupil_mm`;
  - each eye's marks are **columns beside that eye's validity table** (spec §9).
    - Beside `eye_validity_{eye}`, in the same `behavior` module, is a table `eye_marks_{eye}`, one row per gaze sample.
    - Its columns are `timestamp` (the gaze's session seconds) and four uint8 columns: `live_fine`, `judged_fine`, `live_coarse`, `judged_coarse`.
    - Each column's description gives the mark table 0-7.
    - `eye_validity_{eye}` itself is unchanged;
  - `coarse_raw_{eye}` is pixels, `gaze_coarse_{eye}` is degrees, and each has a validity table `validity_coarse_{eye}`;
  - the calibration table `calibration_coarse` has `CALIBRATION_FIELDS`;
  - `eye_pieces` is a `TimeIntervals` with `start_time`, `stop_time`, `kind` (`"piece"` or `"gap"`) and `segment_id` (`""` for a gap);
  - in the notes:
    - per piece, "eye piece 1/0: wl-xeyes' promised times (300 rows) agree with the barcode within X ms", or "...differ by up to X ms, beyond the bound Y ms: a warning, not used for timing";
    - for each `EyeRecordingNote`, its text;
    - with `session_over`, "the session's record says it is over". No author is named, and who said it is never read or published.
- An OpenIris file changes only in its layout number.

- [ ] **Step 1: Write the failing tests**

```python
def test_an_xeyes_file_has_its_marks_coarse_and_pieces(...): ...   # eye_marks_{eye} beside eye_validity_{eye}, its four named columns, one row per gaze sample
def test_the_cross_check_is_in_the_notes(...): ...
def test_an_openiris_file_is_byte_stable_but_for_layout(...): ...   # the layout tests in place, re-frozen
def test_no_person_is_named_in_the_file(...): ...                    # every string in the file
```

- [ ] **Steps 2-5: Run them and watch them fail; implement; freeze the new case (the inputs' commit must be clean, not `+uncommitted`); run `tests/nwb tests/schema/test_nwb_layout.py tests/schema/test_nwb_frozen_rebuild.py tests/schema/test_guardrails.py` and watch them pass; commit** as `feat(nwb): a wl-xeyes session's file, layout N`.

---

### Task 15: The listing names the eye system; wl.works is told

**Files:**
- Modify:
  - `wl_xpreproc/listing/entry.py` (`SessionFacts.eye_system`, `gather_all`, `build_entry`);
  - `wl_xpreproc/contracts/protocol.py` (`SessionEntry.eye_system`; `ListedFlagCode` gains `eye_recording_warning` and `eye_cross_check_outside`; `_without_absent_kiosk` becomes `_without_absent`, dropping `kiosk` and `eye_system` when null);
  - `docs/schemas/` (`wlxpp schemas export`);
  - `docs/pending-wl-works-amendments.md` (a new `# OPEN — ...` section).
- Test: `tests/listing/test_eye_system_listing.py`

**Interfaces:**
- Produces:
  - `entry["eye_system"]` is `"ohdpi"` or `"xeyes"` for a session with a tracker, and absent otherwise. It is Task 9's `eye_system`, decided by which eye folder has data, never by `AcquisitionSystem` rows. The code writes `OPENIRIS_SYSTEM`/`XEYES_SYSTEM`, never the string.
  - Flags:
    - one `eye_recording_warning` per `EyeRecordingNote`, with `segment_id` when the note names a piece;
    - one `eye_cross_check_outside` per `XeyesCrossCheck` row with `within = 0`.
  - The amendment says:
    - what the field and the two flags mean;
    - that every OpenIris session's entry, and so its digest, changes once, at deploy, when it gains `eye_system: "ohdpi"`;
    - that a wl-xeyes session's NWB file is at layout N.

- [ ] **Step 1: Write the failing tests**

```python
def test_an_openiris_session_names_ohdpi(...): ...
def test_an_xeyes_session_names_xeyes_and_its_warnings(...): ...
def test_a_session_without_an_eye_tracker_has_no_eye_system_key(...): ...
```

- [ ] **Steps 2-5: Run them and watch them fail; implement; run `tests/listing tests/schema/test_session_listing.py tests/contracts tests/schema/test_guardrails.py` and watch them pass; commit** as `feat(listing): a session names its eye tracker`.

---

### Task 16: End to end, the whole suite, and the handoff

**Files:**
- Create:
  - `tests/schema/test_nwb_xeyes_demo.py`, a copy of `tests/schema/test_nwb_demo.py` whose session is the `xeyes` recipe and the `xeyes-1000` recipe, landed through the watcher (`scan_once`) rather than by hand;
  - `docs/handoffs/2026-12-19-xeyes-reader.md`.
- Modify: `docs/learnings.md` and `wl.yaml`, if a lesson was paid for.

- [ ] **Step 1: Write the test.** It covers both rates. For each:
  - the session is landed, timed (`SystemTimebase` `fitted`), calibrated, masked and detected;
  - the cross-check is within the bound;
  - the file is built at layout N;
  - the listing names `xeyes`.

  It runs as a test of the whole chain: a failure is a finding about the code, and the fixture is not changed.
- [ ] **Step 2: Run the whole suite once, on 3.11 and on 3.13, with every reference set** (Global Constraints). This run is the final review's gate; the merge-gating run comes after Task 17. Expect every test to pass but the `waits_on_v1` ones, which skip with their reasons. Count those skips and list them in the handoff.
- [ ] **Step 3: Write the handoff.** It covers:
  - what was built;
  - Task 1's live-schema proof;
  - Task 12's ruling and its numbers;
  - the waiting tests;
  - the layout number and who renumbers.
- [ ] **Step 4: Commit** as `test: a wl-xeyes session end to end, at 500 and 1000 a second`.

---

### Task 17 (WAITING on wl-xeyes): version 1

The merge waits for this task (spec §6). Do it once wl-xeyes says its goldens are re-made at version 1.

**Files:**
- Create: `tests/fixtures/xeyes/v1/...`, copied byte for byte at wl-xeyes' commit, with a row in `PROVENANCE.md`.
- Delete: `tests/fixtures/xeyes/v0/`.
- Modify:
  - `tests/xeyes_goldens.py`: `V0` is replaced by `V1 = XEYES_FIXTURES / "v1"`; `GOLDEN` and `WHAT` are read from `V1`; `V1_CASES` names each case's folder;
  - `tests/test_xeyes_fixtures.py`: `test_the_goldens_are_the_sizes_wl_xeyes_wrote`, which pins v0's sizes, is removed;
  - `wl_xpreproc/eye/xeyes.py` (`READ_VERSIONS = frozenset({1})`);
  - `wl_xpreproc/synth/xeyes_live.json` (re-copied from the version-1 500 golden);
  - `wl.yaml` (`consumes: xeyes-files`'s `why` names the new commit; run `wl-check`).

- [ ] **Step 1: Re-copy the goldens** at wl-xeyes' commit, as in Task 2. Read every file through for names and paths before committing.
- [ ] **Step 2: Fill in `V1_CASES`.** Each name is wl-xeyes' folder for that feature. Every `waits_on_v1` test now runs.
- [ ] **Step 3: Accept version 1 only.** Add `test_version_0_is_now_unreadable`.
- [ ] **Step 4: Run `tests/eye tests/timebase tests/ingest tests/schema/test_multi_piece.py tests/test_xeyes_fixtures.py tests/schema/test_guardrails.py` and watch them pass.** A failure is a finding about our reader or about wl-xeyes' files: diagnose it. The fixture stays as it was copied.
- [ ] **Step 5: Re-freeze `docs/fixtures/nwb/vN/xeyes/`** if the template's change moved it. Then run the whole suite on 3.11 and 3.13 with every reference set. This task changes the fixtures and the accepted version, so this run, not Task 16's, gates the merge (Global Constraints).
- [ ] **Step 6: Commit** as `feat(eye): wl-xeyes' files at version 1, and only those`.
