"""What leaves the NAS once it is on two checked tapes, and what keeps it
(design spec `2026-12-25-storage-and-tape-design.md`, section 7).

**Off until a person switches it on**, and off again after a rebuild of the
record: with no row, nothing is ever removed.
"""

from __future__ import annotations

import datetime
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from wl_xsavefile.schema import DEFAULT_PREFIX
from wl_xsavefile.tape.record import Record
from wl_xsavefile.tape.run import _tables, now_utc
from wl_xsavefile.tape.write import cause

KINDS = ("archive",)
# The conditions a person can let go, for one version of one session.
RELEASABLE = ("age", "timing", "nwb")
# Those that only time meets.
TIMED = ("age", "kept", "listed")
MONTH = datetime.timedelta(days=30)
WEEK = datetime.timedelta(days=7)
PER_PASS = 5
#: How long one that was refused is left alone.
RETRY = datetime.timedelta(days=1)


def _after(rows: list[dict], name: str) -> datetime.datetime:
    """Now, but after the latest of these: the latest is what holds, also
    when the clock was set back."""
    return max([now_utc(), *(row[name] + datetime.timedelta(microseconds=1) for row in rows)])


def switch(kind: str, on: bool, *, reason: str = "person", prefix: str = DEFAULT_PREFIX) -> None:
    """Let this kind of data leave by itself, or stop it."""
    table = _tables(prefix).NasSwitch
    table.insert1({"kind": kind, "changed_at": _after((table & {"kind": kind}).to_dicts(), "changed_at"),
                   "is_on": on, "reason": reason})


def on_since(kind: str, *, prefix: str = DEFAULT_PREFIX) -> datetime.datetime | None:
    """Since when it is on without a break, None while it is off."""
    since = None
    for row in (_tables(prefix).NasSwitch & {"kind": kind}).to_dicts(order_by="changed_at"):
        since = (since or row["changed_at"]) if row["is_on"] else None
    return since


def release(owner: str, version: str, line: str, *, released: bool = True, request_id: str = "",
            prefix: str = DEFAULT_PREFIX) -> None:
    """Let one condition go for this version, or take that back."""
    if line not in RELEASABLE:
        raise ValueError(f"{line!r} cannot be released: only {', '.join(RELEASABLE)}")
    table, of = _tables(prefix).NasRelease, {"kind": "archive", "owner": owner, "version": version, "line": line}
    table.insert1({**of, "happened_at": _after((table & of).to_dicts(), "happened_at"), "released": released,
                   "request_id": request_id})


@dataclass(frozen=True, slots=True)
class Line:
    """One condition. `known` is False where the fact could not be looked at:
    then it is not met, and nothing is concluded from it either."""

    name: str
    met: bool
    detail: str = ""
    known: bool = True
    from_: datetime.datetime | None = None  # when time alone will meet it


@dataclass(frozen=True, slots=True)
class Leaving:
    """How one archive stands: every condition, met or not."""

    key: dict
    owner: str
    version: str
    lines: tuple[Line, ...]
    released: frozenset[str]
    refused: tuple[datetime.datetime, str] | None = None  # the last removal tried since it was listed

    @property
    def blocks(self) -> list[Line]:
        return [line for line in self.lines if not line.met and line.name not in self.released]

    @property
    def leaves_on(self) -> datetime.datetime | None:
        """The day it will leave, None while more than time keeps it."""
        days = [line.from_ if line.name in TIMED else None for line in self.blocks]
        return None if None in days else max(days, default=datetime.datetime.min)

    def is_due(self, now: datetime.datetime) -> bool:
        """Whether it belongs on the list: only time keeps it, a week at most."""
        return self.leaves_on is not None and self.leaves_on <= now + WEEK


