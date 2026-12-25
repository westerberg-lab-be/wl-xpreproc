"""Upstream's own loader, for the tests that call U'n'Eye's copied classifier
directly.

`DNN.predict` reads its network with `torch.load(path)`. Upstream's networks
were saved in 2020, before torch's zipfile format, and torch 2.16 refuses that
format under its default `weights_only=True`. The copy stays upstream's byte for
byte (`test_uneye_copy.py`), so a test that calls it loads as the torch upstream
wrote it for did. The pipeline never calls `DNN.predict`: `uneye.py::_unet`
loads the network itself."""

from __future__ import annotations

import functools
from contextlib import contextmanager


@contextmanager
def upstream_loads():
    """`torch.load` with `weights_only=False` while the block runs."""
    import torch

    original = torch.load
    torch.load = functools.partial(original, weights_only=False)
    try:
        yield
    finally:
        torch.load = original
