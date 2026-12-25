"""Layout 5's branch of the reader: layout 4's, with six more trial columns, a
line's rewards and tokens (design spec
`2026-12-24-rewards-and-tokens-design.md` goal 4). The `rewards`,
`token_changes` and `reward_runs` tables are declared and not covered.

**Frozen once a layout 5 file is published**, as `v1.py` says."""

from __future__ import annotations

from wl_xsavefile.nwb.read_layouts import v4

LAYOUT = 5

_TRIALS = "/intervals/trials"
_REQUIRED, _OPTIONAL = v4.TABLES[_TRIALS]
TABLES = {**v4.TABLES, _TRIALS: (_REQUIRED, {
    **_OPTIONAL, "reward_sizes": "str", "task_amounts_changed": "int", "pour_wait_s": "float", "run_s": "float",
    "tokens_start": "float", "tokens_end": "float"})}
PUPIL_FORMS = v4.PUPIL_FORMS
ALWAYS = v4.ALWAYS

BRANCH = v4.Branch(LAYOUT, TABLES)
read_identity, read_session, read_series = BRANCH.read_identity, BRANCH.read_session, BRANCH.read_series
