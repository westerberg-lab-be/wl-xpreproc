"""`wlxsf tape`: label a pair of cartridges, write what waits, say how it
stands, and record what happened to a cartridge (design spec
`2026-12-25-storage-and-tape-design.md`, section 6).

Until the real drive (part 8 of that design) the only drive is a folder of
cartridge folders, `--drive-folder`, and `--cartridge` names the one that is
loaded.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import fcntl
from collections.abc import Callable
from pathlib import Path

from wl_xsavefile.schema import DEFAULT_PREFIX

STATES = ("open", "full", "lost", "damaged", "retired")
PLACES = ("lab", "offsite", "elsewhere")
REASONS = ("no_room", "moved", "missing", "found", "unreadable", "replaced", "worn")

OK, FAILED, NOT_CHECKED, WANTS_ANOTHER = 0, 1, 2, 3


def _share(text: str) -> tuple[str, Path]:
    name, sep, path = text.partition("=")
    if not (name and sep and Path(path).is_absolute()):
        raise argparse.ArgumentTypeError(f"{text!r}: give NAME=PATH, with an absolute path")
    return name, Path(path)


def add_parser(subparsers, absolute_path: Callable[[str], Path]) -> None:
    tape = subparsers.add_parser("tape", help="write, check and look up tape cartridges")
    actions = tape.add_subparsers(dest="action", required=True)

    def action(name: str, summary: str, *, drive: bool = False, nas: bool = False):
        one = actions.add_parser(name, help=summary)
        one.add_argument("--prefix", default=DEFAULT_PREFIX)
        if drive:
            one.add_argument("--drive-folder", type=absolute_path, required=True,
                             help="a folder of cartridge folders, standing in for a drive")
            one.add_argument("--capacity-bytes", type=int, required=True)
            one.add_argument("--cartridge", required=True, help="which folder is loaded")
        if nas:
            one.add_argument("--nas-root", type=absolute_path, default=None)
            one.add_argument("--nwb-share", type=_share, action="append", default=[], metavar="NAME=PATH",
                             help="where a share with published NWB files is mounted; once for each share")
        return one

    action("new-pair", "label the loaded blank cartridge as the next pair's A, or its B", drive=True)
    action("write", "write and check all that waits for the loaded cartridge", drive=True, nas=True)
    copied = action("copy", "make a new partner for a cartridge whose own is lost, one step for each loading", drive=True)
    copied.add_argument("label", help="the cartridge that is left, such as WL0001B")
    copied.add_argument("--staging", type=absolute_path, required=True,
                        help="a folder on a disk, through which the sessions pass from one cartridge to the other")
    action("check", "read every session on the loaded cartridge again", drive=True)
    action("rebuild", "read a lost record back from the loaded cartridge", drive=True)
    asked = action("ask", "ask for something on tape to be put back on the NAS")
    asked.add_argument("subject", nargs="?")
    asked.add_argument("session_datetime", nargs="?", type=datetime.datetime.fromisoformat,
                       help="the session's start, as ISO 8601")
    asked.add_argument("--kiosk", default=None, metavar="ID", help="a kiosk session's leftovers instead")
    asked.add_argument("--nwb", default=None, metavar="MONTAGE/ACTIVATION",
                       help="an NWB file of the session instead of its raw data, such as 0/0")
    withdrawn = action("withdraw", "end a request that is still open")
    withdrawn.add_argument("request_id", help="as `status` names it")
    action("restore", "put back on the NAS what was asked for and is on the loaded cartridge", drive=True, nas=True)
    action("status", "what waits, which cartridge to load, and every cartridge", nas=True)
    marked = action("mark", "record what happened to a cartridge")
    marked.add_argument("label")
    marked.add_argument("state", choices=STATES, nargs="?", default=None, help="its new state; without it, it stays")
    marked.add_argument("--reason", choices=REASONS, required=True)
    marked.add_argument("--place", choices=PLACES, default=None)


@contextlib.contextmanager
def _only_one(folder: Path):
    """One run at a time with this drive. Raises `BlockingIOError`."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".lock").open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _status(args) -> int:
    from wl_xsavefile.tape.record import Record
    from wl_xsavefile.tape.restore import DONE, KEEP_DAYS, states
    from wl_xsavefile.tape.run import now_utc, wants
    from wl_xsavefile.tape.sources import sources

    record = Record.read(args.prefix)
    for label, row in sorted(record.cartridges.items()):
        partner = "" if len(record.live(row.pair)) >= 2 else ", its pair has no two good cartridges"
        print(f"{label}: {row.state}, {row.place}, {max(record.room(label), 0) / 1e12:.2f} TB free{partner}")
    found = sources(args.nas_root, dict(args.nwb_share), prefix=args.prefix)
    if found is None:
        print("not checked: no --nas-root given, so what waits is not known")
        return NOT_CHECKED
    waiting, problems = found
    left = [one for one in waiting if not record.on_tape(*one.key)]
    print(f"{len(left)} of {len(waiting)} not on tape, {sum(one.n_bytes for one in left) / 1e12:.2f} TB")
    for problem in problems:
        print(f"problem: {problem}")
    short = record.short(one.key for one in waiting)
    here = {one.key for one in waiting}
    for row in short:
        held = ", ".join(sorted(record.copied_to(row.set_id))) or "none"
        nas = "" if row.key in here else ", and it was not found on the NAS"
        print(f"fewer than two good copies: {row.kind} {row.owner}, on {held}{nas}")
    asked = states(record, prefix=args.prefix)
    for one in asked:
        # What ended is shown for two weeks. A session with no copy left stays
        # until a person withdraws the request.
        ended = one.state in DONE and one.code != "no_copy"
        if not ended or (one.state != "withdrawn"
                         and one.changed_at >= now_utc() - datetime.timedelta(days=KEEP_DAYS)):
            print(f"asked for, as {one.request_id}: {one.key[0]} {one.key[1]}: "
                  + {"restoring": "begun and not finished,"}.get(one.state, one.state.replace("_", " "))
                  + (f" {one.label}" if one.state in ("waiting_for_cartridge", "restoring") else "")
                  + (f" ({one.code})" if one.code else "")
                  + (f", kept until {one.keep_until:%Y-%m-%d}" if one.keep_until else ""))
    wanted = wants(record, waiting, [one for one in asked if one.state not in DONE])
    print(f"next: {wanted}" if wanted else "next: nothing to load")
    if problems or any(row.key not in here for row in short):
        return FAILED
    return WANTS_ANOTHER if wanted else OK


