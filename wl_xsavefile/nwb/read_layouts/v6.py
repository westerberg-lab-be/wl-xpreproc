"""Layout 6's branch of the reader: layout 5's with the trials table's two
eye-map columns (design spec `2026-12-13-eye-maps-per-rerun-design.md`,
"What happens" 7 and amendment 3). What else layout 6 adds, the rig's
`eye_map_log` and the later maps of `eye_calibration` and
`calibration_coarse`, is declared and not covered.

**Frozen once a layout 6 file is published**, as `v1.py` says."""

from __future__ import annotations

from wl_xsavefile.nwb.read_layouts import v4, v5

LAYOUT = 6

_TRIALS = "/intervals/trials"
_REQUIRED, _OPTIONAL = v5.TABLES[_TRIALS]
TABLES = {**v5.TABLES, _TRIALS: (_REQUIRED, {**_OPTIONAL, "mapping_version": "int", "interlude": "str"})}
PUPIL_FORMS = v5.PUPIL_FORMS
ALWAYS = v5.ALWAYS

BRANCH = v4.Branch(LAYOUT, TABLES)
read_identity, read_session, read_series = BRANCH.read_identity, BRANCH.read_session, BRANCH.read_series
