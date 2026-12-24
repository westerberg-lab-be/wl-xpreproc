"""An alias of `wl_xsavefile`, by its name from 2026-12-06 to 2026-12-24.
Importing it warns once, with a DeprecationWarning.

Every `wl_xpreproc.X` is the very module `wl_xsavefile.X`, not a second copy:
a second copy would declare every DataJoint table twice and give every class
a second identity. The finder below answers each `wl_xpreproc.` import by
importing the `wl_xsavefile.` module and handing that object back.

It covers imports only: not this package's source read by its folder, nor a
stand-in put in `sys.modules` under this name, which no real module looks up.

Who still uses it, on their mains on 2026-12-24: wl-xcon's tests and
wl-phantom (its exporter of our ground truth).
It goes when wl-orchestrator says it goes, and each user is told first.
`wl_preproc` is this package's other alias. Neither imports the other, so
importing one never warns about the other, and each goes by deleting its own
folder and its entry in `pyproject.toml`. `python -m wl_xpreproc.X` is not
promised."""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.machinery
import sys
import warnings

import wl_xsavefile as _new

warnings.warn(
    "wl_xpreproc is renamed wl_xsavefile: import wl_xsavefile instead. This alias is kept until its users have switched.",
    DeprecationWarning,
    stacklevel=2,
)

_OLD, _NEW = "wl_xpreproc", "wl_xsavefile"


class _Alias(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Resolve `wl_xpreproc.X` to the module object `wl_xsavefile.X`."""

    def __init__(self) -> None:
        self._real_specs: dict[str, importlib.machinery.ModuleSpec | None] = {}

    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith(_OLD + "."):
            return None
        return importlib.machinery.ModuleSpec(fullname, self)

    def create_module(self, spec):
        module = importlib.import_module(_NEW + spec.name[len(_OLD):])
        self._real_specs[spec.name] = module.__spec__
        return module

    def exec_module(self, module) -> None:
        # The import system set the alias's spec on the real module; put its
        # own back, so the module is unchanged by having been reached this way.
        module.__spec__ = self._real_specs.pop(module.__spec__.name)


if not any(isinstance(finder, _Alias) for finder in sys.meta_path):
    sys.meta_path.insert(0, _Alias())


def __getattr__(name: str):
    return getattr(_new, name)