def _ask(args) -> int:
    from wl_xsavefile.ingest.landing import to_naive_utc
    from wl_xsavefile.tape.record import Record
    from wl_xsavefile.tape.restore import NotOnTape, ask, states, version_on_tape

    if (args.kiosk is None) == (args.session_datetime is None) or (args.kiosk and args.nwb):
        print("refused: give a session's subject and start, or --kiosk")
        return FAILED
    if args.session_datetime is not None and args.session_datetime.tzinfo is not None:
        args.session_datetime = to_naive_utc(args.session_datetime)
    if args.kiosk:
        kind, owner = "kiosk_leftovers", args.kiosk
    elif args.nwb:
        kind, owner = "nwb", f"{args.subject}/{args.session_datetime.isoformat()}/{args.nwb}"
    else:
        kind, owner = "archive", f"{args.subject} @ {args.session_datetime:%Y-%m-%d %H:%M:%S}"
    try:
        request_id = ask(version_on_tape(kind, owner, prefix=args.prefix), prefix=args.prefix)
    except NotOnTape as error:
        print(f"refused: {error}")
        return FAILED
    (one,) = [one for one in states(Record.read(args.prefix), prefix=args.prefix) if one.request_id == request_id]
    print(f"asked, as {request_id}: it is on {one.label}, side {one.label[-1]}, place: {one.place}")
    return OK


