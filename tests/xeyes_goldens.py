"""Where wl-xeyes' version-1 golden recordings sit here, and which of them holds each case a test needs."""

from __future__ import annotations

import json
from pathlib import Path

XEYES_FIXTURES = Path(__file__).parent / "fixtures" / "xeyes"
V1 = XEYES_FIXTURES / "v1"

GOLDEN = {
    "1000": V1 / "files" / "1000" / "xeyes",
    "500": V1 / "files" / "500" / "xeyes",
    "killed": V1 / "files" / "killed" / "xeyes",
    "pieces": V1 / "files" / "pieces" / "xeyes",
    "absent": V1 / "files" / "absent" / "xeyes",
    "missed": V1 / "files" / "missed" / "xeyes",
    "deeper": V1 / "deeper" / "xeyes",
}

WHAT = json.loads((V1 / "files" / "what.json").read_text())

# Which golden holds each case (wl-xeyes' `docs/asks/wl-xpreproc.md`, "Version 1, frozen").
V1_CASES: dict[str, Path] = {
    "absent": GOLDEN["absent"],
    "restarts": GOLDEN["pieces"],
    "barcode_unknown": GOLDEN["pieces"],
    "session_over": GOLDEN["pieces"],
    "two_long_pieces": GOLDEN["pieces"],
}
