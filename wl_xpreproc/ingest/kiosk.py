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

import os
from pathlib import Path
from typing import Literal

from wl_xpreproc.contracts.animals import same_animal
from wl_xpreproc.contracts.kiosk import KIOSK_ANIMALS_DIRNAME, KIOSK_DIRNAME
from wl_xpreproc.contracts.manifest import SessionManifest
from wl_xpreproc.contracts.paths import DONE_MARKER_FILENAME, MANIFEST_FILENAME, SYSTEMS, XCON_DIRNAME
from wl_xpreproc.ingest.sentinel import MarkerState, read_marker_at
from wl_xpreproc.ingest.verify import Mismatch, _check_files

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
    is this folder's, compared as a subject is (`same_animal`); every marker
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
