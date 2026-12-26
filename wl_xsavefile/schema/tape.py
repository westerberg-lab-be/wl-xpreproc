# wl_xsavefile/schema/tape.py
"""Which cartridge holds what (design spec
`2026-12-25-storage-and-tape-design.md`, section 10).

**These rows outlive what they describe.** An archive made again deletes its
`ArchiveArtifact` row, and the version on the shelf is still on the shelf. So
a set names its owner in text, and nothing here is a foreign key into another
schema.

**No status column**, as in `schema/archive.py`: whether a set is safe is
computed from its copies, their checks and the cartridges' states
(`tape/record.py`).

**No person, and no sentence a person wrote.** Everything here goes on every
cartridge's index, and nobody can take it off again.
"""

from __future__ import annotations

import datajoint as dj

from wl_xsavefile.schema import DEFAULT_PREFIX, pipeline

schema = dj.Schema()


@schema
class Cartridge(dj.Manual):
    definition = """
    # One cartridge, by the label that is printed on it and written to it.
    # Key: (label).
    label : char(7)              # WL0001A
    ---
    pair : int unsigned          # both sides of a pair hold the same sets
    side : enum('A','B','C','D','E','F')   # C on: a replacement of either
    kind : varchar(16)           # the medium, as its maker names it: LTO-9
    capacity_bytes : bigint unsigned
    made_at : datetime(6)   # as on its label: tells two of one name apart
    ours : tinyint               # 0: entered by hand, not written by us
    """


@schema
class CartridgeChange(dj.Manual):
    definition = """
    # Each change of a cartridge's state or place. The latest is how it is.
    # Key: (label, changed_at).
    -> Cartridge
    changed_at : datetime(6)
    ---
    state : enum('open','full','lost','damaged','retired')
    place : enum('lab','offsite','elsewhere')
    reason : enum('made','no_room','moved','missing','found','unreadable','replaced','worn','measured')
    # What it takes in all, where it was found to take less than its maker
    # says; the latest that is given holds.
    usable_bytes = null : bigint unsigned
    # wl.works' id of the request; it keeps who asked and in what words.
    request_id = '' : varchar(64)
    """


@schema
class TapeSet(dj.Manual):
    definition = """
    # One version of what goes on tape together, and the pair it goes on. A
    # new version is a new set. The pair changes only when a side of it has
    # no room left for the set.
    # Key: (set_id).
    set_id : int unsigned auto_increment
    ---
    kind : enum('archive','kiosk_leftovers','nwb')
    # An archive: subject @ session_datetime. Leftovers: the kiosk session's
    # id. An NWB file: its activation's key, joined by slashes.
    owner : varchar(255)
    # Which version: its content, as `digest` has it. An NWB file changes
    # without a record when an annotation is appended to it.
    version : varchar(64)
    # blake3 over sorted (relative path, blake3) pairs, as
    # `archive/store.py::manifest_digest` works it out.
    digest : varchar(64)
    n_bytes : bigint unsigned
    n_files : int unsigned
    pair : int unsigned
    chosen_at : datetime
    unique index (kind, owner, version)
    """

    class File(dj.Part):
        definition = """
        # Key: (set_id, file_no). Not the path: MySQL calls `Notes.txt` and
        # `notes.txt` the same.
        -> master
        file_no : int unsigned       # in the order of the paths, from 1
        ---
        relative_path : varchar(512)
        n_bytes : bigint unsigned
        blake3 : char(64)
        """


@schema
class TapeCopy(dj.Manual):
    definition = """
    # An attempt to write a set to a cartridge, recorded before its first
    # byte, so that a run cut short leaves its number taken and its room
    # counted. It is a copy only by a good check.
    # Key: (set_id, label, attempt).
    -> TapeSet
    -> Cartridge
    attempt : tinyint unsigned
    ---
    begun_at : datetime
    folder : varchar(64)         # under sets/ on the cartridge
    """


@schema
class TapeCheck(dj.Manual):
    definition = """
    # Every file of a copy read back from the medium and compared. The
    # latest is the one that holds.
    # Key: (set_id, label, attempt, checked_at).
    -> TapeCopy
    checked_at : datetime(6)
    ---
    good : tinyint
    reason = '' : varchar(255)   # which file, and what was wrong with it
    """


