"""`ephys/spikeglx_probes.py::unmatched_probe_files`: every imec file or folder of a session's `spikeglx/` that no
probe was read from (design spec `2026-12-23-ni-checks-design.md` section 5)."""

from __future__ import annotations

import pytest

_NI = ("a_g0_t0.nidq.bin", "a_g0_t0.nidq.meta")
_PROBE = tuple(f"a_g0_t0.imec0.{band}.{kind}" for band in ("ap", "lf") for kind in ("bin", "meta"))
_FOLDERS = ("a_g0/a_g0_t0.nidq.bin", *(f"a_g0/a_g0_imec0/{name}" for name in _PROBE))


@pytest.mark.parametrize(("files", "unmatched"), [
    (_NI, []), ((*_NI, *_PROBE), []), (_FOLDERS, []),
    # Two runs, each with its own probe.
    ((*_NI, *_PROBE, "a_g1_t0.nidq.bin", "a_g1_t0.imec0.ap.meta", "a_g1_t0.imec0.ap.bin"), []),
    # The review's folder: no .ap.meta beside the data, LF files alone, and another stem.
    ((*_NI, "a_g0_t0.imec0.ap.bin", "a_g0_t0.imec0.lf.bin", "a_g0_t0.imec0.lf.meta", "a_g0_tcat.imec1.ap.meta"),
     ["a_g0_t0.imec0.ap.bin", "a_g0_t0.imec0.lf.bin", "a_g0_t0.imec0.lf.meta", "a_g0_tcat.imec1.ap.meta"]),
    # A second probe whose .meta is lost, beside one that was read; imec1 is not imec10.
    ((*_NI, *_PROBE, "a_g0_t0.imec1.ap.bin"), ["a_g0_t0.imec1.ap.bin"]),
    ((*_NI, "a_g0_t0.imec1.ap.meta", "a_g0_t0.imec10.ap.bin"), ["a_g0_t0.imec10.ap.bin"]),
    # A probe's folder with nothing in it that names a probe.
    ((*_NI, "a_g0_imec0/notes.txt"), ["a_g0_imec0"]),
    # Deeper than a probe is looked for.
    ((*_NI, "x/y/a_g0_t0.imec0.ap.meta"), ["x/y/a_g0_t0.imec0.ap.meta"]),
    # A run named for a probe is not one.
    (("imec_test_g0/imec_test_g0_t0.nidq.bin", "imec_test_g0/imec_test_g0_t0.nidq.meta"), [])])
def test_what_no_probe_was_read_from(tmp_path, files, unmatched):
    from wl_xsavefile.ephys.spikeglx_probes import unmatched_probe_files

    for name in files:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    assert unmatched_probe_files(tmp_path, sorted(tmp_path.rglob("*.nidq.bin"))) == unmatched
