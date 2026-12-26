"""The NI checks against the database (design spec `2026-12-23-ni-checks-design.md`): each NI file's header is stored
as it is scanned, and the listing and the report read it from there."""

from __future__ import annotations

import pytest

from tests.identities import new_animal, new_serial
from tests.positions import land, passed


@pytest.fixture(scope="module")
def daemon_module(dj_conn, prefix):
    from wl_xsavefile import daemon

    daemon.activate_all(prefix=prefix)
    return daemon


def _landed(tmp_path_factory, systems=("syncbox", "spikeglx"), **update) -> dict:
    session = new_animal().session()
    return land(tmp_path_factory, systems=systems, subject=session.subject, session_id=session.session_id,
                session_datetime=session.session_datetime, probe_serial=new_serial(), **update)


def _folder(key):
    from pathlib import Path

    from wl_xsavefile.schema import ingest

    return Path((ingest.Ingestion & key).fetch1("session_dir"))


def _state(key, **fields) -> None:
    """Every NI `.meta` of the session, its `fields` set."""
    for path in (_folder(key) / "spikeglx").glob("*.nidq.meta"):
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.partition("=")[0] not in fields]
        path.write_text("\n".join([*lines, *(f"{name}={value}" for name, value in fields.items())]) + "\n",
                        encoding="utf-8")


def _silence(key) -> None:
    """The session's NI file with no edge on any line, so no barcode: same length, all zeros."""
    for path in (_folder(key) / "spikeglx").glob("*.nidq.bin"):
        path.write_bytes(bytes(path.stat().st_size))


def _headers(key) -> list[tuple]:
    from wl_xsavefile.schema import core

    return [(row["file_path"], row["sample_rate_hz"], row["ai_termination"])
            for row in (core.NidqHeader & key).to_dicts(order_by="file_path")]


def test_each_ni_files_header_is_stored_when_it_is_scanned(daemon_module, prefix, tmp_path_factory):
    from wl_xsavefile.schema import core

    key = _landed(tmp_path_factory)
    _state(key, niAiTermination="RSE")
    passed(daemon_module, prefix, key)
    (segment,) = (core.Segment & key & {"system": "spikeglx"}).to_arrays("segment_id").tolist()
    assert _headers(key) == [(segment, 30_000.0, "RSE")]


def test_a_header_is_stored_for_a_file_no_clock_places(daemon_module, prefix, tmp_path_factory):
    """A file refused for its timing is still one the card recorded, and it is scanned again on each pass."""
    from wl_xsavefile.schema import core

    key = _landed(tmp_path_factory)
    _silence(key)
    passed(daemon_module, prefix, key)
    assert len(core.RejectedSegment & key & {"system": "spikeglx"}) == 1
    assert [header[1:] for header in _headers(key)] == [(30_000.0, None)]
    _state(key, niAiTermination="NRSE")
    passed(daemon_module, prefix, key)
    assert [header[1:] for header in _headers(key)] == [(30_000.0, "NRSE")]


# --- The flags -------------------------------------------------------------------------------------------------------


def _real(key) -> None:
    """The session as one the rig recorded: the generator marks its own."""
    from wl_xsavefile.schema import ingest

    ingest.Ingestion.update1({**key, "synthetic": 0})


def _remove(key, pattern: str) -> None:
    for path in (_folder(key) / "spikeglx").glob(pattern):
        path.unlink()


def _ni_flags(key) -> list[str]:
    from wl_xsavefile.listing.entry import session_entry
    from wl_xsavefile.timebase.ni_checks import CODES

    return [flag["code"] for flag in session_entry(key)["flags"] if flag["code"] in CODES]


@pytest.fixture(scope="module")
def sessions(daemon_module, prefix, tmp_path_factory):
    """Each by name, after one daemon pass. Every NI file is the generator's, at 30 kHz, and only three sessions
    have the probes' wave. Deleted when the module ends:
    their rows change after the pass, so the next module's pass would list them again among its own."""
    import datetime

    from wl_xsavefile.schema import core, ingest, pipeline
    from wl_xsavefile.synth.recipe import CI_RECIPE, BlockSpec, MontageSpec, SyncWaveSpec, SyntheticTask

    ephys, behaviour = ("syncbox", "spikeglx"), ("syncbox",)
    wave = {"differential": SyncWaveSpec(), "interrupted": SyncWaveSpec(lost_s=(("imec0", 10.0, 75.0),)),
            "short_probe": SyncWaveSpec()}
    minutes = {"blocks": (BlockSpec(task_type=SyntheticTask.RF_MAP, n_trials=30, trial_duration_s=3.0),),
               "montages": (MontageSpec(start_s=0.0, end_s=90.0),)}
    keys = {name: _landed(tmp_path_factory, systems, **({"sync_wave": wave[name]} if name in wave else {}),
                          **(minutes if name == "interrupted" else {})) for name, systems in {
        "nrse": ephys, "differential": ephys, "interrupted": ephys, "only_probes": ephys,
        "short_probe": ephys, "synthetic": ephys,
        "demo": ephys, "behaviour": behaviour, "synthetic_behaviour": behaviour, "demo_behaviour": behaviour,
        "kiosk": behaviour, "untimed": behaviour}.items()}
    _state(keys["nrse"], niAiTermination="NRSE")
    _state(keys["differential"], niAiTermination="Differential")
    _remove(keys["only_probes"], "*.nidq.*")
    # Two seconds of a probe's file are lost from its end.
    (ap,) = (_folder(keys["short_probe"]) / "spikeglx").glob("*.ap.bin")
    ap.write_bytes(ap.read_bytes()[:-2 * 30_000 * 2 * (CI_RECIPE.n_ap_channels + 1)])
    for name, key in keys.items():
        if not name.startswith("synthetic"):
            _real(key)
    passed(daemon_module, prefix, keys["nrse"])
    for name in ("demo", "demo_behaviour"):
        core.SessionDemo.insert1({**keys[name], "gaze": "mouse"}, skip_duplicates=True)
    ingest.KioskCopy.insert1({**keys["kiosk"], "kiosk_dir": "/scratch/kiosk", "kiosk_session": "2024-01-01_01",
                              "animal_folder": "Zz", "lab_day": datetime.date(2024, 1, 1),
                              "copied_at": datetime.datetime(2024, 1, 2)})
    yield keys
    for key in keys.values():
        (pipeline.Session & key).delete(prompt=False)


