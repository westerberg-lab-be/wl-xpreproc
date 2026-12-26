"""Layout 7's branch of the reader: layout 6's with the rig's own reaction time
on a trial (`rig_rt_s`) and the program that ran a run (`software`), wl-xcon's
XC-953 and XC-340. Layout 7 also says two texts right: which trials move a
staircase (`stepped`) and what a condition's `wrong` counts.

**Frozen once a layout 7 file is published**, as `v1.py` says."""

from __future__ import annotations

from wl_xsavefile.nwb.read_layouts import v4, v6

LAYOUT = 7

_TRIALS, _RUNS = "/intervals/trials", "/intervals/runs"
_REQUIRED, _OPTIONAL = v6.TABLES[_TRIALS]
_RUN_REQUIRED, _RUN_OPTIONAL = v6.TABLES[_RUNS]
TABLES = {**v6.TABLES, _TRIALS: (_REQUIRED, {**_OPTIONAL, "rig_rt_s": "float"}),
          _RUNS: (_RUN_REQUIRED, {**_RUN_OPTIONAL, "software": "json"})}
PUPIL_FORMS = v6.PUPIL_FORMS
ALWAYS = v6.ALWAYS

BRANCH = v4.Branch(LAYOUT, TABLES)
read_identity, read_session, read_series = BRANCH.read_identity, BRANCH.read_session, BRANCH.read_series
