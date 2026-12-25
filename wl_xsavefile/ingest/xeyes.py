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

from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM
from wl_xsavefile.eye.xeyes import (
    READ_VERSIONS,
    RECORDING_NAME,
    RECORDINGS_FORMAT,
    Note,
    XeyesUnreadable,
    open_recording,
)

RECORDINGS_FILENAME = "recordings.json"

# What `recordings.json` calls a recording (wl-xeyes' `docs/contracts/xeyes-files.md`, "`recordings.json`").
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
    """The checks of spec section 6, on `<session>/xeyes`. Never raises for what the folder holds.

    - `recordings.json` is there, in the format `xeyes-recordings` at a version this code reads;
    - each recording's `state` is `whole`, `missing` or `empty`; a `missing` or `empty` one is noted;
    - each `whole` recording's folder has a `live.json` this code reads;
    - `session` in `recordings.json` and each `live.json` is `session_id`, or null, which is noted once per
      recording (`recordings.json`'s null adds none: it is null whenever its recordings name none).
    - every numbered folder holding a `live.json` is one `recordings.json` calls `whole`, so each folder a later
      stage reads (`eye.xeyes.read_xeyes`) has had its version and its session checked here;
    - a fault of the disk (a file that cannot be looked at) refuses as unreadable, never raises.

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
    listed: dict[int, str] = {}
    for entry in recordings:
        number = entry.get("number") if isinstance(entry, dict) else None
        if not RECORDING_NAME.fullmatch(str(number)):
            return _unreadable(f"{RECORDINGS_FILENAME}: a recording numbered {number!r}")
        where = f"recording {number}"
        state = entry.get("state")
        if state not in STATES:
            return _unreadable(
                f"{RECORDINGS_FILENAME}: {where}: state {state!r}, not {', '.join(STATES[:-1])} or {STATES[-1]}")
        listed[int(str(number))] = state
        if state != WHOLE:
            why = entry.get("why") or "no reason given"
            notes.append(Note(f"recording_{state}", where, f"{RECORDINGS_FILENAME}: {where} is {state}: {why}"))
            continue
        try:
            has_live_json = (xeyes_dir / str(number) / "live.json").is_file()
            recording = open_recording(xeyes_dir / str(number)) if has_live_json else None
        except (XeyesUnreadable, OSError) as e:
            return _unreadable(f"{number}: {e}" if isinstance(e, OSError) else str(e))
        if recording is None:
            return _unreadable(f"{RECORDINGS_FILENAME} calls {where} whole, and its folder has no live.json")
        if refusal := _session_refusal(f"{number}/live.json", recording.session, session_id):
            return refusal, []
        if recording.session is None:
            notes.append(Note("session_null", where,
                              f"{number}/live.json names no session: a recording started by hand, taken as this one"))

    # Every folder a later stage reads (`eye.xeyes.read_xeyes`: each numbered folder with a `live.json`) must be
    # one checked above, so its version and its session are known.
    try:
        unchecked = sorted(
            (int(folder.name) for folder in xeyes_dir.iterdir()
             if RECORDING_NAME.fullmatch(folder.name) and (folder / "live.json").is_file()
             and listed.get(int(folder.name)) != WHOLE),
        )
    except OSError as e:
        return _unreadable(f"the folder cannot be listed: {e}")
    if unchecked:
        number = unchecked[0]
        state = listed.get(number)
        said = f"calls recording {number} {state}" if state else f"does not list recording {number}"
        return _unreadable(f"{number}/ holds a live.json, and {RECORDINGS_FILENAME} {said}")
    return None, notes


def _whole_row_bytes(folder: Path) -> int:
    """The bytes of one row, as `live.json` says; 1 where it cannot say, so any byte counts."""
    try:
        size = json.loads((folder / "live.json").read_text(encoding="utf-8"))["rows"]["bytes"]
    except (OSError, ValueError, TypeError, KeyError):
        return 1
    return size if isinstance(size, int) and not isinstance(size, bool) and size > 0 else 1


# What a path that is not there raises. Any other OSError means the disk could not say.
_NOT_THERE = (FileNotFoundError, NotADirectoryError)


def _listing(folder: Path) -> list[Path] | None:
    """`folder`'s entries; empty when it is not there; None when it is there and cannot be listed."""
    try:
        return list(folder.iterdir())
    except _NOT_THERE:
        return []
    except OSError:
        return None


def has_eye_data(session_dir: Path, system: str) -> bool:
    """Whether `session_dir` holds data from the eye tracker `system` (spec section 5). Never raises.

    - **xeyes:** some `xeyes/<n>/live.bin` holds at least one whole row. A recording whose `live.json` cannot be read
      counts with any byte, so a folder this code cannot read is still a second tracker, and still checked.
    - **OpenIris:** `find_recordings` finds a recording.

    **What cannot be told counts as data.** Only a folder or file that is not there is no data. Any other fault (a
    folder that cannot be listed, a `live.bin` that cannot be looked at, a network share's blip) answers True, so
    the session is judged: refused as `two_eye_trackers`, or by `check_xeyes` as `xeyes_unreadable`. Answering
    False would land an xeyes session as OpenIris's or with no eye record, for good, since a landed session is
    never looked at again (`ingest/discover.py::_has_content` rules the same way). Only a `system` that is no eye
    tracker raises, a caller's mistake."""
    session_dir = Path(session_dir)
    if system == XEYES_SYSTEM:
        entries = _listing(session_dir / XEYES_SYSTEM)
        if entries is None:
            return True
        for folder in entries:
            if not RECORDING_NAME.fullmatch(folder.name):
                continue
            try:
                if not folder.is_dir():
                    continue
                size = (folder / "live.bin").stat().st_size
            except _NOT_THERE:
                continue
            except OSError:
                return True
            if size and size >= _whole_row_bytes(folder):
                return True
        return False
    if system == OPENIRIS_SYSTEM:
        # Imported here: the timebase package imports the eye readers, which nothing landing needs until now.
        from wl_xsavefile.timebase.extract import find_recordings

        directory = session_dir / OPENIRIS_SYSTEM
        # Listed first: `find_recordings` globs, and a glob over a folder it cannot list finds nothing, silently.
        entries = _listing(directory)
        if entries is None:
            return True
        if not entries:
            return False
        try:
            return bool(find_recordings(OPENIRIS_SYSTEM, directory))
        except _NOT_THERE:
            return False
        except OSError:
            return True
    raise ValueError(f"not an eye tracker: {system!r}")
