"""wl-xeyes' version-0 goldens are committed, whole, and say nothing about a person."""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.xeyes_goldens import GOLDEN, V1_CASES, XEYES_FIXTURES, waits_on_v1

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


def test_the_goldens_are_the_sizes_wl_xeyes_wrote():
    sizes = {
        GOLDEN["1000"] / "1" / "live.bin": 880_000,
        GOLDEN["500"] / "1" / "live.bin": 440_000,
        GOLDEN["killed"] / "1" / "live.bin": 73_920,
        GOLDEN["killed"] / "2" / "live.bin": 176_000,
        GOLDEN["deeper"] / "1" / "live.bin": 660_000,
    }
    for path, size in sizes.items():
        assert path.stat().st_size == size, path


def test_no_fixture_names_a_home_folder():
    texts = [p for p in XEYES_FIXTURES.rglob("*") if p.is_file() and (p.suffix in TEXT_SUFFIXES or p.name == "DONE")]
    assert texts
    for path in texts:
        text = path.read_text()
        assert "/Users/" not in text and "/home/" not in text, path


def test_the_version_1_cases_are_all_waiting():
    assert set(V1_CASES) == {"absent", "restarts", "barcode_unknown", "session_over", "two_long_pieces"}


@waits_on_v1("absent")
def test_gate_is_a_skip_until_task_17():
    raise AssertionError("un-gated: Task 17 replaces this gate with real tests")