def _rebuild(drive, prefix: str) -> int:
    from wl_xsavefile.tape.rebuild import Disagrees, rebuild

    try:
        found = rebuild(drive, prefix=prefix)
    except Disagrees as error:
        print(f"refused, and nothing was changed: {error}")
        return FAILED
    print(f"read {found.label}: {found.added} new row(s)")
    print(f"it knows nothing after {found.written_at}: mark again what was lost, damaged or retired since")
    if found.without_files:
        print(f"next: {len(found.without_files)} set(s) still lack their list of files: load "
              f"{', '.join(found.load_for_files)}")
    for subject, session, held_at, verdict in found.holds:
        print(f"on the cartridge, to be entered again by a person: {verdict} on {subject} {session}, of {held_at}")
    for release in found.releases:
        print(f"let go by a person, and in force again: {release}. Take it back if that was done since")
    return OK


def run(args) -> int:
    from wl_xsavefile.tape.cartridge import ForeignCartridge
    from wl_xsavefile.tape.drive import DriveError, FolderDrive
    from wl_xsavefile.tape.record import FOLDER
    from wl_xsavefile.tape.restore import restore_loaded, withdraw
    from wl_xsavefile.tape.run import WrongCartridge, check_loaded, mark, new_pair, replace_partner, write_loaded

    if args.action == "status":
        return _status(args)
    if args.action == "ask":
        return _ask(args)
    if args.action == "withdraw":
        try:
            withdraw(args.request_id, prefix=args.prefix)
        except ValueError as error:
            print(f"refused: {error}")
            return FAILED
        print(f"withdrawn: {args.request_id}")
        return OK
    if args.action == "restore" and args.nas_root is None:
        print("not checked: no --nas-root given, so nothing was restored")
        return NOT_CHECKED
    if args.action == "mark":
        if args.state is None and args.place is None:
            print("refused: give a new state, or --place, or both")
            return FAILED
        try:
            state = mark(args.label, args.state, args.reason, place=args.place, prefix=args.prefix)
        except ValueError as error:
            print(f"refused: {error}")
            return FAILED
        print(f"{args.label}: {state}" + (f", {args.place}" if args.place else ""))
        return OK
    try:
        with _only_one(args.drive_folder):
            drive = FolderDrive(args.drive_folder, args.capacity_bytes)
            drive.load(args.cartridge)
            try:
                if args.action == "new-pair":
                    label, wanted = new_pair(drive, FOLDER, prefix=args.prefix)
                    print(f"labelled {label}")
                    if wanted:
                        print(f"next: {wanted}")
                    return OK
                if args.action == "rebuild":
                    return _rebuild(drive, args.prefix)
                if args.action == "check":
                    result = check_loaded(drive, prefix=args.prefix)
                elif args.action == "restore":
                    result = restore_loaded(drive, args.nas_root, dict(args.nwb_share), prefix=args.prefix)
                elif args.action == "copy":
                    result = replace_partner(drive, args.label, args.staging, FOLDER, prefix=args.prefix)
                else:
                    result = write_loaded(drive, args.nas_root, dict(args.nwb_share), prefix=args.prefix)
            finally:
                drive.unmount()
    except BlockingIOError:
        print("another `wlxsf tape` is using this drive: try again when it is done")
        return FAILED
    except WrongCartridge as error:
        print(f"next: {error}")
        return WANTS_ANOTHER
    except (ForeignCartridge, DriveError) as error:
        print(f"refused: {error}")
        return FAILED
    except OSError as error:
        print(f"failed: {error}")
        return FAILED
    if result is None:
        print("not checked: no --nas-root given, so nothing was written")
        return NOT_CHECKED
    for line in result.written:
        print(line if args.action == "restore" else f"written and checked: {line}")
    for line in result.checked:
        print(f"read again, and whole: {line}")
    for line in result.failed:
        print(f"failed: {line}")
    if result.wants:
        print(f"next: {result.wants}")
    if result.failed:
        return FAILED
    return WANTS_ANOTHER if result.wants and not (result.written or result.checked) else OK