@dataclass
class Facts:
    """What is the same for every archive of one pass, read once."""

    nas_root: Path
    nwb_shares: dict[str, Path]
    now: datetime.datetime
    prefix: str
    record: Record
    freed: set[tuple]
    kiosk_dirs: dict[tuple, str]
    kiosk_freed: set[str]
    wanted: set[tuple[str, str, str]]
    # The latest of each, by (owner, version).
    keep_until: dict[tuple[str, str], datetime.datetime] = field(default_factory=dict)
    restored_at: dict[tuple[str, str], datetime.datetime] = field(default_factory=dict)
    removed_at: dict[tuple[str, str], datetime.datetime] = field(default_factory=dict)
    listed_at: dict[tuple[str, str], datetime.datetime] = field(default_factory=dict)
    released: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    refused: dict[tuple[str, str], tuple[datetime.datetime, str]] = field(default_factory=dict)
    session_dirs: dict[tuple, str] = field(default_factory=dict)
    on_since: datetime.datetime | None = None

    @classmethod
    def read(cls, nas_root: Path, nwb_shares: dict[str, Path], now: datetime.datetime, prefix: str) -> Facts:
        from wl_xsavefile.archive.scratch import currently_freed
        from wl_xsavefile.schema import archive, ingest
        from wl_xsavefile.tape.restore import open_requests

        tape, record = _tables(prefix), Record.read(prefix)
        archive.activate(prefix=prefix)
        ingest.activate(prefix=prefix)
        facts = cls(
            nas_root, nwb_shares, now, prefix, record,
            freed={(row["subject"], row["session_datetime"]) for row in currently_freed(prefix=prefix)},
            kiosk_dirs={(row["subject"], row["session_datetime"]): row["kiosk_dir"]
                        for row in ingest.KioskCopy.to_dicts()},
            kiosk_freed=set(archive.KioskReclamation.to_arrays("kiosk_dir").tolist()),
            wanted={one.key for one in open_requests(record, prefix=prefix)},
            session_dirs={(row["subject"], row["session_datetime"]): row["session_dir"]
                          for row in ingest.Ingestion.to_dicts()},
            on_since=on_since("archive", prefix=prefix))
        restored = (tape.RestoreRequest * tape.RestoreEvent & {"kind": "archive", "what": "restored"}).to_dicts()
        for row in sorted(restored, key=lambda row: row["happened_at"]):
            of = (row["owner"], row["version"])
            facts.restored_at[of] = row["happened_at"]
            facts.keep_until[of] = max(row["keep_until"], facts.keep_until.get(of, row["keep_until"]))
        for row in tape.NasRemoval.to_dicts(order_by="happened_at"):
            facts.removed_at[(row["owner"], row["version"])] = row["happened_at"]
        for row in tape.NasListing.to_dicts(order_by="happened_at"):
            of = (row["owner"], row["version"])
            facts.listed_at.pop(of, None)
            if row["listed"]:
                facts.listed_at[of] = row["happened_at"]
        for row in tape.NasRefusal.to_dicts(order_by="happened_at"):
            of = (row["owner"], row["version"])
            if of in facts.listed_at and row["happened_at"] >= facts.listed_at[of]:
                facts.refused[of] = (row["happened_at"], row["reason"])
        for row in tape.NasRelease.to_dicts(order_by="happened_at"):
            lines = facts.released.setdefault((row["owner"], row["version"]), set())
            (lines.add if row["released"] else lines.discard)(row["line"])
        return facts

    def has_left(self, owner: str, version: str) -> bool:
        """Whether it was removed and not put back since."""
        removed, restored = self.removed_at.get((owner, version)), self.restored_at.get((owner, version))
        return removed is not None and (restored is None or restored < removed)


def _on_nas(row: dict, facts: Facts) -> Line:
    from wl_xsavefile.archive.scratch import RECLAIMING, staging_dir
    from wl_xsavefile.archive.stage import SENTINEL_NAME

    root = facts.nas_root / row["archive_path"]
    if (root / SENTINEL_NAME).is_file():
        return Line("on_nas", True)
    # The power can go between the move and the record of it.
    left = staging_dir(root, RECLAIMING)
    return Line("on_nas", False, "its finished archive is not on the NAS" + (
        f"; a removal that was cut short left it as {left}" if os.path.lexists(left) else ""))


