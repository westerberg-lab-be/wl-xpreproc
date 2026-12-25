# Rewards and tokens Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans, task by task. Steps use `- [ ]`.

**Goal:** the NWB file says what each trial paid and why, and the animal's tokens, and never names a person.

**Architecture:** the rig's lines are read from the session folder when the file is built, as `stimuli` are. New rows go
through `rig_record.TABLES` and `add_rig_tables`. No database table changes.

**Tech Stack:** Python 3.13, h5py, pynwb, DataJoint, pytest.

**Spec:** `docs/superpowers/specs/2026-12-24-rewards-and-tokens-design.md`. Source of every field: wl-xcon `6606760a`,
`docs/pending-wl-preproc-amendments.md`, "the reward structure" (`git -C <wl-xcon> show origin/main:<path>`, lines 2252
to the end of that section). Read it whole before Task 2. The writers to check a shape against are its
`wl_xcon/record.py`, `sizes.py`, `tokens.py`, `exchange.py` and `taskd.py`.

## Global Constraints

- Every new field is optional: a record without it builds the same tables and columns as today, and its file differs
  from layout 4's only in the layout number.
- A field of the wrong kind reads as not recorded and is a named problem (`events/rigfields.py`), never an exception.
- No person's name or account reaches a published table, note or description.
- `fluid_ml`'s value and meaning do not change. Nothing here sums a session's fluid.
- NWB layout **5**. Layouts 1 to 4, their readers and their frozen files are not edited.
- Lines at most 120 characters. The repository is public: no home paths, or names of people or machines.
- Every fault found and paid for goes in `docs/learnings.md` and `wl.yaml`'s learnings `what:`.

## Review Focus

- A name inside another word, a name that is also a setting's value, and one name held by two kinds of actor.
- A balance of -1, which must not read as "not recorded".
- A trial with an exchange and its own reward: two rows, in the order paid.
- An aborted trial, a trial with no line, and a run the montage leaves out: no row may name a trial not in the file.
- A kiosk lane's line: `pour_wait_s` null, and the day's own trials only.

---

### Task 1: No name in published text

**Files:** `wl_xsavefile/events/rigrecords.py`, `wl_xsavefile/events/rigsession.py`; whatever else publishes a string
the rig wrote (find each: `nwb/gather.py`, `nwb/run_record.py`, `listing/`); tests in `tests/events/test_rigrecords.py`,
`tests/events/test_rigsession.py`, `tests/nwb/test_gather.py`.

**Interfaces:** Produces `people(rows: Iterable[dict]) -> dict[str, str]`, each `name` and `account` of a `box` or
`member` actor at any depth, to its kind (`person` where two kinds share it), and
`without_people(value, people: dict[str, str])`, which returns `value` with each of them replaced in every string value.

- [ ] **Failing tests.** `reason: "paid out by Example Person"` by a member gives `"paid out by member"`; the name is
  replaced in another row that names it only in text; `"Ann"` leaves `"Annex"` as it is; a system actor's name (`pump`)
  stays; mapping keys, numbers and a setting's `was` and `now` stay; the longest name is replaced first; an empty or
  white-space name replaces nothing. An accepted warning's `detail` is cleaned too.
- [ ] Run them: they fail with the name still in the text.
- [ ] Implement: whole words only (`(?<!\w)` and `(?!\w)` about `re.escape`), case-sensitive, over the names of all of
  the session's `controls.jsonl`, `parameter_changes.jsonl`, `warnings.jsonl` and `runs.jsonl` rows together. Only the
  published values (`detail` and the like) are cleaned. The stored `row` column stays as written on a rig, and cleaned
  on a kiosk day as `kiosk_day_rows` does now.
- [ ] Run them and both files' other tests: they pass. Commit.

### Task 2: Read the lines

**Files:** `wl_xsavefile/events/rigtrials.py`, `wl_xsavefile/events/rigruns.py`; their tests.

**Interfaces:** Produces, on `RigTrial`: `reward_sizes: str | None`, `rewards: tuple[Reward, ...] | None`,
`task_amounts_changed: bool | None`, `pour_wait_s: float | None`, `run_s: float | None`, `tokens: Tokens | None`.
`Reward` has the fields of the design's goal 2 as the line names them (`kind`, `at`); `Tokens` has `start`, `end` and
`changes: tuple[TokenChange, ...]`; `TokenChange` has `kind`, `count`, `reason`, `frame`, `spent`, `kept`. On the run:
`reward_record: dict | None`, holding the start and end rows' keys of goal 5 that are present.

