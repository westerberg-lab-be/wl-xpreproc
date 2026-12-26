"""The label a file's identity is under (the rename of 2026-12-24): `wl_xpreproc` in layouts 1 to 3, `wl_xsavefile`
from layout 4 on. On copies of the frozen files, so it needs no database."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import h5py
import pytest

SETS = Path(__file__).resolve().parents[2] / "docs" / "fixtures" / "nwb"
OLD, NEW = "/processing/wl_xpreproc", "/processing/wl_xsavefile"


def _copy(layout: int, tmp_path) -> tuple[Path, str]:
    """A copy of one frozen file of `layout`, and its identifier."""
    frozen = min((SETS / f"v{layout}").glob("*/*.nwb"), key=lambda path: path.stat().st_size)
    path = tmp_path / "copy.nwb"
    shutil.copyfile(frozen, path)
    with h5py.File(path, "r") as handle:
        return path, handle["identifier"][()].decode()


def _refused(path: Path, identifier: str, *said: str) -> None:
    from wl_xsavefile.nwb.read import LayoutUnknown, layout_of, read_identity, read_session

    for read in (layout_of, read_identity, read_session):
        with pytest.raises(LayoutUnknown, match=re.escape(identifier)) as raised:
            read(path)
        assert all(text in str(raised.value) for text in said), str(raised.value)


def test_the_label_goes_by_the_layout():
    from wl_xsavefile.nwb.layout import IDENTITY_PATH, IDENTITY_PATHS, LAYOUT, identity_path

    assert [identity_path(n) for n in (1, 2, 3, 4, 5, 6, 7)] == [f"{OLD}/file_identity"] * 3 + [f"{NEW}/file_identity"] * 4
    assert IDENTITY_PATH == identity_path(LAYOUT) == f"{NEW}/file_identity"
    assert set(IDENTITY_PATHS) == {identity_path(n) for n in range(1, LAYOUT + 1)}


@pytest.mark.parametrize("layout", (1, 2, 3))
def test_an_earlier_layout_under_the_new_label_is_refused(layout, tmp_path):
    path, identifier = _copy(layout, tmp_path)
    with h5py.File(path, "r+") as handle:
        handle.move(OLD, NEW)

    _refused(path, identifier, f"layout {layout}", f"{NEW}/file_identity", f"{OLD}/file_identity")


def test_layout_4_under_the_old_label_is_refused(tmp_path):
    path, identifier = _copy(3, tmp_path)
    with h5py.File(path, "r+") as handle:
        handle[f"{OLD}/file_identity/layout"][0] = 4

    _refused(path, identifier, "layout 4", f"{NEW}/file_identity", f"{OLD}/file_identity")


@pytest.mark.parametrize("layout", (3, 4))
def test_an_identity_under_both_labels_is_refused(layout, tmp_path):
    """Whatever number each says: nothing says which of the two is the file's."""
    path, identifier = _copy(layout, tmp_path)
    here, there = (OLD, NEW) if layout < 4 else (NEW, OLD)
    with h5py.File(path, "r+") as handle:
        handle.copy(handle[here], handle["/processing"], name=there.rsplit("/", 1)[1])

    _refused(path, identifier, f"{NEW}/file_identity", f"{OLD}/file_identity")


def test_no_label_at_all_is_refused_naming_both(tmp_path):
    path, identifier = _copy(3, tmp_path)
    with h5py.File(path, "r+") as handle:
        del handle[OLD]

    _refused(path, identifier, "no layout number", f"{NEW}/file_identity", f"{OLD}/file_identity")


def test_the_identity_of_a_layout_4_file_reads_from_its_own_label(tmp_path):
    from wl_xsavefile.nwb.read import ColumnUnknown, read_identity

    path, identifier = _copy(4, tmp_path)
    assert (read_identity(path).layout, read_identity(path).identifier) == (4, identifier)
    with h5py.File(path, "r+") as handle:
        table = handle[f"{NEW}/file_identity"]
        table.copy("rig", table, name="stray")
    with pytest.raises(ColumnUnknown, match=f"{NEW}/file_identity holds column 'stray', which layout 4"):
        read_identity(path)
