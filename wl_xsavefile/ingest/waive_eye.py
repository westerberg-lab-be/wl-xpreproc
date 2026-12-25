"""Publishing a session without the eye recording that holds it (design spec
`2026-12-23-eye-waiver-design.md`).

The requester ruled that a refused eye recording holds its session, and that a
person can waive it. The person does so by one command, `wlxsf waive-eye`,
which stores each of the session's eye faults in `ingest.EyeWaiver` with who,
why and when, and then lets the session go on: one that landing refused is
evaluated again and lands, and one held at tier D has its timing worked out
again. The waiver is stored first, so a command that stopped partway is
finished by running it again.

Not `land-without` (`ingest/without.py`), which is for a transfer that never
finished: here the files arrived, and are archived and verified as any are.
"""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import NamedTuple

from wl_xsavefile.contracts.manifest import SessionManifest
from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM, SessionLayout
from wl_xsavefile.eye import waiver
from wl_xsavefile.ingest import landing
from wl_xsavefile.ingest.sentinel import session_complete
from wl_xsavefile.ingest.watcher import Outcome, _scan_one
from wl_xsavefile.ingest.without import Refused, landable_manifest
from wl_xsavefile.ingest.xeyes import TWO_TRACKERS_WORDS, check_xeyes, has_eye_data
from wl_xsavefile.schema import DEFAULT_PREFIX, ingest

_NOT_ON_SCRATCH = "its files are not on scratch; rehydrate it first (wlxsf rehydrate)"


class Waived(NamedTuple):
    """What a waiver did: every eye fault it covers; what landing made of a
    session it had refused, else None; a landed session's tier now with what
    still holds it, in words; and why a session that was to land did not,
    empty where it did."""

    faults: list[waiver.Fault]
    outcome: Outcome | None
    tier: str | None
    holds: list[str]
    not_landed: str = ""


def waive_eye(session_dir: Path, *, actor: str, reason: str, prefix: str = DEFAULT_PREFIX,
              now: datetime.datetime | None = None) -> Waived:
    """Record that `actor` published the session at `session_dir` without the
    eye data that holds it, for `reason`, and let it go on. `Refused`, with
    nothing stored, where no eye fault holds it or its faults cannot be known.
    `nwb.lock.Busy`, with the waiver stored and nothing else done, while
    another process builds NWB files: run again, it finishes."""
    from wl_xsavefile import daemon

    at = now or datetime.datetime.now(datetime.UTC)
    # Absolute, as `land_without`'s is: later stages resolve the stored path.
    session_dir = Path(session_dir).absolute()
    if not session_dir.is_dir():
        raise Refused(f"there is no such folder. If it landed, {_NOT_ON_SCRATCH}")
    manifest = landable_manifest(session_dir)
    key = landing.manifest_session_key(manifest)
    daemon.activate_all(prefix=prefix)
    record = {"actor": actor[:64], "reason": reason[:512], "recorded_at": landing.to_naive_utc(at),
              "session_dir": str(session_dir)}
    if not landing.already_ingested(key, prefix=prefix):
        fault = _landing_fault(session_dir, manifest, key, prefix)
        _store(key, [fault], record)
        outcome = _scan_one(session_dir, prefix, True, at)
        return Waived([fault], outcome, None, [], _not_landed(session_dir, outcome))
    return _waive_landed(key, record, prefix)


def _not_landed(session_dir: Path, outcome: Outcome) -> str:
    """Why the watcher did not land the session, in its own words; empty where
    it did."""
    if outcome in (Outcome.INGESTED, Outcome.ALREADY):
        return ""
    rows = (ingest.Quarantine & {"session_dir": str(session_dir)}).to_dicts() if outcome is Outcome.QUARANTINED else []
    if not rows:
        return "it was not evaluated to the end; the watcher's next pass looks at it again"
    return f"{rows[0]['reason']}: {rows[0]['detail']}"


def _landing_fault(session_dir: Path, manifest: SessionManifest, key: dict, prefix: str) -> waiver.Fault:
    """The one eye fault landing refuses that a person can waive, a wl-xeyes
    folder that cannot be read, judged as the watcher judges it."""
    layout = SessionLayout(session_dir.parent, manifest.session_id)
    without = landing.waived_systems(key, prefix=prefix)
    if not session_complete(layout, manifest, without):
        raise Refused("its transfer is not finished, so its eye recording cannot be judged yet")
    refusal = None
    if XEYES_SYSTEM not in without and has_eye_data(session_dir, XEYES_SYSTEM):
        if OPENIRIS_SYSTEM not in without and has_eye_data(session_dir, OPENIRIS_SYSTEM):
            raise Refused(f"{TWO_TRACKERS_WORDS}, and nor can a waiver: move the folder that is not this session's "
                          "out of it")
        refusal, _notes = check_xeyes(layout.system_dir(XEYES_SYSTEM), session_dir.name)
    if refusal is None:
        raise Refused("it has not landed, and no eye fault is what holds it: the daily report says what does")
    if refusal.reason != "xeyes_unreadable":
        raise Refused(f"{refusal.words}: it may be that session's data, so it is not waived; move the folder to the "
                      "session it belongs to")
    return waiver.Fault(XEYES_SYSTEM, "", waiver.FOLDER_UNREADABLE, waiver.stored_words(refusal.words, session_dir))


def _waive_landed(key: dict, record: dict, prefix: str) -> Waived:
    from wl_xsavefile.archive.scratch import currently_freed
    from wl_xsavefile.nwb import lock
    from wl_xsavefile.nwb.build import discard_tier_d
    from wl_xsavefile.schema import core, timebase

    # Timing is worked out from the files: from absent ones it would be stored
    # as a tier D nobody measured.
    landed_dir = Path((ingest.Ingestion & key).fetch1("session_dir"))
    systems = (core.AcquisitionSystem & key).to_arrays("system").tolist()
    if key in currently_freed(prefix=prefix) or not all((landed_dir / system).is_dir() for system in systems):
        raise Refused(_NOT_ON_SCRATCH)
    if not len(timebase.TimingProvenance & key):
        raise Refused("its timing is not worked out yet, so its eye faults are not all known; wait for the daemon's "
                      "next pass")
    faults = timebase.stored_eye_faults(key)
    if not faults:
        tier = (timebase.TimingProvenance & key).fetch1("tier")
        raise Refused(f"no eye fault holds it; its timing tier is {tier}")
    _store(key, faults, record)
    # Under the NWB stages' lock: a build that began at tier D would record its
    # refusal after the row was removed, and nothing would build the file.
    with lock.exclusive(prefix):
        tier, holds = timebase.TimingProvenance().retime(key)
        if tier != "D":
            discard_tier_d(key)
    return Waived(faults, None, tier, holds)


def _store(key: dict, faults: list[waiver.Fault], record: dict) -> None:
    """One `ingest.EyeWaiver` row for each fault no waiver of it covers yet.
    Another command's row of the same piece and second stands, as
    `land_without`'s does."""
    already = waiver.covered(key, faults)
    ingest.EyeWaiver.insert([{**key, **fault._asdict(), **record} for fault in faults if fault not in already],
                            skip_duplicates=True)
