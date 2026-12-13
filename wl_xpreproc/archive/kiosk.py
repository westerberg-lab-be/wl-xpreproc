"""Freeing a group-cage kiosk session folder from scratch (design spec
`2026-12-13-kiosk-intake-design.md` section 6.11).

A kiosk folder is no session: each animal's lab day is copied out of it into
a session of its own (`ingest/kiosk.py::build_day_copy`), and those copies are
what is archived and freed (`archive/scratch.py::free_session`). The kiosk
folder is then a second copy of what they hold, and it may go once that is
so of every file in it.

**What keeps it** (`kiosk_blockers`, one plain reason each):

- an animal with a manifest whose lab days have not all landed as copies:
  quarantined (a quarantine row is history and is never deleted: it keeps
  the folder only while it is the animal's latest outcome, so every lab day
  landed, the last of them after it, supersedes it), waiting, a day's copy refused, or a manifest with no trial
  line at all, which has no day to copy (Task 4's ruling: else its `xcon/`
  would be freed without ever landing);
- a copy its own reclamation conditions do not clear
  (`reclaim.reclaim_conditions`, as `free_session` asks them: the copy's
  DONE markers counted where it lies, or, once it is freed, what its archive
  verified);
- a file no marker lists (`ingest/kiosk.py::unlisted_files`);
- a file in no archived, verified copy, or whose bytes differ from what that
  copy's archive recorded (`scratch.recorded_digests`), compared by path and
  BLAKE3 (the controller's ruling, 2026-12-13). This is what keeps a drinker:
  wl-xcon files the doses of an animal with no lane in a folder of its own,
  and no copy holds it.

**What freeing adds** (`free_kiosk`, as `free_session` adds to its predicate):
each copy's artifact proven on the share now (`proof.prove_artifact`), and
each file no recorded digest names, an animal's manifest and the DONE
markers, compared with the copy's archived file rebuilt from the artifact.
Then the folder is taken off its path and deleted by
`scratch.remove_through_staging`, in one transaction with its
`archive.KioskReclamation` row.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from wl_xpreproc.archive.scratch import Refused
from wl_xpreproc.schema import DEFAULT_PREFIX

#: How many file names a reason shows before "...".
_SHOWN = 5


class Blocked(Refused):
    """`free_kiosk` refused at a blocker `kiosk_blockers` names: the folder is
    waiting, not wrong. The daemon passes over it without an error line; the
    daily report says what it waits on."""


@dataclass(frozen=True)
class _Copy:
    """One animal-day copied from the kiosk folder whose own reclamation
    conditions clear it, and what its archive recorded."""

    key: dict
    animal: str
    where: str
    recorded: dict[str, str]


@dataclass
class _Assessment:
    blockers: list[str] = field(default_factory=list)
    copies: list[_Copy] = field(default_factory=list)
    # Files no recorded digest names, each with its place in a copy and that
    # copy: compared with the archive by `free_kiosk` alone.
    unrecorded: list[tuple[str, str, _Copy]] = field(default_factory=list)


def _shown(names: list[str]) -> str:
    return ", ".join(names[:_SHOWN]) + (", ..." if len(names) > _SHOWN else "")


def _walk(kiosk_dir: Path) -> list[str]:
    """Every file under `kiosk_dir`, relative and sorted. Raises on any fault,
    as `unlisted_files` does, so a file left unseen is never freed."""

    def fault(error: OSError) -> None:
        raise error

    found = []
    for top, _dirnames, filenames in os.walk(kiosk_dir, onerror=fault, followlinks=False):
        found += [(Path(top) / name).relative_to(kiosk_dir).as_posix() for name in filenames]
    return sorted(found)


def _animal_blockers(kiosk_dir: Path, animals: list[Path], rows: list[dict], prefix: str) -> list[str]:
    """Each animal with a manifest whose lab days have not all landed."""
    from wl_xpreproc.contracts.animals import same_animal
    from wl_xpreproc.contracts.manifest import SessionManifest
    from wl_xpreproc.contracts.paths import MANIFEST_FILENAME
    from wl_xpreproc.ingest.kiosk import day_root, lab_days
    from wl_xpreproc.schema import ingest

    blockers = []
    for animal_dir in animals:
        name = animal_dir.name
        own = [row for row in rows if same_animal(row["animal_folder"], name)]
        landed = {row["lab_day"] for row in own}
        quarantined = (ingest.Quarantine & {"session_dir": str(animal_dir)}).to_dicts()
        try:
            manifest = SessionManifest.from_yaml((animal_dir / MANIFEST_FILENAME).read_bytes().decode("utf-8"))
            days = lab_days(animal_dir, manifest.subject)
        except Exception as exc:  # noqa: BLE001 -- any fault reading it keeps the folder, named
            if quarantined:
                blockers.append(f"{name} is quarantined ({quarantined[0]['reason']}), so no day of it is copied")
            else:
                blockers.append(f"{name}'s manifest or trial lines do not read, so its days are not known: "
                                f"{str(exc)[:200]}")
            continue
        if quarantined:
            # A row is history, never deleted: it keeps the folder only while
            # it is the animal's latest outcome. Every lab day landed, the
            # last of them after it, supersedes it (the final review's I1,
            # the controller's ruling).
            failed_at = quarantined[0]["failed_at"]
            if not days or not set(days) <= landed:
                blockers.append(f"{name} is quarantined ({quarantined[0]['reason']}), so no day of it is copied")
                continue
            if max(row["copied_at"] for row in own if row["lab_day"] in days) <= failed_at:
                blockers.append(f"{name} was quarantined ({quarantined[0]['reason']}) after its last lab day "
                                "landed, and nothing on record has superseded it")
                continue
        if not days:
            blockers.append(f"{name} has a manifest and no trial line, so no day of it is copied")
            continue
        for day in days:
            if day in landed:
                continue
            copy_dir = day_root(kiosk_dir.parent, manifest.animal_folder or name, day) / manifest.session_id
            refused = (ingest.Quarantine & {"session_dir": str(copy_dir)}).to_dicts()
            why = f" (its copy is quarantined: {refused[0]['reason']})" if refused else ""
            blockers.append(f"{name}'s lab day {day} has not landed{why}")
    return blockers


def _cleared_copies(rows: list[dict], prefix: str) -> tuple[list[_Copy], list[str]]:
    """The copies their own reclamation conditions clear, as `free_session`
    asks them, and a reason for each that is not cleared."""
    from wl_xpreproc.archive import reclaim
    from wl_xpreproc.archive.scratch import currently_freed, recorded_digests, recorded_session_dir
    from wl_xpreproc.archive.verify import _expected_digests
    from wl_xpreproc.ingest.landing import waived_systems
    from wl_xpreproc.schema import archive

    freed = {(row["subject"], row["session_datetime"]) for row in currently_freed(prefix=prefix)}
    cleared, blockers = [], []
    for row in rows:
        key = {"subject": row["subject"], "session_datetime": row["session_datetime"]}
        where = (f"{row['animal_folder']}'s lab day {row['lab_day']} "
                 f"({key['subject']} @ {key['session_datetime']:%Y-%m-%d %H:%M})")
        try:
            session_dir = Path(recorded_session_dir(key, prefix=prefix))
        except Refused as exc:
            blockers.append(f"{where}: {exc}")
            continue
        if (key["subject"], key["session_datetime"]) in freed:
            # Freed by `free_session`, which refused unless its DONE markers
            # listed exactly what was archived: so what the archive verified is
            # what they listed.
            expected = len(archive.ArchiveVerification & key)
        elif session_dir.is_dir():
            try:
                expected = len(_expected_digests(session_dir, waived_systems(key, prefix=prefix)))
            except ValueError as exc:
                blockers.append(f"{where}: {exc}")
                continue
        else:
            blockers.append(f"{where}: its copy {session_dir} is not on scratch, and no reclamation of it "
                            "is recorded")
            continue
        predicate = reclaim.reclaim_conditions(key, expected, prefix=prefix)
        if not reclaim.reclaimable(predicate):
            blockers.append(f"{where} is not cleared by its own reclamation conditions: blocked on "
                            + ", ".join(reclaim.blocking(predicate)))
            continue
        cleared.append(_Copy(key, row["animal_folder"], where, recorded_digests(key, prefix=prefix)))
    return cleared, blockers


def _assess(kiosk_dir: Path, prefix: str) -> _Assessment:
    """Everything `kiosk_blockers` and `free_kiosk` decide on, in one reading.

    The cheap checks first. A covered file's bytes are hashed only when
    nothing else blocks: hashing every file of a folder that waits anyway
    would be paid on every report and every daemon pass for nothing."""
    from wl_xpreproc.archive.scratch import refuse_leftovers
    from wl_xpreproc.contracts.animals import same_animal
    from wl_xpreproc.contracts.done import blake3_file
    from wl_xpreproc.contracts.kiosk import KIOSK_DIRNAME, XCON_MANIFEST_COPY
    from wl_xpreproc.contracts.paths import DONE_MARKER_FILENAME, MANIFEST_FILENAME, SYSTEMS, XCON_DIRNAME
    from wl_xpreproc.ingest.kiosk import animal_dirs, unlisted_files
    from wl_xpreproc.schema import archive, ingest

    archive.activate(prefix=prefix)
    ingest.activate(prefix=prefix)
    found = _Assessment()
    kiosk_dir = Path(kiosk_dir)
    if not kiosk_dir.is_dir():
        found.blockers.append(f"{kiosk_dir} is not present")
        return found
    if (kiosk_dir / MANIFEST_FILENAME).exists() or not (kiosk_dir / KIOSK_DIRNAME).is_dir():
        found.blockers.append(f"{kiosk_dir} is not a kiosk session folder")
        return found
    before = (archive.KioskReclamation & {"kiosk_dir": str(kiosk_dir)}).to_dicts()
    if before:
        found.blockers.append(f"{kiosk_dir} was freed already, at {before[0]['freed_at']:%Y-%m-%d %H:%M}; "
                              "a folder there again is for a person to look at")
        return found
    try:
        refuse_leftovers(kiosk_dir)
    except Refused as exc:
        found.blockers.append(str(exc))
    try:
        animals = animal_dirs(kiosk_dir)
        unlisted = unlisted_files(kiosk_dir)
        files = _walk(kiosk_dir)
    except OSError as exc:
        found.blockers.append(f"{kiosk_dir} could not be read whole: {exc}")
        return found

    rows = (ingest.KioskCopy & {"kiosk_dir": str(kiosk_dir)}).to_dicts(order_by=["animal_folder", "lab_day"])
    found.blockers += _animal_blockers(kiosk_dir, animals, rows, prefix)
    if not animals and not rows:
        found.blockers.append("no animal-day copied from it has landed")
    copies, not_cleared = _cleared_copies(rows, prefix)
    found.blockers += not_cleared
    found.copies = copies
    if unlisted:
        found.blockers.append(f"{len(unlisted)} file(s) no marker lists: {_shown(unlisted)}")

    # Every file, by where a copy holds it: a shared folder's at the same
    # place in any copy, an animal's `xcon/` at `xcon/` in its own copies,
    # its manifest as wl-xcon's manifest kept beside the day's.
    shared = {KIOSK_DIRNAME, *SYSTEMS}
    names = {animal.name for animal in animals}
    skipped = set(unlisted)
    uncovered: dict[str, list[str]] = {}
    drinkers: list[str] = []
    to_hash: list[tuple[str, set[str]]] = []
    for relative in files:
        if relative in skipped:
            continue
        top, _, rest = relative.partition("/")
        if top in shared:
            holders, place = copies, relative
        elif top in names:
            holders = [copy for copy in copies if same_animal(copy.animal, top)]
            place = XCON_MANIFEST_COPY if rest == MANIFEST_FILENAME else rest
        else:
            if (kiosk_dir / top / XCON_DIRNAME).is_dir() and top not in drinkers:
                drinkers.append(top)
            elif top not in drinkers:
                uncovered.setdefault(top, []).append(relative)
            continue
        folder, _, name = place.partition("/")
        if place == XCON_MANIFEST_COPY or (name == DONE_MARKER_FILENAME and "/" not in name):
            # Named by no marker, so by no recorded digest: held when a copy
            # holds its folder, and compared with the archive by `free_kiosk`.
            holding = [copy for copy in holders if place == XCON_MANIFEST_COPY
                       or any(path.startswith(folder + "/") for path in copy.recorded)]
            if holding:
                found.unrecorded.append((relative, place, holding[0]))
            else:
                uncovered.setdefault(top, []).append(relative)
            continue
        digests = {copy.recorded[place] for copy in holders if place in copy.recorded}
        if digests:
            to_hash.append((relative, digests))
        else:
            uncovered.setdefault(top, []).append(relative)
    found.blockers += [f"a drinker's doses ({drinker}) are in no archived copy" for drinker in drinkers]
    found.blockers += [f"{top}/: {len(names_)} file(s) are in no archived, verified copy: {_shown(names_)}"
                       for top, names_ in uncovered.items()]
    if found.blockers:
        return found

    changed: dict[str, list[str]] = {}
    for relative, digests in to_hash:
        if blake3_file(kiosk_dir / relative) not in digests:
            changed.setdefault(relative.partition("/")[0], []).append(relative)
    found.blockers += [f"{top}/: {len(names_)} file(s) differ from what their archived copies recorded: "
                       f"{_shown(names_)}" for top, names_ in changed.items()]
    return found


def kiosk_blockers(kiosk_dir: Path, *, prefix: str = DEFAULT_PREFIX) -> list[str]:
    """Why the kiosk folder may not be freed yet, one plain reason each; an
    empty list means it may go (this module's docstring lists the checks).

    Reads the database and the folder only, never the share: `free_kiosk`
    adds the archive's own proof, so an empty list here can still be refused
    there, and the refusal names why."""
    return _assess(Path(kiosk_dir), prefix).blockers


def free_kiosk(kiosk_dir: Path, *, nas_root: Path, prefix: str = DEFAULT_PREFIX, freed_by: str = "person") -> int:
    """Delete the kiosk folder from scratch once nothing keeps it and every
    copy's archive is proven now. Returns the bytes freed.

    Raises `Blocked` with the first of `kiosk_blockers`, or `Refused` at the
    first proof that fails, having changed nothing. Self-contained as
    `free_session` is: the blockers are evaluated here rather than trusted
    from a caller. `nas_root` is the share root a person gives `wlxpp
    reclaim`; the plan's signature had none, and without it no copy's
    archive could be proven, nor a file no digest names compared."""
    from wl_xpreproc.archive.proof import prove_artifact
    from wl_xpreproc.archive.scratch import now_utc, recorded_artifact, remove_through_staging
    from wl_xpreproc.archive.verify import hash_reconstruction
    from wl_xpreproc.contracts.done import blake3_file
    from wl_xpreproc.schema import archive

    kiosk_dir = Path(kiosk_dir)
    found = _assess(kiosk_dir, prefix)
    if found.blockers:
        raise Blocked(found.blockers[0])

    artifacts: dict[tuple, Path] = {}
    for copy in found.copies:
        artifact, digest = recorded_artifact(copy.key, nas_root, prefix=prefix)
        proof = prove_artifact(artifact, digest, copy.recorded)
        if not proof.passed:
            raise Refused(f"{copy.where}: {proof.reason}")
        artifacts[(copy.key["subject"], copy.key["session_datetime"])] = artifact

    # A same-size or any edit to a file no digest names would otherwise be
    # freed unseen: `free_session`'s third check, for the kiosk folder's own
    # copy of each. A rebuild that raises is a disagreement, not a crash.
    changed = []
    for relative, place, copy in found.unrecorded:
        artifact = artifacts[(copy.key["subject"], copy.key["session_datetime"])]
        try:
            same = blake3_file(kiosk_dir / relative) == hash_reconstruction(artifact, place)
        except Exception:  # noqa: BLE001 -- nothing is changed yet, and the refusal says so
            same = False
        if not same:
            changed.append(relative)
    if changed:
        raise Refused(f"{len(changed)} file(s) no marker names differ from the archive's copy of them, so "
                      f"freeing would lose them: {_shown(changed)}")

    bytes_freed = sum(path.stat().st_size for path in kiosk_dir.rglob("*") if path.is_file())
    remove_through_staging(
        kiosk_dir,
        lambda: archive.KioskReclamation.insert1({
            "kiosk_dir": str(kiosk_dir),
            "freed_at": now_utc(),
            "bytes_freed": bytes_freed,
            "freed_by": freed_by,
        }),
    )
    return bytes_freed


def kiosk_dirs_on_record(*, prefix: str = DEFAULT_PREFIX) -> list[Path]:
    """Every kiosk folder an animal-day was copied from that is on scratch
    and not recorded as freed, sorted: what the daemon may free. A kiosk
    folder no copy came from is never freeable, so it is not here; the daily
    report finds those on the scratch root."""
    from wl_xpreproc.schema import archive, ingest

    archive.activate(prefix=prefix)
    ingest.activate(prefix=prefix)
    copied = set(ingest.KioskCopy.to_arrays("kiosk_dir").tolist())
    freed = set(archive.KioskReclamation.to_arrays("kiosk_dir").tolist())
    return sorted(Path(kiosk_dir) for kiosk_dir in copied - freed if Path(kiosk_dir).is_dir())
