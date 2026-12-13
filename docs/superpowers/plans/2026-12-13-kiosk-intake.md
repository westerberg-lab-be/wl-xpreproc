# Kiosk Intake Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Take in a group-cage kiosk session as one ordinary pipeline session per animal per lab day, each a self-contained copy, with no animal's data in another's.

**Architecture:** A new kiosk pass in the watcher finds `<sid>/<animal>/session_manifest.yaml` under a folder holding `kiosk/`. It verifies in place, then builds one copy per lab day under `<root>/kiosk-animals/<animal>/<lab_day>/<sid>/` and lands each copy through the existing `_scan_one`. From there every stage runs unchanged, except at four points that read `kiosk-day.json` in the session folder:
- the event stream is cut to the animal's day before assembly;
- the rig-record readers keep the day's lines and read the kiosk's own rows;
- lab time reads `kiosk/`;
- the published file and listing name the kiosk session.

The kiosk folder is freed only when every animal-day from it is archived.

**Tech Stack:** Python 3.11 and 3.13, DataJoint 2.x on MySQL (testcontainers), pydantic contracts, pynwb, BLAKE3, `zoneinfo`.

**Spec:** `docs/superpowers/specs/2026-12-13-kiosk-intake-design.md` (approved 2026-12-13).

## Gates (read before starting)

- **Start only when wl-xcon's end-row and killed-block fix is committed on its `kiosk-design`**, with its row shapes. Xcon sends them. Tasks 1-6 and 8-10 need nothing else from wl-xcon.
- **Task 7 waits for those row shapes.** Before Task 7's first step, read wl-xcon's committed code at the sha Xcon gives. Then write the exact key names into this plan's Task 7 (a plan amendment, committed).
- **Task 11 waits for wl-xcon's per-animal manifest, `kiosk/DONE` and a simulated kiosk folder.** They come after wl-xcon's kiosk merges.
- **Base:** branch `feat/kiosk-intake` from `main` at the time of starting. If `feat/eye-maps-per-rerun` (layout 2) has not merged, ask the user before starting, because Task 8 takes the next layout number.

## Global Constraints

- One pipeline session per animal per lab day. Each is keyed `(subject, session_datetime)` and published as that animal's own file for that day.
- No other animal's trial, run, block or event code in an animal's session or published file.
- A staff member's name (`asserted_by`, `by`) is never stored or published. Only "a staff member asserted it" (`identity_source == "staff_asserted"`) is kept.
- A trial number above `TRIAL_ID_MAX = 32767` in a kiosk day refuses that session's events with the reason. It never drops a trial silently.
- Nothing changes how a rig's session is found, landed or built. Every existing test passes unchanged.
- Quarantine reasons stay within today's `QUARANTINE_REASONS` (it is a MySQL enum): `session_id_mismatch`, `manifest_invalid`, `checksum_mismatch`, `unexpected_failure`.
- The repository is public. A fixture names no person and no home path.
- Commits end with the two attribution lines the session gives. Each lesson paid for goes in `docs/learnings.md` and in wl.yaml's learnings `what:`, in the same commit. Run `wl-check` after any wl.yaml change.
- Tests: during each task, run the task's targeted tests on 3.11. At the end, run the whole suite once on both interpreters, with every reference set.

## Review Focus

1. **A kiosk folder scanned twice, or a crash between copy and landing.** The second scan must not copy again, or leave a `.part` folder that becomes a session. Test: `test_second_scan_copies_nothing_and_lands_already` and `test_a_left_part_folder_is_never_a_session` (Task 4).
2. **An animal whose trials straddle Brussels midnight inside one trial.** The trial belongs to its line's `lab_day`, never to both days. Test: `test_a_trial_across_midnight_is_in_its_lines_day_only` (Task 5).
3. **Two animals' trials adjacent in the stream with no gap.** The cut keeps exactly the words from `TRIAL_START` to `TRIAL_END` of each kept trial. Test: `test_back_to_back_trials_of_two_animals_split_exactly` (Task 6).
4. **A kiosk folder with a file listed by no marker** (a stray file staff left). It is never copied silently, and it blocks freeing. Test: `test_an_unlisted_file_is_reported_and_blocks_freeing` (Task 10).
5. **An animal ID that differs from its folder name only by case.** It is compared with `same_animal`, as subjects are today. Test: `test_animal_folder_compares_like_subjects` (Task 2).

---

### Task 1: Contracts: `animal_folder`, the kiosk names, `kiosk-day.json`