@schema
class RestoreRequest(dj.Manual):
    definition = """
    # One set asked back from tape to its place on the NAS. Who asked is not
    # here: wl.works keeps that beside the id. On no cartridge.
    # Key: (request_id).
    request_id : varchar(64)     # wl.works' own, or cmd-<time> for the command
    ---
    asked_at : datetime(6)
    asked_by : enum('command','wl_works','job')
    kind : enum('archive','kiosk_leftovers','nwb')   # these three as in TapeSet
    owner : varchar(255)
    version : varchar(64)
    """


@schema
class RestoreEvent(dj.Manual):
    definition = """
    # What happened to a request. The latest is how it stands; without one it
    # waits for its cartridge.
    # Key: (request_id, happened_at).
    -> RestoreRequest
    happened_at : datetime(6)
    ---
    what : enum('begun','restored','waits','failed','withdrawn')
    code = '' : enum('','no_room','nas_failed','no_place','changed','overtaken')
    label = null : char(7)       # the cartridge it was read from
    keep_until = null : datetime # it stays on the NAS at least so long
    """


@schema
class NwbContent(dj.Manual):
    definition = """
    # What a published NWB file and its description last held, so that a run
    # reads only the ones that were touched since. A convenience: it is on no
    # cartridge, and an empty table costs one reading of each file.
    # Key: (owner).
    owner : varchar(255)         # as in TapeSet
    ---
    signature : varchar(255)     # both files' size, inode and time of change
    digest : char(64)
    """


# What leaves the NAS (section 7 of the design). Only a session's raw archive
# does; video comes with its own kinds.
_LEAVES = "enum('archive')"


@schema
class NasSwitch(dj.Manual):
    definition = f"""
    # Whether this kind of data may leave the NAS by itself. The latest holds,
    # and no row is off: a record that was lost and read back never deletes.
    # Key: (kind, changed_at).
    kind : {_LEAVES}
    changed_at : datetime(6)
    ---
    is_on : tinyint
    reason : enum('person','rebuilt')
    """


@schema
class NasListing(dj.Manual):
    definition = f"""
    # When a set was put on the list of what leaves within the week, and when
    # it was taken off again because a condition was no longer met.
    # Key: (kind, owner, version, happened_at).
    kind : {_LEAVES}
    owner : varchar(255)         # these two as in TapeSet
    version : varchar(64)
    happened_at : datetime(6)
    ---
    listed : tinyint
    """


@schema
class NasRefusal(dj.Manual):
    definition = f"""
    # When a set was due, and the removal itself refused it: its files are not
    # what is on tape, or something lies in the way. It is tried again a day
    # later, and the daily report names it. A new listing makes it history.
    # Key: (kind, owner, version, happened_at).
    kind : {_LEAVES}
    owner : varchar(255)
    version : varchar(64)
    happened_at : datetime(6)
    ---
    reason : varchar(1000)
    """


@schema
class NasRelease(dj.Manual):
    definition = f"""
    # A person let this version go although one condition is not met. The
    # latest of each condition holds. Who and why is with wl.works, by the id.
    # Key: (kind, owner, version, line, happened_at).
    kind : {_LEAVES}
    owner : varchar(255)
    version : varchar(64)
    line : enum('age','timing','nwb')
    happened_at : datetime(6)
    ---
    released : tinyint           # 0: taken back
    request_id = '' : varchar(64)
    """


@schema
class NasRemoval(dj.Manual):
    definition = f"""
    # What left the NAS, and when. A history: what was restored leaves again.
    # Key: (kind, owner, version, happened_at).
    kind : {_LEAVES}
    owner : varchar(255)
    version : varchar(64)
    happened_at : datetime(6)
    ---
    n_bytes : bigint unsigned
    released = '' : varchar(64)  # the conditions a person let go; '': none
    """


def activate(prefix: str = DEFAULT_PREFIX) -> None:
    """Bind these tables to `{prefix}tape`. Idempotent."""
    pipeline.activate(prefix=prefix)
    if not schema.is_activated():
        schema.activate(f"{prefix}tape", create_tables=True)
