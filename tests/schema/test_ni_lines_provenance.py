"""An NI recording that holds the barcode but not every event line (`timebase/ni_lines.py`), under the sync box."""

from __future__ import annotations

import logging

import pytest

from tests.identities import new_animal, new_serial


@pytest.fixture
def without_an_event_line(dj_conn, prefix, tmp_path):
    from wl_xsavefile import daemon
    from wl_xsavefile.schema import pipeline
    from wl_xsavefile.synth.recipe import NI_CLOCK_RECIPE
    from wl_xsavefile.synth.session import generate_session
    from wl_xsavefile.timebase.clock import nidq_files

    from tests.schema.test_eye_populate import _land

    daemon.activate_all(prefix=prefix)
    session = new_animal().session()
    recipe = NI_CLOCK_RECIPE.model_copy(update={
        "subject": session.subject, "session_id": session.session_id, "probe_serial": new_serial(),
        "systems": ("syncbox", "spikeglx")})
    generate_session(tmp_path, recipe)
    (nidq,) = nidq_files(tmp_path / recipe.session_id)
    meta = nidq.with_suffix(".meta")
    text = meta.read_text()
    assert "niXDChans1=8:31\n" in text
    meta.write_text(text.replace("niXDChans1=8:31\n", "niXDChans1=8:22,24:31\n"))
    key = _land(tmp_path, recipe, session.session_datetime, acquisition_systems=recipe.systems)
    yield key
    (pipeline.Session & key).delete(prompt=False)


def test_a_missing_event_line_costs_the_second_record_and_is_named(without_an_event_line, prefix, caplog):
    """The sync box keeps time and the NI is placed by its barcodes, but its codes are no second record. The log says
    which line was not recorded, since the tier alone does not."""
    from wl_xsavefile import daemon
    from wl_xsavefile.schema import timebase

    with caplog.at_level(logging.WARNING, logger="wl_xsavefile.schema.timebase"):
        daemon.run_once(prefix=prefix)
    key = without_an_event_line
    assert (timebase.SessionClock & key).fetch1("source") == "syncbox"
    assert (timebase.SystemTimebase & key & {"system": "spikeglx"}).fetch1("fit_status") == "fitted"
    assert (timebase.TimingProvenance & key).fetch1("n_full_code_records") == 1
    named = [r.getMessage() for r in caplog.records if "no second record" in r.getMessage()]
    assert any("P0.23 was not recorded" in message for message in named), named
