# wl-xcon's two samples, and NWB layout 7

wl-xcon's main `c637719f` (2026-12-25) says which program ran a run and what the rig took a trial's reaction time to be.
It also sent two sessions whose right answers it worked out from their scripts, not from their records.

- **Branch:** `feat/token-sample-and-software`.
- **Read against** wl-xcon's `docs/pending-wl-preproc-amendments.md` at `c637719f`: "the rig's own reaction time" (XC-953)
  and "a session says which wl-xcon made it" (XC-340).

## What a file has now (layout 7)

| Where | What |
|---|---|
| runs, `software` | the program that ran the run, as JSON text: `name`, `version`, `commit`, `clean`. A null `commit`, or a `clean` that is not true, is "exact program not known" |
| trials, `rig_rt_s` | the rig's online estimate of the reaction time, seconds, by its own frame count. Never the measured one: that is the detected saccades' |
| trials, `stepped` | the text only: a normal trial's `catch_break` counts on a staircase, as a failure, in a run with `software`. A special trial still moves nothing |
| `rig_record/condition_counts`, `wrong` | the text only: what the rig judges wrong. No response is in it only in a task that makes withholding an answer (the detection tasks), a broken hold or no fixation only in a block that scores them, an abort never |

Both columns are there only where the record has them, so an older session's file gains nothing but the number and the
two texts.

- **`software` is each run's, not the session's.** A session resumed by another version goes on in a new run.
  `config.json` has the opening program's too, which is not read.
- **Only its four fields are kept, each in its own form** (a full commit, a version with no local label). The files are
  published, and anything else could name a computer or a person. Another form is read as not known, and said.
- **For percent correct, count each trial's `rig_outcome`**, not `right` and `wrong`.

## What the samples prove

`tests/schema/test_xcon_token_sample.py` (23 trials, 3 runs) and `tests/schema/test_xcon_popout_sample.py` (100 trials,
2 runs) land each folder as wl-xcon wrote it, build its file, and hold it to `expected.json`: each trial's outcome, fluid
and balance, each token change, hand tokens, exchanges, pay-outs and tokens lost; each trial's kind, staircase step and
reaction time to one frame, and each condition's counts. This closes the rewards handoff's first open item, "no wl-xcon
session with tokens has been read".

**What they do not prove:** neither has a `catch_break` (in the pop-out a broken catch trial ends `false_alarm`), nor a
task that makes withholding an answer. The texts of `stepped` and `wrong` rest on wl-xcon's code at `c637719f`
(`taskd.py`'s `stepping`, `scheduler.py`'s `_answer` and `_scored`), not on its notes, which say less than the code does.

## What each reader sees

- **wl-xgameover:** `read_session` reads layout 7, with `rig_rt_s` in `trials` and `software` in `runs`. Its file to test
  against is `docs/fixtures/nwb/v7/tokens/`: the token sample, as the pop-out one would take the frozen set past its size limit.
- **wl.works:** nothing in the API moved. The listing does not give `software`.
