"""A group-cage kiosk session holds several animals; each animal's lab day is
taken in as its own session. These are the names and the small day file that
say which animal and which lab day such a session stands for.

`kiosk` is a marker's system name only (`DoneMarker`), never a `SYSTEMS`
entry: it is not an acquisition system, so `SessionLayout.system_dir` must keep
refusing it.
"""

from __future__ import annotations

import datetime
import json
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

KIOSK_DIRNAME = "kiosk"
KIOSK_ANIMALS_DIRNAME = "kiosk-animals"
KIOSK_DAY_FILENAME = "kiosk-day.json"
XCON_MANIFEST_COPY = "xcon-session_manifest.yaml"

# The lab's calendar: a lab day is a day on the wall clock in Brussels.
LAB_ZONE = ZoneInfo("Europe/Brussels")


@dataclass(frozen=True)
class KioskDay:
    session_id: str
    animal_folder: str
    lab_day: datetime.date
    kiosk_dir: str


def write_kiosk_day(session_dir: Path, day: KioskDay) -> None:
    body = {
        "session_id": day.session_id,
        "animal_folder": day.animal_folder,
        "lab_day": day.lab_day.isoformat(),
        "kiosk_dir": day.kiosk_dir,
    }
    (Path(session_dir) / KIOSK_DAY_FILENAME).write_text(json.dumps(body, indent=2) + "\n")


def read_kiosk_day(session_dir: Path) -> KioskDay | None:
    """`None` when the session has no day file; `ValueError` when it has one
    that cannot be read as a day."""
    path = Path(session_dir) / KIOSK_DAY_FILENAME
    if not path.exists():
        return None
    try:
        body = json.loads(path.read_text())
    except json.JSONDecodeError as error:
        raise ValueError(f"{path} is not JSON: {error}") from error
    if not isinstance(body, dict):
        raise ValueError(f"{path} must hold a JSON object")
    missing = [
        key for key in ("session_id", "animal_folder", "lab_day", "kiosk_dir") if key not in body
    ]
    if missing:
        raise ValueError(f"{path} lacks {missing}")
    # Each name is text, or the day is refused, as a `lab_day` that is not a
    # date is: never coerced, so a null is not read as the text "None".
    for key in ("session_id", "animal_folder", "kiosk_dir"):
        if not isinstance(body[key], str):
            raise ValueError(f"{path} has a {key} that is not text: {body[key]!r}")
    try:
        lab_day = datetime.date.fromisoformat(body["lab_day"])
    except (TypeError, ValueError) as error:
        raise ValueError(f"{path} has a bad lab_day: {body['lab_day']!r}") from error
    return KioskDay(
        session_id=body["session_id"],
        animal_folder=body["animal_folder"],
        lab_day=lab_day,
        kiosk_dir=body["kiosk_dir"],
    )


def day_start(lab_day: datetime.date, session_started_at: datetime.datetime) -> datetime.datetime:
    """When this lab day begins for the session: the session's own start when
    that falls on `lab_day` in the lab's zone, else midnight of `lab_day` there."""
    if session_started_at.astimezone(LAB_ZONE).date() == lab_day:
        return session_started_at
    return datetime.datetime.combine(lab_day, datetime.time(), tzinfo=LAB_ZONE)
