"""An eye waiver end to end (design spec `2026-12-23-eye-waiver-design.md` sections 4 to 6): each session landed by the
watcher, timed by the daemon, refused a file for tier D, waived by the command, and then written.

- `refused`: wl-xeyes' one piece contradicts itself, so no eye data is left;
- `short`: OpenIris was restarted at the end, and its second file is too short to place; the first is good (W1);
- `unreadable`: wl-xeyes' folder cannot be read, so the session is quarantined until the command lands it;
- `disk`: wl-xeyes' `live.json` cannot be read once the session has landed, and the disk's words name its full path."""

from __future__ import annotations

import datetime
import json
import math

import pytest

from tests.identities import new_animal
from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM, SessionLayout

AT = datetime.datetime(2026, 12, 23, 11, 30, tzinfo=datetime.UTC)
ACTOR, REASON = "Waiving Person", "a reason typed by hand"
NAMES = ("refused", "short", "unreadable", "disk")


def _recipes():
    from tests.schema.test_multi_piece import _recipe
    from wl_xsavefile.synth.recipe import RECIPES, SessionRecipe

    xeyes = {**RECIPES["xeyes"].model_dump(), "runs": True}
    eye, words = _recipe()
    return {"refused": (SessionRecipe.model_validate({**xeyes, "xeyes_edits": (("left_fine_x", 10, 11, math.nan),)}),
                        None),
            "short": (eye.model_copy(update={"eye_split_at_s": eye.duration_s - 1.5}), words),
            "unreadable": (SessionRecipe.model_validate(xeyes), None),
            "disk": (SessionRecipe.model_validate(xeyes), None)}


@pytest.fixture(scope="module")
def waived(dj_conn, prefix, tmp_path_factory):
    """Each session by name, with what was seen on the way: `landing` (its first outcome), `tier_before`,
    `build_before`, `done` (the command's answer), `build` and `key`. Deleted when the module ends."""
    from tests.schema.test_nwb_build import _montage, _request
    from tests.schema.test_nwb_probes import _canonical, _position_each_probe
    from wl_xsavefile import daemon
    from wl_xsavefile.contracts.manifest import SessionManifest
    from wl_xsavefile.ingest import landing, watcher
    from wl_xsavefile.ingest.waive_eye import waive_eye
    from wl_xsavefile.nwb.build import build, record
    from wl_xsavefile.responder.jobs import accept
    from wl_xsavefile.schema import core, ingest, nwb, pipeline, timebase
    from wl_xsavefile.synth.session import generate_session, write_done_marker

    daemon.activate_all(prefix=prefix)
    out = {}
    with pytest.MonkeyPatch.context() as patch:
        # This machine's real free space, as `tests/conftest.py`'s per-test fixture sets it.
        patch.setattr(watcher, "scratch_headroom", lambda path: (4000, True))
        for name, (recipe, words) in _recipes().items():
            recipe = recipe.model_copy(update={"subject": new_animal().subject})
            root = tmp_path_factory.mktemp(f"waive-{name}")
            generate_session(root, recipe, code_words=words)
            layout = SessionLayout(root, recipe.session_id)
            if name == "unreadable":
                path = layout.system_dir(XEYES_SYSTEM) / "recordings.json"
                path.write_text(json.dumps({**json.loads(path.read_text("utf-8")), "version": 99}), encoding="utf-8")
                write_done_marker(path.parent, XEYES_SYSTEM, AT)
            key = landing.manifest_session_key(SessionManifest.from_yaml(layout.manifest_path.read_text("utf-8")))
            out[name] = {"key": key, "layout": layout,
                         "landing": watcher.scan_once(root, prefix=prefix).outcomes[str(layout.dir)]}
            if name == "disk":
                (layout.system_dir(XEYES_SYSTEM) / "1" / "live.json").chmod(0)

    def waive(name):
        out[name]["done"] = waive_eye(out[name]["layout"].dir, actor=ACTOR, reason=REASON, prefix=prefix, now=AT)

    waive("unreadable")
    out["report"] = daemon.run_once(prefix=prefix)
    for name in NAMES:
        case, key = out[name], out[name]["key"]
        case["before"] = (timebase.TimingProvenance & key).fetch1()
        if name == "short":
            # No NI, so no probe to position (`tests/schema/test_multi_piece.py`).
            runs = [{"run_number": row["run_number"], "start_s": row["run_start_time"], "end_s": row["run_stop_time"],
                     "works_run_id": f"wr-{row['run_number']}"}
                    for row in (core.Run & key).to_dicts(order_by="run_number")]
            activation = accept(_request(key, f"{key['subject']}-waiver", _montage(runs), runs), prefix=prefix)
            daemon.run_once(prefix=prefix)
        else:
            _position_each_probe(daemon, prefix, key)
            activation = _canonical(daemon, prefix, key, f"{key['subject']}-waiver", [])
        folder = tmp_path_factory.mktemp(f"waive-nwb-{name}")
        case["build_before"] = build(activation, folder)
        record(activation, case["build_before"])
        if name != "unreadable":
            waive(name)
            case["rows_after"] = len(nwb.NwbFile & key)
            case["build"] = build(activation, folder)
            record(activation, case["build"])
        else:
            case["build"] = case["build_before"]
        case["tier"] = (timebase.TimingProvenance & key).fetch1("tier")
    (out["disk"]["layout"].system_dir(XEYES_SYSTEM) / "1" / "live.json").chmod(0o644)
    yield out
    for name in NAMES:
        (pipeline.Session & out[name]["key"]).delete(prompt=False)
        (ingest.EyeWaiver & out[name]["key"]).delete(prompt=False)