**Files:**
- Modify: `wl_xpreproc/contracts/manifest.py` (add the field)
- Modify: `wl_xpreproc/contracts/done.py` (`_known_system` accepts `kiosk`)
- Create: `wl_xpreproc/contracts/kiosk.py`
- Test: `tests/contracts/test_kiosk_contracts.py`

**Interfaces:**
- Produces:
  - `SessionManifest.animal_folder: str | None = None`. Validation: no `/`, not empty, not `.` or `..`.
  - `contracts.kiosk.KIOSK_DIRNAME = "kiosk"` and `KIOSK_ANIMALS_DIRNAME = "kiosk-animals"`.
  - `KIOSK_DAY_FILENAME = "kiosk-day.json"` and `XCON_MANIFEST_COPY = "xcon-session_manifest.yaml"`.
  - `@dataclass(frozen=True) class KioskDay: session_id: str; animal_folder: str; lab_day: datetime.date; kiosk_dir: str`.
  - `read_kiosk_day(session_dir: Path) -> KioskDay | None`, which returns `None` when the file is absent and raises `ValueError` when it is malformed.
  - `write_kiosk_day(session_dir: Path, day: KioskDay) -> None`.
  - `LAB_ZONE = ZoneInfo("Europe/Brussels")`.
  - `day_start(lab_day: datetime.date, session_started_at: datetime.datetime) -> datetime.datetime`: the session's own `started_at` when that falls on `lab_day` in `LAB_ZONE`, else midnight of `lab_day` in `LAB_ZONE`. Always tz-aware.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_manifest_without_animal_folder_reads_as_before(): ...  # every fixture manifest parses; animal_folder is None
def test_animal_folder_refuses_a_slash_dot_or_empty():
    for bad in ("a/b", "", ".", ".."):
        with pytest.raises(ValidationError): SessionManifest(**BASE, animal_folder=bad)
def test_a_kiosk_marker_names_its_system():
    assert DoneMarker(schema_version=1, system="kiosk", transfer_finished_at=AWARE, files=[]).system == "kiosk"
def test_kiosk_day_round_trips(tmp_path):
    day = KioskDay("2027-01-04_01", "monkA", datetime.date(2027, 1, 5), "/s/2027-01-04_01")
    write_kiosk_day(tmp_path, day); assert read_kiosk_day(tmp_path) == day
def test_no_kiosk_day_file_is_none(tmp_path): assert read_kiosk_day(tmp_path) is None
def test_day_start_is_the_session_start_on_its_first_day_and_midnight_after():
    started = datetime.datetime(2027, 1, 4, 15, 30, tzinfo=LAB_ZONE)
    assert day_start(datetime.date(2027, 1, 4), started) == started
    assert day_start(datetime.date(2027, 1, 5), started) == datetime.datetime(2027, 1, 5, tzinfo=LAB_ZONE)
```

- [ ] **Step 2: Run them and watch them fail.** Run `pytest tests/contracts/test_kiosk_contracts.py -q`. Expected: ImportError, or ValidationError for `animal_folder`.
- [ ] **Step 3: Implement the field, the system name and `contracts/kiosk.py` as named.** `kiosk` is allowed only in `DoneMarker._known_system`, never in `SYSTEMS`, so `SessionLayout.system_dir` still refuses it.
- [ ] **Step 4: Run them, plus `tests/contracts tests/ingest -q`, and watch them pass.** Expected: all pass.
- [ ] **Step 5: Commit** as `feat(contracts): a kiosk animal's manifest field, the kiosk marker and the day file`.

### Task 2: A synthetic kiosk session, and finding and checking an animal in place

**Files:**
- Create: `wl_xpreproc/synth/kiosk.py` (the fixture builder; synthetic, never a real recording)
- Create: `wl_xpreproc/ingest/kiosk.py`
- Test: `tests/synth/test_kiosk_synth.py`, `tests/ingest/test_kiosk_find.py`

