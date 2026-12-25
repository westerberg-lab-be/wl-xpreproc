"""Guard test 2 (design spec `2026-12-08-nwb-reader-design.md` section 6):
every frozen file still reads as it read when it was frozen, and still
matches its layout's declaration. A failure here is a reader change: each
layout's branch is frozen."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

SETS = Path(__file__).resolve().parents[2] / "docs" / "fixtures" / "nwb"
#: Each frozen case: its layout's folder and its own.
CASES = sorted(f"{path.parent.name}/{path.name}" for path in SETS.glob("v*/*") if path.is_dir())


def _layout(case: str) -> int:
    return int(case.split("/")[0].removeprefix("v"))


def _nwb(case: str) -> Path:
    (path,) = (SETS / case).glob("*.nwb")
    return path


def _expected(case: str) -> dict:
    return json.loads((SETS / case / "expected.json").read_text())


@pytest.mark.parametrize("case", CASES)
def test_each_frozen_file_reads_as_expected(case):
    from wl_xsavefile.nwb.read import layout_of, read_session
    from wl_xsavefile.nwb.read_layouts.expected import compare, summary

    got, expected = summary(read_session(_nwb(case))), _expected(case)
    everything = {"identity", *got["rows"], *expected["rows"]}

    assert layout_of(_nwb(case)) == _layout(case)
    assert compare(expected, got, everything) == []
    assert got == expected


@pytest.mark.parametrize("case", CASES)
def test_each_frozen_file_matches_its_layout(case):
    from wl_xsavefile.nwb.read_layouts.declared import findings, load

    assert findings(_nwb(case), load(_layout(case))) == []


def test_every_layout_the_reader_reads_has_a_frozen_file():
    from wl_xsavefile.nwb.read import _BRANCHES

    assert {_layout(case) for case in CASES} == set(_BRANCHES)


def test_the_set_covers_p2():
    """wl-xgameover's P2: a demo, a replacement, two montages of one session, and
    a file whose eye was detected."""
    identities = [_expected(case)["identity"] for case in CASES]
    by_activation = {(i["subject"], i["session_datetime"], i["montage_id"], i["activation_id"]) for i in identities}

    assert any(i["demo"] for i in identities)
    assert any(i["supersedes_activation_id"] is not None
               and (i["subject"], i["session_datetime"], i["montage_id"], i["supersedes_activation_id"]) in by_activation
               for i in identities)
    sessions = {}
    for i in identities:
        sessions.setdefault((i["subject"], i["session_datetime"]), set()).add(i["montage_id"])
    assert any(len(montages) > 1 for montages in sessions.values())
    assert any(name.startswith("detections/") for case in CASES for name in _expected(case)["rows"])


def test_every_frozen_file_is_committed():
    """The frozen set is what wl-xgameover tests against, so it must be in git,
    not only in a working tree: `.gitignore`'s `*.nwb` once kept every .nwb
    out of the commit while every local run passed (main's CI 48154852358,
    2026-12-08)."""
    import subprocess

    root = SETS.parents[2]
    tracked = set(subprocess.run(["git", "-C", str(root), "ls-files", "--", "docs/fixtures/nwb"],
                                 capture_output=True, text=True, check=True).stdout.split())
    on_disk = {str(path.relative_to(root)) for path in SETS.glob("v*/**/*") if path.is_file()}

    assert CASES
    assert on_disk - tracked == set()
    assert all(any(name.startswith(f"docs/fixtures/nwb/{case}/") and name.endswith(".nwb") for name in tracked)
               for case in CASES)


def test_the_set_is_small():
    total = sum(path.stat().st_size for path in SETS.rglob("*") if path.is_file())

    assert 0 < total < 25 * 1024 * 1024