def _file(case) -> dict:
    """The written file's text, `text`, with its description's, which carries the notes and is published beside it;
    its own text alone, `inside`; and its `names`."""
    import h5py

    texts = []

    def see(_name, item):
        texts.extend(str(value) for value in item.attrs.values())
        if isinstance(item, h5py.Dataset) and h5py.check_string_dtype(item.dtype):
            values = item.asstr()[()]
            texts.extend([values] if isinstance(values, str) else [str(value) for value in values.ravel()])

    with h5py.File(case["build"].path, "r") as file:
        file.visititems(see)
        names = []
        file.visit(names.append)
    inside = "\n".join(texts)
    return {"text": inside + json.dumps(case["build"].description, default=str), "inside": inside, "names": names}


def test_each_is_held_until_it_is_waived(waived):
    from wl_xsavefile.ingest.watcher import Outcome
    from wl_xsavefile.nwb.gather import TIER_D_REFUSAL

    assert [waived[name]["landing"] for name in NAMES] == [
        Outcome.INGESTED, Outcome.INGESTED, Outcome.QUARANTINED, Outcome.INGESTED]
    for name in ("refused", "short", "disk"):
        assert waived[name]["before"]["tier"] == "D"
        assert (waived[name]["build_before"].status, waived[name]["build_before"].reason) == ("refused", TIER_D_REFUSAL)


def test_the_command_waives_what_holds_each(waived):
    ((refused,), (short,), (unreadable,), (disk,)) = (waived[name]["done"].faults for name in NAMES)
    assert refused[:3] == (XEYES_SYSTEM, "1/0", "piece_refused") and "a mark and its number disagree" in refused.words
    assert short == (OPENIRIS_SYSTEM, "OpenIris-synthetic-2.txt", "timing_rejected", "too_short")
    assert unreadable[:3] == (XEYES_SYSTEM, "", "folder_unreadable") and "version 99" in unreadable.words
    assert disk[:3] == (XEYES_SYSTEM, "1/0", "piece_refused") and "'xeyes/1/live.json'" in disk.words
    for name in ("refused", "short", "disk"):
        assert waived[name]["done"].holds == [] and waived[name]["done"].tier == waived[name]["tier"] != "D"
        assert waived[name]["rows_after"] == 0, "the row refused for tier D is gone, so the daemon builds it"


