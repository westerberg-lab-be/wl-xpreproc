# wl_xsavefile/schema/archive.py
"""Archival state: the artifact, its per-file verification, holds,
reclamations and rehydrations.

**No status column anywhere.** Plan 10 section 1 forbids one and design spec
section 8 gives the reason: a stored verdict is a second answer free to drift
from the facts it came from. Whether a session is reclaimable is COMPUTED from
these rows (`archive/reclaim.py`), never stored.
"""

from __future__ import annotations

import datajoint as dj

from wl_xsavefile.schema import DEFAULT_PREFIX, pipeline

schema = dj.Schema()


@schema
class ArchiveArtifact(dj.Manual):
    definition = """
    # One compressed artifact per session -- wl.works Plan 25 section 1.2's
    # grain, where per-block was designed, recommended and withdrawn.
    # Key: (subject, session_datetime).
    -> pipeline.Session
    ---
    # The settled triple (Plan 23 section 4.3): host + share + relative path.
    # Never an opaque string -- an agent must be able to open the file rather
    # than a human read a path out of a field.
    archive_host  : varchar(64)
    archive_share : varchar(64)
    archive_path  : varchar(255)
    codec         : varchar(32)   # what actually ran, not what the code defaults to
    clevel        : tinyint
    compressed_bytes : bigint
    # blake3 over sorted (relative path, blake3) pairs. A Zarr store is a tree
    # and has no single hash; a digest over concatenated bytes would depend on
    # walk order and differ between two identical copies.
    manifest_digest : varchar(64)
    compressed_at   : datetime
    """


@schema
class ArchiveVerification(dj.Manual):
    definition = """
    # One row per original file. Per file because when verification fails the
    # question is immediately WHICH file, and a per-session boolean cannot
    # answer it (design spec section 4).
    # Key: (subject, session_datetime, relative_path).
    -> ArchiveArtifact
    relative_path : varchar(255)
    ---
    expected_blake3 : varchar(64)   # from the DONE marker, written by the rig
    actual_blake3   : varchar(64)   # from reconstructing the artifact
    matched         : tinyint
    verified_at     : datetime
    """


@schema
class ReclamationHold(dj.Manual):
    definition = """
    # A human blocking or forcing reclamation. The ONLY place a person appears
    # in this subsystem: design spec section 5.3 inverts section 8.5's gate from
    # "wait unless approved" to "proceed unless held".
    # Key: (subject, session_datetime, held_at) -- a session accrues a HISTORY
    # of holds and forces, never one row overwritten in place.
    -> pipeline.Session
    held_at : datetime
    ---
    actor   : varchar(64)
    verdict : enum('hold','force')
    reason  : varchar(512)
    """


@schema
class ScratchReclamation(dj.Manual):
    definition = """
    # What was freed, and when. A HISTORY: a session freed, rehydrated and
    # freed again has two rows (2026-09-26 rehydration design, section 7).
    # Written in one transaction with the rename that takes the session off
    # its path (`archive/scratch.py::free_session`).
    # Key: (subject, session_datetime, reclaimed_at).
    -> pipeline.Session
    reclaimed_at : datetime
    ---
    bytes_freed  : bigint
    # Who freed it: a person by `wlxsf reclaim`, or the daemon with
    # `--auto-reclaim` (design spec `2026-12-06-auto-reclaim-design.md`). The
    # database is rebuilt, never migrated.
    freed_by = 'person' : enum('person','daemon')
    """


@schema
class AutoReclaimRefusal(dj.Manual):
    definition = """
    # A session the daemon's automatic reclamation tried to free and
    # `archive/scratch.py::free_session` refused (design spec
    # `2026-12-06-auto-reclaim-design.md`; the final review's I1). The daemon
    # skips it for a grace after its latest refusal, so a session refused on
    # every pass never holds the queue, and the daily report names it.
    # Key: (subject, session_datetime, refused_at).
    -> pipeline.Session
    refused_at : datetime
    ---
    reason     : varchar(1000)
    """


@schema
class KioskReclamation(dj.Manual):
    definition = """
    # A group-cage kiosk session folder freed from scratch, once every
    # animal-day copied from it was archived and verified and every file in
    # it was in an archived, verified copy (design spec
    # 2026-12-13-kiosk-intake-design.md section 6.11). Keyed by the folder,
    # not a session: a kiosk folder is no pipeline session, so
    # `ScratchReclamation` cannot hold it. Written in one transaction with the
    # rename that takes the folder off its path
    # (`archive/kiosk.py::free_kiosk`). Key: (kiosk_dir).
    kiosk_dir   : varchar(255)   # its full path, as `ingest.KioskCopy.kiosk_dir` names it
    ---
    freed_at    : datetime(6)
    bytes_freed : bigint unsigned
    freed_by    : varchar(32)    # 'person' or 'daemon', as `ScratchReclamation.freed_by`
    """


@schema
class KioskLeftoverArtifact(dj.Manual):
    definition = """
    # One small archive per group-cage kiosk session folder of exactly the
    # files no animal-day copy carries -- a drinker's doses, and any other
    # file outside the kiosk's shared folders and its animals' folders -- in
    # the archive's own format (`archive/store.py::write_store`), verified as
    # a session's is, at `_kiosk/<kiosk_session>.zarr` under the share (the
    # user's decision on the kiosk intake's final review, "Archive it apart";
    # `archive/kiosk.py::archive_leftovers`). Keyed by the folder, as
    # `KioskReclamation` is: a kiosk folder is no pipeline session.
    # Key: (kiosk_dir).
    kiosk_dir     : varchar(255)   # its full path, as `ingest.KioskCopy.kiosk_dir` names it
    ---
    kiosk_session : varchar(64)    # the kiosk session's id, as wl-xcon's manifests name it
    archive_host  : varchar(64)
    archive_share : varchar(64)
    archive_path  : varchar(255)   # relative to the share: _kiosk/<kiosk_session>.zarr
    codec         : varchar(32)
    clevel        : tinyint
    compressed_bytes : bigint
    manifest_digest  : varchar(64)
    compressed_at    : datetime
    """


@schema
class KioskLeftoverVerification(dj.Manual):
    definition = """
    # One row per file of a kiosk folder's leftovers archive, as
    # `ArchiveVerification` is per file of a session's: the BLAKE3 its marker
    # names (or, for a marker itself, which no marker names, its own as it
    # was read when archived) and the BLAKE3 of the file rebuilt from the
    # artifact. Written only when every file matched. Freeing the kiosk
    # folder accepts a leftover file only by its row here.
    # Key: (kiosk_dir, relative_path).
    -> KioskLeftoverArtifact
    relative_path : varchar(255)   # relative to the kiosk folder
    ---
    expected_blake3 : varchar(64)
    actual_blake3   : varchar(64)
    matched         : tinyint
    verified_at     : datetime
    """


@schema
class ScratchRehydration(dj.Manual):
    definition = """
    # A session restored from its NAS artifact to its recorded
    # `Ingestion.session_dir` (2026-09-26 rehydration design, section 5).
    # Written in one transaction with the rename that puts it there
    # (`archive/rehydrate.py::rehydrate_session`).
    # Key: (subject, session_datetime, rehydrated_at).
    -> pipeline.Session
    rehydrated_at : datetime
    ---
    bytes_written : bigint
    """


def activate(prefix: str = DEFAULT_PREFIX) -> None:
    """Bind these tables to `{prefix}archive`. Idempotent."""
    pipeline.activate(prefix=prefix)
    if not schema.is_activated():
        schema.activate(f"{prefix}archive", create_tables=True)
