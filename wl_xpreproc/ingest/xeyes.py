"""A session's `xeyes/` folder, checked before the session lands, and the one rule for which eye tracker it has.

Design spec 2026-12-19-xeyes-reader-design.md sections 5 and 6. wl-xeyes' format document is cited `X:<line>`.

- **`check_xeyes`** reads `recordings.json` and each `whole` recording's `live.json`, never `live.bin`'s rows: a
  12-hour recording is 19 GB, and landing must not read it. A folder it cannot read, or one that names another
  session, gives a `Refusal`, which quarantines the session with the reason and its words. What is noted, never
  refused, comes back as `Note`s, stored as `core.EyeRecordingNote` rows.
- **`has_eye_data`** is the one rule for which tracker a session has. It reads files only, never
  `core.AcquisitionSystem`: an `xeyes/` folder that holds nothing but `recordings.json` still gets a row there,
  and is still no eye record.

This module reads files and knows nothing of the database.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import NamedTuple

from wl_xpreproc.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM
from wl_xpreproc.eye.xeyes import (
    READ_VERSIONS,
    RECORDING_NAME,
    RECORDINGS_FORMAT,
    Note,
    XeyesUnreadable,
    open_recording,
)

RECORDINGS_FILENAME = "recordings.json"

# What `recordings.json` calls a recording (X:552-558).
WHOLE, MISSING, EMPTY = "whole", "missing", "empty"
STATES = (WHOLE, MISSING, EMPTY)

TWO_TRACKERS_WORDS = (
    "a session with data from both eye trackers: the pipeline cannot choose between two eye records"
)


class Refusal(NamedTuple):
    """Why a session's `xeyes/` folder is refused: a `Quarantine.reason`, and what failed in words."""

    reason: str
    words: str


def _unreadable(words: str) -> tuple[Refusal, list[Note]]:
    return Refusal("xeyes_unreadable", words), []


def _session_refusal(where: str, named: object, session_id: str) -> Refusal | None:
    """None when `named` is this session or null (a recording started by hand), else the mismatch."""
    if named is None or named == session_id:
        return None
    return Refusal("xeyes_session_mismatch", f"{where} names session {named!r}, not this session's {session_id!r}")


def check_xeyes(xeyes_dir: Path, session_id: str) -> tuple[Refusal | None, list[Note]]:
    """The four checks of spec section 6, on `<session>/xeyes`. Never raises for what the folder holds.

    - `recordings.json` is there, in the format `xeyes-recordings` at a version this code reads;
    - each recording's `state` is `whole`, `missing` or `empty`; a `missing` or `empty` one is noted;
    - each `whole` recording's folder has a `live.json` this code reads;
    - `session` in `recordings.json` and each `live.json` is `session_id`, or null, which is noted once per
      recording (`recordings.json`'s null adds none: it is null whenever its recordings name none, X:546).

    The first failure refuses, with no notes: a refused session lands nothing to note against."""
    xeyes_dir = Path(xeyes_dir)
    path = xeyes_dir / RECORDINGS_FILENAME
    try:
        about = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _unreadable(f"{RECORDINGS_FILENAME}: not there")
    except (OSError, ValueError) as e:
        return _unreadable(f"{RECORDINGS_FILENAME}: cannot be read: {e}")
    if not isinstance(about, dict):
        return _unreadable(f"{RECORDINGS_FILENAME}: not an object")
    if about.get("format") != RECORDINGS_FORMAT or about.get("version") not in READ_VERSIONS:
        return _unreadable(
            f"{RECORDINGS_FILENAME}: {about.get('format')!r} version {about.get('version')!r}, "
            f"not {RECORDINGS_FORMAT} version {', '.join(map(str, sorted(READ_VERSIONS)))}")
    if refusal := _session_refusal(RECORDINGS_FILENAME, about.get("session"), session_id):
        return refusal, []
    recordings = about.get("recordings")
    if not isinstance(recordings, list):
        return _unreadable(f"{RECORDINGS_FILENAME}: no list of recordings")

    notes: list[Note] = []
    for entry in recordings:
        number = entry.get("number") if isinstance(entry, dict) else None
        if not RECORDING_NAME.fullmatch(str(number)):
            return _unreadable(f"{RECORDINGS_FILENAME}: a recording numbered {number!r}")
        where = f"recording {number}"
        state = entry.get("state")
        if state not in STATES:
            return _unreadable(
                f"{RECORDINGS_FILENAME}: {where}: state {state!r}, not {', '.join(STATES[:-1])} or {STATES[-1]}")
        if state != WHOLE:
            why = entry.get("why") or "no reason given"
            notes.append(Note(f"recording_{state}", where, f"{RECORDINGS_FILENAME}: {where} is {state}: {why}"))
            continue
        if not (xeyes_dir / str(number) / "live.json").is_file():
            return _unreadable(f"{RECORDINGS_FILENAME} calls {where} whole, and its folder has no live.json")
        try:
            recording = open_recording(xeyes_dir / str(number))
        except XeyesUnreadable as e:
            return _unreadable(str(e))
        if refusal := _session_refusal(f"{number}/live.json", recording.session, session_id):
            return refusal, []
        if recording.session is None:
            notes.append(Note("session_null", where,
                              f"{number}/live.json names no session: a recording started by hand, taken as this one"))
    return None, notes


def _whole_row_bytes(folder: Path) -> int:
    """The bytes of one row, as `live.json` says; 1 where it cannot say, so any byte counts."""
    try:
        size = json.loads((folder / "live.json").read_text(encoding="utf-8"))["rows"]["bytes"]
    except (OSError, ValueError, TypeError, KeyError):
        return 1
    return size if isinstance(size, int) and not isinstance(size, bool) and size > 0 else 1


def has_eye_data(session_dir: Path, system: str) -> bool:
    """Whether `session_dir` holds data from the eye tracker `system` (spec section 5). Never raises.

    - **xeyes:** some `xeyes/<n>/live.bin` holds at least one whole row. A recording whose `live.json` cannot be read
      counts with any byte, so a folder this code cannot read is still a second tracker, and still checked.
    - **OpenIris:** `find_recordings` finds a recording.

    A folder that cannot be listed holds no data that can be read, and is no tracker's. Only a `system` that is
    no eye tracker raises, a caller's mistake."""
    session_dir = Path(session_dir)
    if system == XEYES_SYSTEM:
        try:
            folders = [p for p in (session_dir / XEYES_SYSTEM).iterdir()
                       if RECORDING_NAME.fullmatch(p.name) and p.is_dir()]
        except OSError:
            return False
        for folder in folders:
            try:
                size = (folder / "live.bin").stat().st_size
            except OSError:
                continue
            if size and size >= _whole_row_bytes(folder):
                return True
        return False
    if system == OPENIRIS_SYSTEM:
        # Imported here: the timebase package imports the eye readers, which nothing landing needs until now.
        from wl_xpreproc.timebase.extract import find_recordings

        try:
            return bool(find_recordings(OPENIRIS_SYSTEM, session_dir / OPENIRIS_SYSTEM))
        except OSError:
            return False
    raise ValueError(f"not an eye tracker: {system!r}")
