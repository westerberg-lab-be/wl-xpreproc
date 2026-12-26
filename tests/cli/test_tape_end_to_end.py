"""A real archived session to two cartridges, off them without this package,
and all the way back to scratch."""

from __future__ import annotations

import shutil

import blake3
import pytest

from tests.cli.test_reclaim_and_rehydrate import _timing, _verdict
from wl_xsavefile.cli.main import main


@pytest.fixture
def tape(dj_conn, prefix):
    from wl_xsavefile.schema import archive, tape

    archive.activate(prefix=prefix), tape.activate(prefix=prefix)
    yield tape
    for table in (tape.TapeCheck, tape.TapeCopy, tape.TapeSet.File, tape.TapeSet, tape.CartridgeChange, tape.Cartridge,
                  tape.NwbContent, tape.RestoreEvent, tape.RestoreRequest, tape.NasSwitch, tape.NasListing,
                  tape.NasRelease, tape.NasRemoval):
        table().delete_quick()


def _tree(root):
    """Read as anybody could: no function of this package."""
    return {path.relative_to(root).as_posix(): blake3.blake3(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file()}


def test_an_archived_session_reads_off_either_cartridge_as_it_is_on_the_nas(landed, tape, tmp_path, prefix, capsys):
    from wl_xsavefile.archive.stage import SENTINEL_NAME, SHARE_MARKER

    session_dir, key = landed("tpe2e")
    nas_root = tmp_path / "nas"
    nas_root.mkdir()
    (nas_root / SHARE_MARKER).touch()
    assert main(["archive", "--session", str(session_dir), "--nas-root", str(nas_root), "--host", "vault",
                 "--share", "cold", "--prefix", prefix]) == 0

    def wlxsf(action, cartridge):
        more = ["--nas-root", str(nas_root)] if action in ("write", "restore") else []
        return main(["tape", action, *more, "--prefix", prefix, "--drive-folder", str(tmp_path / "shelf"),
                     "--capacity-bytes", str(10**10), "--cartridge", cartridge])

    assert [wlxsf("new-pair", name) for name in "xy"] == [0, 0]
    capsys.readouterr()
    assert [wlxsf("write", name) for name in "xy"] == [0, 0], capsys.readouterr().out
    (store,) = nas_root.glob("tpe2e/*.zarr")
    expected = _tree(store)
    del expected[SENTINEL_NAME]
    assert len(expected) > 10
    for name in "xy":
        copies = [folder for folder in (tmp_path / "shelf" / name / "sets").iterdir()
                  if _tree(folder) == expected]
        assert len(copies) == 1
    # And back: off scratch, off the NAS, asked for, and on scratch again.
    before = _tree(session_dir)
    _timing(key, prefix, tier="A")
    _verdict(key, "force", hour=11, prefix=prefix)  # it has no NWB file
    assert main(["reclaim", "--session", str(session_dir), "--no-dry-run", "--confirm", str(session_dir),
                 "--nas-root", str(nas_root), "--prefix", prefix]) == 0, capsys.readouterr().out
    assert not session_dir.exists()
    shutil.rmtree(store)
    rehydrate = ["rehydrate", "--session", str(session_dir), "--nas-root", str(nas_root), "--prefix", prefix]
    capsys.readouterr()
    assert main(rehydrate) == 1
    asked = f"tape ask tpe2e {key['session_datetime'].isoformat()}"
    assert f"`wlxsf {asked}`" in capsys.readouterr().out
    assert main([*asked.split(), "--prefix", prefix]) == 0
    assert wlxsf("restore", "y") == 0, capsys.readouterr().out
    assert main(rehydrate) == 0
    assert _tree(session_dir) == before
