"""What a session's stored rows say of its NI recording, for the listing and
the daily report alike (design spec `2026-12-23-ni-checks-design.md`)."""

from __future__ import annotations

import collections
import datetime
from typing import NamedTuple

from wl_xsavefile.timebase.ni_checks import nidq_missing


class NiFacts(NamedTuple):
    """`headers`: its `core.NidqHeader` rows, by file. `missing`: it should
    have a nidq file and has none. `probe_clocks`: its `ephys.ProbeClock`
    rows, by file and stream, without their maps. A demo's and a synthetic
    session's are empty and False: their data is made up."""

    headers: list[dict]
    missing: bool
    probe_clocks: list[dict]


def gather_ni(keys) -> dict[tuple[str, datetime.datetime], NiFacts]:
    """The `NiFacts` of each landed session among `keys` (any DataJoint
    restriction), each table read once. Never the disk: scratch is freed."""
    from wl_xsavefile.schema import core, ephys, ingest, timebase

    def sessions(table) -> set:
        return {(row["subject"], row["session_datetime"]) for row in (table & keys).proj().to_dicts()}

    spikeglx = {"system": "spikeglx"}
    landed = {(row["subject"], row["session_datetime"]): bool(row["synthetic"])
              for row in (ingest.Ingestion & keys).proj("synthetic").to_dicts()}
    demos, kiosks, timed = sessions(core.SessionDemo), sessions(ingest.KioskCopy), sessions(timebase.TimingProvenance)
    has_spikeglx = sessions(core.AcquisitionSystem & spikeglx)
    fits = {(row["subject"], row["session_datetime"]): str(row["fit_status"])
            for row in (timebase.SystemTimebase & keys & spikeglx).proj("fit_status").to_dicts()}
    headers = collections.defaultdict(list)
    for row in (core.NidqHeader & keys).to_dicts(order_by="file_path"):
        headers[(row["subject"], row["session_datetime"])].append(
            {name: row[name] for name in ("file_path", "sample_rate_hz", "ai_termination")})
    clocks = collections.defaultdict(list)
    for row in (ephys.ProbeClock & keys).proj("method", "reason", "longest_gap_s").to_dicts(
            order_by=("segment_id", "stream")):
        clocks[(row["subject"], row["session_datetime"])].append(
            {name: row[name] for name in ("segment_id", "stream", "method", "reason", "longest_gap_s")})
    found = {}
    for session, synthetic in landed.items():
        exempt = synthetic or session in demos
        found[session] = NiFacts([] if exempt else headers.get(session, []), nidq_missing(
            timed=session in timed, has_spikeglx=session in has_spikeglx, fit_status=fits.get(session),
            kiosk=session in kiosks, exempt=exempt), [] if exempt else clocks.get(session, []))
    return found
