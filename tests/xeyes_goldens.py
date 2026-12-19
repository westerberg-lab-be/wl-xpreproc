"""Where wl-xeyes' golden recordings sit here, and which cases still wait on its version-1 goldens."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

XEYES_FIXTURES = Path(__file__).parent / "fixtures" / "xeyes"
V0 = XEYES_FIXTURES / "v0"

GOLDEN = {
    "1000": V0 / "files" / "1000" / "xeyes",
    "500": V0 / "files" / "500" / "xeyes",
    "killed": V0 / "files" / "killed" / "xeyes",
    "deeper": V0 / "deeper" / "xeyes",
}

WHAT = json.loads((V0 / "files" / "what.json").read_text())

# Task 17 fills these in with wl-xeyes' version-1 goldens; until then each is None.
V1_CASES: dict[str, Path | None] = {
    "absent": None,
    "restarts": None,
    "barcode_unknown": None,
    "session_over": None,
    "two_long_pieces": None,
}


def waits_on_v1(feature: str):
    return pytest.mark.skipif(
        V1_CASES[feature] is None,
        reason=f"waits on wl-xeyes' version-1 goldens: {feature}",
    )
