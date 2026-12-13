"""When is a plant due for water? Pure logic: no hardware, no files.

Times are naive local time (what the Pi's clock says). The one-hour jump
at daylight-saving changes is irrelevant for watering plants.
"""

from __future__ import annotations

from datetime import datetime

from greenery.common.config import PlantConfig

def next_due(plant: PlantConfig, last_watered: datetime | None, now: datetime) -> datetime:
    """When the plant should next be watered.

    - Never watered: due right away, or at today's `at` time if one is set.
    - Otherwise: `every` after the last watering, snapped to `at` on that day
      if one is set (so a late catch-up watering doesn't shift the schedule).
    """
    if last_watered is None:
        if plant.at is None:
            return now
        return datetime.combine(now.date(), plant.at)

    due = last_watered + plant.every
    if plant.at is not None:
        due = datetime.combine(due.date(), plant.at)
    return due


def is_due(plant: PlantConfig, last_watered: datetime | None, now: datetime) -> bool:
    return now >= next_due(plant, last_watered, now)