**Interfaces:**
- Consumes: Task 1's contracts.
- Produces:
  - `synth.kiosk.write_kiosk_session(root: Path, spec: KioskSpec) -> Path` writes `<root>/<sid>/` with:
    - `syncbox/` (a sync-box stream built with `synth/timeline.py` and `synth/syncbox.py`, as the demo tests do) and its marker;
    - `kiosk/` holding `session.jsonl`, `words.jsonl`, `clock.jsonl`, `dose_intents.jsonl`, `faces/x.png` and its `DONE`;
    - one `<animal>/` per animal with a lane: `session_manifest.yaml` and `xcon/` (`trials.jsonl` with `gap` rows, `trial_starts.jsonl`, `runs.jsonl`, `config.json`, `doses.jsonl`, `DONE`);
    - a drinker folder with `doses.jsonl` only.
  - `KioskSpec` fields:
    - `session_id: str`, `started_at: datetime`;
    - `animals: tuple[str, ...]`, `drinker: str | None`;
    - `trials: tuple[tuple[str, int, str, str], ...]`, each `(animal, wire trial number, lab_day ISO, rig outcome)` in stream order;
    - `restart_after_trial: int | None`, `staff_stop: tuple[str, int] | None` (animal, after trial).
    - Run and block numbers on the wire are session-wide, with one of each skipped after a restart, as wl-xcon's `kiosk.py` numbers them. Each lane's records use its own numbers, and `numbered` rows map the two.
  - `ingest.kiosk.kiosk_folders(root: Path) -> list[Path]`: children of `root` with a `kiosk/` folder and no `session_manifest.yaml`. Never `kiosk-animals/`. Guarded like `_candidate_dirs`.
  - `animal_dirs(kiosk_dir: Path) -> list[Path]`: children of `kiosk_dir` holding a `session_manifest.yaml`.
  - `AnimalCheck = Literal["ready", "waiting"] | tuple[Literal["quarantine"], str, dict]`.
  - `check_animal(kiosk_dir: Path, animal_dir: Path, *, verify: bool) -> tuple[AnimalCheck, SessionManifest | None]`, checked in this order:
    1. The manifest parses (else `manifest_invalid`).
    2. `manifest.session_id == kiosk_dir.name` (else `session_id_mismatch`).
    3. `animal_folder` is set and `same_animal(animal_folder, animal_dir.name)` (else `manifest_invalid`, detail `{"animal_folder": ...}`).
    4. If `xcon/DONE`, `kiosk/DONE` or a listed system's marker is absent: `waiting`.
    5. Every marker's files verify by BLAKE3 where they lie (else `checksum_mismatch`, with the mismatches in detail). Reuse `ingest/verify.py::_check_files` and do not copy it.
    6. Otherwise `ready`.
  - `unlisted_files(kiosk_dir: Path) -> list[str]`: paths relative to `kiosk_dir` that no marker under it lists (`kiosk/DONE`, each system's `DONE`, each animal's `xcon/DONE`), leaving out the markers themselves and the manifests.

- [ ] **Step 1: Write the failing tests**

```python
def test_the_synthetic_kiosk_has_every_file_its_markers_list(tmp_path): ...  # BLAKE3 of each listed file matches
def test_kiosk_folders_skip_rig_sessions_and_kiosk_animals(tmp_path): ...    # a rig session beside it: not listed
def test_animal_dirs_skip_the_drinker(tmp_path): ...                         # drinker has no manifest
def test_a_ready_animal(tmp_path): assert check_animal(k, k/"monkA", verify=True)[0] == "ready"
def test_waiting_without_kiosk_done(tmp_path): ...                           # delete kiosk/DONE -> "waiting"
def test_session_id_disagreeing_with_the_kiosk_folder(tmp_path): ...         # ("quarantine","session_id_mismatch",…)
def test_animal_folder_disagreeing_with_its_folder(tmp_path): ...            # ("quarantine","manifest_invalid",…)
def test_animal_folder_compares_like_subjects(tmp_path): ...                 # "MonkA" vs folder "monka": ready
def test_a_changed_shared_byte_is_a_checksum_mismatch(tmp_path): ...         # flip one byte in kiosk/session.jsonl
def test_unlisted_files_names_a_stray(tmp_path): ...                         # kiosk/notes.txt -> ["kiosk/notes.txt"]
```

- [ ] **Step 2: Run them and watch them fail.** Run `pytest tests/synth/test_kiosk_synth.py tests/ingest/test_kiosk_find.py -q`. Expected: ImportError.
- [ ] **Step 3: Implement `synth/kiosk.py`, then `ingest/kiosk.py`, as named.** wl-xcon's amendments section (named in the spec's header) gives the shapes of the synthetic `session.jsonl` rows: `numbered` (`animal`, `level`, `own`, `wire`), `lane_opened`, `restarted`, `closed` (with `behind`) and `lab_day`. Trial lines carry `trial_in_animal`, `identity_source`, `asserted_by` (a placeholder actor map, never a name) and `lab_day`. Run every test that checks for names (`tests/test_guardrails.py`) with this task's tests.
- [ ] **Step 4: Run the tests, plus `tests/test_guardrails.py`, and watch them pass.**
- [ ] **Step 5: Commit** as `feat(ingest): find a kiosk's animals and check each in place`.

