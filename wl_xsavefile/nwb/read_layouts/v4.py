"""Layout 4's branch of the reader: layout 3's, with the file's identity under
this package's new name (the rename of 2026-12-24, wl-xpreproc to
wl-xsavefile): `/processing/wl_xsavefile/file_identity`. The table's columns
are layout 3's, and so is everything else.

**Frozen once a layout 4 file is published**, as `v1.py` says."""

from __future__ import annotations

import dataclasses

import h5py

from wl_xsavefile.nwb.read import PartMissing, Table
from wl_xsavefile.nwb.read_layouts import v1, v3

LAYOUT = 4

IDENTITY = "/processing/wl_xsavefile/file_identity"
TABLES = {IDENTITY if key == v1.IDENTITY else key: columns for key, columns in v3.TABLES.items()}
PUPIL_FORMS = v3.PUPIL_FORMS

#: The covered tables every layout 4 file holds.
ALWAYS = (v1.ALWAYS - {v1.IDENTITY}) | {IDENTITY}


@dataclasses.dataclass(frozen=True)
class Branch(v3.Branch):
    """Layout 3's reading, with the identity table where layout 4 has it."""

    def _table(self, handle: h5py.File, named: str, where: str, key: str | None = None) -> Table | None:
        if where != v1.IDENTITY:
            return super()._table(handle, named, where, key)
        table = super()._table(handle, named, IDENTITY)
        if table is None:
            raise PartMissing(f"{named}: {IDENTITY} is missing; layout {self.layout} requires it")
        return table


BRANCH = Branch(LAYOUT, TABLES)
read_identity, read_session, read_series = BRANCH.read_identity, BRANCH.read_session, BRANCH.read_series
