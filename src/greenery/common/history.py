"""Append-only CSV logs of what happened, meant for the server.

Kept separate from the state files on purpose: CSVs can be sent, rotated or
deleted without affecting when plants get watered or photographed.
"""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

WATERING_FIELDS = ["timestamp", "plant", "pump", "amount_ml", "seconds"]
CAPTURE_FIELDS = ["timestamp", "camera", "kind", "plant", "plants_in_view", "file",
                  "width", "height", "exposure_us", "gain", "awb_red", "awb_blue",
                  "lens_position", "lux", "brightness", "dark"]


def append_row(path: Path, fields: list[str], row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        if new_file:
            writer.writeheader()
        writer.writerow(row)


def _timestamp(when: datetime) -> str:
    # Timezone-aware ISO 8601, so the server interprets it correctly.
    return when.astimezone().isoformat(timespec="seconds")


def log_watering(path: Path, when: datetime, plant: str, pump: str,
                 amount_ml: float, seconds: float) -> None:
    append_row(path, WATERING_FIELDS, {
        "timestamp": _timestamp(when),
        "plant": plant,
        "pump": pump,
        "amount_ml": round(amount_ml, 1),
        "seconds": round(seconds, 2),
    })


def log_capture(path: Path, when: datetime, **fields) -> None:
    unknown = set(fields) - set(CAPTURE_FIELDS)
    if unknown:
        raise ValueError(f"unknown capture fields: {sorted(unknown)}")
    append_row(path, CAPTURE_FIELDS, {"timestamp": _timestamp(when), **fields})
