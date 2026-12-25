"""`timebase.XeyesCrossCheck`: each placed xeyes piece's promised times against the barcode (design spec
2026-12-19-xeyes-reader-design.md section 7.4). A row outside the bound is a warning, never a refusal."""

from __future__ import annotations

import pytest

from tests.schema.test_xeyes_timing import _write_xeyes_session  # noqa: F401
from tests.schema.test_xeyes_timing import landed  # noqa: F401
from wl_xsavefile.contracts.paths import XEYES_SYSTEM


@pytest.mark.parametrize("profile", ["xeyes", "xeyes-1000"])
def test_a_synthetic_session_has_a_cross_check_row_within(landed, profile):  # noqa: F811
    from wl_xsavefile.schema import core, timebase

    key, recipe = landed.key(profile), landed.recipe(profile)
    rows = (timebase.XeyesCrossCheck & key).to_dicts()
    assert len(rows) == 1 == len(core.Segment & key & {"system": XEYES_SYSTEM})
    (row,) = rows
    assert row["segment_id"] == "1/0" and row["system"] == XEYES_SYSTEM
    assert row["n_rows"] > 1 and row["within"] == 1
    assert row["bound_us"] == pytest.approx(1e6 / recipe.xeyes_rate_hz)
    assert 0 <= row["max_residual_us"] <= row["bound_us"]


def test_a_refused_piece_has_no_cross_check(landed):  # noqa: F811
    from wl_xsavefile.schema import timebase

    assert not len(timebase.XeyesCrossCheck & landed.key("refused"))
    assert not len(timebase.XeyesCrossCheck & landed.key("dead_ni_line"))


def test_the_daemon_populates_the_cross_check(landed):  # noqa: F811
    from wl_xsavefile import daemon
    from wl_xsavefile.schema import timebase

    assert timebase.XeyesCrossCheck in daemon._computed_tables()
    assert not [e for e in landed.report["errors"] if e.startswith("XeyesCrossCheck")]
