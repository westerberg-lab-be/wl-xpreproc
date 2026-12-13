"""A kiosk animal's lab day, published (design spec
`2026-12-13-kiosk-intake-design.md` section 6.9): its trials carry
`trial_in_animal`, `identity_source` and `lab_day`, `rig_outcome` names the
kiosk's two outcomes, a trial ended `animal_changed` is in no condition's
count, the file names its kiosk session and lab day in its identity table,
and no staff member's name is anywhere in it. A rig session's file gains
none of the kiosk's columns: the layout number moved, its meaning did not
(the frozen files' rebuild, `tests/schema/test_nwb_frozen_rebuild.py`, holds
that table by table)."""

from __future__ import annotations

import datetime

import h5py
import numpy as np
import pytest

from tests.identities import new_animal
from wl_xpreproc.nwb.layout import LAYOUT

#: The synthetic kiosk's first lab day; the file is its second animal's second.
DAY = datetime.date(2024, 3, 9)
LAB_DAY = DAY + datetime.timedelta(days=1)
KIOSK_COLUMNS = ("trial_in_animal", "identity_source", "lab_day")


@pytest.fixture(scope="module")
def daemon_module(dj_conn, prefix):
    from wl_xpreproc import daemon

    daemon.activate_all(prefix=prefix)
    return daemon


@pytest.fixture(scope="module")
def kiosk_file(daemon_module, prefix, tmp_path_factory):
    """The second animal's second lab day, with a control staff made on its
    lane: its built file, the spec and the animal."""
    from tests.schema.frozen_cases import kiosk_day_file, kiosk_spec
    from wl_xpreproc.nwb.build import build

    first, second, drinker = (new_animal().subject for _ in range(3))
    spec = kiosk_spec(first, second, drinker, DAY)
    _key, activation, _dir = kiosk_day_file(daemon_module, prefix, tmp_path_factory, f"{second}-kiosk", spec,
                                            second, LAB_DAY, staff_control=True)
    result = build(activation, tmp_path_factory.mktemp("kiosk-nwb"))
    assert result.status == "written", (result.reason, result.findings)
    return result, spec


def _identity(path) -> dict:
    with h5py.File(path, "r") as handle:
        table = handle["/processing/wl_xpreproc/file_identity"]
        return {name: (table[name][0].decode() if isinstance(table[name][0], bytes) else table[name][0])
                for name in table if name != "id"}


def _text(value) -> list[str]:
    """Every string in an HDF5 value: text, an array of it, or a compound's
    fields."""
    if isinstance(value, bytes):
        return [value.decode("utf-8", errors="replace")]
    if isinstance(value, str):
        return [value]
    if isinstance(value, np.ndarray):
        if value.dtype.names:
            return [text for row in value.ravel() for field in row for text in _text(field)]
        if value.dtype.kind in "OSU":
            return [text for item in value.ravel() for text in _text(item)]
    if isinstance(value, np.void) and value.dtype.names:
        return [text for field in value for text in _text(field)]
    return []


def _every_string(path) -> list[str]:
    """Every string the file holds: every object's name, every attribute and
    every text dataset's values, in every group."""
    out: list[str] = []
    with h5py.File(path, "r") as handle:
        def visit(name, item):
            out.append(name)
            for value in item.attrs.values():
                out.extend(_text(value))
            if isinstance(item, h5py.Dataset) and (h5py.check_string_dtype(item.dtype) is not None
                                                   or item.dtype.kind in "OSU" or item.dtype.names):
                out.extend(_text(item[()]))

        for value in handle.attrs.values():
            out.extend(_text(value))
        handle.visititems(visit)
    return out


def test_a_kiosk_day_file_has_its_columns_and_names(kiosk_file):
    from wl_xpreproc.nwb.read import layout_of, read_session
    from wl_xpreproc.nwb.read_layouts.declared import findings, load

    result, spec = kiosk_file
    trials = read_session(result.path).trials

    assert layout_of(result.path) == LAYOUT == 2
    assert findings(result.path, load(LAYOUT)) == []
    assert list(trials["trial_id"]) == [5, 6, 7]
    assert list(trials["trial_in_animal"]) == [3, -1, 4]
    assert list(trials["identity_source"]) == ["staff_asserted", "camera", "camera"]
    assert list(trials["lab_day"]) == [LAB_DAY.isoformat()] * 3
    assert list(trials["rig_outcome"]) == ["correct", "animal_changed", "correct"]
    assert list(trials["outcome"]) == ["correct", "abort", "correct"]
    identity = _identity(result.path)
    assert (identity["kiosk_session"], identity["lab_day"]) == (spec.session_id, LAB_DAY.isoformat())
    with h5py.File(result.path, "r") as handle:
        said = handle["/intervals/trials/rig_outcome"].attrs["description"]
    assert "left" in said and "animal_changed" in said


def test_animal_changed_is_in_no_condition_count(kiosk_file):
    """Trial 6 ended `animal_changed`, so it is no trial of its condition's:
    the file's conditions and its runs' count trials 5 and 7 alone."""
    from wl_xpreproc.nwb.read import read_session

    result, _spec = kiosk_file
    conditions = read_session(result.path).conditions

    assert list(conditions["condition"]) == ["touch"]
    assert list(conditions["n_trials"]) == [2]
    (run,) = result.description["runs"]
    assert [(entry["name"], entry["trials"]["total"]) for entry in run["conditions"]] == [("touch", 2)]
    assert run["conditions"][0]["trials"]["by_outcome"] == {"correct": 2}


def test_no_staff_name_in_the_file(kiosk_file):
    """Neither the name a staff member asserted an animal by (`asserted_by`)
    nor one a staff control was made by (`by`) is anywhere in the file: not
    in a table, a column, an attribute or a description. The control itself
    is there, by kind."""
    from wl_xpreproc.nwb.read import read_session
    from wl_xpreproc.synth.kiosk import STAFF

    result, _spec = kiosk_file
    strings = _every_string(result.path)

    assert strings
    assert not [text for text in strings if STAFF["name"] in text]
    controls = read_session(result.path).controls
    assert controls is not None and list(controls["by_kind"]) == ["person"]


def test_a_rig_session_file_is_byte_stable_but_for_layout(daemon_module, prefix, tmp_path_factory):
    """A rig session's file gains no kiosk column and names no kiosk: its
    identity's two kiosk fields are empty, and its trials have none of the
    three. The name its record gives who accepted a warning is in no string
    of it, as before (`nwb/rig_record.py`: by kind only)."""
    from tests.schema.test_nwb_layout import _rig_file
    from wl_xpreproc.nwb.read import read_session
    from wl_xpreproc.nwb.read_layouts.declared import findings, load

    (result,) = _rig_file(daemon_module, prefix, tmp_path_factory)
    assert result.status == "written", (result.reason, result.findings)

    assert findings(result.path, load(LAYOUT)) == []
    identity = _identity(result.path)
    assert (identity["layout"], identity["kiosk_session"], identity["lab_day"]) == (LAYOUT, "", "")
    assert not set(KIOSK_COLUMNS) & set(read_session(result.path).trials)
    assert not [text for text in _every_string(result.path) if "Typed Name" in text]