### Task 3: The day copy

**Files:**
- Modify: `wl_xpreproc/ingest/kiosk.py`
- Test: `tests/ingest/test_kiosk_copy.py`

**Interfaces:**
- Consumes: Task 2's `check_animal`, `synth.kiosk`; Task 1's `KioskDay`, `day_start`.
- Produces:
  - `lab_days(animal_dir: Path, subject: str) -> list[datetime.date]`: the sorted, distinct `lab_day` values of the animal's trial lines in `xcon/trials.jsonl`, skipping `gap` rows.
  - `day_root(root: Path, animal_folder: str, lab_day: datetime.date) -> Path` returns `root / KIOSK_ANIMALS_DIRNAME / animal_folder / lab_day.isoformat()`.
  - `build_day_copy(kiosk_dir: Path, animal_dir: Path, manifest: SessionManifest, lab_day: datetime.date, root: Path) -> Path` returns the copy's session folder, `day_root(...) / manifest.session_id`. It holds:
    - the day manifest, which is wl-xcon's with `started_at = day_start(lab_day, manifest.started_at)`, written as `session_manifest.yaml`;
    - wl-xcon's manifest byte for byte, as `XCON_MANIFEST_COPY`;
    - `kiosk-day.json`;
    - the animal's `xcon/` whole, `kiosk/` whole, and each `expected_systems` folder whole.

  The copy is written to `<dest>.part-<uuid4 hex>` beside `dest`. Each copied file is then checked by BLAKE3 against its marker, and the folder is renamed into place with `os.rename`. A destination that already exists is left alone and returned unchanged.

- [ ] **Step 1: Write the failing tests**

```python
def test_two_lab_days_make_two_copies_each_whole(tmp_path): ...       # both copies hold the whole xcon/ and kiosk/
def test_each_day_manifest_has_its_own_started_at(tmp_path): ...     # day 1 = session start; day 2 = 00:00 Brussels
def test_xcon_manifest_is_kept_byte_for_byte(tmp_path): ...
def test_the_kiosk_day_file_names_the_day(tmp_path): ...
def test_a_failed_copy_leaves_no_session(tmp_path, monkeypatch): ...  # make the BLAKE3 check fail: no dest, no .part left
def test_an_existing_copy_is_not_rewritten(tmp_path): ...             # mtime unchanged on a second call
```

- [ ] **Step 2: Run them and watch them fail.** Expected: AttributeError (`lab_days` missing).
- [ ] **Step 3: Implement as named.** `shutil.copytree` per folder, then the BLAKE3 check with `contracts/done.py`'s hashing helper, then the rename. A failed check removes the `.part` folder and raises `ValueError` naming the file.
- [ ] **Step 4: Run and watch them pass.**
- [ ] **Step 5: Commit** as `feat(ingest): a kiosk animal's day copied whole and moved into place`.

### Task 4: The kiosk pass in the scan, and `ingest.KioskCopy`

**Files:**
- Modify: `wl_xpreproc/ingest/watcher.py` (`scan_once`)
- Modify: `wl_xpreproc/schema/ingest.py` (add `KioskCopy`)
- Test: `tests/ingest/test_kiosk_scan.py`

**Interfaces:**
- Consumes: Tasks 2 and 3.
- Produces:
  - The `ingest.KioskCopy(dj.Manual)` table:
    - key `-> pipeline.Session`;
    - attributes `kiosk_dir: varchar(255)`, `animal_folder: varchar(64)`, `lab_day: date`, `copied_at: datetime(6)`.
  - `scan_once` adds one entry per animal-day copy, keyed by `str(copy_dir)`. Its outcome is `_scan_one(copy_dir, …)` with the copy's `day_root` as its root.
  - An animal that is not ready adds one entry keyed by `str(animal_dir)`: `Outcome.DEFERRED` when waiting, `Outcome.QUARANTINED` when quarantined. The quarantine is written through `landing.quarantine(str(animal_dir), reason=…, detail=…, prefix=…)`.
  - Under `refuses_new_sessions(root)` every kiosk entry is `Outcome.REFUSED`, and nothing is copied.
  - A `KioskCopy` row is written once its copy has landed (`Outcome.INGESTED`).
  - The kiosk pass runs per animal under the same broad `try` as `_scan_one`, so one animal's fault never loses another's.

