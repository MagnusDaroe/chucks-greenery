"""Reading the archive on the server. Same layout as the Pi's outbox:

    <archive>/images/2026-12-13/cam1_timelapse_2026-12-13T08-00-00.jpg
    <archive>/telemetry/waterings/2026-12-13.csv
    <archive>/telemetry/captures/2026-12-13.csv
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from greenery.common.outbox import slugify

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


# ---------------------------------------------------------------------------
# Pi status and waterings (for the website)
# ---------------------------------------------------------------------------
def pi_status(archive: Path) -> dict:
    """The Pi's latest status snapshot (see greenery/pi_status.py), or {}."""
    path = archive / "status" / "pi.json"
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


@dataclass(frozen=True)
class Watering:
    when: datetime         # Pi local time
    plant: str
    pump: str
    amount_ml: float
    seconds: float


def waterings(archive: Path) -> list[Watering]:
    """Every watering in the archive, oldest first."""
    folder = archive / "telemetry" / "waterings"
    out: list[Watering] = []
    if not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.csv")):
        with path.open(newline="") as f:
            for row in csv.DictReader(f):
                try:
                    out.append(Watering(
                        # the CSV stores the Pi's offset; photo names use Pi wall-clock time
                        when=datetime.fromisoformat(row["timestamp"]).replace(tzinfo=None),
                        plant=row["plant"], pump=row["pump"],
                        amount_ml=float(row["amount_ml"]), seconds=float(row["seconds"])))
                except (KeyError, ValueError):
                    continue
    return sorted(out, key=lambda w: w.when)


def watering_photos(archive: Path, w: Watering) -> tuple[Photo | None, Photo | None]:
    """The before- and after-watering photos belonging to a watering, if any.

    before: taken up to 5 min before the pump started (or a minute after, clock jitter)
    after:  the first after-watering photo of that plant within 3 h
    """
    slug = slugify(w.plant)
    candidates = []
    for day in {w.when.date(), (w.when + timedelta(hours=3)).date()}:
        candidates += photos_on(archive, day.isoformat())
    mine = [p for p in candidates if p.plant == slug]
    before = [p for p in mine if p.kind == "before-watering"
              and -timedelta(minutes=5) <= p.taken - w.when <= timedelta(minutes=1)]
    after = [p for p in mine if p.kind == "after-watering"
             and timedelta(0) < p.taken - w.when <= timedelta(hours=3)]
    return (max(before, key=lambda p: p.taken, default=None),
            min(after, key=lambda p: p.taken, default=None))
