"""Guard test 4 (design spec `2026-12-08-nwb-reader-design.md` section 6):
each frozen file, of any layout, rebuilt today from its own inputs, still
means what it meant, but for the layout number it is stamped with. The record's tables and the file's identity must read the
same (the final review's finding 3: wl-xgameover keeps demos and superseded files
out of history by the identity), the tables' floats to a microsecond
(`expected.differences`: a rig-clock time moves by a fraction of one under
another BLAS) and everything else exactly; the eye's tables,
which a detector change may move, must still match the declaration. A
failure is a writer change that needs a new layout."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from wl_xsavefile.nwb.layout import LAYOUT

SETS = Path(__file__).resolve().parents[2] / "docs" / "fixtures" / "nwb"
#: Each frozen case's folder; a case is frozen under one layout only.
FOLDERS = {path.name: path for path in sorted(SETS.glob("v*/*")) if path.is_dir()}
CASES = list(FOLDERS)
RECORD_TABLES = {"runs", "blocks", "trials", "conditions", "task_events", "controls", "parameter_changes", "stimuli",
                 "stimulus_objects"}


@pytest.fixture(scope="module")
def daemon_module(dj_conn, prefix):
    from wl_xsavefile import daemon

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


def _naming_no_one(case: str, texts):
    """Why each run stopped (`runs.stopped_because`) as a file names it since layout 5: wl-xcon's sentence says who
    (`stopped by {by}`), and each person of the case's own record is their actor's kind (design spec
    `2026-12-24-rewards-and-tokens-design.md`, goal 1). The frozen files of layouts 1 to 4 keep the name typed at
    the synthetic rig; nothing else in them is read otherwise, so any other text that moved is still seen."""
    import numpy as np

    from tests.schema.frozen_cases import CASES as SPECS
    from wl_xsavefile.events.rigrecords import session_people, without_people

    # A replacement's inputs are those of the case it is of.
    who = session_people(FOLDERS[SPECS[case].get("of", case)] / "inputs")
    said = [without_people(text.decode() if isinstance(text, bytes) else text, who) for text in texts]
    return np.asarray([text.encode() if isinstance(was, bytes) else text for was, text in zip(texts, said)],
                      dtype=np.asarray(texts).dtype)


def test_there_are_frozen_files():
    assert CASES


@pytest.mark.parametrize("case", CASES)
def test_the_writer_still_means_what_it_meant(rebuilt, case):
    from wl_xsavefile.nwb.read import read_session
    from wl_xsavefile.nwb.read_layouts.declared import findings, load
    from wl_xsavefile.nwb.read_layouts.expected import compare, differences, summary

    result, _activation = rebuilt[case]
    assert result.status == "written", (result.reason, result.findings)
    expected = json.loads((FOLDERS[case] / "expected.json").read_text())
    (frozen,) = FOLDERS[case].glob("*.nwb")
    now = read_session(result.path)
    assert now.layout == LAYOUT
    expected["identity"]["layout"] = LAYOUT
    was = read_session(frozen)
    was.runs["stopped_because"] = _naming_no_one(case, was.runs["stopped_because"])
    moved = compare(expected, summary(now), {"identity"}) + differences(was, now, RECORD_TABLES)

    assert not moved, [f"the writer changed what layout {LAYOUT} means for {line}: a new layout is needed (spec §6)"
                       for line in moved]
    assert findings(result.path, load(LAYOUT)) == []


#: The record's eye tables, as `read_layouts.expected` names them: each detector's events, the both-eyes sources,
#: the mask, and the detectors' agreement.
EYE_TABLES = {"detections", "sources", "validity", "agreement"}
#: Where a file publishes the eye's own data: the gaze and pupil series and their timestamps, the calibration, the
#: glitch repairs and the mask, and every detector's events.
EYE_GROUPS = ("processing/behavior/EyeTracking", "processing/behavior/PupilTracking",
              "processing/behavior/eye_calibration", "processing/behavior/eye_glitch_repairs_left",
              "processing/behavior/eye_glitch_repairs_right", "processing/behavior/eye_validity_left",
              "processing/behavior/eye_validity_right", "processing/eye_events",
              # A wl-xeyes session's own (design spec `2026-12-19-xeyes-reader-design.md` section 9): coarse's
              # series are in EyeTracking above.
              "processing/behavior/eye_marks_left", "processing/behavior/eye_marks_right",
              "processing/behavior/validity_coarse_left", "processing/behavior/validity_coarse_right",
              "processing/behavior/calibration_coarse", "processing/behavior/eye_pieces")
#: A float32 gaze or pupil sample keeps about 7 digits; a rig-clock time moves a fraction of a microsecond under
#: another BLAS (`read_layouts.expected.FLOAT_TOLERANCE`).
EYE_RTOL, EYE_ATOL = 1e-6, 1e-6


def _eye_datasets(path: Path) -> dict:
    """Every dataset under `EYE_GROUPS`, by its path in the file; an object reference is left out, since what
    it points to is compared where it lies."""
    import h5py

    out = {}
    with h5py.File(path, "r") as handle:
        def keep(name, item):
            if isinstance(item, h5py.Dataset) and h5py.check_dtype(ref=item.dtype) is None:
                out[f"{group}/{name}"] = item[()]

        for group in EYE_GROUPS:
            if group in handle:
                handle[group].visititems(keep)
    return out


#: The cases whose BMD events are not compared between computers. BMD samples a random chain, and a last-digit
#: difference in the gaze can send it another way: on this case GitHub's Linux fits the map to within 3e-13 degrees
#: of macOS's, every other detector's rows are the same, and BMD starts an event two samples earlier (2026-12-25).
#: BMD on one input is held by `tests/eye/detect/test_bmd_*.py`, and its rows in a file by the case `eye`.
BMD_SAMPLED_APART = frozenset({"eye-maps"})


def _tables_but_bmd(session):
    """`session` without BMD's events, sources and agreement rows, which it must have."""
    import dataclasses

    agreement = session.agreement
    others = (agreement["detector_a"] != "bmd") & (agreement["detector_b"] != "bmd")
    assert others.any() and not others.all() and "bmd" in session.sources
    return dataclasses.replace(
        session, agreement={column: values[others] for column, values in agreement.items()},
        detections={key: table for key, table in session.detections.items() if key[0] != "bmd"},
        sources={name: table for name, table in session.sources.items() if name != "bmd"})


