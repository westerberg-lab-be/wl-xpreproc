"""The aliases `wl_preproc` and `wl_xpreproc` of `wl_xsavefile` (the renames of 2026-12-06 and 2026-12-24): each
warns, once, about itself alone, and every module reached through either is the very `wl_xsavefile` module, never a
second copy."""

from __future__ import annotations

import subprocess
import sys

import pytest

ALIASES = ("wl_preproc", "wl_xpreproc")


def _run(code: str) -> None:
    """`code` in a process of its own, so neither alias is imported yet."""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("alias", ALIASES)
def test_an_alias_warns_once_about_itself(alias):
    _run(f"""
import warnings
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    import {alias}
    import {alias}.contracts.protocol
    from {alias}.nwb import layout
said = [w for w in caught if "renamed" in str(w.message)]
assert len(said) == 1, [str(w.message) for w in said]
assert str(said[0].message).startswith("{alias} is renamed wl_xsavefile"), said[0]
assert said[0].category is DeprecationWarning and said[0].filename == "<string>", said[0]
""")


@pytest.mark.parametrize("alias", ALIASES)
def test_an_alias_gives_the_very_modules(alias):
    _run(f"""
import importlib, sys, warnings
warnings.simplefilter("ignore", DeprecationWarning)
import {alias}
old = importlib.import_module("{alias}.events.rigruns")
from {alias}.contracts import protocol as old_protocol
import wl_xsavefile, wl_xsavefile.contracts.protocol as new_protocol, wl_xsavefile.events.rigruns as new
assert old is new and old_protocol is new_protocol
assert old_protocol.MetadataBundle is new_protocol.MetadataBundle
assert new.__name__ == new.__spec__.name == "wl_xsavefile.events.rigruns"
assert new_protocol.__spec__.name == "wl_xsavefile.contracts.protocol"
assert {alias}.events is wl_xsavefile.events
""")


@pytest.mark.parametrize("order", [ALIASES, ALIASES[::-1]], ids=["-".join(ALIASES), "-".join(ALIASES[::-1])])
def test_both_aliases_declare_each_table_once(order):
    """In one process, in either order: one module, and one class for each DataJoint table."""
    _run(f"""
import collections, importlib, warnings
warnings.simplefilter("ignore")
modules = [importlib.import_module(name + ".schema.core") for name in {(*order, "wl_xsavefile")!r}]
assert modules[0] is modules[1] is modules[2]
import datajoint as dj

def below(cls):
    for each in cls.__subclasses__():
        yield each
        yield from below(each)

ours = collections.Counter((c.__module__, c.__qualname__) for c in set(below(dj.Table)) if c.__module__.startswith("wl_"))
assert ("wl_xsavefile.schema.core", "Run") in ours
assert set(ours.values()) == {{1}} and all(module.startswith("wl_xsavefile.") for module, _name in ours), ours
""")


def test_the_wheel_takes_both_aliases():
    """An installed package has them, not only a checkout: `packages.find` includes each by its name."""
    import tomllib
    from fnmatch import fnmatchcase
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    include = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["setuptools"]["packages"]["find"]["include"]
    for name in (*ALIASES, "wl_xsavefile", "wl_xsavefile.nwb"):
        assert (root / name.replace(".", "/") / "__init__.py").is_file(), name
        assert any(fnmatchcase(name, pattern) for pattern in include), name