@pytest.mark.parametrize("name", NAMES)
def test_the_file_is_built_and_says_what_was_left_out(waived, name):
    case = waived[name]
    # The watcher dates a synthetic session at `SYNTH_EPOCH`, which is still to come: the one critical finding.
    from wl_xsavefile.nwb.validate import blocks

    critical = {finding["check"] for finding in case["build"].findings if blocks(finding)}
    assert case["build"].path is not None and critical <= {"check_session_start_time_future_date"}, critical
    (fault,) = case["done"].faults
    text = _file(case)["text"]
    assert fault.words in text and "waived" in text and "2026-12-23" in text
    if fault.piece:
        assert fault.piece in text


@pytest.mark.parametrize("name", ("refused", "unreadable", "disk"))
def test_a_file_with_no_eye_data_left_says_why(waived, name):
    found = _file(waived[name])
    assert not [path for path in found["names"] if "gaze" in path or "pupil" in path]
    assert "so the file has no eye data" in found["inside"]


def test_the_good_piece_is_in_the_file(waived):
    from wl_xsavefile.schema import core

    found = _file(waived["short"])
    assert [path for path in found["names"] if "gaze" in path]
    assert "so the file has no eye data" not in found["text"]
    assert "Part of the eye recording was refused and a person waived it" in found["inside"]
    assert len(core.Segment & waived["short"]["key"] & {"system": OPENIRIS_SYSTEM}) == 1


@pytest.mark.parametrize("name", NAMES)
def test_the_person_and_their_reason_are_not_in_the_file(waived, name):
    from wl_xsavefile.schema import ingest, nwb

    text = _file(waived[name])["text"] + json.dumps((nwb.NwbFile & waived[name]["key"]).to_dicts(), default=str)
    assert ACTOR not in text and REASON not in text
    assert str(waived[name]["layout"].dir) not in _file(waived[name])["text"]
    assert (ingest.EyeWaiver & waived[name]["key"]).fetch1("actor", "reason") == (ACTOR, REASON)


def test_the_waived_files_are_still_archived_and_verified(waived, prefix):
    from wl_xsavefile.archive.verify import _expected_digests
    from wl_xsavefile.ingest.landing import waived_systems

    for name in NAMES:
        case = waived[name]
        listed = _expected_digests(case["layout"].dir, waived_systems(case["key"], prefix=prefix))
        assert any(path.startswith((XEYES_SYSTEM, OPENIRIS_SYSTEM)) for path in listed), name


def test_a_second_run_changes_nothing_and_finishes_a_first_that_stopped(waived, prefix, monkeypatch):
    """The waiver is stored first. A command that died before the timing leaves the session as it was, still timed,
    and the next run ends where one run does, with one waiver and the written file untouched."""
    from wl_xsavefile.ingest.waive_eye import waive_eye
    from wl_xsavefile.schema import ingest, nwb, timebase

    case = waived["refused"]
    key = case["key"]
    after = (timebase.TimingProvenance & key).fetch1()
    built = (nwb.NwbFile & key).fetch1("status", "built_at")
    (ingest.EyeWaiver & key).delete(prompt=False)
    timebase.TimingProvenance().retime(key)
    assert (timebase.TimingProvenance & key).fetch1() == case["before"]

    def dies(self, key):
        raise RuntimeError("the machine stopped")

    def run():
        return waive_eye(case["layout"].dir, actor=ACTOR, reason=REASON, prefix=prefix, now=AT)

    with monkeypatch.context() as patch:
        patch.setattr(timebase.TimingProvenance, "retime", dies)
        with pytest.raises(RuntimeError):
            run()
    assert (timebase.TimingProvenance & key).fetch1() == case["before"] and len(ingest.EyeWaiver & key) == 1
    for _ in range(2):
        assert run().tier == after["tier"]
        assert (timebase.TimingProvenance & key).fetch1() == after and len(ingest.EyeWaiver & key) == 1
    assert (nwb.NwbFile & key).fetch1("status", "built_at") == built


