"""`wlxsf nas`: what leaves the NAS once it is on two checked tapes, the
switch for it, and what a person lets go by hand (design spec
`2026-12-25-storage-and-tape-design.md`, section 7)."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from pathlib import Path

from wl_xsavefile.cli.tape import FAILED, NOT_CHECKED, OK, _share
from wl_xsavefile.schema import DEFAULT_PREFIX


def add_parser(subparsers, absolute_path: Callable[[str], Path]) -> None:
    nas = subparsers.add_parser("nas", help="what leaves the NAS once it is on two tapes")
    actions = nas.add_subparsers(dest="action", required=True)

    def action(name: str, summary: str, *, shares: bool = False):
        one = actions.add_parser(name, help=summary)
        one.add_argument("--prefix", default=DEFAULT_PREFIX)
        if shares:
            one.add_argument("--nas-root", type=absolute_path, default=None)
            one.add_argument("--nwb-share", type=_share, action="append", default=[], metavar="NAME=PATH",
                             help="where a share with published NWB files is mounted; once for each share")
        return one

    action("status", "whether anything leaves by itself, what leaves this week, and what is stuck", shares=True)
    action("leave", "one pass now, as the daemon makes it", shares=True)
    switched = action("switch", "let raw data leave the NAS by itself, or stop it")
    switched.add_argument("to", choices=("on", "off"))
    switched.add_argument("--confirm", default=None, help="`on`, typed again: from then on data is deleted from the NAS")
    released = action("release", "let one session go although one condition is not met")
    released.add_argument("subject")
    released.add_argument("session_datetime", type=datetime.datetime.fromisoformat,
                          help="the session's start, as ISO 8601")
    released.add_argument("--line", choices=("age", "timing", "nwb"), required=True)
    released.add_argument("--take-back", action="store_true", help="the condition counts again")


def _switch(args) -> int:
    from wl_xsavefile.tape import leaving
    from wl_xsavefile.tape.record import FOLDER, Record

    if args.to == "on":
        if args.confirm != "on":
            print("refused: from then on, raw data that is on two checked tapes is deleted from the NAS after a month "
                  "and a week on the list. Add `--confirm on`")
            return FAILED
        if not any(len([one for one in Record.read(args.prefix).live(row.pair) if one.kind != FOLDER]) >= 2
                   for row in Record.read(args.prefix).cartridges.values()):
            print("refused: there is no pair of real cartridges in the record. Folders that stand in for them do not "
                  "count")
            return FAILED
    leaving.switch("archive", args.to == "on", prefix=args.prefix)
    print("on: nothing leaves before it was listed for a week from now" if args.to == "on"
          else "off: nothing leaves the NAS")
    return OK


def _release(args) -> int:
    from wl_xsavefile.ingest.landing import to_naive_utc
    from wl_xsavefile.schema import archive
    from wl_xsavefile.tape import leaving
    from wl_xsavefile.tape.sources import archive_owner

    when = args.session_datetime if args.session_datetime.tzinfo is None else to_naive_utc(args.session_datetime)
    archive.activate(prefix=args.prefix)
    rows = (archive.ArchiveArtifact & {"subject": args.subject, "session_datetime": when}).to_dicts()
    if not rows:
        print(f"refused: no archive of {args.subject} @ {when} is recorded")
        return FAILED
    owner = archive_owner(rows[0])
    leaving.release(owner, rows[0]["manifest_digest"], args.line, released=not args.take_back, prefix=args.prefix)
    print(f"{owner}: `{args.line}` " + ("counts again" if args.take_back else "does not keep it any more"))
    return OK


def _print(heading: str, lines: list[str]) -> None:
    print(f"{heading}: {len(lines) or 'none'}")
    for line in lines:
        print(f"  {line}")


def run(args) -> int:
    from wl_xsavefile.tape import leaving

    if args.action == "switch":
        return _switch(args)
    if args.action == "release":
        return _release(args)
    since = leaving.on_since("archive", prefix=args.prefix)
    print(f"on since {since:%Y-%m-%d %H:%M}" if since else "off: nothing leaves the NAS")
    if args.nas_root is None:
        print("not checked: no --nas-root given")
        return NOT_CHECKED
    shares = dict(args.nwb_share)
    if args.action == "leave":
        done = leaving.leave(args.nas_root, shares, prefix=args.prefix)
        for heading, lines in (("removed", done.removed), ("new on the list", done.listed),
                               ("off the list", done.unlisted), ("problems", done.problems)):
            _print(heading, lines)
        return FAILED if done.problems else OK
    if reason := leaving.unreachable(args.nas_root, shares):
        print(f"not checked: {reason}")
        return NOT_CHECKED
    now = leaving.now_utc()
    facts = leaving.Facts.read(args.nas_root, shares, now, args.prefix)
    found, problems = leaving.standings(facts)
    _print("leaves this week" if since else "would leave this week", leaving.soon(found, now))
    _print("due, and not on the daemon's list yet", leaving.not_listed(found, facts))
    _print("stays though its time is over", leaving.stuck(found, now))
    _print("problems", problems)
    return FAILED if problems else OK
