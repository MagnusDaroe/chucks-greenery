"""Leaf and fruit counts from chucks-greenery-vision (results/counts.csv), per camera and day.

The vision repo counts every archived photo with its current best model and counts
everything again when a better model is promoted. This module only reads that file:
it needs no model and no PyTorch.
"""

from __future__ import annotations

import csv
import json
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


def results_dir(counts: Path | None) -> Path | None:
    """counts.csv lives in the vision repo's results/ folder, next to outlines/ and calibration.json."""
    return counts.parent if counts else None


def outlines(counts: Path | None, photo: str) -> dict | None:
    """Outlines of one photo for the website: {"leaf": ["x,y x,y ...", ...], "fruit": [...]}.

    photo is the archive path below images/, e.g. "2026-12-14/cam1_timelapse_...jpg".
    Coordinates are 0-1 (fractions of the photo), ready for an SVG polygon in a 0 0 1 1 box.
    None if the photo has no outlines (not counted yet, or too dark).
    """
    root = results_dir(counts)
    if root is None:
        return None
    base = (root / "outlines").resolve()
    path = (base / photo).with_suffix(".txt").resolve()
    if not path.is_relative_to(base) or not path.is_file():
        return None
    out: dict[str, list[str]] = {"leaf": [], "fruit": []}
    for name, pts in read_outline_file(path, _class_names(base)):
        out.setdefault(name, []).append(" ".join(f"{x:.4f},{y:.4f}" for x, y in pts))
    return out


Polygon = list[tuple[float, float]]


def _class_names(outlines_dir: Path) -> list[str]:
    try:
        return json.loads((outlines_dir / "classes.json").read_text())
    except (OSError, ValueError):
        return ["fruit", "leaf"]


def read_outline_file(path: Path, names: list[str]) -> list[tuple[str, Polygon]]:
    """YOLO polygon lines → [(class name, [(x, y), ...])], coordinates 0-1. Bad lines are skipped."""
    found = []
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return found
    for line in lines:
        v = line.split()
        if len(v) < 7 or (len(v) - 1) % 2 or not v[0].isdigit() or int(v[0]) >= len(names):
            continue
        try:
            xy = [float(x) for x in v[1:]]
        except ValueError:
            continue
        found.append((names[int(v[0])], list(zip(xy[::2], xy[1::2]))))
    return found


def calibration(counts: Path | None) -> dict | None:
    """How the counting model compares with the hand-labelled test set (see the vision repo)."""
    root = results_dir(counts)
    try:
        return json.loads((root / "calibration.json").read_text()) if root else None
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Growth: leaf sizes and where the leaves are, from the saved outlines
# ---------------------------------------------------------------------------
# Leaf size bins: % of the photo, each bin √2 × the one before (a doubling every two bins).
SIZE_EDGES = [round(0.025 * 2 ** (k / 2), 4) for k in range(13)]     # 0.025 … 1.6 %
GRID_W, GRID_H = 72, 86          # coverage map cells (same shape as the 2166 × 2592 photos)


def polygon_area(pts: Polygon) -> float:
    """Area as a % of the photo (coordinates are fractions of width and height)."""
    s = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))
    return abs(s) / 2 * 100


def day_leaves(counts_path: Path | None, counts: list[Count], day: date, kind: str = "timelapse") -> list[list[Polygon]]:
    """Leaf outlines of every photo of one kind on one day (one list of polygons per photo)."""
    root = results_dir(counts_path)
    if root is None:
        return []
    base = root / "outlines"
    names = _class_names(base)
    photos = []
    for c in counts:
        if c.taken.date() == day and c.kind == kind:
            path = (base / c.photo).with_suffix(".txt")
            if path.is_file():
                photos.append([pts for name, pts in read_outline_file(path, names) if name == "leaf"])
    return photos


def size_histogram(photos: list[list[Polygon]]) -> list[float]:
    """Leaves per photo in each size bin (averaged over the day's photos). Sizes outside the
    bins go into the first or last bin."""
    bins = [0.0] * (len(SIZE_EDGES) - 1)
    for leaves in photos:
        for pts in leaves:
            a = polygon_area(pts)
            i = next((k for k in range(len(bins)) if a < SIZE_EDGES[k + 1]), len(bins) - 1)
            bins[i] += 1
    return [b / len(photos) for b in bins] if photos else bins


