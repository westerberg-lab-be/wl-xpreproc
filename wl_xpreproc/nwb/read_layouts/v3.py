"""Layout 3's branch of the reader: layout 2's with the trials table's two
eye-map columns (design spec `2026-12-13-eye-maps-per-rerun-design.md`,
"What happens" 7). What else layout 3 adds, the rig's `eye_map_log` and the
later maps of `eye_calibration`, no reader of ours covers. A kiosk's names
read as layout 2's do.

**Frozen once a layout 3 file is published**, as `v1.py` says."""

from __future__ import annotations

from wl_xpreproc.nwb.read_layouts import v1, v2

LAYOUT = 3

_TRIALS = "/intervals/trials"
TABLES = {**v2.TABLES, _TRIALS: (v2.TABLES[_TRIALS][0], {
    **v2.TABLES[_TRIALS][1], "mapping_version": "int", "interlude": "str"})}

BRANCH = v1.Branch(LAYOUT, TABLES)
read_identity, read_session, read_series = BRANCH.read_identity, BRANCH.read_session, BRANCH.read_series
