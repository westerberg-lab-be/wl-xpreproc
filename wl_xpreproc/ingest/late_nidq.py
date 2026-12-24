"""Adding a nidq file that arrived after its session landed without one
(design spec `2026-12-23-ni-checks-design.md` section 4).

Nothing looks for it by itself: the watcher is done with a landed session, and
a system not there at landing has no `core.AcquisitionSystem` row, or a stored
`no_recording`. One command, `wlxpp add-nidq`, checks the files against their
`DONE`, records who and why, times them and works the session's tier out
again. Every step can be repeated, so a command that stopped partway is
finished by running it again.

**The archive made without the file is forgotten first**: its row is what lets
scratch be freed, and the only copy of the new file would go with it. The
daemon then archives the session again.
"""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import NamedTuple

from wl_xpreproc.contracts.paths import DONE_MARKER_FILENAME, SessionLayout
from wl_xpreproc.ingest import landing
from wl_xpreproc.ingest.sentinel import MarkerState, read_marker
from wl_xpreproc.ingest.verify import Mismatch, _check_files
from wl_xpreproc.ingest.without import Refused, landable_manifest
from wl_xpreproc.schema import DEFAULT_PREFIX, ingest

_SYSTEM = "spikeglx"


class Added(NamedTuple):
    """The NI files added; and, for a session already timed, its tier now and
    what holds it, in words. `tier` is None for one the daemon has yet to time."""

    files: list[str]
    tier: str | None
    holds: list[str]


def add_nidq(session_dir: Path, *, actor: str, reason: str, prefix: str = DEFAULT_PREFIX,
             now: datetime.datetime | None = None) -> Added:
    """Add the NI files now in the landed session at `session_dir`. `Refused`,
    with nothing stored, where they cannot be added."""
    from wl_xpreproc import daemon
    from wl_xpreproc.archive.scratch import currently_freed
    from wl_xpreproc.schema import archive, core, timebase

    at = now or datetime.datetime.now(datetime.UTC)
    session_dir = Path(session_dir).absolute()
    if not session_dir.is_dir():
        raise Refused("there is no such folder. If it landed, rehydrate it first (wlxpp rehydrate)")
    manifest = landable_manifest(session_dir)
    key = landing.manifest_session_key(manifest)
    daemon.activate_all(prefix=prefix)
    if not landing.already_ingested(key, prefix=prefix):
        raise Refused("it is not landed yet: a nidq file there when it lands is taken with it")
    ingestion = (ingest.Ingestion & key).fetch1()
    landed_dir = Path(ingestion["session_dir"])
    if key in currently_freed(prefix=prefix) or not landed_dir.is_dir():
        raise Refused("its files are not on scratch; rehydrate it first (wlxpp rehydrate)")
    system = {**key, "system": _SYSTEM}
    if not len(ingest.LateNidq & key):
        _refuse_if_fixed(key, system)
    files = _checked_files(landed_dir)

    without = (ingest.LandedWithout & system).to_dicts()
    ingest.LateNidq.insert1({
        **key, "actor": actor[:64], "reason": reason[:512], "recorded_at": landing.to_naive_utc(at),
        "files": ", ".join(files)[:1024],
        "landed_without": f"by {without[0]['actor']} at {without[0]['recorded_at']:%Y-%m-%d %H:%M} UTC: "
                          f"{without[0]['reason']}" if without else None}, skip_duplicates=True)
    (archive.ArchiveArtifact & key).delete(prompt=False)
    (ingest.LandedWithout & system).delete(prompt=False)
    core.AcquisitionSystem.insert1(system, skip_duplicates=True)
    ingest.Ingestion.update1({**key, "topology": {**ingestion["topology"], _SYSTEM: "present"}})
    (timebase.SystemTimebase & system & {"fit_status": "no_recording"}).delete(prompt=False)
    if not len(timebase.TimingProvenance & key):
        return Added(files, None, [])
    # Timed already, without it: the daemon never times a session twice.
    timebase.SystemTimebase.populate(system)
    core.Segment.populate(system)
    return Added(files, *timebase.TimingProvenance().retime(key))


def _refuse_if_fixed(key: dict, system: dict) -> None:
    """`Refused` where the session has its nidq file, needs none, or holds
    something worked out without it that this command cannot work out again."""
    from wl_xpreproc.schema import core, request, timebase

    if len(ingest.KioskCopy & key):
        raise Refused("it is a kiosk animal's day, and a kiosk records no nidq file")
    fits = (timebase.SystemTimebase & system).to_arrays("fit_status").tolist()
    if fits and fits[0] != "no_recording":
        raise Refused("it already has a nidq file")
    if not fits and len(core.AcquisitionSystem & system):
        raise Refused("its SpikeGLX folder has not been read yet: the daemon's next pass finds the file by itself")
    if len(timebase.SessionClock & key & {"source": "lab"}):
        raise Refused("it is timed by lab time, which was chosen because it had no NI recording; choosing its clock "
                      "again is not built")
    if len(timebase.TimingProvenance.Bridge & key):
        raise Refused("its sync box restarted, and what follows the restart was placed without the NI; placing it "
                      "again is not built")
    accepted = request.first_accepted_request(key)
    if accepted is not None:
        raise Refused(f"wl.works' request {accepted} was accepted, so its montages and NWB files are fixed without "
                      "the file; adding it then is not built")


def _checked_files(session_dir: Path) -> list[str]:
    """The NI files, relative to `spikeglx/`, once `DONE` lists each with its
    `.meta` and every file it lists matches it."""
    from wl_xpreproc.timebase.clock import nidq_files

    layout = SessionLayout(session_dir.parent, session_dir.name)
    folder = layout.system_dir(_SYSTEM)
    files = nidq_files(session_dir)
    if not files:
        raise Refused(f"there is no NI file (*.nidq.bin) in its {_SYSTEM} folder")
    state, marker = read_marker(layout, _SYSTEM)
    if state is not MarkerState.PARSED:
        raise Refused(f"its {_SYSTEM}/{DONE_MARKER_FILENAME} is {state}, so the files cannot be checked: copy it as "
                      "the transfer writes it, listing every file")
    listed = {entry.path for entry in marker.files}
    names = [str(path.relative_to(folder)) for path in files]
    unlisted = [name for path, name in zip(files, names)
                if not {name, str(path.with_suffix(".meta").relative_to(folder))} <= listed]
    if unlisted:
        raise Refused(f"its {_SYSTEM}/{DONE_MARKER_FILENAME} does not list {', '.join(unlisted)} with its .meta")
    wrong: list[Mismatch] = []
    _check_files(_SYSTEM, folder, marker, wrong)
    if wrong:
        raise Refused(f"its files do not match its {DONE_MARKER_FILENAME}: "
                      + "; ".join(f"{found.path} ({found.problem})" for found in wrong[:5]))
    return names
