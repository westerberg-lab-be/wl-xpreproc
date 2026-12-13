"""Guard test 4 (design spec `2026-12-08-nwb-reader-design.md` section 6):
each frozen file, of any layout, rebuilt today from its own inputs, still
means what it meant, but for the layout number it is stamped with. The record's tables and the file's identity must read the
same (the final review's finding 3: wl-xeval keeps demos and superseded files
out of history by the identity), the tables' floats to a microsecond
(`expected.differences`: a rig-clock time moves by a fraction of one under
another BLAS) and everything else exactly; the eye's tables,
which a detector change may move, must still match the declaration. A
failure is a writer change that needs a new layout."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

SETS = Path(__file__).resolve().parents[2] / "docs" / "fixtures" / "nwb"
#: Each frozen case's folder; a case is frozen under one layout only.
FOLDERS = {path.name: path for path in sorted(SETS.glob("v*/*")) if path.is_dir()}
CASES = list(FOLDERS)
RECORD_TABLES = {"runs", "blocks", "trials", "conditions", "task_events", "controls", "parameter_changes", "stimuli",
                 "stimulus_objects"}


@pytest.fixture(scope="module")
def daemon_module(dj_conn, prefix):
    from wl_xpreproc import daemon

    daemon.activate_all(prefix=prefix)
    return daemon


@pytest.fixture(scope="module")
def rebuilt(daemon_module, prefix, tmp_path_factory):
    from tests.schema.frozen_cases import CASES as SPECS
    from tests.schema.frozen_cases import build_cases

    for case in CASES:
        frozen = json.loads((FOLDERS[case] / "inputs.json").read_text())
        assert frozen["spec"] == SPECS[case], f"{case}: frozen_cases.CASES no longer builds it as it was frozen"
    return build_cases(daemon_module, prefix, tmp_path_factory, CASES,
                       lambda case: FOLDERS[case] / "inputs" / "xcon")


def test_there_are_frozen_files():
    assert CASES


@pytest.mark.parametrize("case", CASES)
def test_the_writer_still_means_what_it_meant(rebuilt, case):
    from wl_xpreproc.nwb.layout import LAYOUT
    from wl_xpreproc.nwb.read import read_session
    from wl_xpreproc.nwb.read_layouts.declared import findings, load
    from wl_xpreproc.nwb.read_layouts.expected import compare, differences, summary

    result, _activation = rebuilt[case]
    assert result.status == "written", (result.reason, result.findings)
    expected = json.loads((FOLDERS[case] / "expected.json").read_text())
    (frozen,) = FOLDERS[case].glob("*.nwb")
    now = read_session(result.path)
    assert now.layout == LAYOUT
    expected["identity"]["layout"] = LAYOUT
    moved = compare(expected, summary(now), {"identity"}) + differences(read_session(frozen), now, RECORD_TABLES)

    assert not moved, [f"the writer changed what layout {LAYOUT} means for {line}: a new layout is needed (spec §6)"
                       for line in moved]
    assert findings(result.path, load(LAYOUT)) == []
