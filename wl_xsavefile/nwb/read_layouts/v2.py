"""Layout 2's branch of the reader: layout 1's with what a group-cage kiosk
animal's lab day adds (design spec `2026-12-13-kiosk-intake-design.md`
section 6.9): the trials table's three kiosk columns, and the identity
table's `kiosk_session` and `lab_day`, which every layout 2 file carries
('' for a rig's session). `FileIdentity` stays layout 1's, so a layout 1
file reads as it always has: the kiosk's names are in the identity table,
and each trial's `lab_day` in the trials.

**Frozen once a layout 2 file is published**, as `v1.py` says."""

from __future__ import annotations

from wl_xsavefile.nwb.read_layouts import v1

LAYOUT = 2

_TRIALS = "/intervals/trials"
TABLES = {
    **v1.TABLES,
    _TRIALS: (v1.TABLES[_TRIALS][0], {
        **v1.TABLES[_TRIALS][1], "trial_in_animal": "int", "identity_source": "str", "lab_day": "str"}),
    v1.IDENTITY: ({**v1.TABLES[v1.IDENTITY][0], "kiosk_session": "str", "lab_day": "str"},
                  v1.TABLES[v1.IDENTITY][1]),
}

BRANCH = v1.Branch(LAYOUT, TABLES)
read_identity, read_session, read_series = BRANCH.read_identity, BRANCH.read_session, BRANCH.read_series
