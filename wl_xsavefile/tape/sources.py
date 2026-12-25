"""What the NAS holds that belongs on tape: verified archives, kiosk
folders' leftovers, and published NWB files, each at its present version
(design spec `2026-12-25-storage-and-tape-design.md`, section 6)."""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from pathlib import Path

from wl_xsavefile.schema import DEFAULT_PREFIX
from wl_xsavefile.tape.write import Source, cause, digest_of, entries_of


@dataclass(frozen=True, slots=True)
class Waiting:
    """One source, when it was recorded, and about how large it is."""

    source: Source
    recorded_at: datetime.datetime
    n_bytes: int

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.source.kind, self.source.owner, self.source.version)


def _sentinel_missing(root: Path) -> str | None:
    from wl_xsavefile.archive.stage import SENTINEL_NAME

    try:
        return None if (root / SENTINEL_NAME).is_file() else f"no completion sentinel in {root}"
    except OSError as error:
        return f"{root} cannot be read: {error.strerror}"


def _archive(kind: str, owner: str, row: dict, nas_root: Path, recorded_at: datetime.datetime) -> Waiting:
    from wl_xsavefile.archive.stage import SENTINEL_NAME

    root = nas_root / row["archive_path"]
    return Waiting(Source(kind=kind, owner=owner, version=row["manifest_digest"], root=root,
                          exclude=frozenset({SENTINEL_NAME}), digest=row["manifest_digest"],
                          proof=lambda: _sentinel_missing(root)), recorded_at, row["compressed_bytes"])


@dataclass(frozen=True, slots=True)
class Place:
    """Where a set belongs on the NAS."""

    root: Path  # the archive's own folder, or the folder a file lies in
    whole_folder: bool  # the set is all of `root`, and has a sentinel
    share_problem: str | None
    overtaken: bool = False  # another version belongs there now


def place_of(kind: str, owner: str, version: str, nas_root: Path, nwb_shares: dict[str, Path], *,
             prefix: str = DEFAULT_PREFIX) -> Place | None:
    """Where this set belongs, None when nothing is recorded there any more,
    or its share was not named."""
    from wl_xsavefile.archive.stage import share_unreachable
    from wl_xsavefile.nwb.publish import Share, key_of, placement_history
    from wl_xsavefile.schema import archive
    from wl_xsavefile.schema import nwb as nwb_schema

    archive.activate(prefix=prefix)
    if kind == "nwb":
        nwb_schema.activate(prefix=prefix)
        history = next((rows for name, rows in placement_history().items()
                        if "/".join(str(part) for part in name) == owner), None)
        if not history or history[-1]["share"] not in nwb_shares:
            return None
        last = history[-1]
        mount = nwb_shares[last["share"]]
        path = mount / last["path"]
        # A file that is there and as published, with other content than the
        # one asked for, was annotated since: that one is newer.
        problem = Share("slow", mount, last["host"], last["share"]).unreachable()
        if nwb_schema.NwbCorrecting & key_of(last):
            problem = "it is being corrected: the next run looks again"
        there = path.exists() and _nwb_proof(key_of(last), path) is None
        return Place(path.parent, False, problem,
                     overtaken=there and _present_digest(path) != version)
    if kind == "archive":
        rows = [row for row in archive.ArchiveArtifact.to_dicts() if archive_owner(row) == owner]
    else:
        rows = (archive.KioskLeftoverArtifact & {"kiosk_session": owner}).to_dicts()
    if not rows:
        return None
    return Place(nas_root / rows[0]["archive_path"], True, share_unreachable(nas_root),
                 overtaken=rows[0]["manifest_digest"] != version)


def archive_owner(row: dict) -> str:
    return f"{row['subject']} @ {row['session_datetime']:%Y-%m-%d %H:%M:%S}"


def _names(path: Path) -> tuple[str, ...]:
    """An NWB file and its description, where it has one."""
    from wl_xsavefile.nwb.publish import description_path

    described = description_path(path)
    return (path.name, described.name) if described.exists() else (path.name,)


def _present_digest(path: Path) -> str:
    return digest_of(entries_of(Source(kind="nwb", owner="", version="", root=path.parent, files=_names(path))))