def _scratch_freed(who: tuple, facts: Facts) -> Line:
    from wl_xsavefile.archive.scratch import REHYDRATING, staging_dir

    detail, kiosk_dir, folder = "", facts.kiosk_dirs.get(who), facts.session_dirs.get(who)
    if who not in facts.freed:
        detail = "its copy on scratch is not freed yet"
    elif kiosk_dir is not None and kiosk_dir not in facts.kiosk_freed:
        detail = "its kiosk folder on scratch is not freed yet"
    elif folder and os.path.lexists(left := staging_dir(Path(folder), REHYDRATING)):
        detail = f"it is being put back on scratch, or that was cut short: {left}"
    return Line("scratch_freed", not detail, detail)


def _nwb(session: dict, published: tuple[bool, str], facts: Facts) -> Line:
    from wl_xsavefile.schema import core, request
    from wl_xsavefile.tape.sources import _nwb_files

    if not published[0]:
        return Line("nwb", False, published[1])
    keys = []
    for montage_id in ((core.Montage & session) - core.RetiredMontage).to_arrays("montage_id"):
        current = request.current_canonical({**session, "montage_id": int(montage_id)})
        keys.append({name: current[name] for name in request.Activation.primary_key})
    files, problems = _nwb_files(facts.nwb_shares, facts.prefix, keys)
    if problems:
        return Line("nwb", False, problems[0], known=False)
    if len(files) != len(keys):
        return Line("nwb", False, "a file of it is being corrected")
    missing = [one.source.owner for one in files if not facts.record.on_real_tape(*one.key)]
    return Line("nwb", not missing, f"not on two tapes as it is now: {', '.join(missing)}" if missing else "")


def _timed(name: str, from_: datetime.datetime, now: datetime.datetime, detail: str) -> Line:
    return Line(name, from_ <= now, "" if from_ <= now else f"{detail} {from_:%Y-%m-%d}", from_=from_)


def assess(row: dict, facts: Facts) -> Leaving:
    """Every condition for one `ArchiveArtifact` row, worked out now."""
    from wl_xsavefile.archive.reclaim import reclaim_conditions
    from wl_xsavefile.tape.sources import archive_owner

    session = {name: row[name] for name in ("subject", "session_datetime")}
    who, owner, version = tuple(session.values()), archive_owner(row), row["manifest_digest"]
    of, now = (owner, version), facts.now
    lines: list[Line] = []

    def look(name: str, work: Callable[[], Line]) -> None:
        # An error is a condition not met, and never an answer.
        try:
            lines.append(work())
        except OSError as error:
            lines.append(Line(name, False, f"cannot be looked at: {cause(error)}", known=False))

    look("on_nas", lambda: _on_nas(row, facts))
    on_tape = facts.record.on_real_tape("archive", owner, version)
    lines.append(Line("on_tape", on_tape, "" if on_tape else "not on two checked tapes in a good state"))
    look("scratch_freed", lambda: _scratch_freed(who, facts))
    # These four are asked as they are for scratch; the count of files is for
    # a condition that is not among them.
    held = {one.name: one for one in reclaim_conditions(session, 1, prefix=facts.prefix).conditions}
    for name, asked in (("timing_resolved", "timing_resolved"), ("timing", "not_tier_d")):
        lines.append(Line(name, held[asked].passed, held[asked].detail))
    published = held["canonical_nwb_present"]
    look("nwb", lambda: _nwb(session, (published.passed, published.detail), facts))
    lines.append(Line("no_hold", held["no_hold"].passed, held["no_hold"].detail))
    wanted = ("archive", owner, version) in facts.wanted
    lines.append(Line("not_wanted", not wanted, "it was asked for, and that request is open" if wanted else ""))
    lines.append(_timed("age", row["session_datetime"] + MONTH, now, "a month old on"))
    kept = facts.keep_until.get(of)
    lines.append(_timed("kept", kept, now, "restored, and kept until") if kept else Line("kept", True))
    # Off counts as listed today: so the list can be read before switching on.
    since = max(facts.listed_at.get(of, now), facts.on_since or now)
    lines.append(_timed("listed", since + WEEK, now, "listed for a week on"))
    return Leaving(session, owner, version, tuple(lines), frozenset(facts.released.get(of, ())),
                   facts.refused.get(of))