- [ ] **Step 1: Write the failing tests** (DB tests, with the `dj_conn`, `prefix` and `daemon.activate_all` fixtures as in `tests/schema/test_xcon_manifest_demo.py`)

```python
def test_each_animal_day_lands_as_its_own_session(...): ...   # 2 animals × 2 days -> 4 Ingestion rows, 4 KioskCopy rows
def test_the_drinker_lands_nothing(...): ...
def test_second_scan_copies_nothing_and_lands_already(...): ...   # outcomes ALREADY; no new folders
def test_a_left_part_folder_is_never_a_session(...): ...          # a stray <dest>.part-x: not a candidate, not landed
def test_a_quarantined_animal_does_not_stop_the_other(...): ...
def test_tight_scratch_refuses_and_copies_nothing(...): ...       # patch watcher.scratch_headroom -> (0, False)
def test_a_rig_session_beside_a_kiosk_lands_as_before(...): ...
```

- [ ] **Step 2: Run them and watch them fail.**
- [ ] **Step 3: Implement as named.** Add `KioskCopy` next to `Ingestion`.
- [ ] **Step 4: Run the task's tests, plus `tests/ingest tests/schema/test_xcon_manifest_demo.py`, and watch them pass.**
- [ ] **Step 5: Commit** as `feat(ingest): the scan takes a kiosk session in, one animal-day at a time`.

### Task 5: The kiosk day in the rig-record readers and lab time

**Files:**
- Create: `wl_xpreproc/events/kiosk.py`
- Modify:
  - `wl_xpreproc/events/rigtrials.py` (`read_rig_trials`)
  - `wl_xpreproc/events/rigruns.py` (`read_rig_runs`)
  - `wl_xpreproc/timebase/labtime.py` (`read_clock_rows`, `read_lab_timeline`)
- Test: `tests/events/test_kiosk_records.py`, `tests/timebase/test_kiosk_labtime.py`

**Interfaces:**
- Consumes: Task 1's `read_kiosk_day`; Task 2's synthetic session.
- Produces:
  - `events.kiosk.Numbered = dict[tuple[str, int], int]`, mapping `(level, own)` to `wire` for one animal, where `level` is `"run"` or `"block"`.
  - `read_numbered(session_dir: Path, animal: str) -> Numbered`, from `kiosk/session.jsonl`'s `numbered` rows, compared with `same_animal`.
  - `day_trial_numbers(session_dir: Path, subject: str) -> frozenset[int] | None`: the wire trial numbers on the animal's trial lines of the copy's `lab_day`, or `None` when the session is not a kiosk day.
  - `RigTrial` gains:
    - `trial_in_animal: int | None`, `identity_source: str | None`, `lab_day: datetime.date | None`;
    - `staff_asserted: bool`, true exactly when `identity_source == "staff_asserted"`.
    - `asserted_by` is read nowhere.
  - In a kiosk day, `read_rig_trials`:
    - reads `kind == "gap"` rows as breaks, never as trials or problems;
    - keeps only lines whose `lab_day` is the copy's.
  - In a kiosk day, `read_rig_runs` keeps the day's runs. Each `RigRun.number` is the wire number, mapped through `read_numbered`, so it joins the stream's run numbers as on a rig. `RigRun` gains `own_number: int | None`.
  - `read_clock_rows` and `read_lab_timeline` read `kiosk/clock.jsonl` and `kiosk/words.jsonl` when `read_kiosk_day(session_dir)` is not `None`, and `xcon/`'s otherwise.
  - `behind_files(session_dir: Path, animal: str) -> tuple[str, ...]`: the files the session log's `closed` row names as left `behind` for this animal, sorted, and empty when the record is whole. This covers a shortfall declared final (design §5.7).

- [ ] **Step 1: Write the failing tests**

```python
def test_gap_rows_are_breaks_not_problems(tmp_path): ...            # problems == []; no RigTrial from a gap row
def test_only_the_copys_day_is_read(tmp_path): ...
def test_a_trial_across_midnight_is_in_its_lines_day_only(tmp_path): ...
def test_staff_assertion_is_a_flag_and_no_name(tmp_path): ...       # no RigTrial field holds the asserted_by value
def test_left_and_animal_changed_are_kept_as_rig_outcomes(tmp_path): ...
def test_runs_join_by_their_wire_number(tmp_path): ...              # own 1 -> wire 3 after another animal's run 2
def test_a_rig_session_reads_exactly_as_before(tmp_path): ...       # an existing fixture: identical RigRecord
def test_lab_time_reads_the_kiosk_words_on_a_kiosk_day(tmp_path): ...
def test_a_record_left_behind_names_its_files(tmp_path): ...       # closed row behind -> ('trials.jsonl',)
```

