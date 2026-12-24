# wl_xpreproc/schema/ingest.py
"""What was ingested, and what refused to be.

`Session` records when the recording *happened*; nothing recorded when it was
*ingested*, and the daily report's first line is "ingested in the last 24 h".
Deriving that from `session_datetime` answers a different question, and answers
it wrongly for any backfill.

`Quarantine` is keyed on the session **directory path** rather than on
(subject, session_datetime). The worst failure this pipeline has is an
unparseable manifest, and the manifest is precisely what yields that key — so a
key-addressed row cannot represent the failures that most need recording. The
path is available in every case, because the watcher is standing in it.

`Ingestion.topology`'s comment below promises "the full per-system state map,
read as a unit" — true for a session landed by exactly one call, which is
every session absent an actual race. `wl_xpreproc/ingest/landing.py`'s
`land_session` is idempotent by construction rather than locked (design spec
section 13 excludes a lock deliberately), and after a genuine race with
differing topology this column freezes at whichever call landed first while
`core.AcquisitionSystem` keeps unioning in every system any racing call ever
saw — so this column can go on describing a system as absent after a real
`AcquisitionSystem` row for it already exists. See `landing.py`'s module
docstring for the mechanism. Read `topology` as a unit for the ordinary,
race-free case; it is not a live cross-table guarantee.
"""

from __future__ import annotations

import datajoint as dj

from wl_xpreproc.contracts.paths import SYSTEMS, XCON_DIRNAME
from wl_xpreproc.schema import DEFAULT_PREFIX, pipeline

schema = dj.Schema()

QUARANTINE_REASONS: frozenset[str] = frozenset(
    {
        "manifest_invalid",
        "manifest_schema_version",
        "session_id_mismatch",
        "checksum_mismatch",
        "params_invalid",
        # element-animal declares `subject : varchar(8)`. The manifest's
        # `subject` is an unconstrained `str`, so a longer name validates
        # cleanly and then fails at the insert. Caught as a manifest problem
        # rather than surfacing as a MySQL error mid-landing.
        "subject_unrepresentable",
        # The identical shape one column over: Ingestion.session_dir is
        # varchar(255), and a storage root nested deep enough produces a
        # session_dir string this long with nothing else about the session
        # being wrong at all. Named and checked at source (Task 8's watcher,
        # `landing.INGESTION_SESSION_DIR_MAX_LEN`) specifically so a
        # completely valid session does not land in `unexpected_failure`
        # forever -- session_dir does not shorten between polls, so an
        # unclassified catch-all quarantine would never resolve on its own,
        # unlike a genuinely transient condition.
        "session_dir_unrepresentable",
        # The watcher's outer exception boundary (wl_xpreproc/ingest/watcher.py,
        # `_scan_one`): every failure above is a known, classified shape this
        # pipeline anticipates and names. This one is not -- a session-params
        # dict with mixed int/str keys that json.dumps(sort_keys=True) cannot
        # sort, a genuinely unclassified DataJoint fault, anything else that
        # slips past every earlier, specific check. Recorded rather than
        # raised, so it costs one session, not every session in the same
        # scan -- and recorded under its own name rather than folded into
        # `params_invalid` or another existing reason, because collapsing an
        # unanticipated failure into a reason that implies a specific, known
        # cause would misdiagnose it the next time someone reads this table.
        "unexpected_failure",
        # Data from both eye trackers, OpenIris's and wl-xeyes', in one
        # session. wl-xeyes replaces OpenIris on the rig (the
        # requester's ruling), so a session with both is a mistake, and the
        # pipeline cannot choose between two eye records (design spec
        # 2026-12-19-xeyes-reader-design.md section 5).
        "two_eye_trackers",
        # wl-xeyes' folder cannot be read as the format it names: no
        # `recordings.json`, a format or version this code does not read, a
        # recording state that is none of `whole`, `missing` and `empty`, a
        # `whole` recording without its `live.json`, or a `live.json` that
        # cannot be read. Its own name, not `manifest_invalid`: the manifest
        # is sound, and the words say which file failed (spec section 6).
        "xeyes_unreadable",
        # A `live.json` or `recordings.json` that names another session than
        # the manifest's (a null, a recording started by hand, is taken with
        # a warning). Landing it would file another session's gaze under this
        # one (spec section 6).
        "xeyes_session_mismatch",
    }
)

_REASON_ENUM = "enum(" + ",".join(f"'{r}'" for r in sorted(QUARANTINE_REASONS)) + ")"


@schema
class Ingestion(dj.Manual):
    definition = """
    # One row per session successfully landed. Key: (subject, session_datetime).
    -> pipeline.Session
    ---
    ingested_at   : datetime      # when this row was written, not when the session ran
    session_dir   : varchar(255)  # where it came from; provenance, never a key
    integrity     : enum('verified','declared_only','skipped')
    topology      : <blob>        # the full per-system state map, read as a unit
    manifest_hash : varchar(64)   # blake3 of the manifest FILE'S BYTES
    synthetic = 0 : tinyint       # 1 for a session this package's generator made, as its manifest says
    """


