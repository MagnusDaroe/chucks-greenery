"""Reading the archive on the server. Same layout as the Pi's outbox:

    <archive>/images/2026-12-13/cam1_timelapse_2026-12-13T08-00-00.jpg
    <archive>/telemetry/waterings/2026-12-13.csv
    <archive>/telemetry/captures/2026-12-13.csv
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# cam1_before-watering_the-other-plants_2026-12-13T08-00-00(-1).jpg
_NAME = re.compile(
    r"^(?P<camera>[^_]+)_(?P<kind>[a-z-]+)(?:_(?P<plant>.+?))?"
    r"_(?P<ts>\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2})(?:-\d+)?\.jpg$")
_DATE_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class Photo:
    path: Path
    taken: datetime        # Pi local time
    camera: str
    kind: str              # timelapse | health | before-watering | after-watering
    plant: str | None      # slug, for watering photos

    def relative_to(self, archive: Path) -> str:
        return self.path.relative_to(archive).as_posix()


def parse_photo(path: Path) -> Photo | None:
    m = _NAME.match(path.name)
    if not m:
        return None
    return Photo(path=path, taken=datetime.strptime(m["ts"], "%Y-%m-%dT%H-%M-%S"),
                 camera=m["camera"], kind=m["kind"], plant=m["plant"])


def latest_photo(archive: Path, kind: str | None = None) -> Photo | None:
    """Newest photo (optionally of one kind). Looks in the newest day folders first."""
    images = archive / "images"
    if not images.is_dir():
        return None
    days = sorted((d for d in images.iterdir() if d.is_dir() and _DATE_DIR.match(d.name)),
                  reverse=True)
    for day in days:
        photos = [p for p in map(parse_photo, day.glob("*.jpg"))
                  if p and (kind is None or p.kind == kind)]
        if photos:
            return max(photos, key=lambda p: (p.taken, p.path.name))
    return None


def last_waterings(archive: Path) -> dict[str, dict]:
    """Latest watering row per plant, from the daily waterings CSVs."""
    folder = archive / "telemetry" / "waterings"
    latest: dict[str, dict] = {}
    if not folder.is_dir():
        return latest
    for path in sorted(folder.glob("*.csv")):          # oldest first, later rows win
        with path.open(newline="") as f:
            for row in csv.DictReader(f):
                latest[row["plant"]] = row
    return latest


def is_day(text: str) -> bool:
    """Looks like a day folder name, "2026-12-13"."""
    return bool(_DATE_DIR.match(text))


def days_with_photos(archive: Path, kind: str | None = None) -> list[str]:
    """Days ("2026-12-13") that have at least one photo (of `kind`), oldest first."""
    images = archive / "images"
    if not images.is_dir():
        return []
    return [d.name for d in sorted(images.iterdir())
            if d.is_dir() and _DATE_DIR.match(d.name) and photos_on(archive, d.name, kind)]


def photos_on(archive: Path, day: str, kind: str | None = None) -> list[Photo]:
    """All photos of one day (of `kind`), in the order they were taken."""
    if not _DATE_DIR.match(day):
        return []
    folder = archive / "images" / day
    if not folder.is_dir():
        return []
    photos = [p for p in map(parse_photo, folder.glob("*.jpg"))
              if p and (kind is None or p.kind == kind)]
    return sorted(photos, key=lambda p: (p.taken, p.path.name))
