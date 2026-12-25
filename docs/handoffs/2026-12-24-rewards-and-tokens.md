# Rewards and tokens in the NWB file: layout 5

wl-xcon's tasks pay named reward sizes chosen by rules, and some pay tokens exchanged for fluid later (its XC-802). The
NWB file showed only `fluid_ml`. It now shows what each trial paid and why, and its tokens.

- **Spec:** `docs/superpowers/specs/2026-12-24-rewards-and-tokens-design.md`.
- **Plan:** `docs/superpowers/plans/2026-12-24-rewards-and-tokens.md`, five tasks.
- **Branch:** `feat/rewards-and-tokens`, from the rename's.
- **Read against** wl-xcon's `main` at `6606760a`: `sizes.py`, `tokens.py`, `exchange.py`, `record.py`, `taskd.py` and
  its amendment, "the reward structure".

## What a file has now

All of it from the rig's record, in the `rig_record` module and the trials table, and only where the record says it. A
session from before wl-xcon's reward structure gains nothing. `docs/fixtures/nwb/layout-5.json` gives each column's
meaning.

| Where | What |
|---|---|
| `rig_record/rewards` | one row for each reward a trial paid, in the order paid: size, whose amounts, what chose it, mL paid, asked and before rounding, capped, doses and how given, and when it was earned in session seconds (through the rig's clock fit) |
| `rig_record/token_changes` | one row for each change of a trial's token balance: gain, loss, exchange or refused, its count, reason and frame, and an exchange's spent and kept |
| `rig_record/reward_runs` | one row for each run whose rows say any of it: its reward and token declarations, what it carried from the run it goes on from, and its closing balance |
| trials | `reward_sizes`, `task_amounts_changed`, `pour_wait_s`, `run_s`, `tokens_start`, `tokens_end` |
| `rig_record/controls` | hand rewards, hand tokens, exchanges, pay-outs, refused pay-outs and lost tokens, as before, in `detail`; the table's description now names them |
| task events | 4146 to 4149 are `TOKEN_GAINED`, `TOKEN_LOST`, `TOKEN_EXCHANGED` and `HAND_TOKEN`, not `CODE_4146` and so on |

Four things to know before using them:
- **A balance may be below zero.** `tokens_start`, `tokens_end`, `count`, `spent`, `kept` and `token_balance` are
  floats, NaN for none. A `-1` there is a balance of minus one.
- **`task_amounts_changed` is 1 or -1, never 0.** The rig marks only the changed trials, so -1 is "not marked".
- **A session's fluid is not the sum of `fluid_ml`.** A hand reward, a pay-out, and an exchange whose trial has no line
  are in `controls` only. An exchange whose trial has a line is in both: do not add it twice.
- **Nothing is corrected.** A trial whose rewards do not sum to its `fluid_ml` (past 1e-9 mL), or whose changes do not
  sum to its balances, is named in the file's notes, and both are published as written.

## No person's name

wl-xcon writes who acted into sentences: a pay-out's `reason` is `paid out by <name>`, and a run's `stopped_because` is
`stopped by <name>`, `session ended by <name>` or `scheduled stop (...) set by <name>`. The cleaning of actors read
mappings only. **`stopped_because` was already published with the name**, in the runs table and in wl.works' listing.

Every person named in the session's records (each actor's name and account) is now replaced by their kind, wherever it
stands as a whole word, in the detail of a control, a change or a warning and in `stopped_because`. The replacement is
made as the records are read, and again as a file is built. A rig's stored rows keep what was written, in the database
only. Settings' values, task declarations, rewards and token changes are not searched: wl-xcon writes no actor into them,
and a name typed as one of the task's own words must not change that word.

**A color set's `source` is the exception among declarations.** Each color added at a console adds the sentence `defined
on <rig> by <name> on <date>`, which every later run's `color_sets` carries, in sessions that person had no part in. The
name is replaced by their kind from the sentence itself. A `source` that still has wl-xcon's mark of a person after
that is left out, and the file's notes say so. If wl-xcon changes that sentence, change `rigrecords._DEFINED_BY`.

A record from before 2026-10-02 gives who acted as plain text; they are `person`. The listing serves what the database
holds, so a session read before this change keeps its old `stopped_because` until it is read again. No live database
exists yet.

Three frozen layout 1 files keep the name typed at a synthetic rig (`fuzz`, `xcon-reference`). They are not edited; the
rebuild test reads that one column through the same cleaning.

## What each reader sees

- **wl-xeval:** `read_session` reads layout 5, with the six new columns in `trials`. The three new tables are declared
  and not covered, so `read_session` does not return them; ask when they are wanted. `docs/fixtures/nwb/v5/rewards/` is
  the file to test against. An event it looked for as `CODE_4146` to `CODE_4149` has its name now; the `code` column is
  the same. `CODE_256` and `CODE_257` keep theirs.
- **wl-xonline:** nothing it reads has moved. It reads wl-xcon's trial stream, not this file; what it computes for a
  trial's rewards can be held against `rewards` and `token_changes`.
- **wl.works:** the listing's `stopped_because` says `stopped by member (wl.works)` or `stopped by box (box,
  unverified)`, never a name. Who acted is where it was, in the fields that give a member's name and account. Nothing
  else in the API moved.
- **`feat/eye-maps-per-rerun` becomes layout 6** when it merges, not 5.

## What is not proven

- No wl-xcon session with tokens has been read: the synthetic one is written from wl-xcon's source
  (`synth/peripherals.py::REWARD_TRIALS`). When wl-xcon sends a token demo, build it end to end.
- wl-xtasks publishes no code table a program can read yet: `contracts/task_codes.py` mirrors its
  `HANDOVER-wl-xcon.md`, as wl-xcon's `tasks/allocation.py` does.