- [ ] **Step 2: Run them and watch them fail.**
- [ ] **Step 3: Implement as named.** `lane_row` read-back follows wl-xcon's `record.whole_lines` at the sha Xcon gives. Read that function there and port it with a citation. Declare it under `tools:` in wl.yaml with `forked_from` at that full sha, and run `wl-check`.
- [ ] **Step 4: Run the task's tests, plus `tests/events tests/timebase tests/test_guardrails.py`, and watch them pass.**
- [ ] **Step 5: Commit** as `feat(events): a kiosk day's own trials, runs and clock`.

### Task 6: The stream cut to one animal's day

**Files:**
- Modify: `wl_xpreproc/events/kiosk.py`
- Modify: `wl_xpreproc/schema/events.py` (`populate_session`; a new `KioskCut` part of the events schema)
- Test: `tests/events/test_kiosk_cut.py`, `tests/schema/test_kiosk_events_populate.py`

**Interfaces:**
- Consumes: Task 5's `day_trial_numbers` and `read_numbered`.
- Produces:
  - `@dataclass(frozen=True) class CutCounts: kept: int; other_trials: int; unattributed: int`.
  - `cut_for_day(decoded: list[DecodedEvent], trials: frozenset[int], wire_runs: frozenset[int], wire_blocks: frozenset[int]) -> tuple[list[DecodedEvent], CutCounts]`, which keeps:
    - every event from a `TRIAL_START` to the next `TRIAL_END` (inclusive) when that span's `TRIAL_NUMBER` is in `trials`;
    - a `RUN_START` or `BLOCK_START` payload whose `words[0]` is in `wire_runs` or `wire_blocks`;
    - every `DecodeError`, so that a lost word is still seen.

    Everything else is dropped: another animal's trial spans are counted in `other_trials`, and the rest in `unattributed`. Task 7 adds the ends.
  - `populate_session` cuts `decoded` right after `clock_for(...).decoded()` when `read_kiosk_day(session_dir)` is not `None`. It raises `ValueError("kiosk day: trial number N is above 32767 ...")` when any kept trial number exceeds `TRIAL_ID_MAX`.
  - The `events.KioskCut(dj.Manual)` table: key `-> pipeline.Session`; attributes `kept: int`, `other_trials: int`, `unattributed: int`, `behind: varchar(1024)` (Task 5's `behind_files` joined by `, `; empty when whole). One row per kiosk day. The report names a day whose `behind` is not empty.

- [ ] **Step 1: Write the failing tests**

```python
def test_back_to_back_trials_of_two_animals_split_exactly(): ...   # A's kept words == A's words in the stream
def test_other_animals_codes_never_survive(): ...                  # no kept TRIAL_NUMBER outside `trials`
def test_decode_errors_are_kept(): ...
def test_a_rig_session_populates_exactly_as_before(...): ...       # an existing fixture; Event row count unchanged
def test_a_kiosk_day_populates_only_its_animals_trials(...): ...   # Trial ids == the day's wire numbers
def test_a_trial_number_over_the_cap_refuses_the_day(...): ...     # spec with trial 40000 -> ValueError, no Trial rows
```

- [ ] **Step 2: Run them and watch them fail.**
- [ ] **Step 3: Implement as named.**
- [ ] **Step 4: Run the task's tests, plus `tests/events tests/schema/test_events_populate*.py`, and watch them pass.**
- [ ] **Step 5: Commit** as `feat(events): a kiosk day's stream holds only its animal's trials`.

### Task 7 (shapes amended 2026-12-13 from wl-xcon `3cbac978`): ends and killed blocks from the record

**The shapes, from wl-xcon `kiosk-design` at `3cbac978`** (read in its `wl_xcon/kiosk.py` and `docs/pending-wl-preproc-amendments.md`, 2026-12-13; amended into this plan before Task 7 started):
- **End row**, one per `RUN_END` or `BLOCK_END`, in `kiosk/session.jsonl`:
  `{"kind": "ended", "at", "at_local", "animal", "level": "run"|"block", "own", "wire", "word": 4|3, "process", "n"}`.
  - `(process, n)` is the word's row in `kiosk/words.jsonl`.
  - An End or interrupt sends every running lane's ends; its end row says `strobed: true`.
  - wl-xcon's XC-743 is not covered: a lane whose own trial an interrupt lands in sends no ends, so its run stays open (assembled as unclosed, as on a rig).
  - The allocation's 4136 after a staff stop follows its marker at `n+1` and has no row: count it `unattributed`.
- **Killed block:** an ordinary `numbered` row (`animal`, `level: "block"`, `own`, `wire`) plus `by: {"kind": "system", "name": "taskd"}` and `trial`, the `TRIAL_NUMBER` its `BLOCK_START` framed. It is written just before its `restarted` row.
- **`restarted` row:** gains `skipped: {"run": int, "block": int}`, the numbers this process never issues. A skipped number with no `numbered` row (its `trial_starts.jsonl` row lost to a power cut) is counted `unattributed`.

So `end_words(session_dir, animal) -> frozenset[tuple[int, int]]` gives `(process, n)` pairs, and the places Task 7 joins on are `(process, n)` pairs, not single integers.

**Files:**
- Modify: `wl_xpreproc/events/kiosk.py`, `wl_xpreproc/synth/kiosk.py`
- Test: `tests/events/test_kiosk_ends.py`

**Interfaces:**
- Consumes: Task 6's `cut_for_day`; lab time's word order (`timebase/labtime.py`).
- Produces:
  - `end_words(session_dir: Path, animal: str) -> frozenset[tuple[int, int]]`: the `(process, n)` of every `ended` row naming `animal`.
  - `cut_for_day(..., ends: frozenset[tuple[int, int]] = frozenset(), places: list[tuple[int, int]] | None = None)`, where `places[i]` is decoded event `i`'s `(process, n)` in `kiosk/words.jsonl`. An end marker is kept when its place is in `ends`; one at another place is counted `unattributed`.
  - Joining decoded events to word places checks each word's value against `kiosk/words.jsonl` and raises `ValueError` on the first disagreement. The session's events then refuse to build with that reason.
  - The synthetic kiosk writes wl-xcon's end rows and killed-block rows in their committed shape.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_staff_stop_ends_only_its_animals_run_and_block(): ...
def test_an_end_at_the_next_turn_after_another_animals_trial(): ...
def test_an_end_with_no_row_is_dropped_and_counted(): ...
def test_a_killed_block_is_its_animals_by_its_numbered_row(): ...
def test_words_and_stream_disagreeing_refuse_the_day(): ...
```

- [ ] **Steps 2-5: run them and watch them fail, implement, run and watch them pass, then commit** as `feat(events): a kiosk's run and block ends, from wl-xcon's rows`.

### Task 8: The published file: kiosk columns and the next layout

**Files:**
- Modify:
  - `wl_xpreproc/nwb/layout.py` (`LAYOUT`)
  - `wl_xpreproc/nwb/trial_record.py` (columns)
  - `wl_xpreproc/nwb/conditions.py` (counts)
  - the builder's file-identity or session description, where the session's names are written
- Create:
  - `docs/fixtures/nwb/layout-<N>.json`
  - `wl_xpreproc/nwb/read_layouts/v<N>.py`
  - the frozen case `docs/fixtures/nwb/v<N>/kiosk-day/`
- Modify: `wl.yaml` (nwb-session points at `layout-<N>.json`)
- Test: `tests/nwb/test_nwb_kiosk.py`, plus the layout tests already in place

**Interfaces:**
- Consumes: Task 5's `RigTrial` fields; Task 4's `KioskCopy`.
- Produces:
  - `N` is the next layout number at build (2 if eye maps has not merged, 3 if it has).
  - Trials gain three columns:
    - `trial_in_animal` (int, -1 if none);
    - `identity_source` (text, empty if none);
    - `lab_day` (text, ISO date, empty if none).
  - `rig_outcome`'s description lists `left` and `animal_changed`. The coded `outcome` column is unchanged.
  - Condition counts leave out every trial whose rig outcome is `animal_changed`.
  - The file names its kiosk session id and lab day in its identity table, as `kiosk_session` and `lab_day`, both empty for a rig session.
  - Follow the pattern of the layout-2 commits on `feat/eye-maps-per-rerun`: declaration, reader branch, freeze tooling, frozen case.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_kiosk_day_file_has_its_columns_and_names(...): ...
def test_animal_changed_is_in_no_condition_count(...): ...
def test_no_staff_name_in_the_file(...): ...                 # read every string in the file; the synthetic asserted_by absent
def test_a_rig_session_file_is_byte_stable_but_for_layout(...): ...  # the layout tests in place, re-frozen
```

- [ ] **Steps 2-5: run them and watch them fail; implement, freeze the new case (the inputs' commit must be clean, not "+uncommitted"); run `tests/nwb` and watch it pass; commit** as `feat(nwb): a kiosk day's file, layout N`.

### Task 9: The listing's `kiosk` field

**Files:**
- Modify: `wl_xpreproc/listing/entry.py` (`SessionFacts`, `gather_all`, `build_entry`)
- Modify: `docs/` listing contract (where the listing's fields are written for wl.works)
- Test: `tests/listing/test_kiosk_listing.py`

**Interfaces:**
- Consumes: Task 4's `KioskCopy`.
- Produces: `entry["kiosk"]` is `{"session_id": str, "lab_day": "YYYY-MM-DD", "others": [subject, ...]}` for a kiosk day, and is absent for a rig session. `others` lists the other animals with a `KioskCopy` row from the same `kiosk_dir`, sorted, once each.

- [ ] **Step 1: Write the failing tests** `test_a_kiosk_day_names_its_session_day_and_others` and `test_a_rig_session_has_no_kiosk_key`.
- [ ] **Steps 2-5: run, implement, pass, commit** as `feat(listing): a kiosk day names its kiosk session`.

### Task 10: Freeing the kiosk folder

**Files:**
- Modify: `wl_xpreproc/schema/archive.py` (add `KioskReclamation`)
- Create: `wl_xpreproc/archive/kiosk.py`
- Modify:
  - `wl_xpreproc/archive/auto_reclaim.py` (frees a kiosk folder after its sessions)
  - `wl_xpreproc/cli/report.py` (lists kiosk folders awaiting freeing, and why)
- Test: `tests/archive/test_kiosk_reclaim.py`

**Interfaces:**
- Consumes: Task 2's `animal_dirs` and `unlisted_files`; Task 4's `KioskCopy`; `archive/scratch.py`'s checks.
- Produces:
  - The `archive.KioskReclamation(dj.Manual)` table:
    - key `kiosk_dir: varchar(255)`;
    - attributes `freed_at: datetime(6)`, `bytes_freed: bigint unsigned`, `freed_by: varchar(32)`.
  - `kiosk_blockers(kiosk_dir: Path, *, prefix: str) -> list[str]`: one plain reason per blocker. An empty list means the folder may go. Its checks:
    - every animal dir with a manifest has a `KioskCopy` row for each of its `lab_days`;
    - every such session is archived and verified, by `scratch.py`'s own predicate for that session;
    - `unlisted_files(kiosk_dir) == []`.
  - `free_kiosk(kiosk_dir: Path, *, prefix: str, freed_by: str) -> int` raises `scratch.Refused` with the first blocker, having changed nothing. Otherwise it deletes the folder through `scratch.py`'s staging-then-delete, writes the row, and returns the bytes freed.

- [ ] **Step 1: Write the failing tests**

```python
def test_kept_while_an_animal_day_is_unarchived(...): ...
def test_kept_while_an_animal_is_quarantined(...): ...
def test_an_unlisted_file_is_reported_and_blocks_freeing(...): ...
def test_freeing_one_animal_day_leaves_the_kiosk_folder_and_the_others(...): ...
def test_freed_once_every_day_is_archived(...): ...   # folder gone, one KioskReclamation row
```

- [ ] **Steps 2-5: run, implement, pass (`tests/archive tests/cli`), commit** as `feat(archive): a kiosk folder freed only after every animal-day`.

### Task 11 (GATED: wl-xcon's kiosk merge): wl-xcon's own simulated kiosk session, end to end

**Files:**
- Create: `tests/fixtures/xcon/kiosk-demo/<sid>/` (wl-xcon's folder copied byte for byte; read through for names and paths before committing), with a row in `tests/fixtures/xcon/PROVENANCE.md`
- Create: `tests/schema/test_xcon_kiosk_demo.py`
- Modify: `docs/learnings.md` if any lesson was paid for; `docs/handoffs/` with a handoff for the branch

**Interfaces:**
- Consumes: everything above.

- [ ] **Step 1: Write the test.** Each animal-day lands; each one's `Trial` ids equal its day's wire numbers from its own trial lines; `KioskCut.other_trials` > 0 where animals interleave; the declared-final shortfall, if the demo has one, is named in the session's notes.
- [ ] **Step 2: Run it.** It passes against Tasks 1-10. A failure is a finding about our code or about wl-xcon's folder: diagnose it, and do not change the fixture.
- [ ] **Step 3: Commit** as `test: wl-xcon's simulated kiosk session lands, an animal-day at a time`.
