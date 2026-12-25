"""The listing's flags about a session's NI recording (design spec `2026-12-23-ni-checks-design.md` sections 1 and 3),
from rows made by hand."""

from __future__ import annotations

import pytest

from tests.listing.test_entry import _facts

_GOOD = {"file_path": "100.nidq.bin", "sample_rate_hz": 49_999.2, "ai_termination": "NRSE"}


def _ni_flags(**changes) -> list[tuple]:
    from wl_xsavefile.listing.entry import build_entry

    return [(flag["code"], flag["segment_id"]) for flag in build_entry(_facts(**changes))["flags"]]


def test_a_right_header_is_not_flagged():
    assert _ni_flags(nidq_headers=[_GOOD]) == []


def test_each_ni_file_is_flagged_for_itself():
    headers = [{**_GOOD, "ai_termination": "Differential"},
               {**_GOOD, "file_path": "200.nidq.bin", "ai_termination": None, "sample_rate_hz": 25_000.0}, _GOOD]
    assert _ni_flags(nidq_headers=headers) == [
        ("ni_termination_not_nrse", "100.nidq.bin"), ("ni_termination_not_stated", "200.nidq.bin"),
        ("ni_rate_unexpected", "200.nidq.bin")]


def test_a_session_with_no_nidq_file_is_flagged_once():
    from wl_xsavefile.listing.entry import build_entry

    (flag,) = build_entry(_facts(nidq_missing=True))["flags"]
    assert (flag["code"], flag["segment_id"], flag["run_number"]) == ("nidq_missing", None, None)
    assert "nidq" in flag["message"]


def test_the_codes_are_the_contracts():
    from typing import get_args

    from wl_xsavefile.contracts.protocol import ListedFlagCode
    from wl_xsavefile.timebase.ni_checks import CODES

    assert set(CODES) <= set(get_args(ListedFlagCode))


@pytest.mark.parametrize(("given", "missing"), [
    # Timed, and nothing recorded by the NI: no SpikeGLX system, or one that held no NI file.
    ({}, True), ({"fit_status": "no_recording"}, True),
    # Not timed yet, so nobody has looked.
    ({"timed": False}, False), ({"timed": False, "fit_status": "no_recording"}, False),
    # An NI file is there, whatever became of it, or is about to be read.
    ({"fit_status": "fitted"}, False), ({"fit_status": "unfittable"}, False), ({"has_spikeglx": True}, False),
    # Sessions that have none by design, or whose data is made up.
    ({"kiosk": True}, False), ({"exempt": True}, False)])
def test_when_a_nidq_file_is_missing(given, missing):
    from wl_xsavefile.timebase.ni_checks import nidq_missing

    facts = {"timed": True, "has_spikeglx": given.get("fit_status") is not None, "fit_status": None, "kiosk": False,
             "exempt": False, **given}
    assert nidq_missing(**facts) is missing


def test_probe_files_no_probe_was_read_from_are_flagged_once():
    from wl_xsavefile.listing.entry import build_entry

    files = [f"a_g0_t0.imec{n}.ap.bin" for n in range(5)]
    (flag,) = build_entry(_facts(unmatched_probe_files=files))["flags"]
    assert (flag["code"], flag["segment_id"]) == ("probe_files_unread", None)
    assert files[0] in flag["message"] and files[4] not in flag["message"] and "2 more" in flag["message"]
