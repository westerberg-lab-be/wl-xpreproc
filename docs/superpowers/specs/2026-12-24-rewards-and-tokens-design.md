# Rewards and tokens in the NWB file

**Status:** approved by the requester 2026-12-24 ("Build it"). Asked by wl-xcon (its XC-802;
`docs/pending-wl-preproc-amendments.md`, "the reward structure", read at its `main` `6606760a`, where the reward
structure is merged). Codes: wl-xtasks `82705fc5`, `HANDOVER-wl-xcon.md`, its XC-289 entry.

## Intent

A trial used to pay one fluid amount, `fluid_ml`. wl-xcon's tasks now pay named sizes chosen by rules, and some pay
tokens that are exchanged for fluid later. The rig records all of it, and the NWB file shows only `fluid_ml`. An analysis
of reward or motivation needs to know what each trial paid, why, and how many tokens the animal held.

## Goals

1. **No person's name in a file.** A pay-out's row says `reason: "paid out by <name>"`, and a control's `detail` is
   published. Today `_no_names` cleans mappings only, so that text would reach the file. The reader collects the names
   and accounts of every actor in the session's records, and replaces each, wherever it stands in published text, with
   the actor's kind. This is fixed first, and applies to every published `detail`, not only a pay-out's.
2. **`rewards`, a new table**, one row for each reward a trial's line lists, in the order paid: `trial_id`,
   `reward` (its place in the trial, from 0), `size`, `size_kind`, `why`, `ml`, `uncapped_ml`, `exact_ml`, `capped`,
   `doses`, `form`, `groups`, `gap_s`, `delay_s`, and `session_time` (its `at` through the rig's clock fit, NaN without
   one).
3. **`token_changes`, a new table**, one row for each change a trial's line lists: `trial_id`, `change` (its place),
   `kind` (gain, loss, exchange or refused), `count`, `reason`, `frame`, `spent`, `kept`.
4. **New trial columns**, each only where some line carries its field, as every such column: `reward_sizes`,
   `task_amounts_changed`, `pour_wait_s`, `run_s`, `tokens_start` and `tokens_end`. The last two are floats, NaN for
   none, because a balance may be -1 and so -1 cannot mean "not recorded".
5. **`reward_runs`, a new table**, one row for each run whose start or end row says any of it: the `rewards` and `tokens`
   declarations, `reward_rules_from`, `tokens_from` and `held_exchange` as JSON text, with `token_balance`, `lost_at_end`
   and `tokens_held` as numbers.
6. **Hand rewards, hand tokens, exchanges and pay-outs** are already rows of the `controls` table, their fields in
   `detail`. They stay there. The table's description names the new kinds, and says which moved fluid that is on no
   trial's line: a hand reward, a pay-out, and an exchange whose trial has no line. Changes to reward settings are
   already rows of `parameter_changes`, `departs_from_task` in their detail.
7. **The four token codes by name**: 4146 `TOKEN_GAINED`, 4147 `TOKEN_LOST`, 4148 `TOKEN_EXCHANGED`, 4149 `HAND_TOKEN`,
   instead of `CODE_4146` and so on, from a small table that mirrors wl-xtasks' allocation and says so. The numbers stay
   wl-xtasks' (ADR-0007). `CODE_256` and `CODE_257` keep their names.
8. **A check, never a refusal:** a line whose rewards' `ml` do not sum to its `fluid_ml`, or whose token changes do not
   sum to its balances, is named in the file's notes, and both are published as written.

## Non-goals

- Any change to `fluid_ml`, to a dose's timing on the reward line, or to what the animal is given. This reads records.
- A total of fluid per session. A total must add what no line holds, and wl-xcon owns that count.
- wl.works' listing.

## Approaches

- **Tables of their own (chosen).** A trial pays none, one or several rewards. `stimuli` and `objects` already hold
  many per trial this way, and a table is read and filtered directly.
- **Columns in the trials table**, as wl-xcon suggested ("in whatever columns suit"). A trial with two rewards needs
  lists in cells, some fifteen of them, each harder to read.
- **The line's text as JSON in one column.** Least work, and every analysis would parse it again.

## What it changes

- **NWB layout 5** (layout 4 is the rename's). `feat/eye-maps-per-rerun` becomes layout 6. Layouts 1 to 4 read as
  before; a frozen file is added for 5.
- **No new database table.** The lines are read from the session folder when the file is built, as the stimuli are. The
  run rows are read the same way.
- A record from before the reward structure gains nothing and loses nothing.
- wl-xeval and wl-xonline read the new tables when they choose to.

## Tests

- Each field on a line with none, one and several rewards; a size capped; no calibration (`doses` null); an exchange;
  a pay-out; a kiosk lane's line.
- A name in a pay-out's `reason`, in another row's text, inside another word, and one shared by two people.
- A negative balance, and one of exactly -1.
- An end-to-end build of a wl-xcon token demo, once it sends one. The synthetic session writes both until then.

## Builder's calls

- An order in the file: `rewards` and `token_changes` are in the `rig_record` module, beside `stimuli`.
- A field of the wrong kind reads as not recorded and is a named problem, as every optional field.