def _datasets_but_bmd(datasets: dict) -> dict:
    """The same of `_eye_datasets`' values, or of `_every_value`'s, whose attributes all stay."""
    agreement = "processing/eye_events/detector_agreement/"
    others = (datasets[f"{agreement}detector_a"] != b"bmd") & (datasets[f"{agreement}detector_b"] != b"bmd")
    assert others.any() and not others.all()
    return {name: value[others] if name.startswith(agreement) and "@" not in name else value
            for name, value in datasets.items() if "@" in name or not name.startswith("processing/eye_events/bmd_")}


def test_the_agreement_rows_are_read_in_the_keys_order(rebuilt, monkeypatch):
    """The table's second reference to `EyeDetection` gives MySQL another index to read by, and it chose that one in
    one run of several (2026-12-23), so the file's rows came in another order. The file's order is the key's."""
    import datajoint as dj

    from wl_xsavefile.nwb.gather import gather

    _result, activation = rebuilt["eye"]
    asked = []
    connection = dj.conn()
    real = connection.query
    # On the connection itself, as the other tests that count its queries do: once one has, an attribute of its own
    # hides anything set on its class.
    monkeypatch.setattr(connection, "query", lambda query, *a, **k: asked.append(query) or real(query, *a, **k))
    gather(activation)
    reads = [query for query in asked if "`value`" in query and "detector_agreement`" in query]
    assert reads and all("ORDER BY" in query for query in reads), reads


@pytest.mark.parametrize("case", CASES)
def test_the_published_eye_data_is_what_was_frozen(rebuilt, case):
    """Guard test 4 for the eye: each frozen file's eye data, rebuilt today, is what it was. `expected.json`'s
    eye digests are the frozen file's own, read back exactly, and the rebuild holds the same rows as the frozen
    file with its floats to a tolerance (Linux rounds them otherwise in their last digits), so a change that
    moves what a one-piece session publishes fails here. BMD's rows are left out where they cannot be the same on
    another computer (`BMD_SAMPLED_APART`). A detector change that moves its rows needs a new
    layout, as any meaning does."""
    import numpy as np

    from wl_xsavefile.nwb.read import read_session
    from wl_xsavefile.nwb.read_layouts.expected import SCORE_TOLERANCE, differences, summary

    result, _activation = rebuilt[case]
    assert result.status == "written", (result.reason, result.findings)
    expected = json.loads((FOLDERS[case] / "expected.json").read_text())
    (frozen,) = FOLDERS[case].glob("*.nwb")
    was = read_session(frozen)

    held = summary(was)
    eye = sorted(name for name in expected["digests"] if name.split("/", 1)[0] in EYE_TABLES)
    assert {name: (held["rows"][name], held["digests"][name]) for name in eye} == {
        name: (expected["rows"][name], expected["digests"][name]) for name in eye}
    now = read_session(result.path)
    old, new = _eye_datasets(frozen), _eye_datasets(result.path)
    if case in BMD_SAMPLED_APART:
        was, now = _tables_but_bmd(was), _tables_but_bmd(now)
        old, new = _datasets_but_bmd(old), _datasets_but_bmd(new)
    assert differences(was, now, EYE_TABLES) == []

    assert sorted(old) == sorted(new)
    for name, value in old.items():
        built = new[name]
        if isinstance(value, np.ndarray) and value.dtype.kind == "f":
            assert value.shape == built.shape, name
            assert np.allclose(value, built, rtol=EYE_RTOL, atol=SCORE_TOLERANCE if _is_score(name) else EYE_ATOL,
                               equal_nan=True), name
        else:
            assert np.array_equal(value, built) if isinstance(value, np.ndarray) else value == built, name
    if case == "eye":
        assert "processing/behavior/EyeTracking/gaze_left/data" in old
        assert any(name.startswith("detections/") for name in eye)