@pytest.mark.parametrize(("name", "codes"), [
    ("nrse", ["ni_rate_unexpected", "probe_clock_uncertain"]),
    ("interrupted", ["ni_termination_not_stated", "ni_rate_unexpected", "probe_wave_interrupted"]),
    ("differential", ["ni_termination_not_nrse", "ni_rate_unexpected"]),
    ("short_probe", ["ni_termination_not_stated", "ni_rate_unexpected", "probe_clock_doubtful"]),
    ("only_probes", ["nidq_missing"]), ("behaviour", ["nidq_missing"]),
    ("synthetic", []), ("demo", []), ("synthetic_behaviour", []), ("demo_behaviour", []), ("kiosk", [])])
def test_what_each_session_is_flagged_for(sessions, name, codes):
    assert _ni_flags(sessions[name]) == codes


def test_the_flags_outlive_the_files_and_wait_for_the_timing(sessions):
    """Both are read from stored rows: a freed folder keeps its flags, and a session nobody timed has none."""
    import shutil

    from wl_xsavefile.schema import timebase

    shutil.rmtree(_folder(sessions["differential"]))
    assert _ni_flags(sessions["differential"]) == ["ni_termination_not_nrse", "ni_rate_unexpected"]
    (timebase.TimingProvenance & sessions["untimed"]).delete(prompt=False)
    assert _ni_flags(sessions["untimed"]) == []


def test_none_of_it_moves_the_tier(sessions):
    from wl_xsavefile.schema import timebase

    tiers = {name: (timebase.TimingProvenance & sessions[name]).fetch1("tier")
             for name in ("nrse", "differential", "synthetic", "behaviour", "synthetic_behaviour")}
    assert tiers["nrse"] == tiers["differential"] == tiers["synthetic"] != "D"
    assert tiers["behaviour"] == tiers["synthetic_behaviour"] != "D"


def test_the_daily_report_names_them_for_a_week(sessions, prefix, tmp_path):
    import datetime

    from wl_xsavefile.cli.report import build_report
    from wl_xsavefile.schema import ingest

    now = datetime.datetime(2024, 6, 1, 12, tzinfo=datetime.UTC)
    names = ("nrse", "synthetic", "interrupted", "short_probe", "differential", "behaviour",
             "synthetic_behaviour", "kiosk")
    for name in names:
        ingest.Ingestion.update1({**sessions[name], "ingested_at": datetime.datetime(2024, 5, 28)})

    def section(title, at):
        text = build_report(tmp_path, prefix=prefix, now=at)
        (found,) = [part for part in text.split("\n## ") if part.startswith(title)]
        return found

    missing = section("Sessions with no nidq file", now)
    assert [name for name in names if sessions[name]["subject"] in missing] == ["behaviour"]
    assert "is not picked up yet: keep it with the session" in missing and "wlxsf" not in missing
    settings = section("NI card settings to check", now)
    assert [name for name in names if sessions[name]["subject"] in settings] == [
        "nrse", "interrupted", "short_probe", "differential"]
    assert "Differential" in settings
    clocks = section("Probe clocks to check", now)
    assert [name for name in names if sessions[name]["subject"] in clocks] == [
        "nrse", "interrupted", "short_probe"]
    (header,), (gap,), (short,) = ([line for line in clocks.splitlines() if sessions[name]["subject"] in line]
                                 for name in ("nrse", "interrupted", "short_probe"))
    assert "imec0" in header and "line P0.7 was not recorded" in header
    assert "imec0" in gap and "away for 66 s" in gap
    assert "imec0" in short and "may be wrong by that much" in short
    later = section("Sessions with no nidq file", now + datetime.timedelta(days=7))
    assert sessions["behaviour"]["subject"] not in later