- [ ] **Failing tests** for a line with `rewards` `[]`, one and two; `doses` null; `tokens` null and with each change
  kind; `rewards` that is not a list; a reward missing `size`; a run row with and without each key.
- [ ] Implement with `Fields` and `OPTIONAL`, and `carries` naming what a line has. Run the tests. Commit.

### Task 3: Write them, layout 5

**Files:** `wl_xsavefile/nwb/trial_record.py`, a new `wl_xsavefile/nwb/rewards.py`, `rig_record.py` (`TABLES`, and the
`controls` table's description), `run_record.py`, `gather.py`, `layout.py` (`LAYOUT = 5`), `read.py`,
`read_layouts/v5.py`, `docs/fixtures/nwb/layout-5.json`, `docs/fixtures/nwb/README.md`; tests beside each.

**Interfaces:** Produces `reward_rows(trials, matched, clock) -> tuple[dict[str, list[dict]], list[str]]`: the rows of
`rewards` and `token_changes`, and the notes. `clock` turns the rig's POSIX seconds into session seconds, or is None
(`core.RigClock`: `rig_s = rig_at_zero + session_s * (1 + drift_ppm / 1e6)`).

- [ ] **Failing tests** for the tables and columns of the design's goals 2 to 5, with exactly those names. A missing
  number is NaN in a float column and -1 in an integer one, a missing flag is -1, text is `''`, and `groups` is JSON
  text. `count`, `spent`, `kept`, `tokens_start`, `tokens_end` and `token_balance` are floats, NaN where missing.
- [ ] **Failing tests** for goal 8: rewards summing to 0.3 beside a `fluid_ml` of 0.2 give a note naming the trial, and
  1e-10 apart gives none (the tolerance is wl-xcon's own, 1e-9 mL); changes other than `refused` that do not sum to
  `end - start` give a note.
- [ ] Implement. `layout-5.json` is layout 4's with the new tables and columns, declared and not `covered`. `v5.py`
  follows `v4.py`. Every layout-4 branch and declaration stays as it is.
- [ ] Run `tests/nwb`, `tests/schema/test_nwb_layout.py`, `tests/schema/test_guardrails.py`. Commit.

### Task 4: The four codes by name

**Files:** a new `wl_xsavefile/contracts/task_codes.py`, `nwb/event_rows.py`, `schema/events.py`; their tests.

**Interfaces:** Produces `TASK_CODE_NAMES: dict[int, str]` = `{4146: "TOKEN_GAINED", 4147: "TOKEN_LOST",
4148: "TOKEN_EXCHANGED", 4149: "HAND_TOKEN"}` and `event_name(code: int) -> str`: the Marker's name, else this table's,
else `CODE_<code>`. Both places that name an event use it. The module says that it mirrors wl-xtasks' allocation
(ADR-0007) and that a number is requested there, never here.

- [ ] Failing tests: the four names in the file's task events and in element-event's `Event`; 256 and 4150 stay `CODE_*`.
- [ ] Implement, run the tests, commit.

### Task 5: The synthetic session, the frozen file, the documents

**Files:** `wl_xsavefile/synth/peripherals.py` and `recipe.py`, `tests/schema/frozen_cases.py`,
`docs/fixtures/nwb/v5/rewards/`, `docs/ops/lab-host-protocol.md`, a new `docs/handoffs/2026-12-24-rewards-and-tokens.md`.

- [ ] A recipe option writes rewards and tokens as wl-xcon does, off by default so that every existing frozen case
  rebuilds unchanged: a capped reward, a trial paying two, an exchange, a pay-out by a member, a debt to -1.
- [ ] A test builds that session through the database and reads each table back. It also searches every string dataset
  and attribute of the file for the member's name, and finds none.
- [ ] Commit the code, then freeze the case with `tools/freeze_nwb_fixtures.py docs/fixtures/nwb/v5` and commit it.
- [ ] The handoff says what wl-xeval, wl-xonline and wl.works see, and that the eye maps become layout 6. The protocol
  document gains only what a sender or reader of the API sees, if anything.
- [ ] Run `tests/nwb`, `tests/events` and `tests/schema/test_nwb_*.py`. Commit.