#: Attributes that change from one build to the next of the same inputs: each object's own id, and where the
#: namespace cache is.
_UNSTABLE_ATTRIBUTES = frozenset({"object_id", ".specloc"})
#: What the installed pynwb stamps the file with, not this layout: the root's `nwb_version` (`_every_value`).
_PYNWB_ATTRIBUTES = frozenset({"@nwb_version"})


def _every_value(path: Path) -> dict:
    """Every dataset in the file by its path, and every attribute of every object as `path@name` (the root's as
    `@name`), but what changes from one build to the next of the same inputs: the moment it was written, each
    object's own id, references (they name places in one file, not meanings), and what pynwb writes from what
    it has installed: the namespace cache under specifications/ and the root's nwb_version. The frozen files,
    and 3.11's pynwb 4.1, write core 2.10.0 and hdmf-common 1.9.0; 3.13's pynwb 4.2 writes core 2.11.0 and
    hdmf-common 1.10.0, and stamps nwb_version 2.11.0."""
    import h5py
    import numpy as np

    def reference(value) -> bool:
        if isinstance(value, (h5py.Reference, h5py.RegionReference)):
            return True
        return isinstance(value, np.ndarray) and (h5py.check_dtype(ref=value.dtype) is not None
                                                  or any(isinstance(each, h5py.Reference) for each in value.flat))

    out = {}

    def keep(name, item):
        if name == "specifications" or name.startswith("specifications/"):
            return
        if isinstance(item, h5py.Dataset) and h5py.check_dtype(ref=item.dtype) is None and name != "file_create_date":
            out[name] = item[()]
        for key, value in item.attrs.items():
            if key not in _UNSTABLE_ATTRIBUTES and f"{name}@{key}" not in _PYNWB_ATTRIBUTES and not reference(value):
                out[f"{name}@{key}"] = value

    with h5py.File(path, "r") as handle:
        keep("", handle)
        handle.visititems(keep)
    return out


#: The descriptions layout 2 reworded in every file (`intervals/trials/rig_outcome` for a kiosk's left and
#: animal_changed, `conditions/n_trials` for a kiosk trial of no condition).
LAYOUT_2_REWORDED = frozenset({"intervals/trials/rig_outcome@description",
                               "processing/behavior/conditions/n_trials@description"})


#: What layout 5 reworded in a file whose rig kept a record: the record's module (what each trial paid), the
#: controls table, which names the rig's token rows, and that table's kinds.
LAYOUT_5_REWORDED = frozenset({"processing/rig_record@description", "processing/rig_record/controls@description",
                               "processing/rig_record/controls/kind@description"})

#: What layout 6 reworded in a file whose runs declared color sets: what a set's source says of who added a color.
LAYOUT_6_REWORDED = "intervals/runs/color_sets@description"

#: What layout 7 says right: which trials move a staircase, and what a condition's `wrong` counts.
LAYOUT_7_REWORDED = frozenset({"intervals/trials/stepped@description",
                               "processing/rig_record/condition_counts/wrong@description"})


def _is_score(name: str) -> bool:
    """Whether `name` is U'n'Eye's score, which has the limit `differences` gives it."""
    return name.startswith("processing/eye_events/uneye_") and name.endswith("/reliability")


def _same(value, now, atol: float = EYE_ATOL) -> bool:
    import numpy as np

    value, now = np.asarray(value), np.asarray(now)
    if value.dtype.kind == "f" and now.dtype.kind == "f":
        return value.shape == now.shape and np.allclose(value, now, rtol=EYE_RTOL, atol=atol, equal_nan=True)
    return value.shape == now.shape and np.array_equal(value, now)


