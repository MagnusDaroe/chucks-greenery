"""A snapshot of how the Pi is doing, for the server's website.

Written by the watering check (every 15 min) to data/outbox/status/pi.json.
The server's pull moves it into its archive like everything else in the
outbox, so the website always has the latest one (and can tell how old it is).
"""

from __future__ import annotations

import dataclasses
import logging
import subprocess
from datetime import datetime
from pathlib import Path

from greenery.camera import photos
from greenery.camera.schedule import next_slot, next_time_of_day
from greenery.common import outbox, system
from greenery.common.config import Config
from greenery.common.paths import ROOT
from greenery.common.state import load_state, write_json_atomic
from greenery.watering.schedule import next_due

log = logging.getLogger("pi_status")


def status_path(data_dir: Path) -> Path:
    return outbox.outbox_dir(data_dir) / "status" / "pi.json"


def _iso(when: datetime | None) -> str | None:
    return when.astimezone().isoformat(timespec="seconds") if when else None


def _version() -> dict:
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%h|%cI|%s"],
                             capture_output=True, text=True, timeout=10).stdout.strip()
        commit, when, subject = out.split("|", 2)
        return {"commit": commit, "date": when, "subject": subject}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def build_status(config: Config, data_dir: Path, now: datetime) -> dict:
    watered = load_state(data_dir / "state.json")
    plants = []
    for plant in config.plants:
        last = watered.get(plant.name)
        plants.append({
            "name": plant.name, "pump": plant.pump, "amount_ml": plant.amount_ml,
            "every_hours": plant.every.total_seconds() / 3600,
            "at": plant.at.strftime("%H:%M") if plant.at else None,
            "last_watered": _iso(last), "next_due": _iso(next_due(plant, last, now)),
        })

    cam_state = photos.load_camera_state(data_dir)
    next_photos = {}
    if config.timelapse:
        start, end = config.timelapse.window or (config.lamp.on, config.lamp.off)
        next_photos["timelapse"] = _iso(next_slot(now, start, end, config.timelapse.every))
    if config.health:
        next_photos["health"] = _iso(next_time_of_day(now, config.health.at))

    images = list((outbox.outbox_dir(data_dir) / "images").rglob("*.jpg"))
    info = system.gather(data_dir)
    return {
        "generated": _iso(now),
        "version": _version(),
        "plants": plants,
        "lamp": ({"on": config.lamp.on.strftime("%H:%M"), "off": config.lamp.off.strftime("%H:%M"),
                  "is_on": config.lamp.is_on(now)} if config.lamp else None),
        "photos": {
            "last": {k: _iso(v) for k, v in cam_state.last.items()},
            "next": next_photos,
            "pending_after_watering": [{"plant": p.plant, "due": _iso(p.due)}
                                       for p in cam_state.pending],
        },
        "outbox": {"photos_waiting": len(images),
                   "bytes_waiting": sum(p.stat().st_size for p in images)},
        "warnings": list(config.warnings),
        "system": dataclasses.asdict(info),
    }


def write_status(config: Config, data_dir: Path, now: datetime) -> None:
    """Never raises: the status is nice to have, watering is what matters."""
    try:
        write_json_atomic(status_path(data_dir), build_status(config, data_dir, now))
    except Exception:
        log.exception("couldn't write the Pi status for the server")
