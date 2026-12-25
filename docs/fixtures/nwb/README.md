# wl-xsavefile's NWB layouts and their frozen files

Design spec: `docs/superpowers/specs/2026-12-08-nwb-reader-design.md`.

- `layout-<n>.json` declares everything the builder writes in layout n, with a meaning for each
  column. `covered` marks what the reader (`wl_xsavefile/nwb/read.py`) reads.
- `v<n>/` holds layout n's frozen files, one folder per case:
  - the `.nwb`;
  - `expected.json`, what the reader returned when it was frozen (identity, row counts, a digest
    of each table: `wl_xsavefile/nwb/read_layouts/expected.py`);
  - `inputs.json`, how it was built (the case's spec in `tests/schema/frozen_cases.py`, its
    identity and the commit);
  - `inputs/xcon/` for a case grafted from a wl-xcon session (`wl_xsavefile/synth/graft.py`).

**A frozen set is never edited.** A change to what the builder writes, in shape or in meaning, is
a new layout number, with its own declaration, its own branch of the reader and its own `v<n+1>/`,
frozen by `tools/freeze_nwb_fixtures.py docs/fixtures/nwb/v<n+1>`.

Three tests hold them:
- `tests/schema/test_nwb_layout.py`: every file the builder writes today matches the newest
  declaration;
- `tests/nwb/test_frozen_files.py`: every frozen file still reads as `expected.json` says;
- `tests/schema/test_nwb_frozen_rebuild.py`: each file, rebuilt from its inputs, still means what it
  meant.

A case is frozen once, under the layout that first had something to show by it, and every later
writer must still rebuild it.

## The two labels

A file's identity (its layout number, subject, session and activation) is one table, `file_identity`, under this
package's name:
- **`/processing/wl_xsavefile/file_identity` from layout 4 on**, the package's name since 2026-12-24;
- **`/processing/wl_xpreproc/file_identity` in layouts 1 to 3**, its name before that.

No real session was published before layout 4: only the frozen samples here and synthetic files carry the old label.
The reader looks under both. It refuses a file that has both, or whose number is under the other layouts' label. Read
files through `wl_xsavefile/nwb/read.py`, not by path.

## v7's case

| case | what it is |
|---|---|
| `popout` | wl-xcon's pop-out sample of 2026-12-25, grafted: 100 trials of visual search in two runs, special trials among them, each trial's reaction time as the rig counted it (`rig_rt_s`) and each run's program (`software`). `tests/fixtures/xcon/popout-sample/expected.json` says what every trial was, worked out apart from the record |

## v6's case

| case | what it is |
|---|---|
| `eye-maps` | a synthetic session whose eye-calibration dots were run again partway and the new map put in use: two eye maps, and the rig's record of them |

## v5's case

| case | what it is |
|---|---|
| `rewards` | a synthetic session whose rig paid named reward sizes and tokens, two runs of 3 and 2 trials: a capped reward, a trial paying its own reward and an exchange, a pay-out by a person, and a run in debt at -1. The person is in no text of the file |

## v4's case

| case | what it is |
|---|---|
| `xeyes-relabelled` | v3's `xeyes`, the same session and activation, as layout 4 writes it. The two differ in the label, the layout number, and the two texts that name the package (`session_description`, and the label's own description): `tests/schema/test_nwb_frozen_rebuild.py` compares every value |

## v3's case

| case | what it is |
|---|---|
| `xeyes` | a synthetic wl-xeyes session at 500 images a second under the sync box, its gaze held on four dots its record names, so fine and coarse are both calibrated, its noise a dual-Purkinje tracker's few hundredths of a degree (`synth/xeyes.py::PIXEL_SCALE`): the pupil in mm, each eye's marks, coarse raw and calibrated, and its one piece |

## v2's case

| case | what it is |
|---|---|
| `kiosk-day` | one animal's lab day of a synthetic group-cage kiosk session: a trial staff asserted, one ended `animal_changed`, and a control staff made on the lane |

## v1's cases

| case | what it is |
|---|---|
| `fuzz-blfo8er8`, `fuzz-dmpt52j8`, `fuzz-mqar0dl2` | wl-xcon's fuzzed sessions (drawn settings, live changes, controls, pauses, stops), grafted |
| `reference` | a closed wl-xcon pop-out session, 5 trials, grafted |
| `reference-replaced` | the same session again, a canonical superseding `reference`'s |
| `eye` | a synthetic eye session, every detector run |
| `demo` | a synthetic session the rig marked a demo |
| `two-montages-m1`, `two-montages-m2` | one synthetic session with two montages, one file each |

A grafted session's eye is not calibrated: no wl-xcon stream yet names a fixation target, so those
files carry pupils but no gaze or detections. The `eye` case carries them.