def _moved(old: dict, new: dict, skip: frozenset = frozenset()) -> list:
    """The names both hold whose values differ, floats to a tolerance (Linux rounds a fit otherwise in its last
    digits)."""
    from wl_xsavefile.nwb.read_layouts.expected import SCORE_TOLERANCE

    return sorted(name for name in set(old) & set(new) if name not in skip
                  and not _same(old[name], new[name], SCORE_TOLERANCE if _is_score(name) else EYE_ATOL))


def _as_frozen_serials(old: dict, new: dict) -> dict:
    """`new` with each probe serial of the test series (`tests/identities.py::new_serial`) read as the frozen
    file's. A case that draws its probe's serial from that counter (`frozen_cases._montages`) gets the
    series' first when frozen in a process of its own, and a later one in a suite run that drew serials before
    it: the same probe under another number, the counter's and not the writer's. Its device's name, its
    `serial_number` and its description carry it, and only those."""
    import re

    from tests.identities import SERIAL_PREFIX

    def serials(values: dict) -> list[str]:
        found = {match.group(1) for name in values
                 for match in [re.match(rf"general/devices/probe-({SERIAL_PREFIX}\d{{6}})(?:@|$)", name)] if match}
        return sorted(found)

    was, now = serials(old), serials(new)
    assert len(was) == len(now), (was, now)
    swap = dict(zip(now, was))
    if not swap or all(a == b for a, b in swap.items()):
        return new

    def read(text: str) -> str:
        for a, b in swap.items():
            text = text.replace(a, b)
        return text

    return {read(name): read(value) if isinstance(value, str) else value for name, value in new.items()}


#: The label layouts 1 to 3 keep the identity under, and layout 4's (the rename of 2026-12-24).
OLD_LABEL, NEW_LABEL = "processing/wl_xpreproc", "processing/wl_xsavefile"
#: The texts in a file that name this package, by their place in a layout 4 file.
NAMING_TEXTS = frozenset({"session_description", f"{NEW_LABEL}@description"})


def _in_layout_4_words(old: dict) -> dict:
    """An earlier layout's file as layout 4 says the same: its identity under the new label, and this package's
    name in the texts that give it. Nothing else, so any other text that changed is still seen."""
    if not any(name.startswith(OLD_LABEL) for name in old):
        return dict(old)  # a file of layout 4 says it so already
    out = {}
    for name, value in old.items():
        if name.startswith(OLD_LABEL):
            name = NEW_LABEL + name.removeprefix(OLD_LABEL)
        if name in NAMING_TEXTS:
            text = value.decode() if isinstance(value, bytes) else value
            assert "wl-xpreproc" in text, name
            text = text.replace("wl-xpreproc", "wl-xsavefile")
            value = text.encode() if isinstance(value, bytes) else text
        out[name] = value
    return out


def test_a_layout_4_file_is_its_layout_3_twin_but_for_the_name():
    """The two frozen files of one session and one activation, `xeyes` in layout 3 and `xeyes-relabelled` in layout
    4: the label, the layout number and the texts that name the package, and nothing else, floats and all."""
    (old_path,), (new_path,) = (FOLDERS[case].glob("*.nwb") for case in ("xeyes", "xeyes-relabelled"))
    old, new = _every_value(old_path), _every_value(new_path)
    layout = f"{NEW_LABEL}/file_identity/layout"

    assert old_path.name == new_path.name
    assert not any(name.startswith(NEW_LABEL) for name in old) and not any(name.startswith(OLD_LABEL) for name in new)
    said = _in_layout_4_words(old)
    assert sorted(said) == sorted(new)
    assert _moved(said, new) == [layout]
    assert (said[layout].tolist(), new[layout].tolist()) == ([3], [4])
    # Without that reading, what moved is exactly the texts named here: the comparison is not blind to them.
    assert _moved(old, new) == ["session_description"]


def test_the_stable_comparison_sees_a_changed_description(tmp_path):
    """The review of task 14 (I1): a description, a unit, colnames and neurodata_type are attributes, so a
    comparison of datasets alone would let an OpenIris file's meaning move unseen."""
    import shutil

    import h5py

    (frozen,) = FOLDERS["eye"].glob("*.nwb")
    copy = tmp_path / frozen.name
    shutil.copyfile(frozen, copy)
    pupil = "processing/behavior/PupilTracking/pupil_left"
    with h5py.File(copy, "r+") as handle:
        handle[pupil].attrs["description"] = "changed"
        handle[f"{pupil}/data"].attrs["unit"] = "mm"

    assert _moved(_every_value(frozen), _every_value(copy)) == [f"{pupil}/data@unit", f"{pupil}@description"]