@dataclass
class Pass:
    """What one pass did, a line each."""

    listed: list[str] = field(default_factory=list)
    unlisted: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def unreachable(nas_root: Path, nwb_shares: dict[str, Path]) -> str | None:
    """Why nothing can be concluded now: a share that is not mounted looks
    like one with nothing on it."""
    from wl_xsavefile.archive.stage import share_unreachable
    from wl_xsavefile.nwb.publish import Share

    if reason := share_unreachable(nas_root):
        return reason
    return next((reason for name, mount in sorted(nwb_shares.items())
                 if (reason := Share("slow", mount, "", name).unreachable())), None)


def standings(facts: Facts) -> tuple[list[tuple[dict, Leaving]], list[str]]:
    """Every archive that has not left, the oldest recording first, and what
    could not be worked out."""
    from wl_xsavefile.archive.scratch import RECLAIMING, staging_dir
    from wl_xsavefile.schema import archive
    from wl_xsavefile.tape.sources import archive_owner

    out, problems = [], []
    for row in archive.ArchiveArtifact.to_dicts(order_by=["session_datetime", "subject"]):
        owner, version = archive_owner(row), row["manifest_digest"]
        try:
            if facts.has_left(owner, version) and not _on_nas(row, facts).met:
                left = staging_dir(facts.nas_root / row["archive_path"], RECLAIMING)
                if os.path.lexists(left):
                    problems.append(f"{owner}: it left, but its deletion was cut short: remove {left} by hand")
                continue
            found = assess(row, facts)
        except Exception as error:  # noqa: BLE001 -- one session never stops the others
            problems.append(f"{owner}: could not be judged, so it stays: {type(error).__name__}: {error}")
            continue
        out.append((row, found))
    return out, problems


def soon(found: list[tuple[dict, Leaving]], now: datetime.datetime) -> list[str]:
    """What leaves within the week, a line each, with its day."""
    return [f"{one.owner}: on {max(one.leaves_on, now):%Y-%m-%d}" for _, one in found
            if one.is_due(now) and one.refused is None]


def stuck(found: list[tuple[dict, Leaving]], now: datetime.datetime) -> list[str]:
    """What should have left a week ago or more and stays, with what keeps it."""
    out = []
    for row, one in found:
        reasons = [f"{line.name}: {line.detail}" for line in one.blocks if line.name not in TIMED]
        if reasons and now < row["session_datetime"] + MONTH + WEEK:
            continue
        if one.refused is not None:
            reasons.append(f"tried on {one.refused[0]:%Y-%m-%d} and refused: {one.refused[1]}")
        if reasons:
            out.append(f"{one.owner}: {'; '.join(reasons)}")
    return out


def not_listed(found: list[tuple[dict, Leaving]], facts: Facts) -> list[str]:
    """What is due while it is on, and the daemon has not put on its list."""
    return [] if facts.on_since is None else [
        one.owner for _, one in found if one.is_due(facts.now) and (one.owner, one.version) not in facts.listed_at]


def _left(prefix: str) -> list[tuple[dict, bool]]:
    """The `ArchiveArtifact` row of all that left the NAS, and whether it is
    on two good tapes now. Nothing on the NAS is looked at."""
    from wl_xsavefile.schema import archive
    from wl_xsavefile.tape.sources import archive_owner

    if not _tables(prefix).NasRemoval():
        return []
    archive.activate(prefix=prefix)
    facts = Facts.read(Path(), {}, now_utc(), prefix)
    return [(row, facts.record.on_real_tape("archive", *of))
            for row in archive.ArchiveArtifact.to_dicts(order_by=["subject", "session_datetime"])
            for of in [(archive_owner(row), row["manifest_digest"])] if facts.has_left(*of)]


