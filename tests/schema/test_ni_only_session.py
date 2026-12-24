"""A session whose SpikeGLX recorded the NI alone, no probe (design spec `2026-12-23-ni-checks-design.md` section 5):
it needs no positions, and gets its file end to end without `PUT /positions`."""

from __future__ import annotations

import datetime

import pytest

from tests.identities import new_animal, new_serial
from tests.positions import before_t0, land, passed, put
from wl_xpreproc.contracts.paths import SessionLayout

AT = datetime.datetime(2026, 12, 23, 11, 30, tzinfo=datetime.UTC)


@pytest.fixture(scope="module")
def daemon_module(dj_conn, prefix):
    from wl_xpreproc import daemon

    daemon.activate_all(prefix=prefix)
    return daemon


def _status(key) -> tuple:
    from wl_xpreproc.listing.entry import session_entry

    entry = session_entry(key)
    return entry["positions_status"], None if entry["montages"] is None else len(entry["montages"])


def _spikeglx(key):
    from pathlib import Path

    from wl_xpreproc.schema import ingest

    return Path((ingest.Ingestion & key).fetch1("session_dir")) / "spikeglx"


@pytest.fixture(scope="module")
def derived(daemon_module, prefix, tmp_path_factory):
    """Each session's `(status, montages)` after one pass, and its key."""
    changes = {
        "ni_only": ("*_imec*",), "probe": (), "ni_and_intan": ("*_imec*",), "no_ni": ("*.nidq.*", "*_imec*"),
        "rejected": ("*_imec*",), "positioned": ("*_imec*",), "emptied": ("*_imec*",), "uncensused": ("*_imec*",)}
    keys = {}
    for name, patterns in changes.items():
        session = new_animal().session()
        systems = ("syncbox", "spikeglx", *(("rhs",) if name == "ni_and_intan" else ()))
        keys[name] = land(tmp_path_factory, systems=systems, subject=session.subject, session_id=session.session_id,
                          session_datetime=session.session_datetime, probe_serial=new_serial())
        folder = _spikeglx(keys[name])
        for pattern in patterns:
            for path in folder.glob(pattern):
                path.unlink()
        if name == "rejected":
            (whole,) = folder.glob("*.nidq.bin")
            silent = folder / "z_g1_t0.nidq.bin"
            silent.write_bytes(bytes(whole.stat().st_size))
            silent.with_suffix(".meta").write_bytes(whole.with_suffix(".meta").read_bytes())
    passed(daemon_module, prefix, keys["ni_only"])
    put(keys["positioned"], [{"serial": new_serial(), "insertion_number": 1,
                              "inserted_at": before_t0(keys["positioned"])}], prefix=prefix)
    put(keys["emptied"], [], prefix=prefix)
    from wl_xpreproc.montage.stage import derive_session
    from wl_xpreproc.schema import core, ephys

    assert len(core.RejectedSegment & keys["rejected"]) == 1 and len(core.Segment & keys["rejected"]
                                                                     & {"system": "spikeglx"}) == 1
    (ephys.ProbeCensus & keys["uncensused"]).delete(prompt=False)
    for name in ("positioned", "emptied", "uncensused"):
        derive_session(keys[name])
    return {name: _status(key) for name, key in keys.items()}


@pytest.mark.parametrize(("name", "status"), [
    ("ni_only", ("not_needed", 1)), ("emptied", ("not_needed", 1)),
    # It recorded a probe, or may have: Intan's are in no census, and a file that was refused was not read.
    ("probe", ("waiting", None)), ("ni_and_intan", ("waiting", None)), ("rejected", ("waiting", None)),
    ("no_ni", ("waiting", None)), ("uncensused", ("waiting", None)),
    ("positioned", ("placed", 1))])
def test_only_a_census_of_no_probe_needs_no_positions(derived, name, status):
    assert derived[name] == status


def test_an_ni_only_session_gets_its_file_without_positions(daemon_module, prefix, tmp_path_factory, monkeypatch):
    from tests.positions import job
    from wl_xpreproc.contracts.manifest import SessionManifest
    from wl_xpreproc.contracts.protocol import MetadataBundle
    from wl_xpreproc.ingest import landing, watcher
    from wl_xpreproc.nwb.build import build
    from wl_xpreproc.nwb.validate import blocks
    from wl_xpreproc.responder.jobs import accept
    from wl_xpreproc.schema import pipeline, timebase
    from wl_xpreproc.synth.recipe import CI_RECIPE, SessionRecipe
    from wl_xpreproc.synth.session import generate_session, write_done_marker

    root = tmp_path_factory.mktemp("ni-only")
    recipe = SessionRecipe.model_validate({**CI_RECIPE.model_dump(), "systems": ["syncbox", "spikeglx"], "runs": True,
                                           "subject": new_animal().subject})
    generate_session(root, recipe)
    layout = SessionLayout(root, recipe.session_id)
    folder = layout.system_dir("spikeglx")
    for path in folder.glob("*_imec*"):
        path.unlink()
    write_done_marker(folder, "spikeglx", AT)
    manifest = SessionManifest.from_yaml(layout.manifest_path.read_text(encoding="utf-8"))
    layout.manifest_path.write_text(manifest.model_copy(update={"synthetic": False}).to_yaml(), encoding="utf-8")
    key = landing.manifest_session_key(manifest)
    try:
        assert watcher.scan_once(root, prefix=prefix).outcomes[str(layout.dir)] is watcher.Outcome.INGESTED
        passed(daemon_module, prefix, key)
        assert (timebase.TimingProvenance & key).fetch1("tier") == "A"
        assert _status(key) == ("not_needed", 1)
        request = job(key, f"{key['subject']}-ni-only", 1)
        details = {"species": "Macaca mulatta", "sex": "F", "date_of_birth": datetime.date(2016, 3, 2)}
        request = request.model_copy(update={"metadata": MetadataBundle.model_validate(
            {**request.metadata.model_dump(), "subject_details": details})})
        activation = accept(request, prefix=prefix)
        passed(daemon_module, prefix, key)
        built = build(activation, tmp_path_factory.mktemp("ni-only-nwb"))
        critical = {finding["check"] for finding in built.findings if blocks(finding)}
        # The watcher dates a synthetic session at `SYNTH_EPOCH`, which is still to come: the one critical finding.
        assert built.path is not None and critical <= {"check_session_start_time_future_date"}, (built.reason, critical)
    finally:
        (pipeline.Session & key).delete(prompt=False)
