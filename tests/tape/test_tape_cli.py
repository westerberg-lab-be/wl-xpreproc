"""`wlxsf tape`, as a person types it."""

from __future__ import annotations

import fcntl

import pytest

from wl_xsavefile.cli.main import main


@pytest.fixture
def wlxsf(tmp_path, prefix, capsys):
    def do(action: str, *more: str, cartridge: str | None = None) -> tuple[int, str]:
        line = ["tape", action, *more, "--prefix", prefix]
        if cartridge is not None:
            line += ["--drive-folder", str(tmp_path / "shelf"), "--capacity-bytes", "100000", "--cartridge", cartridge]
        capsys.readouterr()
        return main(line), capsys.readouterr().out

    return do


def test_from_two_blank_cartridges_to_a_session_on_tape(wlxsf, nas):
    nas.archive("tpcli1")
    root = ("--nas-root", str(nas.root))
    code, out = wlxsf("status", *root)
    assert code == 3 and "1 of 1 not on tape" in out and "new-pair" in out
    assert wlxsf("write", *root, cartridge="x")[0] == 3
    assert wlxsf("new-pair", cartridge="x") == (0, "labelled WL0001A\nnext: load a blank cartridge for WL0001B\n")
    assert wlxsf("new-pair", cartridge="y") == (0, "labelled WL0001B\n")
    code, out = wlxsf("write", *root, cartridge="x")
    assert code == 0 and "written and checked: archive tpcli1" in out and "next: load WL0001B" in out
    code, out = wlxsf("write", *root, cartridge="x")
    assert code == 3 and "next: load WL0001B" in out
    code, out = wlxsf("write", *root, cartridge="y")
    assert code == 0 and "next" not in out
    code, out = wlxsf("status", *root)
    assert code == 0 and "0 of 1 not on tape" in out and "nothing to load" in out
    code, out = wlxsf("check", cartridge="x")
    assert code == 0 and "read again, and whole: archive tpcli1" in out
    # Only one copy is left, and the session is on the NAS no more.
    wlxsf("mark", "WL0001A", "lost", "--reason", "missing")
    nas.forget(nas.keys[0])
    code, out = wlxsf("status", *root)
    assert code == 1 and "not found on the NAS" in out and "wlxsf tape copy WL0001B" in out


def test_a_cartridge_is_marked_and_a_sentence_is_refused(wlxsf, tape):
    wlxsf("new-pair", cartridge="x"), wlxsf("new-pair", cartridge="y")
    assert wlxsf("mark", "WL0001A", "full", "--reason", "moved", "--place", "offsite")[0] == 0
    assert "WL0001A: full, offsite" in wlxsf("status")[1]
    assert wlxsf("mark", "WL0001A", "--reason", "moved", "--place", "lab") == (0, "WL0001A: full, lab\n")
    assert wlxsf("mark", "WL0001A", "--reason", "moved")[0] == 1
    assert wlxsf("mark", "WL0001A", "lost", "--reason", "left in a car")[0] == 2
    assert wlxsf("mark", "WL0009A", "lost", "--reason", "missing")[0] == 1


def test_a_session_is_asked_for_and_put_back(wlxsf, nas):
    import shutil

    one = nas.archive("tpcli2")
    root = ("--nas-root", str(nas.root))
    wlxsf("new-pair", cartridge="x"), wlxsf("new-pair", cartridge="y")
    assert wlxsf("ask", "tpcli2", "2027-05-01T09:00:00") == (
        1, "refused: archive tpcli2 @ 2027-05-01 09:00:00: its present version is not on tape\n")
    wlxsf("write", *root, cartridge="x"), wlxsf("write", *root, cartridge="y")
    shutil.rmtree(one["store"])
    code, out = wlxsf("ask", "tpcli2", "2027-05-01T09:00:00")
    assert code == 0 and "it is on WL0001A, side A, place: lab" in out
    code, out = wlxsf("status", *root)
    assert "waiting for cartridge WL0001A" in out and "run `wlxsf tape restore`" in out
    assert wlxsf("restore", cartridge="x")[0] == 2
    code, out = wlxsf("restore", *root, cartridge="x")
    assert code == 0 and "back on the NAS" in out and (one["store"] / "a.bin").read_bytes() == b"data"
    assert "restored, kept until" in wlxsf("status", *root)[1]
    # Two hours ahead of UTC is the same moment.
    code, out = wlxsf("ask", "tpcli2", "2027-05-01T11:00:00+02:00")
    assert code == 0
    request_id = out.split("asked, as ")[1].split(":")[0]
    assert f"asked for, as {request_id}" in wlxsf("status", *root)[1]
    assert wlxsf("withdraw", request_id) == (0, f"withdrawn: {request_id}\n")
    assert wlxsf("withdraw", request_id)[0] == 1 and request_id not in wlxsf("status", *root)[1]
    for more in (("--kiosk", "k"), ("tpcli2", "2027-05-01T09:00:00", "--nwb", "0/0")):
        code, out = wlxsf("ask", *more)
        assert code == 1 and "nothing of this name is recorded" in out
    assert wlxsf("ask")[0] == 1 and wlxsf("ask", "nobody", "2027-05-01T09:00:00")[0] == 1


def test_without_a_nas_nothing_is_called_done(wlxsf, tape):
    code, out = wlxsf("status")
    assert code == 2 and "not checked" in out


def test_a_foreign_cartridge_and_a_busy_drive_are_refused(wlxsf, nas, tmp_path):
    folder = tmp_path / "shelf" / "z"
    folder.mkdir(parents=True)
    (folder / "holiday.mov").write_bytes(b"x")
    code, out = wlxsf("write", "--nas-root", str(nas.root), cartridge="z")
    assert code == 1 and "refused" in out
    with (tmp_path / "shelf" / ".lock").open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        assert "another `wlxsf tape`" in wlxsf("new-pair", cartridge="z")[1]
