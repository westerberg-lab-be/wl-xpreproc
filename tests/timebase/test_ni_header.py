"""What an NI file's `.meta` says of the card, and what is worth a person's look (design spec
`2026-12-23-ni-checks-design.md` section 1)."""

from __future__ import annotations

import pytest

_META = "typeThis=nidq\nniSampRate={rate}\nsnsMnMaXaDw=0,0,18,1\n{more}"


def _read(tmp_path, more="", rate="50000"):
    from wl_xsavefile.timebase._nidq_meta import read_nidq_meta

    path = tmp_path / "run_g0_t0.nidq.meta"
    path.write_text(_META.format(rate=rate, more=more), encoding="utf-8")
    return read_nidq_meta(path)


@pytest.mark.parametrize("written", ["NRSE", "RSE", "Differential", "PseudoDifferential", "Default"])
def test_the_termination_is_read_as_spikeglx_writes_it(tmp_path, written):
    assert _read(tmp_path, f"niAiTermination={written}\n").ai_termination == written


@pytest.mark.parametrize("more", ["", "niAiTermination=\n"])
def test_a_meta_that_does_not_state_its_termination_says_none(tmp_path, more):
    assert _read(tmp_path, more).ai_termination is None


def _codes(termination="NRSE", rate=50_000.0):
    from wl_xsavefile.timebase.ni_checks import header_problems

    return [problem.code for problem in header_problems(rate, termination)]


def test_nrse_at_fifty_kilohertz_is_no_problem():
    assert _codes() == []


def test_another_termination_and_none_are_different_problems():
    assert _codes("Differential") == ["ni_termination_not_nrse"]
    assert _codes(None) == ["ni_termination_not_stated"]


@pytest.mark.parametrize(("rate", "codes"), [
    (49_998.7, []), (50_050.0, []), (49_950.0, []),
    (50_050.1, ["ni_rate_unexpected"]), (49_949.9, ["ni_rate_unexpected"]), (30_000.0, ["ni_rate_unexpected"])])
def test_a_calibrated_rate_passes_and_another_rate_does_not(rate, codes):
    assert _codes(rate=rate) == codes


def test_the_words_name_what_was_read():
    from wl_xsavefile.timebase.ni_checks import header_problems

    termination, rate = header_problems(25_000.0, "RSE")
    assert "RSE" in termination.words and "NRSE" in termination.words
    assert "25000" in rate.words and "50000" in rate.words
