"""What an eye waiver covers (design spec `2026-12-23-eye-waiver-design.md`).

A refused eye recording holds its session (the requester's ruling), and a
person can waive it by `wlxsf waive-eye` (`ingest/waive_eye.py`), which stores
`ingest.EyeWaiver`. This module says what a session's eye faults are, in one
shape, and which of them a stored waiver covers.

- **The eye trackers' rows alone.** `piece_faults` drops every other system's,
  so no caller can excuse one by mistake (ruling W1).
- **In the same words alone.** A piece refused again for another reason is
  another fault, and holds the session until a person has seen it.
"""

from __future__ import annotations

import collections
from pathlib import Path
from typing import NamedTuple

from wl_xsavefile.contracts.paths import EYE_SYSTEMS, OPENIRIS_SYSTEM, XEYES_SYSTEM

PIECE_REFUSED = "piece_refused"          # wl-xeyes' reader refused the piece
TIMING_REJECTED = "timing_rejected"      # the piece could not be placed in session time
NO_RECORDING = "no_recording"            # the tracker recorded nothing
FOLDER_UNREADABLE = "folder_unreadable"  # landing cannot read wl-xeyes' folder
FAULTS = (PIECE_REFUSED, TIMING_REJECTED, NO_RECORDING, FOLDER_UNREADABLE)

NO_RECORDING_WORDS = "the eye tracker's folder holds no recording"
TRACKERS = {OPENIRIS_SYSTEM: "OpenIris", XEYES_SYSTEM: "wl-xeyes"}
# `ingest.EyeWaiver.words`, and `core.EyeRecordingNote.note_text`.
WORDS_MAX_LEN = 1024


class Fault(NamedTuple):
    """One eye fault, as `ingest.EyeWaiver` stores it. `piece` is a
    `core.RejectedSegment.file_path`, or empty for the whole tracker."""

    system: str
    piece: str
    fault: str
    words: str


def stored_words(words: str, session_dir: Path | str) -> str:
    """`words` without the session's own folder, which a disk fault names and
    the listing and the NWB file must not, cut to the column."""
    return words.replace(f"{session_dir}/", "").replace(str(session_dir), "")[:WORDS_MAX_LEN]


def piece_faults(rejected: list[dict], notes: list[dict]) -> list[Fault]:
    """The eye trackers' pieces among one session's `core.RejectedSegment`
    rows. A refused piece's words are its `core.EyeRecordingNote`'s; a piece
    rejected for its timing has only its stored reason."""
    from wl_xsavefile.timebase.segments import XEYES_REFUSED

    said = {(note["system"], note["note_where"]): note["note_text"] for note in notes
            if note["note_code"] == "piece_refused"}
    return sorted(
        Fault(row["system"], row["file_path"], PIECE_REFUSED,
              said.get((row["system"], row["file_path"]), row["reason"])) if row["reason"] == XEYES_REFUSED
        else Fault(row["system"], row["file_path"], TIMING_REJECTED, row["reason"])
        for row in rejected if row["system"] in EYE_SYSTEMS)


def _session(row: dict) -> dict:
    return {name: row[name] for name in ("subject", "session_datetime")}


def covered(session_key: dict, faults: list[Fault]) -> list[Fault]:
    """Those of `faults` a stored waiver of the session covers."""
    from wl_xsavefile.schema import ingest

    stored = {Fault(*(row[name] for name in Fault._fields))
              for row in (ingest.EyeWaiver & _session(session_key)).to_dicts()}
    return [fault for fault in faults if fault in stored]


def folder_waived(session_key: dict, session_dir: Path, words: str) -> bool:
    """Whether a person waived wl-xeyes' folder in the words landing now
    refuses it in, so the session may land without it."""
    fault = Fault(XEYES_SYSTEM, "", FOLDER_UNREADABLE, stored_words(words, session_dir))
    return bool(covered(session_key, [fault]))


def folder_refusal(session_key: dict, session_dir: Path) -> str | None:
    """Why wl-xeyes' folder is refused now, for a session a person waived it
    in, whatever the words then were; None for every other session, whose
    folder is then never looked at. Each stage that reads the folder reads a
    waived one as no data: a piece in it that could be read alone is not used."""
    from wl_xsavefile.ingest.xeyes import check_xeyes
    from wl_xsavefile.schema import ingest

    if not len(ingest.EyeWaiver & _session(session_key) & {"system": XEYES_SYSTEM, "fault": FOLDER_UNREADABLE}):
        return None
    session_dir = Path(session_dir)
    refusal, _notes = check_xeyes(session_dir / XEYES_SYSTEM, session_dir.name)
    return None if refusal is None else stored_words(refusal.words, session_dir)


def in_force(keys: list[dict]) -> dict[tuple, list[dict]]:
    """The waivers of `keys`' sessions that cover something stored now, by
    `(subject, session_datetime)`: `ingest.EyeWaiver` rows, one for each fault.
    Read from the database and never the disk, so freeing a session's files
    changes nothing the listing says of it."""
    from wl_xsavefile.schema import core, ingest, timebase

    keys = [_session(key) for key in keys]
    waivers = collections.defaultdict(list)
    for row in (ingest.EyeWaiver & keys).to_dicts(order_by=("system", "piece", "recorded_at")) if keys else []:
        waivers[(row["subject"], row["session_datetime"])].append(row)
    found = {}
    for (subject, session_datetime), rows in waivers.items():
        key = {"subject": subject, "session_datetime": session_datetime}
        pieces = set(piece_faults((core.RejectedSegment & key).to_dicts(), (core.EyeRecordingNote & key).to_dicts()))
        silent = set((timebase.SystemTimebase & key & {"fit_status": "no_recording"}).to_arrays("system").tolist())
        current = {}
        for row in rows:
            fault = Fault(*(row[name] for name in Fault._fields))
            if fault in pieces or (not fault.piece and fault.system in silent):
                current.setdefault(fault, row)
        if current:
            found[(subject, session_datetime)] = list(current.values())
    return found


def description_sentence(rows: list[dict], *, placed: bool) -> str:
    """What the NWB file's description says of the waivers in force, `rows`:
    "refused" only where something was, and "no eye data" only where no eye
    piece is `placed`. Empty with no waiver."""
    if not rows:
        return ""
    refused = any(row["fault"] != NO_RECORDING for row in rows)
    if placed:
        what = "Part of the eye recording was refused" if refused else "One eye tracker recorded nothing"
        return f" {what} and a person waived it: the notes name it."
    what = "The eye recording was refused" if refused else "The eye tracker recorded nothing"
    return f" {what} and a person waived it, so the file has no eye data."


def left_out(row: dict) -> str:
    """One `ingest.EyeWaiver` row in words, for the listing and the NWB file:
    what is left out, why it was refused, and that a person waived it and
    when. Never who, nor their reason: both leave the lab."""
    what = f"piece {row['piece']}" if row["piece"] else "recording"
    why = f"rejected for its timing, {row['words']}" if row["fault"] == TIMING_REJECTED else row["words"]
    return (f"{TRACKERS[row['system']]} {what} is left out: {why}; a person waived it on "
            f"{row['recorded_at']:%Y-%m-%d}")
