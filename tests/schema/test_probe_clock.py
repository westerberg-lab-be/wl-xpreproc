"""`ephys.ProbeClock` through the daemon (design spec `2026-12-25-neural-signals-design.md` sections 1 and 7): every
probe of every SpikeGLX segment has a map to the NI card's clock, from the wave where both recorded it and from the
headers, with a reason, where they did not."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from tests.identities import new_animal, new_serial
from tests.schema.test_spikeglx_restart import _session

FAST_PPM = 400.0


def _landed(tmp_path_factory, mutate=None, **update):
    """`(recipe, key)` of a landed session of a new animal, with a wave unless `update` says otherwise."""
    from wl_xsavefile.synth.recipe import SyncWaveSpec

    session = new_animal().session()
    given = {"sync_wave": SyncWaveSpec(probe_drift_ppm=(FAST_PPM,)), "probe_serial": new_serial(), **update}
    return _session(tmp_path_factory, mutate, subject=session.subject, session_id=session.session_id,
                    session_datetime=session.session_datetime, **given)


def _minute(**wave) -> dict:
    """A minute with one planted unit, on a probe fast enough to be 24 ms off by its end."""
    from wl_xsavefile.synth.recipe import BlockSpec, MontageSpec, SyncWaveSpec, SyntheticTask

    return {"blocks": (BlockSpec(task_type=SyntheticTask.RF_MAP, n_trials=20, trial_duration_s=3.0),),
            "montages": (MontageSpec(start_s=0.0, end_s=60.0),), "n_units": 1,
            "system_drift_ppm": (("spikeglx", 18.0),),
            "sync_wave": SyncWaveSpec(probe_drift_ppm=(FAST_PPM,), **wave)}


def _no_line(directory: Path) -> None:
    """The NI file as a card of an earlier board records it: P0.7 is not among its lines."""
    for meta in directory.glob("*.nidq.meta"):
        meta.write_text(meta.read_text().replace("niXDChans1=7:31", "niXDChans1=8:31"))


def _ap(directory: Path, stream: str, suffix: str) -> Path:
    (path,) = directory.glob(f"*_{stream}.ap.{suffix}")
    return path


def _bad_meta(directory: Path) -> None:
    _ap(directory, "imec0", "meta").write_bytes(b"imSampRate=\xff\xfe\n")


def _no_rate(directory: Path) -> None:
    meta = _ap(directory, "imec0", "meta")
    meta.write_text("".join(line for line in meta.read_text().splitlines(keepends=True)
                            if not line.startswith("imSampRate=")))


def _no_bin(directory: Path) -> None:
    _ap(directory, "imec0", "bin").unlink()


def _short_bin(directory: Path) -> None:
    """A probe's file that ends five seconds before the NI card's, at a whole sample."""
    from wl_xsavefile.synth.recipe import CI_RECIPE

    data = _ap(directory, "imec0", "bin")
    with data.open("r+b") as file:
        file.truncate(data.stat().st_size
                      - round(5 * CI_RECIPE.ap_sample_rate_hz) * (CI_RECIPE.n_ap_channels + 1) * 2)


def _cut_bin(directory: Path) -> None:
    data = _ap(directory, "imec0", "bin")
    with data.open("r+b") as file:
        file.truncate(data.stat().st_size - 2)


@pytest.fixture(scope="module")
def landed(dj_conn, prefix, tmp_path_factory):
    """Every session, then one daemon pass."""
    from wl_xsavefile import daemon
    from wl_xsavefile.synth.recipe import SyncWaveSpec

    daemon.activate_all(prefix=prefix)

    def two(mutate=None, **wave):
        spec = SyncWaveSpec(probe_drift_ppm=(FAST_PPM, -FAST_PPM), **wave)
        return _landed(tmp_path_factory, mutate, extra_probes=[{"serial": new_serial()}], sync_wave=spec)

    sessions = {
        "minute": _landed(tmp_path_factory, **_minute()),
        "stopped": _landed(tmp_path_factory, **_minute(lost_s=(("ni", 20.2, 1000.0),))),
        "dead_probe": two(dead=("imec0",)),
        "dead_ni": _landed(tmp_path_factory, sync_wave=SyncWaveSpec(dead=("ni",))),
        "no_line": _landed(tmp_path_factory, _no_line),
        "no_wave": _landed(tmp_path_factory, sync_wave=None),
        "restart": _landed(tmp_path_factory, **_minute(), spikeglx_restart={"at_s": 31.0, "gap_s": 0.5}),
        "bad_meta": two(_bad_meta), "no_rate": two(_no_rate), "no_bin": two(_no_bin), "cut_bin": two(_cut_bin),
        "short_bin": two(_short_bin),
    }
    report = daemon.run_once(prefix=prefix)
    mine = {key["subject"] for _recipe, key in sessions.values()}
    assert not [error for error in report["errors"] if "ProbeClock" in error and any(name in error for name in mine)]
    return sessions


def _rows(key) -> list[dict]:
    from wl_xsavefile.schema import ephys

    return (ephys.ProbeClock & key).to_dicts(order_by=("segment_id", "stream"))


def _folder(key) -> Path:
    from wl_xsavefile.schema import ingest

    return Path((ingest.Ingestion & key).fetch1("session_dir")) / "spikeglx"


def _last_spike(landed) -> tuple[dict, float, int, float]:
    """The clock's row, the last planted spike's session time, the AP sample of its trough, and the AP rate."""
    from wl_xsavefile.synth.recipe import CI_RECIPE
    from wl_xsavefile.synth.spikeglx import SPIKEGLX_PRE_ROLL_S
    from wl_xsavefile.synth.timeline import build_timeline

    recipe, key = landed["minute"]
    (row,) = _rows(key)
    rate_hz = CI_RECIPE.ap_sample_rate_hz
    spike_s = [time_s for time_s, _unit in build_timeline(recipe).spikes if time_s < 59.9][-1]
    assert spike_s > 59.0
    data = np.fromfile(_ap(_folder(key), "imec0", "bin"), dtype=np.int16).reshape(-1, CI_RECIPE.n_ap_channels + 1)
    near = round((spike_s + SPIKEGLX_PRE_ROLL_S) * rate_hz * (1 + FAST_PPM * 1e-6))
    window = data[near - 90:near + 90, :-1]
    trough = near - 90 + int(np.argmin(window[:, np.argmin(window.min(axis=0))]))
    return row, spike_s, trough, rate_hz


def test_a_probe_with_the_wave_is_placed_by_it(landed):
    (row,) = _rows(landed["minute"][1])
    assert (row["method"], row["reason"]) == ("wave", "")
    assert row["n_pairs"] >= 118 and (row["n_unpaired_probe"], row["n_unpaired_ni"]) == (0, 0)
    assert row["unpaired_share"] == 0.0
    assert row["drift_ppm"] == pytest.approx(FAST_PPM, abs=1.0)
    assert 0 < row["residual_us_max"] < 60.0 and row["longest_gap_s"] == pytest.approx(0.5, abs=0.5)
    # The generator's NI file is longer by the session's own drift, a few ms.
    assert abs(row["end_difference_s"]) < 5e-3
    assert row["knots_probe_s"].dtype == row["knots_ni_s"].dtype == np.float64
    assert row["knots_probe_s"][0] == 0.0 and len(row["knots_probe_s"]) == len(row["knots_ni_s"]) >= 6


def test_a_planted_spike_is_at_its_own_session_time(landed):
    """After a minute at 400 ppm, 24 ms of the probe's own drift, and the session's drift on top."""
    from wl_xsavefile.schema import ephys

    row, spike_s, trough, rate_hz = _last_spike(landed)
    (found,) = ephys.probe_session_s(row, np.array([trough]), rate_hz)
    assert found == pytest.approx(spike_s, abs=0.1e-3)


def test_by_the_headers_alone_the_same_spike_is_far_off(landed, monkeypatch):
    from wl_xsavefile.schema import ephys
    from wl_xsavefile.timebase.sync_wave import from_headers

    row, spike_s, trough, rate_hz = _last_spike(landed)
    monkeypatch.setattr(ephys, "probe_clock", lambda key: from_headers(60.0))
    (found,) = ephys.probe_session_s(row, np.array([trough]), rate_hz)
    assert 20e-3 < found - spike_s < 30e-3


def test_a_wave_that_stopped_shows_its_gap_to_the_files_end(landed):
    (row,) = _rows(landed["stopped"][1])
    assert row["method"] == "wave"
    assert row["longest_gap_s"] == pytest.approx(40.0, abs=1.5)
    # More than half of the probe's edges have no partner, and nearly all of them come after the wave had gone.
    assert row["n_unpaired_probe"] > 70 and row["n_unpaired_ni"] <= 1
    assert row["unpaired_share"] < 0.05


@pytest.mark.parametrize(("name", "says"), [
    ("dead_ni", "the NI card has no wave"), ("no_line", "line P0.7 was not recorded"),
    ("no_wave", "line P0.7 was not recorded")])
def test_a_recording_without_the_wave_is_placed_by_its_headers_and_says_why(landed, name, says):
    from wl_xsavefile.schema import ephys

    (row,) = _rows(landed[name][1])
    assert row["method"] == "header" and says in row["reason"]
    assert row["n_pairs"] == 0
    assert {row[name] for name in ("longest_gap_s", "unpaired_share", "end_difference_s", "drift_ppm",
                                      "residual_us_max")} == {None}
    times = np.array([0.0, 12.5])
    assert np.array_equal(ephys.probe_clock(row).to_ni(times), times)


@pytest.mark.parametrize(("name", "says"), [
    ("dead_probe", "the probe has no wave"), ("bad_meta", "utf-8"), ("no_rate", "imSampRate"),
    ("no_bin", "is missing"), ("cut_bin", "do not divide into")])
def test_one_probes_fault_leaves_the_other_probe_its_wave(landed, name, says):
    first, second = _rows(landed[name][1])
    assert (first["stream"], first["method"]) == ("imec0", "header") and says in first["reason"]
    assert (second["stream"], second["method"], second["reason"]) == ("imec1", "wave", "")
    assert second["drift_ppm"] == pytest.approx(-FAST_PPM, abs=5.0)


def test_a_probe_file_that_ends_early_says_by_how_much(landed):
    """The sign is the probe's: it ends before the NI card's file."""
    first, second = _rows(landed["short_bin"][1])
    assert (first["method"], second["method"]) == ("wave", "wave")
    assert first["end_difference_s"] == pytest.approx(-5.0, abs=5e-3)
    assert abs(second["end_difference_s"]) < 5e-3


def test_no_reason_names_a_folder_of_this_machine(landed):
    """The listing sends them to wl.works."""
    reasons = [(row["reason"], str(_folder(key).parent)) for _recipe, key in landed.values() for row in _rows(key)]
    assert not [reason for reason, folder in reasons if folder in reason or "/" in reason]


def test_the_edges_of_a_probe_without_a_partner_are_counted(landed):
    first, _second = _rows(landed["dead_probe"][1])
    assert first["n_unpaired_probe"] == 0 and first["n_unpaired_ni"] > 20


def test_each_run_of_a_restarted_session_has_its_own_map(landed):
    rows = _rows(landed["restart"][1])
    assert len({row["segment_id"] for row in rows}) == len(rows) == 2
    assert [(row["method"], row["reason"]) for row in rows] == [("wave", "")] * 2
    assert all(row["drift_ppm"] == pytest.approx(FAST_PPM, abs=5.0) for row in rows)


def test_a_second_pass_adds_nothing(landed, prefix):
    from wl_xsavefile import daemon
    from wl_xsavefile.schema import ephys

    before = (ephys.ProbeClock & [key for _recipe, key in landed.values()]).keys()
    daemon.run_once(prefix=prefix)
    assert (ephys.ProbeClock & [key for _recipe, key in landed.values()]).keys() == before


@pytest.mark.parametrize("gone", ["folder", "ni", "ap_meta"])
def test_files_that_are_gone_are_waited_for_and_never_recorded(landed, tmp_path, gone):
    """The session's folder is freed and restored whole. A row made in between would say for good that the probe had
    no wave."""
    from wl_xsavefile.schema import ephys

    _recipe, key = landed["minute"]
    (row,) = _rows(key)
    clock_key = {name: row[name] for name in ephys.ProbeClock.primary_key}
    folder = _folder(key)
    moved = {"folder": folder, "ni": next(folder.glob("*.nidq.bin")), "ap_meta": _ap(folder, "imec0", "meta")}[gone]
    (ephys.ProbeClock & clock_key).delete(prompt=False)
    moved.rename(tmp_path / "away")
    try:
        with pytest.raises(FileNotFoundError):
            ephys.ProbeClock.populate(clock_key)
        assert not ephys.ProbeClock & clock_key
    finally:
        (tmp_path / "away").rename(moved)
        ephys.ProbeClock.populate(clock_key)
    assert (ephys.ProbeClock & clock_key).fetch1("method") == "wave"


def test_a_fault_of_the_machine_that_passes_leaves_no_row(landed, prefix, monkeypatch):
    """Too many files open: the key is in `error`, as any stage's is, and once a person clears it the wave is used."""
    import errno
    import os

    from wl_xsavefile import daemon
    from wl_xsavefile.schema import ephys
    from wl_xsavefile.timebase import channels

    (row,) = _rows(landed["minute"][1])
    clock_key = {name: row[name] for name in ephys.ProbeClock.primary_key}
    mine = ephys.ProbeClock.jobs & clock_key
    (ephys.ProbeClock & clock_key).delete(prompt=False)
    real = np.memmap

    def failing(path, *args, **kwargs):
        if str(path).endswith(".ap.bin"):
            raise OSError(errno.EMFILE, os.strerror(errno.EMFILE), str(path))
        return real(path, *args, **kwargs)

    try:
        with monkeypatch.context() as patched:
            patched.setattr(channels.np, "memmap", failing)
            report = daemon.run_once(prefix=prefix)
        assert [error for error in report["errors"] if "Too many open files" in error]
        assert not ephys.ProbeClock & clock_key
        assert [str(status) for status in mine.to_arrays("status")] == ["error"]
        daemon.run_once(prefix=prefix)
        assert not ephys.ProbeClock & clock_key
        (mine & "status = 'error'").delete()
        daemon.run_once(prefix=prefix)
    finally:
        ephys.ProbeClock.populate(clock_key)
    assert (ephys.ProbeClock & clock_key).fetch1("method") == "wave"


def test_an_nwb_file_waits_for_every_probes_clock(landed):
    """And so does freeing scratch, which waits for the published file."""
    from wl_xsavefile.nwb.gather import readiness
    from wl_xsavefile.schema import ephys

    _recipe, key = landed["dead_probe"]
    first, second = _rows(key)
    clock_key = {name: second[name] for name in ephys.ProbeClock.primary_key}
    assert readiness(key) is None
    (ephys.ProbeClock & clock_key).delete(prompt=False)
    try:
        assert readiness(key).startswith("waiting on ProbeClock: 1 key(s)")
    finally:
        ephys.ProbeClock.populate(clock_key)
    assert readiness(key) is None