def _nwb_proof(key: dict, path: Path) -> str | None:
    from wl_xsavefile.nwb.publish import mismatches
    from wl_xsavefile.schema import nwb as nwb_schema

    checksums = (nwb_schema.NwbFile.Dataset & key).to_dicts()
    if not checksums:
        return f"{path}: no checksums are recorded for it"
    try:
        bad = mismatches(path, checksums)
    except OSError as error:
        return f"{path} cannot be read: {error}"
    if bad:
        return f"{path}: {len(bad)} dataset(s) are not as recorded, first {bad[0]}"
    # Last: a correction that began meanwhile has its marker by now.
    return f"{path} is being corrected" if nwb_schema.NwbCorrecting & key else None


class _Changing(Exception):
    """A file was written to while it was read."""


def _content(tape, owner: str, root: Path, names: tuple[str, ...]) -> str:
    """The digest of these files, read only when one of them was touched
    since it was last worked out."""
    def signature() -> str:
        stats = [(root / name).stat() for name in names]
        return " ".join(f"{one.st_size}-{one.st_ino}-{one.st_mtime_ns}" for one in stats)

    seen = signature()
    known = (tape.NwbContent & {"owner": owner}).to_dicts()
    if known and known[0]["signature"] == seen:
        return known[0]["digest"]
    digest = digest_of(entries_of(Source(kind="nwb", owner=owner, version="", root=root, files=names)))
    if signature() != seen:
        raise _Changing
    tape.NwbContent.insert1({"owner": owner, "signature": seen, "digest": digest}, replace=True)
    return digest


def _nwb_files(nwb_shares: dict[str, Path], prefix: str) -> tuple[list[Waiting], list[str]]:
    from wl_xsavefile.nwb.publish import key_of, placement_history
    from wl_xsavefile.schema import nwb as nwb_schema
    from wl_xsavefile.schema import tape

    nwb_schema.activate(prefix=prefix)
    tape.activate(prefix=prefix)
    correcting = [key_of(row) for row in nwb_schema.NwbCorrecting.to_dicts()]
    waiting, problems = [], []
    for name, history in sorted(placement_history().items()):
        owner, last = "/".join(str(part) for part in name), history[-1]
        key = key_of(last)
        if key in correcting:
            continue  # its next pass takes it, corrected
        if last["share"] not in nwb_shares:
            problems.append(f"nwb {owner}: it lies on the share {last['share']!r}, which --nwb-share does not name")
            continue
        path = nwb_shares[last["share"]] / last["path"]
        try:
            names = _names(path)
            n_bytes = sum((path.parent / name).stat().st_size for name in names)
            # Its content is its version: a move between shares is no new
            # one, and an annotation or a corrected description is, also when
            # the size stays.
            digest = _content(tape, owner, path.parent, names)
        except OSError as error:
            problems.append(f"nwb {owner}: {path} cannot be read: {cause(error)}")
            continue
        except _Changing:
            problems.append(f"nwb {owner}: {path} was written to while it was read: the next run looks again")
            continue
        waiting.append(Waiting(
            Source(kind="nwb", owner=owner, version=digest, root=path.parent, files=names, digest=digest,
                   proof=lambda key=key, path=path: _nwb_proof(key, path)),
            last["session_datetime"], n_bytes))
    return waiting, problems


def sources(nas_root: Path | None, nwb_shares: dict[str, Path], *,
            prefix: str = DEFAULT_PREFIX) -> tuple[list[Waiting], list[str]] | None:
    """Everything that belongs on tape, the oldest recording first, and what
    could not be looked at. None without `nas_root`: nothing was checked,
    which is not the same as nothing waiting."""
    from wl_xsavefile.cli.report import _verified_archives, _verified_leftover_archives

    archives = _verified_archives(prefix=prefix, nas_root=nas_root)
    if archives is None:
        return None
    waiting = [_archive("archive", archive_owner(row), row, nas_root, row["session_datetime"]) for row in archives]
    waiting += [_archive("kiosk_leftovers", row["kiosk_session"], row, nas_root, row["compressed_at"])
                for row in _verified_leftover_archives(prefix=prefix, nas_root=nas_root) or []]
    files, problems = _nwb_files(nwb_shares, prefix)
    return sorted(waiting + files, key=lambda one: (one.recorded_at, one.key)), problems
