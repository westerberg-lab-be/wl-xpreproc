"""A group-cage kiosk session's animals, found and checked where they lie
(design spec `2026-12-13-kiosk-intake-design.md` sections 5.2, 5.4, 6.1 and
6.2).

A kiosk session folder holds `kiosk/` and no manifest of its own; each animal
with a lane has `<sid>/<animal>/session_manifest.yaml` and its record in
`<sid>/<animal>/xcon/`. The kiosk folder itself is never a session. An animal
is complete when its `xcon/DONE`, the one `kiosk/DONE` and each listed
system's marker are there, and its files and the shared ones are verified
against those markers before anything is copied.
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Literal

from wl_xsavefile.contracts.animals import same_animal
from wl_xsavefile.contracts.kiosk import (
    KIOSK_ANIMALS_DIRNAME,
    KIOSK_DIRNAME,
    XCON_MANIFEST_COPY,
    KioskDay,
    day_start,
    write_kiosk_day,
)
from wl_xsavefile.contracts.manifest import SessionManifest
from wl_xsavefile.contracts.paths import DONE_MARKER_FILENAME, MANIFEST_FILENAME, SYSTEMS, XCON_DIRNAME
from wl_xsavefile.events.kiosk import TRIALS, session_log_rows, whole_lines
from wl_xsavefile.ingest.landing import KIOSK_COPY_ANIMAL_FOLDER_MAX_LEN
from wl_xsavefile.ingest.sentinel import MarkerState, read_marker_at
from wl_xsavefile.ingest.verify import Mismatch, _check_files

AnimalCheck = Literal["ready", "waiting"] | tuple[Literal["quarantine"], str, dict]

# What a marker that is not there, or cannot be read, means here: the
# transfer has not been seen to finish, as `sentinel.missing_systems` reads it.
_NOT_CLOSED = (MarkerState.ABSENT, MarkerState.INVALID)


def kiosk_folders(root: Path) -> list[Path]:
    """`root`'s children holding a `kiosk/` folder and no manifest of their
    own: one kiosk session each. Never `kiosk-animals/`, where this
    pipeline's own copies lie, whatever it holds.

    Guarded as `watcher._candidate_dirs` is, and for its reason: a fault on
    one child skips that child, and a fault listing `root` stops the walk with
    what was found, so one bad folder never loses the scan of the others.
    `_candidate_dirs` reports a root-level fault for the same root on the same
    scan, so it is not reported twice. A child is a candidate there exactly
    when its manifest is a file, and here exactly when it is not, so no folder
    is both.
    """
    try:
        resolved = Path(root).resolve()
    except (OSError, RuntimeError):
        return []
    try:
        iterator = iter(resolved.iterdir())
    except OSError:
        return []
    found: list[Path] = []
    while True:
        try:
            child = next(iterator)
        except StopIteration:
            break
        except OSError:
            break
        if child.name == KIOSK_ANIMALS_DIRNAME:
            continue
        try:
            if (child.is_dir() and (child / KIOSK_DIRNAME).is_dir()
                    and not (child / MANIFEST_FILENAME).is_file()):
                found.append(child)
        except OSError:
            continue
    return sorted(found)


def animal_dirs(kiosk_dir: Path) -> list[Path]:
    """`kiosk_dir`'s children holding a manifest: its animals with a lane. A
    drinker with no lane has none, and is no session here. The shared
    folders, `kiosk/` and each system's, are never animals, whatever they hold
    (wl-xcon gives no animal the kiosk folder's name, XC-683): a stray
    manifest in one is a file no marker lists (`unlisted_files`).

    **Raises** on any fault listing the folder, rather than guarding as
    `kiosk_folders` does: freeing the kiosk folder waits on every animal
    listed here (design section 6.11), so a list missing one animal must
    never be returned as if it were whole."""
    shared = {KIOSK_DIRNAME, *SYSTEMS}
    return sorted(child for child in Path(kiosk_dir).iterdir()
                  if child.name not in shared and child.is_dir() and (child / MANIFEST_FILENAME).is_file())


def _markers(kiosk_dir: Path, animal_dir: Path, manifest: SessionManifest) -> list[tuple[str, Path]]:
    """Each marker this animal waits on, as `(system, its folder)`: its own
    record's, the kiosk's, then each listed system's."""
    return [(XCON_DIRNAME, animal_dir / XCON_DIRNAME), (KIOSK_DIRNAME, kiosk_dir / KIOSK_DIRNAME),
            *((system, kiosk_dir / system) for system in manifest.expected_systems)]


def check_animal(kiosk_dir: Path, animal_dir: Path, *,
                 verify: bool) -> tuple[AnimalCheck, SessionManifest | None]:
    """Whether one animal of a kiosk session can be taken in: `ready`,
    `waiting` for a marker, or a quarantine's reason and detail, with its
    manifest where it could be read. Checked in this order: the manifest
    parses; its `session_id` is the kiosk folder's name; its `animal_folder`
    is this folder's, compared as a subject is (`same_animal`), and no longer
    than `ingest.KioskCopy` holds (`landing.KIOSK_COPY_ANIMAL_FOLDER_MAX_LEN`,
    the review's M6); every marker
    it waits on is there; and, with `verify`, every file each lists hashes as
    listed where it lies (`verify._check_files`, the rig session's check).

    Never raises: the manifest's read and parse share one guard, as
    `watcher._evaluate_session`'s do, and `read_marker_at` and `_check_files`
    are total over their own filesystem calls. A marker that cannot be read
    is waited on, as `sentinel.missing_systems` waits on one."""
    try:
        manifest = SessionManifest.from_yaml((Path(animal_dir) / MANIFEST_FILENAME).read_bytes().decode("utf-8"))
    except Exception as exc:
        return ("quarantine", "manifest_invalid", {"error": str(exc)[:2000]}), None
    if manifest.session_id != Path(kiosk_dir).name:
        return ("quarantine", "session_id_mismatch",
                {"manifest": manifest.session_id, "directory": Path(kiosk_dir).name}), manifest
    if manifest.animal_folder is None or not same_animal(manifest.animal_folder, Path(animal_dir).name):
        return ("quarantine", "manifest_invalid",
                {"animal_folder": manifest.animal_folder, "directory": Path(animal_dir).name}), manifest
    if len(manifest.animal_folder) > KIOSK_COPY_ANIMAL_FOLDER_MAX_LEN:
        return ("quarantine", "manifest_invalid",
                {"animal_folder": manifest.animal_folder,
                 "error": f"animal_folder is {len(manifest.animal_folder)} characters, more than the "
                          f"{KIOSK_COPY_ANIMAL_FOLDER_MAX_LEN} a kiosk copy's record holds"}), manifest
    read = [(system, directory, *read_marker_at(directory / DONE_MARKER_FILENAME))
            for system, directory in _markers(Path(kiosk_dir), Path(animal_dir), manifest)]
    if any(state in _NOT_CLOSED for _, _, state, _ in read):
        return "waiting", manifest
    if verify:
        mismatches: list[Mismatch] = []
        for system, directory, state, marker in read:
            if state is MarkerState.PARSED and marker is not None:
                _check_files(system, directory, marker, mismatches)
        if mismatches:
            return ("quarantine", "checksum_mismatch",
                    {"mismatches": [mismatch._asdict() for mismatch in mismatches][:200]}), manifest
    return "ready", manifest


def unlisted_files(kiosk_dir: Path) -> list[str]:
    """Every file under `kiosk_dir` that no marker under it lists, relative to
    `kiosk_dir`, sorted: the markers are `kiosk/DONE`, each system's `DONE`
    and each child folder's `xcon/DONE` (an animal's, or a drinker's: wl-xcon
    gives every animal folder it writes into its own). The markers themselves
    and the manifests of the animals `animal_dirs` finds are left out; a
    manifest anywhere else is named. A marker that cannot be read lists
    nothing, so its files are named.

    **A symlink is named, never followed**, a file's or a folder's, whatever
    a marker lists: a link out of the folder would hide what it points at,
    and freeing the folder would leave it dangling.

    **Raises** `OSError` on any fault walking the folder (`os.walk` with an
    `onerror` that raises: `Path.rglob` skips a folder it cannot read without
    a word, on 3.11 and 3.13 alike): a file left unseen would let the kiosk
    folder be freed with it (design section 6.11)."""
    kiosk_dir = Path(kiosk_dir)
    folders = [kiosk_dir / KIOSK_DIRNAME, *(kiosk_dir / system for system in SYSTEMS)]
    folders += [child / XCON_DIRNAME for child in kiosk_dir.iterdir() if child.is_dir()]
    covered: set[Path] = set()
    for folder in folders:
        marker_path = folder / DONE_MARKER_FILENAME
        covered.add(marker_path)
        state, marker = read_marker_at(marker_path)
        if state is MarkerState.PARSED and marker is not None:
            covered |= {folder / entry.path for entry in marker.files}
    covered |= {animal / MANIFEST_FILENAME for animal in animal_dirs(kiosk_dir)}

    def fault(error: OSError) -> None:
        raise error

    unlisted = []
    for top, dirnames, filenames in os.walk(kiosk_dir, onerror=fault, followlinks=False):
        here = Path(top)
        for name in dirnames:
            if (here / name).is_symlink():
                unlisted.append(here / name)
        for name in filenames:
            path = here / name
            if path.is_symlink() or path not in covered:
                unlisted.append(path)
    return sorted(path.relative_to(kiosk_dir).as_posix() for path in unlisted)


def lab_days(animal_dir: Path, subject: str) -> list[datetime.date]:
    """The sorted, distinct `lab_day` of the animal's trial lines, read by
    wl-xcon's rule (`events.kiosk.whole_lines`): its `xcon/trials.jsonl`'s
    rows, then the rows its kiosk's session log carried for it (`lane_row`)
    that the file does not end with, so a day whose every trial line the file
    refused still has its copy. `gap` rows are skipped (they stand between
    trials, on no day of their own), and so is a line that is no row (a torn
    last line, which the rule passes over and the day's reader reports) or
    whose `lab_day` is not a date. A line naming another subject than
    `subject` is not this animal's and is skipped, compared as a subject is
    (`same_animal`). The session log's `animal` is wl-xcon's own name for the
    animal, its folder's."""
    animal_dir = Path(animal_dir)
    rows = session_log_rows(animal_dir.parent)
    days: set[datetime.date] = set()
    for line in whole_lines(animal_dir / XCON_DIRNAME, TRIALS, rows, animal_dir.name):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("kind") == "gap" or not isinstance(row.get("lab_day"), str):
            continue
        if isinstance(row.get("subject"), str) and not same_animal(row["subject"], subject):
            continue
        try:
            days.add(datetime.date.fromisoformat(row["lab_day"]))
        except ValueError:
            continue
    return sorted(days)


def day_root(root: Path, animal_folder: str, lab_day: datetime.date) -> Path:
    return Path(root) / KIOSK_ANIMALS_DIRNAME / animal_folder / lab_day.isoformat()


class CopyMismatch(ValueError):
    """A copy whose files do not hash as their markers list, as copied: the
    bytes changed between the kiosk folder and the copy. Carries each
    `Mismatch`, so the scan quarantines it as `checksum_mismatch`, naming the
    files, as it does a rig session's."""

    def __init__(self, message: str, mismatches: list[Mismatch]):
        super().__init__(message)
        self.mismatches = mismatches


def build_day_copy(kiosk_dir: Path, animal_dir: Path, manifest: SessionManifest,
                   lab_day: datetime.date, root: Path) -> Path:
    """One animal's lab day as a self-contained session folder under `root`:
    the day's manifest (wl-xcon's, `started_at` moved to `day_start`), wl-xcon's
    own kept byte for byte, the day file, and the animal's `xcon/`, the shared
    `kiosk/` and each expected system's folder, each whole. Never another
    animal's folder.

    Written beside its destination as `<dest>.part-<uuid4 hex>`, every copied
    file hashed against the marker that lists it (`verify._check_files`, the
    rig session's check), then moved into place with `os.rename`: a failed
    check removes the part folder and raises `CopyMismatch` (a `ValueError`)
    naming the files, so no half copy is ever a session. A destination
    already there is returned unchanged.

    **The copy is always hashed, whatever the scan's `verify`.** Its check is
    the only thing that keeps a shared file changed between the kiosk folder
    and the copy out of the copy, and the copy is what lands; the in-place
    check `--no-verify` skips only guards what is about to be copied.

    **Two scans building the same day at once** each write a part folder of
    their own; the one that renames second finds the destination there, not
    empty, and its rename fails. That destination is the other scan's copy,
    checked as this one was before its own rename, so this call's part folder
    is removed and the destination returned, never a failure. A rename that
    fails with no destination there still raises."""
    kiosk_dir, animal_dir = Path(kiosk_dir), Path(animal_dir)
    dest = day_root(root, manifest.animal_folder, lab_day) / manifest.session_id
    if dest.exists():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(f"{dest.name}.part-{uuid.uuid4().hex}")
    try:
        part.mkdir()
        sources = [(XCON_DIRNAME, animal_dir / XCON_DIRNAME)] + [
            (system, folder) for system, folder in _markers(kiosk_dir, animal_dir, manifest)[1:]]
        for system, folder in sources:
            shutil.copytree(folder, part / system)
        raw = (animal_dir / MANIFEST_FILENAME).read_bytes()
        (part / XCON_MANIFEST_COPY).write_bytes(raw)
        day_manifest = manifest.model_copy(update={"started_at": day_start(lab_day, manifest.started_at)})
        (part / MANIFEST_FILENAME).write_text(day_manifest.to_yaml(), encoding="utf-8")
        write_kiosk_day(part, KioskDay(session_id=manifest.session_id, animal_folder=manifest.animal_folder,
                                       lab_day=lab_day, kiosk_dir=kiosk_dir.name))
        mismatches: list[Mismatch] = []
        for system, _ in sources:
            state, marker = read_marker_at(part / system / DONE_MARKER_FILENAME)
            if state is not MarkerState.PARSED or marker is None:
                mismatches.append(Mismatch(system, DONE_MARKER_FILENAME, "marker_unreadable"))
            else:
                _check_files(system, part / system, marker, mismatches)
        if mismatches:
            first = mismatches[0]
            raise CopyMismatch(f"copy of {dest} failed its check: {first.system}/{first.path}: {first.problem}"
                               f" ({len(mismatches)} in all)", mismatches)
        try:
            os.rename(part, dest)
        except OSError:
            if not dest.is_dir():
                raise
            shutil.rmtree(part, ignore_errors=True)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    return dest