def report_lines(at: datetime.datetime, nas_root: Path | None, nwb_shares: dict[str, Path], *,
                 prefix: str = DEFAULT_PREFIX) -> list[str]:
    """The daily report's section (`at` naive UTC)."""
    from wl_xsavefile.tape.sources import archive_owner

    tape, heading = _tables(prefix), "## Leaving the NAS"
    if not Record.read(prefix).cartridges:
        return [f"{heading} — off", "", "- nothing is on tape yet"]
    since = on_since("archive", prefix=prefix)
    lines = [f"{heading} — " + (f"on since {since:%Y-%m-%d}" if since else "off"), ""]
    left = (tape.NasRemoval & f"happened_at > '{at - datetime.timedelta(days=1)}'").to_dicts(order_by="happened_at")
    lines += [f"- left in the last 24 h: {row['owner']}, {row['n_bytes'] / 1e9:.1f} GB" for row in left]
    lines += [f"- **off the NAS, and on fewer than two good tapes:** {archive_owner(row)}. Copy its tape now: see "
              "`wlxsf tape status`" for row, good in _left(prefix) if not good]
    # Without the share of the NWB files most sessions would seem stuck.
    reason = ("no `--nas-root` or `--nwb-share` given to `wlxsf report`" if nas_root is None or not nwb_shares
              else unreachable(nas_root, nwb_shares))
    if reason:
        return [*lines, f"- what leaves this week, and what is stuck: not checked: {reason}"]
    facts = Facts.read(nas_root, nwb_shares, at, prefix)
    found, problems = standings(facts)
    lines += [f"- {'leaves' if since else 'would leave'}: {line}" for line in soon(found, at)]
    lines += [f"- due, and not on the list yet, so its week has not begun: {owner}. Does the daemon run, with these "
              "shares?" for owner in not_listed(found, facts)]
    lines += [f"- stays though its time is over: {line}" for line in stuck(found, at)]
    lines += [f"- problem: {line}" for line in problems]
    return lines if len(lines) > 2 else [*lines, "- nothing this week"]


def on_tape_only(*, prefix: str = DEFAULT_PREFIX) -> list[dict]:
    """The `ArchiveArtifact` rows of what left the NAS and is on two good
    tapes: as safe as an archive that is still there."""
    return [row for row, good in _left(prefix) if good]


def _list(found: Leaving, listed: bool, now: datetime.datetime, prefix: str) -> None:
    table = _tables(prefix).NasListing
    of = {"kind": "archive", "owner": found.owner, "version": found.version}
    latest = max((row["happened_at"] for row in (table & of).to_dicts()), default=None)
    moment = now if latest is None else max(now, latest + datetime.timedelta(microseconds=1))
    table.insert1({**of, "happened_at": moment, "listed": listed})


class _Stays(Exception):
    """It is not removed. The text says why."""


def _files(root: Path) -> list[tuple]:
    """What is there, without reading it."""
    return sorted((str(path.relative_to(root)), stat.st_size, stat.st_ino, stat.st_mtime_ns)
                  for path in root.rglob("*") if path.is_file() for stat in [path.stat()])


