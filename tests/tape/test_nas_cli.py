"""`wlxsf nas`, as a person types it."""

from __future__ import annotations

import pytest

from tests.tape.test_leaving import NOW, _names, _tier_d, published, ready, shelf, stands  # noqa: F401 -- fixtures
from wl_xsavefile.cli.main import main
from wl_xsavefile.tape import leaving


@pytest.fixture
def wlxsf(tmp_path, prefix, capsys):
    def do(action: str, *more: str, nas: bool = False) -> tuple[int, str]:
        line = ["nas", action, *more, "--prefix", prefix]
        if nas:
            line += ["--nas-root", str(tmp_path / "nas"), "--nwb-share", f"hdd={tmp_path / 'hdd'}"]
        capsys.readouterr()
        return main(line), capsys.readouterr().out

    return do


@pytest.fixture
def at(monkeypatch):
    monkeypatch.setattr(leaving, "now_utc", lambda: NOW)


def test_it_is_off_and_only_a_typed_confirmation_with_real_tapes_switches_it_on(wlxsf, tape, pair, prefix):  # noqa: F811
    assert wlxsf("status") == (2, "off: nothing leaves the NAS\nnot checked: no --nas-root given\n")
    assert wlxsf("switch", "on")[0] == 1
    assert "no pair of real cartridges" in wlxsf("switch", "on", "--confirm", "on")[1]
    labels = pair()
    assert wlxsf("switch", "on", "--confirm", "on")[0] == 1
    for label in labels:
        tape.Cartridge.update1({"label": label, "kind": "LTO-9"})
    assert wlxsf("switch", "on")[0] == 1 and leaving.on_since("archive", prefix=prefix) is None
    assert wlxsf("switch", "on", "--confirm", "on")[0] == 0 and leaving.on_since("archive", prefix=prefix)
    assert wlxsf("switch", "off") == (0, "off: nothing leaves the NAS\n")


def test_the_status_names_what_leaves_and_what_is_stuck(ready, wlxsf, at, tape, prefix):  # noqa: F811
    rows = ready("nlc01", "nlc02")
    _tier_d(rows[1], tape, prefix)
    code, out = wlxsf("status", nas=True)
    assert code == 0 and out.startswith("on since ")
    assert "leaves this week: 1\n  nlc01 @ 2027-05-01 09:00:00: on 2027-06-22\n" in out
    assert "stays though its time is over: 1\n  nlc02 @ 2027-05-01 09:00:00: timing: tier D\n" in out
    code, out = wlxsf("leave", nas=True)
    assert code == 0 and "new on the list: 1\n" in out and "removed: none\n" in out


def test_a_release_as_typed_and_taken_back(ready, wlxsf, stands, tape, prefix):  # noqa: F811
    (row,) = ready("nlc03")
    _tier_d(row, tape, prefix)
    typed = ("release", "nlc03", "2027-05-01T09:00:00", "--line", "timing")
    assert wlxsf(*typed)[0] == 0 and _names(stands(row)) == ["listed"]
    assert wlxsf(*typed, "--take-back")[0] == 0 and _names(stands(row)) == ["timing", "listed"]
    assert wlxsf("release", "nlc03", "2027-05-02T09:00:00", "--line", "timing")[0] == 1
    assert wlxsf("release", "nlc03", "2027-05-01T09:00:00", "--line", "no_hold")[0] == 2
