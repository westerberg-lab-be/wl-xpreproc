"""wl-xeyes' version-1 goldens are committed, whole, and say nothing about a person."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from tests.xeyes_goldens import GOLDEN, V1_CASES, XEYES_FIXTURES

REPO = Path(__file__).resolve().parent.parent
TEXT_SUFFIXES = {".json", ".jsonl", ".yaml", ".yml", ".md"}


def git_ls_files(folder: str) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z", folder],
        cwd=REPO, check=True, capture_output=True, text=True,
    ).stdout
    return [name for name in out.split("\0") if name]


def rel(path: Path) -> str:
    return path.relative_to(REPO).as_posix()


def test_every_xeyes_fixture_file_is_committed():
    tracked = set(git_ls_files("tests/fixtures/xeyes"))
    on_disk = {rel(p) for p in XEYES_FIXTURES.rglob("*") if p.is_file()}
    assert on_disk and on_disk - tracked == set()
    assert any(name.endswith("/live.bin") for name in tracked)


def test_no_fixture_names_a_home_folder():
    texts = [p for p in XEYES_FIXTURES.rglob("*") if p.is_file() and (p.suffix in TEXT_SUFFIXES or p.name == "DONE")]
    assert texts
    for path in texts:
        text = path.read_text()
        assert "/Users/" not in text and "/home/" not in text, path


def test_every_golden_says_version_1_and_every_case_names_one():
    assert set(V1_CASES) == {"absent", "restarts", "barcode_unknown", "session_over", "two_long_pieces"}
    assert set(V1_CASES.values()) <= set(GOLDEN.values())
    for folder in GOLDEN.values():
        lives = sorted(folder.glob("*/live.json"))
        assert lives and {json.loads(path.read_text())["version"] for path in lives} == {1}, folder