def _remove(row: dict, nas_root: Path, nwb_shares: dict[str, Path], now: datetime.datetime, prefix: str) -> int:
    """Take one archive off the NAS. Raises `_Stays`, or `Refused`, before
    anything is changed. Returns the bytes freed."""
    from wl_xsavefile.archive.proof import prove_artifact
    from wl_xsavefile.archive.scratch import refuse_leftovers, remove_through_staging
    from wl_xsavefile.schema import archive

    root, session = nas_root / row["archive_path"], {name: row[name] for name in ("subject", "session_datetime")}

    def judged() -> tuple[Leaving, Facts]:
        # The archive's own row too: one made again meanwhile has another.
        rows = (archive.ArchiveArtifact & session).to_dicts()
        if rows != [row]:
            raise _Stays("it was archived again meanwhile")
        facts = Facts.read(nas_root, nwb_shares, now, prefix)
        found = assess(row, facts)
        if found.blocks:
            raise _Stays("; ".join(f"{line.name}: {line.detail}" for line in found.blocks))
        return found, facts

    judged()
    # Its own folder inside the share, and no way out of it.
    if root.is_symlink() or nas_root.resolve() not in root.resolve().parents or not row["archive_path"].strip("./"):
        raise _Stays(f"{row['archive_path']!r} is no folder of its own on the share")
    refuse_leftovers(root)
    seen = _files(root)
    # The very version that is on tape: what is recorded is the tapes'
    # digest too, and the archive was rebuilt to the rig's when it was made.
    proof = prove_artifact(root, row["manifest_digest"], None)
    if not proof.passed:
        raise _Stays(proof.reason)
    n_bytes = sum(size for _, size, *_ in seen)

    def record() -> None:
        # Reading it can take an hour: everything once more, directly before.
        # The database last, since listing the files can take long too.
        if _files(root) != seen:
            raise _Stays("its files changed while they were read")
        found, facts = judged()
        before = facts.restored_at.get((found.owner, found.version))
        moment = _after([{"at": before}] if before else [], "at")
        # Off the list too: when it is restored and due again, a new week begins.
        _list(found, False, now, prefix)
        _tables(prefix).NasRemoval.insert1({
            "kind": "archive", "owner": found.owner, "version": found.version, "happened_at": moment,
            "n_bytes": n_bytes, "released": ",".join(
                line.name for line in found.lines if not line.met and line.name in found.released)})

    remove_through_staging(root, record)
    return n_bytes


def leave(nas_root: Path, nwb_shares: dict[str, Path], *, now: datetime.datetime | None = None,
          limit: int = PER_PASS, prefix: str = DEFAULT_PREFIX) -> Pass:
    """One pass: put on the list what leaves within the week, take off it what
    does not any more, and remove what was on it for a week, trying at most
    `limit`: each is read whole first. One refused is left alone for a day."""
    from wl_xsavefile.archive.scratch import Refused

    done, now = Pass(), now or now_utc()
    if not Record.read(prefix).cartridges:
        return done  # nothing is on tape, so nothing can leave
    if reason := unreachable(nas_root, nwb_shares):
        done.problems.append(f"{reason}; nothing was listed or removed")
        return done
    facts = Facts.read(nas_root, nwb_shares, now, prefix)
    found, done.problems = standings(facts)
    # A share that went away meanwhile makes everything look as if it were gone.
    if reason := unreachable(nas_root, nwb_shares):
        done.problems.append(f"{reason}; nothing was listed or removed")
        return done
    ready = []
    for row, one in found:
        listed = (one.owner, one.version) in facts.listed_at
        if one.is_due(now):
            if not listed:
                _list(one, True, now, prefix)
                done.listed.append(one.owner)
            elif not one.blocks and (one.refused is None or one.refused[0] + RETRY <= now):
                ready.append((row, one))
        elif listed and (one.leaves_on is not None
                         or any(line.known and line.name not in TIMED for line in one.blocks)):
            _list(one, False, now, prefix)
            done.unlisted.append(f"{one.owner}: {', '.join(line.name for line in one.blocks)}")
    for row, one in ready[:limit]:
        try:
            freed = _remove(row, nas_root, nwb_shares, now, prefix)
        except Exception as error:  # noqa: BLE001 -- one session never stops the others
            reason = str(error) if isinstance(error, (_Stays, Refused)) else f"{type(error).__name__}: {error}"
            done.problems.append(f"{one.owner}: stays: {reason}")
            _tables(prefix).NasRefusal.insert1(
                {"kind": "archive", "owner": one.owner, "version": one.version, "happened_at": now,
                 "reason": reason[:1000]}, skip_duplicates=True)
        else:
            done.removed.append(f"{one.owner}: {freed / 1e9:.1f} GB")
    return done
