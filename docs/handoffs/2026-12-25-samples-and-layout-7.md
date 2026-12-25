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
| trials, `stepped` | the text only: a broken catch trial counts on a staircase, as a failure, in a run with `software` |
| `rig_record/condition_counts`, `wrong` | the text only: wrong answers. An abort, no response and leaving the target early are in neither `right` nor `wrong` |

Both columns are there only where the record has them, so an older session's file gains nothing but the number and the
two texts.

- **`software` is each run's, not the session's.** A session resumed by another version goes on in a new run.
  `config.json` has the opening program's too, which is not read: it is the first run's unless no run was started.
- **Only its four fields are kept.** The files are published, and a field added later could name a computer or a person.
- **For percent correct, count each trial's `rig_outcome`**, not `right` and `wrong`.

## What the samples prove

`tests/schema/test_xcon_token_sample.py` (23 trials, 3 runs) and `tests/schema/test_xcon_popout_sample.py` (100 trials,
2 runs) land each folder as wl-xcon wrote it, build its file, and hold it to `expected.json`: each trial's outcome, fluid
and balance, each token change, hand tokens, exchanges, pay-outs and tokens lost; each trial's kind, staircase step and
reaction time to one frame, and each condition's counts. This closes the rewards handoff's first open item, "no wl-xcon
session with tokens has been read".

The pop-out sample has no `catch_break`: there a broken catch trial ends `false_alarm`.

## What each reader sees

- **wl-xeval:** `read_session` reads layout 7, with `rig_rt_s` in `trials` and `software` in `runs`. Its file to test
  against is `docs/fixtures/nwb/v7/popout/`.
- **wl.works:** nothing in the API moved. The listing does not give `software`.