@schema
class KioskCopy(dj.Manual):
    definition = """
    # A session that is one animal's lab day of a group-cage kiosk session,
    # copied out of the kiosk folder and landed (design spec
    # 2026-12-13-kiosk-intake-design.md section 6.4). Written by the scan once
    # the copy has landed; what freeing the kiosk folder waits on, and what the
    # listing names the other animals by. Key: (subject, session_datetime).
    -> pipeline.Session
    ---
    kiosk_dir     : varchar(255)  # the kiosk session folder it was copied from, its full path
    kiosk_session : varchar(64)   # the kiosk session's id as wl-xcon's manifest names it (not taken from kiosk_dir's name)
    animal_folder : varchar(64)   # the animal's folder in it, as wl-xcon named it
    lab_day       : date          # the lab day (Brussels) this session holds
    copied_at     : datetime(6)   # when the scan that landed it ran
    """


@schema
class SessionChange(dj.Manual):
    definition = """
    # Every change to a landed session's entry in GET /sessions (design spec
    # 2026-10-01-session-listing-and-run-requests-design.md section 2.1),
    # appended by the daemon's listing stage alone, under its lock, when the
    # entry's digest differs from the session's last. The sequence only
    # increases, and is GET /sessions' cursor. Key: (change_seq).
    change_seq : int unsigned auto_increment
    ---
    -> pipeline.Session
    digest     : char(64)     # sha256 of the entry's JSON, keys sorted
    changed_at : datetime(6)
    """


@schema
class Quarantine(dj.Manual):
    definition = f"""
    # A session directory that failed validation. Key: session_dir.
    # NOT keyed on (subject, session_datetime) — see this module's docstring.
    session_dir  : varchar(255)
    ---
    failed_at    : datetime
    reason       : {_REASON_ENUM}
    detail       : <blob>
    subject=null    : varchar(32)   # best effort; may be unparseable
    session_dt=null : datetime      # best effort; may be unparseable
    """


_WAIVABLE_ENUM = "enum(" + ",".join(f"'{name}'" for name in (*SYSTEMS, XCON_DIRNAME)) + ")"


@schema
class LandedWithout(dj.Manual):
    definition = f"""
    # A system, or the rig's record (xcon), a person landed a session without
    # because its transfer never finished, by `wlxpp land-without` (design spec
    # 2026-10-18-training-records-and-backup-clock-design.md section 5,
    # decision 10): who, why and when. Written before the session lands, so
    # keyed by its manifest's session and naming no parent. The watcher, the
    # stall check and the report no longer wait for it.
    # Key: (subject, session_datetime, system).
    subject          : varchar(8)     # element-animal's width, as the manifest's must fit
    session_datetime : datetime
    system           : {_WAIVABLE_ENUM}
    ---
    actor       : varchar(64)
    reason      : varchar(512)
    recorded_at : datetime
    session_dir : varchar(255)        # the folder it was landed from
    """


@schema
class LateNidq(dj.Manual):
    definition = """
    # A nidq file added after its session landed without one, by `wlxpp
    # add-nidq` (design spec 2026-12-23-ni-checks-design.md section 4): who,
    # why and when. Key: (subject, session_datetime).
    -> pipeline.Session
    ---
    actor       : varchar(64)
    reason      : varchar(512)
    recorded_at : datetime
    files       : varchar(1024)          # the NI files found, relative to spikeglx/
    landed_without = null : varchar(700) # the land-without of SpikeGLX this undid, in words
    """


_SYSTEM_ENUM = "enum(" + ",".join(f"'{name}'" for name in SYSTEMS) + ")"


@schema
class EyeWaiver(dj.Manual):
    definition = f"""
    # An eye fault a person published the session without, by `wlxpp waive-eye`
    # (design spec 2026-12-23-eye-waiver-design.md): a piece that was refused or
    # rejected for its timing, or a tracker that recorded nothing or whose
    # folder cannot be read. It covers that fault only in the words it has here,
    # and never another system's. Not LandedWithout, whose files never arrived:
    # these did, and are archived and verified as any are. Can be written before
    # the session lands, so it names no parent.
    # Key: (subject, session_datetime, system, piece, recorded_at).
    subject          : varchar(8)     # element-animal's width, as LandedWithout's
    session_datetime : datetime
    system           : {_SYSTEM_ENUM}  # an eye tracker
    piece            : varchar(255)   # as core.RejectedSegment.file_path; empty for the whole tracker
    recorded_at      : datetime
    ---
    fault       : varchar(32)         # eye.waiver.FAULTS
    words       : varchar(1024)       # why it was refused, as the pipeline said it then
    actor       : varchar(64)
    reason      : varchar(512)
    session_dir : varchar(255)        # the folder it was waived from
    """


def activate(prefix: str = DEFAULT_PREFIX) -> None:
    """Bind these tables to `{prefix}ingest`. Idempotent."""
    pipeline.activate(prefix=prefix)
    if not schema.is_activated():
        schema.activate(f"{prefix}ingest", create_tables=True)