def median_size(photos: list[list[Polygon]]) -> float | None:
    sizes = [polygon_area(p) for leaves in photos for p in leaves]
    return median(sizes) if sizes else None


def _fill(grid: list[list[int]], pts: Polygon, w: int, h: int) -> None:
    """Scanline fill: mark the cells whose centre lies inside the polygon."""
    xy = [(x * w, y * h) for x, y in pts]
    ys = [y for _, y in xy]
    for row in range(max(0, int(min(ys))), min(h, int(max(ys)) + 1)):
        cy = row + 0.5
        xs = []
        for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1]):
            if (y1 <= cy < y2) or (y2 <= cy < y1):
                xs.append(x1 + (cy - y1) * (x2 - x1) / (y2 - y1))
        xs.sort()
        for a, b in zip(xs[::2], xs[1::2]):
            for col in range(max(0, int(a + 0.5)), min(w, int(b + 0.5))):
                grid[row][col] = 1


def coverage(photos: list[list[Polygon]], w: int = GRID_W, h: int = GRID_H) -> list[list[float]]:
    """Per cell: the share of the day's photos in which a leaf covers it (0-1).
    Averaging over the day keeps a leaf that sways from counting as growth."""
    total = [[0.0] * w for _ in range(h)]
    for leaves in photos:
        grid = [[0] * w for _ in range(h)]
        for pts in leaves:
            _fill(grid, pts, w, h)
        for r in range(h):
            for c in range(w):
                total[r][c] += grid[r][c]
    n = max(len(photos), 1)
    return [[v / n for v in row] for row in total]


def centre(cover: list[list[float]]) -> tuple[float, float] | None:
    """Where the leaves are on average, as fractions of width and height (cells weighted by cover)."""
    s = sx = sy = 0.0
    for r, row in enumerate(cover):
        for c, v in enumerate(row):
            s += v; sx += v * (c + 0.5); sy += v * (r + 0.5)
    return (sx / s / len(cover[0]), sy / s / len(cover)) if s else None


def smooth(cover: list[list[float]]) -> list[list[float]]:
    """3 × 3 average: a leaf that shifted a little between days no longer reads as growth."""
    h, w = len(cover), len(cover[0])
    out = [[0.0] * w for _ in range(h)]
    for r in range(h):
        for c in range(w):
            vals = [cover[rr][cc] for rr in range(max(0, r - 1), min(h, r + 2))
                    for cc in range(max(0, c - 1), min(w, c + 2))]
            out[r][c] = sum(vals) / len(vals)
    return out


def drop_specks(mask: list[list[bool]], min_cells: int = 6) -> list[list[bool]]:
    """Remove patches smaller than min_cells (4-connected): noise, not a change in the plant."""
    h, w = len(mask), len(mask[0])
    seen = [[False] * w for _ in range(h)]
    out = [[False] * w for _ in range(h)]
    for r in range(h):
        for c in range(w):
            if not mask[r][c] or seen[r][c]:
                continue
            patch, stack = [], [(r, c)]
            seen[r][c] = True
            while stack:
                y, x = stack.pop()
                patch.append((y, x))
                for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                    if 0 <= ny < h and 0 <= nx < w and mask[ny][nx] and not seen[ny][nx]:
                        seen[ny][nx] = True
                        stack.append((ny, nx))
            if len(patch) >= min_cells:
                for y, x in patch:
                    out[y][x] = True
    return out


def changes(now: list[list[float]], then: list[list[float]]) -> tuple[list[list[bool]], list[list[bool]]]:
    """(new, gone): areas with leaves on one day and clearly not on the other, after smoothing."""
    a, b = smooth(now), smooth(then)
    new = [[x >= .5 and y < .15 for x, y in zip(ra, rb)] for ra, rb in zip(a, b)]
    gone = [[y >= .5 and x < .15 for x, y in zip(ra, rb)] for ra, rb in zip(a, b)]
    return drop_specks(new), drop_specks(gone)