@pytest.mark.parametrize("case", [case for case in CASES if FOLDERS[case].parent.name != f"v{LAYOUT}"])
def test_an_earlier_file_is_byte_stable_but_for_layout(rebuilt, case):
    """Design spec `2026-12-19-xeyes-reader-design.md` section 9, and the rename of 2026-12-24: a file of an earlier
    layout, built today, changes in nothing but its layout number, what layout 4 renamed in every file, the
    identity's label and the texts that name this package (`_in_layout_4_words`), what layouts 5 to 7 reworded
    (`LAYOUT_5_REWORDED`, `LAYOUT_6_REWORDED`, `LAYOUT_7_REWORDED`), and what layout 5 names by kind (`_naming_no_one`). Every dataset and every attribute of
    the rebuild is the frozen file's, floats to a tolerance (Linux rounds a fit otherwise in its last digits),
    and only the identity's layout has moved. A layout 1 file gains only what layout 2 added to every file: the
    identity's two kiosk columns ('' for a rig's session), their attributes, and their two names at the end of
    the identity's colnames."""
    from wl_xsavefile.nwb.layout import IDENTITY_PATH

    result, _activation = rebuilt[case]
    assert result.status == "written", (result.reason, result.findings)
    (frozen,) = FOLDERS[case].glob("*.nwb")
    old = _in_layout_4_words(_every_value(frozen))
    why = "intervals/runs/stopped_because"
    old[why] = _naming_no_one(case, old[why])
    new = _as_frozen_serials(old, _every_value(result.path))
    identity = IDENTITY_PATH.lstrip("/")
    layout = f"{identity}/layout"
    kiosk = ("kiosk_session", "lab_day")
    from_layout_1 = FOLDERS[case].parent.name == "v1"

    assert set(old) - set(new) == set()
    gained = set(new) - set(old)
    if from_layout_1:
        assert {f"{identity}/{column}" for column in kiosk} <= gained
        assert all(name.split("@", 1)[0] in {f"{identity}/{column}" for column in kiosk} for name in gained), gained
        assert new[f"{identity}@colnames"].tolist() == [*old[f"{identity}@colnames"].tolist(), *kiosk]
    else:
        assert gained == set()
    assert new[layout].tolist() == [LAYOUT] and old[layout].tolist() != [LAYOUT]
    skip = {layout, f"{identity}@colnames"} if from_layout_1 else {layout}
    if from_layout_1:
        # Layout 2 reworded these two in every file, for the kiosk's two outcomes and its trials of no
        # condition: each must now read as the layout 2 frozen file does, so nothing since has moved them.
        (layout_2,) = FOLDERS["kiosk-day"].glob("*.nwb")
        reworded = _in_layout_4_words(_every_value(layout_2))
        for name in LAYOUT_2_REWORDED:
            assert new[name] == reworded[name], name
        skip |= LAYOUT_2_REWORDED
    # Layout 5's words must be the ones its own frozen file has, so nothing since has moved them.
    (layout_5,) = FOLDERS["rewards"].glob("*.nwb")
    said = _every_value(layout_5)
    for name in LAYOUT_5_REWORDED & set(new):
        assert new[name] == said[name], name
    skip |= LAYOUT_5_REWORDED
    # Layout 6 says one thing more, in its declaration's words, and keeps the rest of the sentence before it.
    if LAYOUT_6_REWORDED in new:
        from wl_xsavefile.nwb.read_layouts.declared import load

        end = " As JSON text ('' if none)."
        assert new[LAYOUT_6_REWORDED] == load(LAYOUT)["objects"]["/intervals/runs"]["optional"]["color_sets"]["means"]
        assert new[LAYOUT_6_REWORDED].startswith(old[LAYOUT_6_REWORDED].removesuffix(end))
        skip.add(LAYOUT_6_REWORDED)
    # Layout 7's two must be the words its own frozen file has, so nothing since has moved them.
    (layout_7,) = FOLDERS["tokens"].glob("*.nwb")
    said = _every_value(layout_7)
    for name in LAYOUT_7_REWORDED & set(new):
        assert new[name] == said[name], name
    skip |= LAYOUT_7_REWORDED
    if case in BMD_SAMPLED_APART:
        old, new = _datasets_but_bmd(old), _datasets_but_bmd(new)
    assert _moved(old, new, skip=frozenset(skip)) == []
    assert sum("@" in name for name in old) > 100, "the attributes are compared"
