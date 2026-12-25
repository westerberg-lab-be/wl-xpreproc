"""Layout 3's branch of the reader: layout 2's, with what a wl-xeyes
session's file adds (design spec `2026-12-19-xeyes-reader-design.md` section
9). Its covered tables are layout 2's. What it reads otherwise is the pupil:
an OpenIris file's as before, OpenIris's five columns in pixels, and a
wl-xeyes file's as wl-xeyes states it, one column, `pupil_mm`, in mm. The
marks, coarse, its validity and calibration, and the pieces are declared,
not covered: the reader does not read them.

**Frozen once a layout 3 file is published**, as `v1.py` says."""

from __future__ import annotations

import dataclasses

import h5py

from wl_xsavefile.nwb.read import KindWrong
from wl_xsavefile.nwb.read_layouts import v1, v2

LAYOUT = 3

TABLES = dict(v2.TABLES)

#: wl-xeyes' pupil: its one column, its unit, and the series' dtype and unit.
XEYES_PUPIL_COLUMNS = ("pupil_mm",)
XEYES_PUPIL_UNITS = ("mm",)
XEYES_PUPIL_UNIT = "mm"
#: Each form a pupil series may take, `(dtype, columns, unit)`: OpenIris's, then wl-xeyes'.
PUPIL_FORMS = (*v1.PUPIL_FORMS, (v1.PUPIL_DTYPE, len(XEYES_PUPIL_COLUMNS), XEYES_PUPIL_UNIT))


@dataclasses.dataclass(frozen=True)
class Branch(v1.Branch):
    """Layout 1's reading, with the pupil in either tracker's form."""

    def _pupil_form(self, named: str, where: str, data: h5py.Dataset,
                    times: h5py.Dataset) -> tuple[tuple[str, ...], tuple[str, ...]]:
        unit = data.attrs.get("unit")
        unit = unit.decode() if isinstance(unit, bytes) else unit
        if unit != XEYES_PUPIL_UNIT:
            return super()._pupil_form(named, where, data, times)
        if (data.dtype.name != v1.PUPIL_DTYPE or data.ndim != 2 or data.shape[1] != len(XEYES_PUPIL_COLUMNS)
                or times.shape != data.shape[:1]):
            raise KindWrong(f"{named}: {where} is {data.dtype.name} {list(data.shape)} in {unit!r} with "
                            f"{list(times.shape)} times; layout {self.layout} has a pupil in mm {v1.PUPIL_DTYPE} "
                            f"[n, {len(XEYES_PUPIL_COLUMNS)}] with n times")
        return XEYES_PUPIL_COLUMNS, XEYES_PUPIL_UNITS


BRANCH = Branch(LAYOUT, TABLES)
read_identity, read_session, read_series = BRANCH.read_identity, BRANCH.read_session, BRANCH.read_series
