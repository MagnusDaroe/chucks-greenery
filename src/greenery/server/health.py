"""Leaf and fruit counts from chucks-greenery-vision (results/counts.csv), per camera and day.

The vision repo counts every archived photo with its current best model and counts
everything again when a better model is promoted. This module only reads that file:
it needs no model and no PyTorch.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from statistics import median


@dataclass(frozen=True)
class Count:
    photo: str            # "2026-12-14/cam1_timelapse_2026-12-14T07-00-01.jpg"
    taken: datetime
    camera: str
    kind: str
    leaves: int
    fruit: int
    leaf_area: float | None   # % of the frame covered by leaves
    model: str


@dataclass(frozen=True)
class Day:
    day: date
    leaves: float         # median over the day's photos: one odd frame does not move it
    low: int
    high: int
    fruit: float
    leaf_area: float | None
    photos: int


def _num(text: str, kind=int):
    try:
        return kind(text)
    except (TypeError, ValueError):
        return None


def load_counts(path: Path | None) -> list[Count]:
    """Counted photos, oldest first. Dark photos (lamp off, nothing counted) are left out."""
    if path is None or not path.exists():
        return []
    out = []
    try:
        with path.open(newline="") as f:
            for r in csv.DictReader(f):
                leaves, taken = _num(r.get("leaves")), r.get("taken")
                if leaves is None or not taken:
                    continue
                try:
                    when = datetime.fromisoformat(taken)
                except ValueError:
                    continue
                out.append(Count(photo=r.get("photo", ""), taken=when, camera=r.get("camera", ""),
                                 kind=r.get("kind", ""), leaves=leaves, fruit=_num(r.get("fruit")) or 0,
                                 leaf_area=_num(r.get("leaf_area_pct"), float), model=r.get("model", "")))
    except (OSError, csv.Error):
        return []
    return sorted(out, key=lambda c: c.taken)


def daily(counts: list[Count]) -> list[Day]:
    by_day: dict[date, list[Count]] = {}
    for c in counts:
        by_day.setdefault(c.taken.date(), []).append(c)
    days = []
    for day in sorted(by_day):
        cs = by_day[day]
        areas = [c.leaf_area for c in cs if c.leaf_area is not None]
        days.append(Day(day=day, leaves=median(c.leaves for c in cs), low=min(c.leaves for c in cs),
                        high=max(c.leaves for c in cs), fruit=median(c.fruit for c in cs),
                        leaf_area=median(areas) if areas else None, photos=len(cs)))
    return days


def by_camera(counts: list[Count]) -> dict[str, list[Count]]:
    out: dict[str, list[Count]] = {}
    for c in counts:
        out.setdefault(c.camera, []).append(c)
    return dict(sorted(out.items()))


def model_label(model: str) -> str:
    """'r003-1a2b3c4d' → 'round 003'; 'medium_opensource-4e19fc5d' → 'medium_opensource'."""
    name = model.rsplit("-", 1)[0] if "-" in model else model
    return f"round {name[1:]}" if name[:1] == "r" and name[1:].isdigit() else name
