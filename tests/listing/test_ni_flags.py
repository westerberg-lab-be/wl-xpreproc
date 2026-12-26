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


_CLOCK = {"segment_id": "100.nidq.bin", "stream": "imec0", "method": "wave", "reason": "", "longest_gap_s": 0.5,
          "end_difference_s": 1e-5, "residual_us_max": 31.0, "unpaired_share": 0.0}


def _clock_flags(*rows) -> list[dict]:
    from wl_xsavefile.listing.entry import build_entry

    return build_entry(_facts(probe_clocks=[{**_CLOCK, **row} for row in rows]))["flags"]


def test_a_probe_placed_by_the_wave_is_not_flagged():
    assert _clock_flags({}, {"stream": "imec1", "longest_gap_s": 60.0}) == []


def test_each_probe_placed_without_the_wave_is_flagged_for_itself():
    placed = {"method": "header", "longest_gap_s": None, "end_difference_s": None, "residual_us_max": None,
              "unpaired_share": None}
    flags = _clock_flags({**placed, "stream": "imec1", "reason": "the probe has no wave"}, {},
                         {**placed, "segment_id": "200.nidq.bin", "reason": "line P0.7 was not recorded"})
    assert [(flag["code"], flag["segment_id"]) for flag in flags] == [
        ("probe_clock_uncertain", "100.nidq.bin"), ("probe_clock_uncertain", "200.nidq.bin")]
    for flag, words in zip(flags, (("imec1", "the probe has no wave"), ("imec0", "line P0.7 was not recorded")),
                           strict=True):
        assert all(word in flag["message"] for word in words)


def test_a_wave_that_was_away_for_over_a_minute_is_flagged():
    (flag,) = _clock_flags({"stream": "imec3", "longest_gap_s": 754.4})
    assert (flag["code"], flag["segment_id"]) == ("probe_wave_interrupted", "100.nidq.bin")
    assert "imec3" in flag["message"] and "754 s" in flag["message"]


def test_a_minute_is_the_limit():
    from wl_xsavefile.timebase.ni_checks import WAVE_GAP_S

    assert WAVE_GAP_S == 60.0
    assert [flag["code"] for flag in _clock_flags({"longest_gap_s": 60.1})] == ["probe_wave_interrupted"]


@pytest.mark.parametrize(("found", "says"), [
    ({"end_difference_s": 1.0}, "1.000 s after"), ({"end_difference_s": -2.0}, "2.000 s before"),
    ({"residual_us_max": 4887.0}, "4.9 ms"),
])
def test_a_map_that_does_not_hold_is_flagged_in_plain_words(found, says):
    (flag,) = _clock_flags({"stream": "imec2", **found})
    assert (flag["code"], flag["segment_id"]) == ("probe_clock_doubtful", "100.nidq.bin")
    assert "imec2" in flag["message"] and says in flag["message"] and "may be wrong by" in flag["message"]


def test_edges_without_a_partner_are_flagged_in_plain_words():
    (flag,) = _clock_flags({"unpaired_share": 0.123})
    assert flag["code"] == "probe_clock_doubtful" and "12 % of the wave's edges" in flag["message"]


def test_the_limits_of_a_doubtful_map():
    from wl_xsavefile.timebase.ni_checks import END_DIFFERENCE_S, RESIDUAL_US, UNPAIRED_SHARE

    assert (END_DIFFERENCE_S, RESIDUAL_US, UNPAIRED_SHARE) == (0.25, 250.0, 0.05)
    assert _clock_flags({"end_difference_s": 0.25, "residual_us_max": 250.0, "unpaired_share": 0.05},
                        {"end_difference_s": -0.25}) == []
    for past in ({"end_difference_s": 0.251}, {"end_difference_s": -0.251}, {"residual_us_max": 250.1},
                 {"unpaired_share": 0.051}):
        assert [flag["code"] for flag in _clock_flags(past)] == ["probe_clock_doubtful"]


def test_one_map_can_be_doubtful_for_two_reasons_and_its_wave_interrupted():
    """One flag of each code for a probe: the first names every reason."""
    doubtful, away = _clock_flags({"end_difference_s": 1.0, "residual_us_max": 600.0, "longest_gap_s": 90.0})
    assert (doubtful["code"], away["code"]) == ("probe_clock_doubtful", "probe_wave_interrupted")
    assert "1.000 s after" in doubtful["message"] and "0.6 ms" in doubtful["message"]
