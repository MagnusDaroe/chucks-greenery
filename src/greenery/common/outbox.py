"""Where things meant for the server are written: data/outbox/.

    data/outbox/
    ├── telemetry/
    │   ├── waterings/2026-12-13.csv     one CSV per day
    │   └── captures/2026-12-13.csv      one row per photo (with camera settings)
    └── images/
        └── 2026-12-13/cam1_timelapse_2026-12-13T08-00-00.jpg

Notes for whoever collects these (the server):
  - Images are written once and never changed: safe to move/delete after copying.
  - A day's CSV keeps growing until midnight. Copy today's file without deleting
    it; only past days are finished and safe to delete from the Pi.
"""

from __future__ import annotations

import csv
import re
from datetime import datetime
from pathlib import Path

from greenery.common.history import WATERING_FIELDS, append_row


def outbox_dir(data_dir: Path) -> Path:
    return data_dir / "outbox"


def watering_csv(data_dir: Path, when: datetime) -> Path:
    return outbox_dir(data_dir) / "telemetry" / "waterings" / f"{when:%Y-%m-%d}.csv"


def captures_csv(data_dir: Path, when: datetime) -> Path:
    return outbox_dir(data_dir) / "telemetry" / "captures" / f"{when:%Y-%m-%d}.csv"


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "x"


def image_path(data_dir: Path, when: datetime, camera: str, kind: str,
               plant: str | None = None) -> Path:
    """A fresh, unique path like images/2026-12-13/cam1_before-watering_chili_2026-12-13T08-00-00.jpg"""
    folder = outbox_dir(data_dir) / "images" / f"{when:%Y-%m-%d}"
    parts = [slugify(camera), kind.replace("_", "-")]
    if plant:
        parts.append(slugify(plant))
    parts.append(f"{when:%Y-%m-%dT%H-%M-%S}")
    stem = "_".join(parts)
    path, n = folder / f"{stem}.jpg", 1
    while path.exists():
        path, n = folder / f"{stem}-{n}.jpg", n + 1
    return path


def migrate_legacy_waterings(data_dir: Path) -> int:
    """Move rows from the old single data/waterings.csv into daily outbox files."""
    legacy = data_dir / "waterings.csv"
    if not legacy.exists():
        return 0
    with legacy.open(newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        when = datetime.fromisoformat(row["timestamp"]).astimezone()
        append_row(watering_csv(data_dir, when), WATERING_FIELDS,
                   {k: row.get(k, "") for k in WATERING_FIELDS})
    legacy.rename(legacy.with_name("waterings.csv.migrated"))
    return len(rows)
