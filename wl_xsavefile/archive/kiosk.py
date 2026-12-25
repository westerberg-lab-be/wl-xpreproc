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
  BLAKE3 (the controller's ruling, 2026-12-13);
- a file no day copy carries -- a drinker's doses: wl-xcon files the doses
  of an animal with no lane in a folder of its own -- that the kiosk
  folder's leftovers archive (`archive_leftovers`) did not record by path
  and BLAKE3, or whose bytes differ from what it recorded (the user's
  decision on the final review, "Archive it apart");
- a folder with an `xcon/` and no manifest that is no drinker by wl-xcon's
  own record (`drinker_folders`): an animal with a lane whose manifest is
  missing, whose days cannot land (the controller's ruling on the
  re-review's N1).

**What freeing adds** (`free_kiosk`, as `free_session` adds to its predicate):
each copy's artifact, and the leftovers archive, proven on the share now
(`proof.prove_artifact`), and
each file no recorded digest names, an animal's manifest and the DONE
markers, compared with the copy's archived file rebuilt from the artifact.
Then the folder is taken off its path and deleted by
`scratch.remove_through_staging`, in one transaction with its
`archive.KioskReclamation` row.
"""

from __future__ import annotations

import datetime
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from wl_xsavefile.archive.scratch import Refused
from wl_xsavefile.contracts.paths import DONE_MARKER_FILENAME as _DONE, XCON_DIRNAME as _XCON
from wl_xsavefile.schema import DEFAULT_PREFIX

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
    # Files no recorded digest names, each with its place in a copy and every
    # copy holding it: compared with each copy's archive by `free_kiosk`
    # alone, since every copy holding one must agree (the deferred minor A2).
    unrecorded: list[tuple[str, str, list[_Copy]]] = field(default_factory=list)
    # The leftovers archive's row and what it recorded, when there is one.
    leftovers: dict | None = None
    leftover_files: dict[str, str] = field(default_factory=dict)


#: What a disagreement between archived copies asks of a person: nothing a
#: later scan does clears it (the review's M2).
DISAGREE_NEXT = ("Waiting will not clear this: the copies were archived from this one folder, so a person must find "
                 "out why they differ before the folder can be freed")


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
    from wl_xsavefile.contracts.animals import same_animal
    from wl_xsavefile.contracts.manifest import SessionManifest
    from wl_xsavefile.contracts.paths import MANIFEST_FILENAME
    from wl_xsavefile.ingest.kiosk import day_root, lab_days
    from wl_xsavefile.schema import ingest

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
    from wl_xsavefile.archive import reclaim
    from wl_xsavefile.archive.scratch import currently_freed, recorded_digests, recorded_session_dir
    from wl_xsavefile.archive.verify import _expected_digests
    from wl_xsavefile.ingest.landing import waived_systems
    from wl_xsavefile.schema import archive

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
    from wl_xsavefile.archive.scratch import refuse_leftovers
    from wl_xsavefile.contracts.animals import same_animal
    from wl_xsavefile.contracts.done import blake3_file
    from wl_xsavefile.contracts.kiosk import KIOSK_DIRNAME, XCON_MANIFEST_COPY
    from wl_xsavefile.contracts.paths import DONE_MARKER_FILENAME, MANIFEST_FILENAME, SYSTEMS, XCON_DIRNAME
    from wl_xsavefile.ingest.kiosk import animal_dirs, unlisted_files
    from wl_xsavefile.schema import archive, ingest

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
    drinker_names = drinker_folders(kiosk_dir)
    leftovers = (archive.KioskLeftoverArtifact & {"kiosk_dir": str(kiosk_dir)}).to_dicts()
    if leftovers:
        found.leftovers = leftovers[0]
        found.leftover_files = {row["relative_path"]: row["expected_blake3"] for row in
                                (archive.KioskLeftoverVerification & {"kiosk_dir": str(kiosk_dir), "matched": 1})
                                .to_dicts()}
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
    laneless: list[str] = []
    # Each file to hash, with what each copy holding it recorded: every one
    # must have recorded its bytes now (the deferred minors A2 and A5).
    to_hash: list[tuple[str, list[tuple[str, str]]]] = []
    for relative in files:
        if relative in skipped:
            continue
        top, _, rest = relative.partition("/")
        if top in shared:
            holders, place = copies, relative
        elif top in names:
            holders = [copy for copy in copies if same_animal(copy.animal, top)]
            place = XCON_MANIFEST_COPY if rest == MANIFEST_FILENAME else rest
        elif top in drinker_names:
            # No day copy carries it: held only by the leftovers archive.
            if relative in found.leftover_files:
                to_hash.append((relative, [("the kiosk folder's leftovers archive",
                                            found.leftover_files[relative])]))
            elif found.leftovers is None:
                if top not in drinkers:
                    drinkers.append(top)
            else:
                uncovered.setdefault(top, []).append(relative)
            continue
        else:
            # An `xcon/` and no manifest, and no drinker by the session log:
            # an animal with a lane whose days cannot land. Never archived
            # apart, which would free the folder with the animal untaken.
            if (kiosk_dir / top / XCON_DIRNAME).is_dir():
                if top not in laneless:
                    laneless.append(top)
            else:
                uncovered.setdefault(top, []).append(relative)
            continue
        folder, _, name = place.partition("/")
        if place == XCON_MANIFEST_COPY or (name == DONE_MARKER_FILENAME and "/" not in name):
            # Named by no marker, so by no recorded digest: held when a copy
            # holds its folder, and compared with the archive by `free_kiosk`.
            holding = [copy for copy in holders if place == XCON_MANIFEST_COPY
                       or any(path.startswith(folder + "/") for path in copy.recorded)]
            if holding:
                found.unrecorded.append((relative, place, holding))
            else:
                uncovered.setdefault(top, []).append(relative)
            continue
        digests = [(copy.where, copy.recorded[place]) for copy in holders if place in copy.recorded]
        if digests:
            to_hash.append((relative, digests))
        else:
            uncovered.setdefault(top, []).append(relative)
    found.blockers += [f"{name} has an xcon/ and no manifest, and the kiosk's session log does not name it an "
                       "animal with no lane: none of its days can land" for name in laneless]
    failed = leftovers_failure(kiosk_dir) if drinkers else None
    if failed:
        # The daemon made it and it failed verification, on every pass since:
        # said, with why, rather than as an archive still to be made (the
        # deferred minor A3, the re-review's N5).
        found.blockers.append(f"the kiosk folder's leftovers archive failed verification, so the drinker's doses "
                              f"({', '.join(drinkers)}) are in no verified archive: {failed}")
    else:
        found.blockers += [f"a drinker's doses ({drinker}) are in no archive yet: the daemon archives the kiosk "
                           "folder's leftovers once every animal-day copied from it is archived"
                           for drinker in drinkers]
    found.blockers += [f"{top}/: {len(names_)} file(s) are in no archived, verified copy: {_shown(names_)}"
                       for top, names_ in uncovered.items()]
    if found.blockers:
        return found

    changed: dict[str, list[str]] = {}
    disagree: list[str] = []
    for relative, digests in to_hash:
        now = blake3_file(kiosk_dir / relative)
        apart = [where for where, digest in digests if digest != now]
        if len(apart) == len(digests):
            changed.setdefault(relative.partition("/")[0], []).append(relative)
        elif apart:
            # Every copy holding a file must hold it as it is: one that
            # recorded other bytes means the shared record changed between
            # copies, which a person must look at before the folder goes.
            disagree.append(f"{relative} differs from what {_shown(apart)} recorded, though the other copies "
                            f"recorded it as it is: the copies disagree. {DISAGREE_NEXT}")
    found.blockers += [f"{top}/: {len(names_)} file(s) differ from what their archived copies recorded: "
                       f"{_shown(names_)}" for top, names_ in changed.items()]
    found.blockers += disagree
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
    from a caller. `nas_root` is the share root a person gives `wlxsf
    reclaim`; the plan's signature had none, and without it no copy's
    archive could be proven, nor a file no digest names compared."""
    from wl_xsavefile.archive.proof import prove_artifact
    from wl_xsavefile.archive.scratch import now_utc, recorded_artifact, remove_through_staging
    from wl_xsavefile.archive.verify import hash_reconstruction
    from wl_xsavefile.contracts.done import blake3_file
    from wl_xsavefile.schema import archive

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
    if found.leftovers is not None:
        artifact = Path(nas_root) / found.leftovers["archive_path"]
        proof = prove_artifact(artifact, found.leftovers["manifest_digest"], found.leftover_files)
        if not proof.passed:
            raise Refused(f"the kiosk folder's leftovers archive: {proof.reason}")

    # A same-size or any edit to a file no digest names would otherwise be
    # freed unseen: `free_session`'s third check, for the kiosk folder's own
    # copy of each. A rebuild that raises is a disagreement, not a crash.
    # Every copy holding such a file is compared, not the first alone: a copy
    # that differs means the folder and the copies disagree, and the refusal
    # names that copy (the deferred minor A2). A file every copy holds
    # otherwise would be lost; one only some copies hold otherwise is kept as
    # it is by the rest, so the refusal says the copies disagree instead, and
    # each counts once however many copies hold it (the review's M2).
    lost: list[str] = []
    disagree = []
    for relative, place, holding in found.unrecorded:
        now = blake3_file(kiosk_dir / relative)
        apart = []
        for copy in holding:
            artifact = artifacts[(copy.key["subject"], copy.key["session_datetime"])]
            try:
                same = now == hash_reconstruction(artifact, place)
            except Exception:  # noqa: BLE001 -- nothing is changed yet, and the refusal says so
                same = False
            if not same:
                apart.append(copy.where)
        if len(apart) == len(holding):
            lost.append(relative)
        elif apart:
            disagree.append(f"{relative} (in {_shown(apart)})")
    if lost:
        raise Refused(f"{len(lost)} file(s) no marker names differ from every archived copy of them, so freeing "
                      f"would lose them: {_shown(lost)}")
    if disagree:
        raise Refused(f"{len(disagree)} file(s) no marker names differ between the archived copies, the kiosk "
                      f"folder's matching another copy's: {_shown(disagree)}. {DISAGREE_NEXT}")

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
    from wl_xsavefile.schema import archive, ingest

    archive.activate(prefix=prefix)
    ingest.activate(prefix=prefix)
    copied = set(ingest.KioskCopy.to_arrays("kiosk_dir").tolist())
    freed = set(archive.KioskReclamation.to_arrays("kiosk_dir").tolist())
    return sorted(Path(kiosk_dir) for kiosk_dir in copied - freed if Path(kiosk_dir).is_dir())


# --- the leftovers archive: files no day copy carries --------------------------

#: The share's folder for what belongs to a kiosk session and to no subject:
#: a subject's folder is `<subject>/`, and this name is no animal's.
LEFTOVERS_AREA = "_kiosk"


@dataclass(frozen=True)
class LeftoversOutcome:
    """`archive_leftovers`' result: where the artifact was published, each
    file's verdict, and whether all matched (the row is written only then);
    and, when not, why."""

    artifact_path: Path
    verdicts: list
    all_matched: bool
    reason: str = ""


#: What a failed leftovers archive leaves in its work folder on scratch, beside
#: what it staged: why it failed. The folder is kept on a failure, as a
#: session's `.archiving` folder is, and removed with it on a success, so the
#: note says why the latest attempt failed, for as long as none has passed.
LEFTOVERS_FAILED = "verification-failed.txt"


def leftovers_work(kiosk_dir: Path) -> Path:
    """The scratch folder `archive_leftovers` stages and writes the store in,
    beside the kiosk folder."""
    return Path(kiosk_dir).parent / f".{Path(kiosk_dir).name}.leftovers"


def leftovers_failure(kiosk_dir: Path) -> str | None:
    """Why the kiosk folder's latest leftovers archive failed verification,
    from the note it left (`LEFTOVERS_FAILED`), or None where none failed or
    the note cannot be read."""
    try:
        return (leftovers_work(kiosk_dir) / LEFTOVERS_FAILED).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


#: What a drinker's folder may hold: wl-xcon files the doses of an animal
#: with no lane as `<drinker>/xcon/doses.jsonl` (`Kiosk._flush_doses`), and
#: nothing else of it; the marker beside them is the synthetic kiosk's
#: assumption (`synth/kiosk.py`), so it is allowed, never required.
_DRINKER_FILES = frozenset({f"{_XCON}/doses.jsonl", f"{_XCON}/{_DONE}"})


def drinker_folders(kiosk_dir: Path) -> set[str]:
    """The folders of `kiosk_dir` that are a drinker's by wl-xcon's own
    record: one of the kiosk's group, named by no `lane_opened` row's
    `animal` (an animal with no lane), holding no manifest, and holding its
    doses alone (`_DRINKER_FILES`). The group is the `opened` row's
    `enrolled`, with its `roster`: wl-xcon opens a kiosk with an empty roster
    unless the console names animals, any enrolled face may work, and a
    roster names only enrolled animals (`identity.Group.may_work` and
    `link.py`'s open check, b4aae09e; its XC-790). wl-xcon (3cbac978,
    `kiosk.py`) writes both rows, and so does the synthetic kiosk. Any other folder outside the kiosk's shared folders and its
    animals' is no drinker, whatever it holds (the controller's ruling on
    the re-review's N1)."""
    from wl_xsavefile.contracts.animals import same_animal
    from wl_xsavefile.contracts.kiosk import KIOSK_DIRNAME
    from wl_xsavefile.contracts.paths import MANIFEST_FILENAME, SYSTEMS
    from wl_xsavefile.events.kiosk import session_log_rows

    kiosk_dir = Path(kiosk_dir)
    rows = [row for row in session_log_rows(kiosk_dir) if isinstance(row, dict)]
    opened = next((row for row in rows if row.get("kind") == "opened"), None)
    group = [name for key in ("enrolled", "roster") for name in (opened or {}).get(key) or []
             if isinstance(name, str)]
    lanes = [row["animal"] for row in rows if row.get("kind") == "lane_opened" and isinstance(row.get("animal"), str)]
    found = set()
    for folder in sorted(kiosk_dir.iterdir()) if kiosk_dir.is_dir() else []:
        name = folder.name
        if not folder.is_dir() or name in {KIOSK_DIRNAME, *SYSTEMS} or (folder / MANIFEST_FILENAME).exists():
            continue
        if not any(same_animal(name, member) for member in group):
            continue
        if any(same_animal(name, animal) for animal in lanes):
            continue
        held = {path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()}
        if held and held <= _DRINKER_FILES:
            found.add(name)
    return found


def leftover_files(kiosk_dir: Path) -> list[str]:
    """Every file under `kiosk_dir` no animal-day copy carries and that goes
    into its leftovers archive, relative and sorted: each file of a drinker's
    folder (`drinker_folders`) that a marker lists or that is a marker. A
    file no marker lists is not one: it keeps the folder as unlisted
    (`unlisted_files`), archived or not. A file of any other folder no day
    copy carries is never one either: it keeps the folder, named."""
    from wl_xsavefile.ingest.kiosk import unlisted_files

    kiosk_dir = Path(kiosk_dir)
    drinkers = drinker_folders(kiosk_dir)
    unlisted = set(unlisted_files(kiosk_dir))
    return [relative for relative in _walk(kiosk_dir)
            if relative.partition("/")[0] in drinkers and relative not in unlisted]


def _leftover_digests(kiosk_dir: Path, files: list[str]) -> dict[str, str]:
    """Each leftover file's reference BLAKE3: the one its folder's `xcon/DONE`
    names, written by wl-xcon, as a session's reference is its marker's; a
    marker itself, which no marker names, by its own BLAKE3 as read now."""
    from wl_xsavefile.contracts.done import blake3_file
    from wl_xsavefile.contracts.paths import DONE_MARKER_FILENAME
    from wl_xsavefile.ingest.sentinel import MarkerState, read_marker_at

    named: dict[str, str] = {}
    for marker_path in {Path(kiosk_dir) / relative for relative in files
                        if Path(relative).name == DONE_MARKER_FILENAME}:
        state, marker = read_marker_at(marker_path)
        if state is MarkerState.PARSED and marker is not None:
            for entry in marker.files:
                named[(marker_path.parent / entry.path).relative_to(kiosk_dir).as_posix()] = entry.blake3
    return {relative: named[relative] if relative in named else blake3_file(Path(kiosk_dir) / relative)
            for relative in files}


def _every_copy_archived(kiosk_dir: Path, prefix: str) -> list[str]:
    """Why the leftovers archive is not due yet, or nothing: every animal
    with a manifest has every lab day landed (`_animal_blockers`), and every
    day copy from the folder has its `ArchiveArtifact` row."""
    from wl_xsavefile.ingest.kiosk import animal_dirs
    from wl_xsavefile.schema import archive, ingest

    rows = (ingest.KioskCopy & {"kiosk_dir": str(kiosk_dir)}).to_dicts()
    if not rows:
        return ["no animal-day copied from it has landed"]
    waiting = _animal_blockers(kiosk_dir, animal_dirs(kiosk_dir), rows, prefix)
    unarchived = [row for row in rows if not len(archive.ArchiveArtifact
                                                 & {"subject": row["subject"],
                                                    "session_datetime": row["session_datetime"]})]
    return waiting + [f"{row['animal_folder']}'s lab day {row['lab_day']} is not archived" for row in unarchived]


def archive_leftovers(kiosk_dir: Path, nas_root: Path, host: str, share: str, *,
                      prefix: str = DEFAULT_PREFIX) -> LeftoversOutcome | None:
    """Archive the files of `kiosk_dir` no animal-day copy carries
    (`leftover_files`) as one artifact of the archive's own format
    (`store.write_store`), verified as a session's is (`verify.verify_against`
    against each file's reference, `_leftover_digests`), published at
    `_kiosk/<kiosk_session>.zarr` under `nas_root`, confirmed by its manifest
    digest and sentineled; and record it, with a row per file, only when
    every file matched (the user's decision on the kiosk intake's final
    review, "Archive it apart"). Returns None when there is nothing to
    archive.

    Raises `Refused` before touching the share when it is not due (an
    animal-day not landed or not archived), already made, or when its path
    is recorded for another kiosk folder (two kiosks' sessions may share an
    id): a recorded archive is never replaced."""
    import datajoint as dj

    from wl_xsavefile.archive.stage import SENTINEL_NAME, refuse_a_path_owned_elsewhere, share_unreachable
    from wl_xsavefile.archive.store import manifest_digest, write_store
    from wl_xsavefile.archive.verify import verify_against
    from wl_xsavefile.ingest import landing
    from wl_xsavefile.schema import archive, ingest

    archive.activate(prefix=prefix)
    ingest.activate(prefix=prefix)
    kiosk_dir = Path(kiosk_dir)
    if len(archive.KioskLeftoverArtifact & {"kiosk_dir": str(kiosk_dir)}):
        raise Refused(f"{kiosk_dir}'s leftovers are archived already")
    waiting = _every_copy_archived(kiosk_dir, prefix)
    if waiting:
        raise Refused(f"{kiosk_dir}'s leftovers are not archived before every animal-day copied from it is: "
                      f"{waiting[0]}")
    files = leftover_files(kiosk_dir)
    if not files:
        return None
    if reason := share_unreachable(nas_root):
        raise Refused(reason)
    (kiosk_session,) = {row["kiosk_session"] for row in
                        (ingest.KioskCopy & {"kiosk_dir": str(kiosk_dir)}).to_dicts()}
    archive_path = f"{LEFTOVERS_AREA}/{kiosk_session}.zarr"
    other = (archive.KioskLeftoverArtifact & {"archive_path": archive_path}).to_dicts()
    if other:
        raise Refused(f"{archive_path} is recorded for another kiosk folder, {other[0]['kiosk_dir']}")
    refuse_a_path_owned_elsewhere(Path(nas_root) / archive_path, Path(nas_root), kiosk_dir=str(kiosk_dir),
                                  prefix=prefix)
    expected = _leftover_digests(kiosk_dir, files)

    # Only the leftovers, under a folder named by the kiosk session, so the
    # store is `<kiosk_session>.zarr` and holds them at their own paths.
    work = leftovers_work(kiosk_dir)
    if work.exists():
        shutil.rmtree(work)
    staged = work / "files" / kiosk_session
    for relative in files:
        (staged / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(kiosk_dir / relative, staged / relative)
    result = write_store(staged, work / "store")
    verdicts = verify_against(result.path, expected)
    all_matched = all(verdict.matched for verdict in verdicts)

    published = Path(nas_root) / archive_path
    if published.exists():
        shutil.rmtree(published)  # no row names it (checked above): what is there was never recorded
    published.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(result.path, published)
    share_differs = manifest_digest(published) != result.manifest_digest
    if not all_matched or share_differs:
        mismatched = sorted(verdict.relative_path for verdict in verdicts if not verdict.matched)
        why = ([f"{len(mismatched)} of {len(verdicts)} file(s) did not match what their marker names: "
                f"{_shown(mismatched)}"] if mismatched else [])
        why += ["the share's copy differs from the store written (its manifest digest)"] if share_differs else []
        reason = "; ".join(why)
        (work / LEFTOVERS_FAILED).write_text(reason + "\n", encoding="utf-8")
        return LeftoversOutcome(published, verdicts, False, reason)
    shutil.rmtree(work)
    (published / SENTINEL_NAME).write_text(datetime.datetime.now(datetime.UTC).isoformat(), encoding="utf-8")
    now = landing.to_naive_utc(datetime.datetime.now(datetime.UTC))
    with dj.conn().transaction:
        archive.KioskLeftoverArtifact.insert1({
            "kiosk_dir": str(kiosk_dir), "kiosk_session": kiosk_session, "archive_host": host,
            "archive_share": share, "archive_path": archive_path, "codec": result.codec, "clevel": result.clevel,
            "compressed_bytes": result.compressed_bytes, "manifest_digest": result.manifest_digest,
            "compressed_at": now})
        archive.KioskLeftoverVerification.insert([{
            "kiosk_dir": str(kiosk_dir), "relative_path": verdict.relative_path,
            "expected_blake3": verdict.expected, "actual_blake3": verdict.actual, "matched": 1,
            "verified_at": now} for verdict in verdicts])
    return LeftoversOutcome(published, verdicts, True)


def archive_due_leftovers(nas_root: Path, host: str, share: str, *,
                          prefix: str = DEFAULT_PREFIX) -> tuple[int, list[str]]:
    """The daemon's pass over the kiosk folders on record (`kiosk_dirs_on_record`):
    each whose every animal-day copy is archived, with leftovers and no
    leftovers archive yet, archived (`archive_leftovers`). Returns how many
    were made and an error line for each that failed; one never stops the
    others. A folder not yet due is passed over without a line: the daily
    report says what keeps it."""
    from wl_xsavefile.schema import archive

    made, errors = 0, []
    for kiosk_dir in kiosk_dirs_on_record(prefix=prefix):
        try:
            if len(archive.KioskLeftoverArtifact & {"kiosk_dir": str(kiosk_dir)}):
                continue
            if _every_copy_archived(kiosk_dir, prefix) or not leftover_files(kiosk_dir):
                continue
            outcome = archive_leftovers(kiosk_dir, nas_root, host, share, prefix=prefix)
        except Exception as exc:  # noqa: BLE001 -- one folder must not stop the others
            errors.append(f"kiosk leftovers {kiosk_dir}: {type(exc).__name__}: {exc}")
            continue
        if outcome is None:
            continue
        if outcome.all_matched:
            made += 1
        else:
            errors.append(f"kiosk leftovers {kiosk_dir}: verification failed: {outcome.reason}")
    return made, errors
