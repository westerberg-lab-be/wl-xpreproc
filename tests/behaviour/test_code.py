"""The code a behaviour job runs (design spec `2026-12-07-behaviour-job-design.md`
section 5.2). Local bare repositories stand in for GitHub: no test reaches it."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from wl_xsavefile.behaviour.code import BehaviourConfig, CodeUnavailable, fetch, resolve, xsavefile_commit


def _git(*args, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _remote(tmp_path: Path, name: str) -> tuple[Path, Path]:
    """A bare repository `name`.git with one commit on main, and the working
    copy that pushes to it."""
    bare = tmp_path / "remotes" / f"{name}.git"
    work = tmp_path / "work" / name
    bare.mkdir(parents=True)
    work.mkdir(parents=True)
    _git("init", "--bare", "-b", "main", cwd=bare)
    _git("init", "-b", "main", cwd=work)
    _git("config", "user.email", "t@example.invalid", cwd=work)
    _git("config", "user.name", "t", cwd=work)
    (work / "README").write_text(name)
    _git("add", "README", cwd=work)
    _git("commit", "-m", "one", cwd=work)
    _git("remote", "add", "origin", str(bare), cwd=work)
    _git("push", "origin", "main", cwd=work)
    return bare, work


def _push_another(work: Path) -> str:
    (work / "README").write_text("two")
    _git("commit", "-am", "two", cwd=work)
    _git("push", "origin", "main", cwd=work)
    return _git("rev-parse", "HEAD", cwd=work)


def _config(tmp_path: Path, **changes) -> BehaviourConfig:
    remotes = {name: str(_remote(tmp_path, name)[0]) for name in ("wl-xgameover", "wl-xtasks", "wl-xcon")}
    source = _remote(tmp_path, "wl-xsavefile")[1]
    return BehaviourConfig(root=tmp_path / "root", remotes=remotes, xsavefile_source=source, **changes)


def test_fetch_clones_once_and_follows_the_branch(tmp_path):
    config = _config(tmp_path)
    clone, first = fetch(config, "wl-xgameover")
    assert clone == config.root / "clones" / "wl-xgameover"
    second = _push_another(tmp_path / "work" / "wl-xgameover")
    again, sha = fetch(config, "wl-xgameover")
    assert again == clone and sha == second != first
    assert (clone / "README").read_text() == "two"


def test_a_failed_fetch_never_uses_the_old_clone(tmp_path):
    import shutil

    config = _config(tmp_path)
    fetch(config, "wl-xtasks")
    shutil.rmtree(tmp_path / "remotes" / "wl-xtasks.git")
    with pytest.raises(CodeUnavailable, match="wl-xtasks"):
        fetch(config, "wl-xtasks")


def test_a_dirty_source_is_refused(tmp_path):
    config = _config(tmp_path)
    assert len(xsavefile_commit(config.xsavefile_source)) == 40
    (config.xsavefile_source / "README").write_text("edited")
    with pytest.raises(CodeUnavailable, match="uncommitted"):
        xsavefile_commit(config.xsavefile_source)


def test_an_env_is_built_once_per_pair(tmp_path):
    built = []

    def build_env(env: Path, sources: dict) -> Path:
        built.append(env.name)
        wlxgo = env / "bin" / "wlxgo"
        wlxgo.parent.mkdir(parents=True)
        wlxgo.write_text("#!/bin/sh\n")
        return wlxgo

    config = _config(tmp_path, build_env=build_env)
    first = resolve(config)
    assert first.commits["wl_xsavefile"] == xsavefile_commit(config.xsavefile_source)
    assert first.library == config.root / "clones" / "wl-xcon" / "docs" / "references" / "library.bib"
    assert first.xgameover == config.root / "clones" / "wl-xgameover"
    assert first.xtasks == config.root / "clones" / "wl-xtasks"
    resolve(config)
    assert len(built) == 1
    _push_another(tmp_path / "work" / "wl-xgameover")
    resolve(config)
    assert len(built) == 2 and built[0] != built[1]


def test_an_unfinished_environment_is_built_again(tmp_path):
    """The review's I3: an environment counts as built only once its build
    finished; a failed or interrupted one is removed and built again."""
    built = []

    def build_env(env: Path, sources: dict) -> Path:
        built.append(env.name)
        wlxgo = env / "bin" / "wlxgo"
        wlxgo.parent.mkdir(parents=True, exist_ok=True)
        wlxgo.write_text("#!/bin/sh\n")
        if len(built) == 1:
            raise CodeUnavailable("installing wl-xgameover: the network went away")
        return wlxgo

    config = _config(tmp_path, build_env=build_env)
    with pytest.raises(CodeUnavailable):
        resolve(config)
    resolve(config)
    resolve(config)
    assert len(built) == 2


def test_a_failed_fetch_keeps_the_commits_before_it(tmp_path):
    """Minor 9: an error result names the code it did fetch."""
    import shutil

    config = _config(tmp_path)
    shutil.rmtree(tmp_path / "remotes" / "wl-xcon.git")
    with pytest.raises(CodeUnavailable) as caught:
        resolve(config)
    assert set(caught.value.commits) == {"wl_xgameover", "wl_xtasks"}
    assert all(len(sha) == 40 for sha in caught.value.commits.values())


def test_building_an_environment_leaves_both_sources_as_they_were(tmp_path, monkeypatch):
    """setuptools builds inside the folder it is given and leaves `build/`
    there: untracked, so the next job's clean-tree check refused this host's
    own source, and every job after the first was an error."""
    from wl_xsavefile.behaviour.code import uv_env

    works = {name: _remote(tmp_path, name)[1] for name in ("wl-xgameover", "wl-xsavefile")}
    sources = {name: (work, xsavefile_commit(work)) for name, work in works.items()}
    # Somebody pulls meanwhile: what is installed is still the commit named.
    _push_another(works["wl-xsavefile"])
    # `uv`, as far as it matters: it is given folders, and builds in them.
    uv = tmp_path / "bin" / "uv"
    uv.parent.mkdir()
    uv.write_text('#!/bin/sh\n[ "$1" = pip ] || exit 0\nshift 4\n'
                  'for d in "$@"; do mkdir "$d/build" && touch "$d/build/lib" && '
                  f'cat "$d/README" >> "{tmp_path}/built"; done\n')
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", str(uv.parent), prepend=":")
    env = tmp_path / "env"
    assert uv_env(env, sources) == env / "bin" / "wlxgo"
    assert (tmp_path / "built").read_text() == "wl-xgameoverwl-xsavefile"
    assert all(xsavefile_commit(work) for work in works.values())


def test_the_repositories_are_the_labs_own():
    assert BehaviourConfig(root=Path("/x")).remotes == {
        name: f"https://github.com/westerberg-lab-be/{name}.git" for name in ("wl-xgameover", "wl-xtasks", "wl-xcon")}
