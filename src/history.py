"""Append-only CSV log of what happened (data/waterings.csv).

This is the data meant to be shipped to the server later. It is kept separate
from state.json on purpose: the CSV can be sent, rotated or deleted without
affecting when plants get watered.
"""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

WATERING_FIELDS = ["timestamp", "plant", "pump", "amount_ml", "seconds"]


def append_row(path: Path, fields: list[str], row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        if new_file:
            writer.writeheader()
        writer.writerow(row)


def log_watering(path: Path, when: datetime, plant: str, pump: str,
                 amount_ml: float, seconds: float) -> None:
    append_row(path, WATERING_FIELDS, {
        # Timezone-aware ISO 8601, so the server interprets it correctly.
        "timestamp": when.astimezone().isoformat(timespec="seconds"),
        "plant": plant,
        "pump": pump,
        "amount_ml": round(amount_ml, 1),
        "seconds": round(seconds, 2),
    })