def test_files_not_on_scratch_refuse_and_change_nothing(waived, prefix):
    from wl_xsavefile.ingest.waive_eye import waive_eye
    from wl_xsavefile.ingest.without import Refused
    from wl_xsavefile.schema import timebase

    case = waived["short"]
    before = (timebase.TimingProvenance & case["key"]).fetch1()
    eye = case["layout"].system_dir(OPENIRIS_SYSTEM)
    eye.rename(eye.with_name("away"))
    try:
        with pytest.raises(Refused, match="rehydrate"):
            waive_eye(case["layout"].dir, actor=ACTOR, reason=REASON, prefix=prefix)
    finally:
        eye.with_name("away").rename(eye)
    assert (timebase.TimingProvenance & case["key"]).fetch1() == before


def _held_again(case):
    """The session as it was before its waiver: tier D, its one activation's row refused for it. The key."""
    from wl_xsavefile.nwb.build import BuildResult, _discard, record
    from wl_xsavefile.nwb.gather import TIER_D_REFUSAL
    from wl_xsavefile.schema import ingest, nwb, request, timebase

    key = case["key"]
    (ingest.EyeWaiver & key).delete(prompt=False)
    timebase.TimingProvenance().retime(key)
    (activation,) = (request.Activation & key).keys()
    if len(nwb.NwbFile & activation):
        _discard(activation)
    record(activation, BuildResult(status="refused", reason=TIER_D_REFUSAL))
    return key


@pytest.mark.parametrize("replaced, answer", [("is_superseded", True), ("retired_by", 3)])
def test_a_row_the_daemon_would_never_build_again_is_kept(waived, monkeypatch, replaced, answer):
    """The final review's M1: a superseded activation's row, and a retired montage's, stay with their history."""
    from wl_xsavefile.nwb.build import discard_tier_d
    from wl_xsavefile.schema import nwb, request

    key = _held_again(waived["refused"])
    before = (len(nwb.NwbFile & key), len(nwb.NwbChange & key))
    with monkeypatch.context() as patch:
        patch.setattr(request, replaced, lambda key: answer)
        assert discard_tier_d(key) == 0
    assert (len(nwb.NwbFile & key), len(nwb.NwbChange & key)) == before and before[0] == 1
    assert discard_tier_d(key) == 1 and not len(nwb.NwbFile & key)


def test_the_command_waits_for_no_one_building_and_says_so(waived, prefix, capsys):
    """The final review's M1: a pass building now could record the tier D refusal again after it was removed, so the
    timing and the removal happen under the NWB stages' own lock."""
    from tests.schema.test_request import _raw_connection
    from wl_xsavefile.cli.main import main
    from wl_xsavefile.nwb.lock import lock_name
    from wl_xsavefile.schema import ingest, nwb, timebase

    case = waived["refused"]
    key = _held_again(case)
    args = ["waive-eye", "--session", str(case["layout"].dir), "--actor", ACTOR, "--reason", REASON,
            "--prefix", prefix]
    other = _raw_connection()
    try:
        with other.cursor() as cursor:
            cursor.execute("SELECT GET_LOCK(%s, 0)", (lock_name(prefix),))
            assert cursor.fetchone()[0] == 1
        assert main(args) == 1
    finally:
        other.close()
    said = capsys.readouterr().out
    assert "holds the NWB lock" in said and "run this command again" in said
    assert (timebase.TimingProvenance & key).fetch1("tier") == "D"
    assert len(ingest.EyeWaiver & key) == 1 and len(nwb.NwbFile & key) == 1
    assert main(args) == 0
    assert (timebase.TimingProvenance & key).fetch1("tier") != "D"
    assert len(ingest.EyeWaiver & key) == 1 and not len(nwb.NwbFile & key)
