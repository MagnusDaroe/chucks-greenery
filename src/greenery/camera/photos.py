"""Photos: what is due, taking it, and remembering it.

Used by capture.py (timelapse, health, after-watering photos, every minute)
and by main.py (before-watering photo, and scheduling the after-watering one).

Both go through the camera lock, so only one program uses the camera at a time.
Nothing here ever raises into the watering code: a camera problem is logged,
and the plants still get their water.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from greenery.camera.schedule import latest_slot, latest_time_of_day
from greenery.common import outbox
from greenery.common.config import CameraConfig, Config, PhotoSettings, PlantConfig
from greenery.common.history import log_capture
from greenery.common.state import read_json, run_lock, write_json_atomic

log = logging.getLogger("photos")

CAMERA_LOCK = "camera.lock"
STATE_FILE = "camera_state.json"
HEALTH_MAX_LATENESS = timedelta(hours=1)      # later than this, a health photo is skipped
AFTER_MAX_LATENESS = timedelta(hours=1)       # same for after-watering photos
DARK_BRIGHTNESS = 10.0                         # 0-255; below this a photo counts as black
WATERING_LOCK_WAIT_S = 60.0                    # how long watering waits for the camera

CameraFactory = Callable[[CameraConfig], object]


# ---------------------------------------------------------------------------
# State: data/camera_state.json
# ---------------------------------------------------------------------------
@dataclass
class Pending:
    plant: str
    due: datetime


@dataclass
class CameraState:
    last: dict[str, datetime]   # "timelapse/cam1" -> slot of the last photo taken
    pending: list[Pending]      # after-watering photos still to take


def load_camera_state(data_dir: Path) -> CameraState:
    raw = read_json(data_dir / STATE_FILE)
    return CameraState(
        last={k: datetime.fromisoformat(v) for k, v in raw.get("last", {}).items()},
        pending=[Pending(p["plant"], datetime.fromisoformat(p["due"]))
                 for p in raw.get("pending", [])],
    )


def save_camera_state(data_dir: Path, state: CameraState) -> None:
    write_json_atomic(data_dir / STATE_FILE, {
        "last": {k: v.isoformat(timespec="seconds") for k, v in state.last.items()},
        "pending": [{"plant": p.plant, "due": p.due.isoformat(timespec="seconds")}
                    for p in state.pending],
    })


# ---------------------------------------------------------------------------
# What is due
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Job:
    kind: str                 # timelapse | health | before_watering | after_watering
    photo: PhotoSettings
    slot: datetime            # the scheduled moment this photo belongs to
    key: str | None = None    # state key for timelapse/health
    plant: str | None = None  # for watering photos
    pending: Pending | None = None


def due_jobs(config: Config, state: CameraState, now: datetime) -> tuple[list[Job], list[Pending]]:
    """Photos to take now, and after-watering photos that are too late to bother."""
    jobs: list[Job] = []

    tl = config.timelapse
    if tl:
        start, end = tl.window or (config.lamp.on, config.lamp.off)
        slot = latest_slot(now, start, end, tl.every)
        key = f"timelapse/{tl.photo.camera}"
        if slot and (key not in state.last or state.last[key] < slot):
            jobs.append(Job("timelapse", tl.photo, slot, key=key))

    health = config.health
    if health:
        slot = latest_time_of_day(now, health.at, HEALTH_MAX_LATENESS)
        key = f"health/{health.photo.camera}"
        if slot and (key not in state.last or state.last[key] < slot):
            jobs.append(Job("health", health.photo, slot, key=key))

    stale: list[Pending] = []
    wp = config.watering_photos
    for p in state.pending:
        if p.due > now:
            continue
        if wp is None or wp.after is None or now - p.due > AFTER_MAX_LATENESS:
            stale.append(p)
        else:
            jobs.append(Job("after_watering", wp.photo, p.due, plant=p.plant, pending=p))
    return jobs, stale


def lamp_allows(config: Config, photo: PhotoSettings, now: datetime) -> bool:
    return photo.outside_lamp == "take" or config.lamp is None or config.lamp.is_on(now)


# ---------------------------------------------------------------------------
# Taking a photo
# ---------------------------------------------------------------------------
def take_photo(job: Job, config: Config, data_dir: Path, now: datetime,
               make_camera: CameraFactory, dry_run: bool) -> Path:
    cam_cfg = config.cameras[job.photo.camera]
    path = outbox.image_path(data_dir, now, cam_cfg.name, job.kind, job.plant)
    p = job.photo
    meta = make_camera(cam_cfg).capture(path, p.width, p.height, p.quality)

    dark = meta.get("brightness") is not None and meta["brightness"] < DARK_BRIGHTNESS
    if dark:
        log.warning("%s photo from %s is almost black (brightness %.1f/255). "
                    "Is the lamp really on? Its timer may disagree with [lamp] in the config.",
                    job.kind, cam_cfg.name, meta["brightness"])
    else:
        log.info("%s photo%s %s: %s", job.kind, f" ({job.plant})" if job.plant else "",
                 "not saved (dry run)" if dry_run else "saved", path.name)

    if not dry_run:
        log_capture(outbox.captures_csv(data_dir, now), now,
                    camera=cam_cfg.name, kind=job.kind, plant=job.plant or "",
                    plants_in_view=";".join(cam_cfg.plants),
                    file=str(path.relative_to(outbox.outbox_dir(data_dir))),
                    dark=int(dark), **{"width": p.width, "height": p.height, **meta})
    return path


def run_captures(config: Config, data_dir: Path, now: datetime,
                 make_camera: CameraFactory, dry_run: bool = False) -> int:
    """Take every photo that is due. Caller handles AlreadyRunning from the lock.
    Returns how many photos were taken."""
    taken = 0
    with run_lock(data_dir / CAMERA_LOCK):
        state = load_camera_state(data_dir)
        jobs, stale = due_jobs(config, state, now)

        for p in stale:
            log.warning("after-watering photo for %s (due %s) dropped: too late or no longer configured",
                        p.plant, p.due.isoformat(" ", "minutes"))
            state.pending.remove(p)

        for job in jobs:
            if not lamp_allows(config, job.photo, now):
                log.info("%s photo skipped: the lamp is off", job.kind)
            else:
                try:
                    take_photo(job, config, data_dir, now, make_camera, dry_run)
                    taken += 1
                except Exception:
                    log.exception("%s photo failed; will retry next minute", job.kind)
                    continue   # not marked done, so it is tried again
            # done (taken or deliberately skipped)
            if job.key:
                state.last[job.key] = job.slot
            if job.pending:
                state.pending.remove(job.pending)

        if not dry_run and (jobs or stale):
            save_camera_state(data_dir, state)
    return taken


# ---------------------------------------------------------------------------
# Watering photos (called from main.py)
# ---------------------------------------------------------------------------
class WateringPhotographer:
    """Takes the before-watering photo and schedules the after-watering one.
    Never raises: watering must go ahead whatever the camera does."""

    def __init__(self, config: Config, data_dir: Path, make_camera: CameraFactory,
                 dry_run: bool = False) -> None:
        self.config = config
        self.data_dir = data_dir
        self.make_camera = make_camera
        self.dry_run = dry_run
        self.wp = config.watering_photos

    def _applies(self, plant: PlantConfig) -> bool:
        return self.wp is not None and self.config.cameras[self.wp.photo.camera].sees(plant.name)

    def before(self, plant: PlantConfig, now: datetime) -> None:
        if not self._applies(plant) or not self.wp.before:
            return
        if not lamp_allows(self.config, self.wp.photo, now):
            log.info("before-watering photo for %s skipped: the lamp is off", plant.name)
            return
        try:
            with run_lock(self.data_dir / CAMERA_LOCK, timeout=WATERING_LOCK_WAIT_S):
                take_photo(Job("before_watering", self.wp.photo, now, plant=plant.name),
                           self.config, self.data_dir, now, self.make_camera, self.dry_run)
        except Exception:
            log.exception("before-watering photo for %s failed; watering anyway", plant.name)

    def schedule_after(self, plant: PlantConfig, watered_at: datetime) -> None:
        if not self._applies(plant) or self.wp.after is None:
            return
        due = watered_at + self.wp.after
        if self.dry_run:
            log.info("[dry-run] would take an after-watering photo of %s at %s",
                     plant.name, due.isoformat(" ", "minutes"))
            return
        try:
            with run_lock(self.data_dir / CAMERA_LOCK, timeout=WATERING_LOCK_WAIT_S):
                state = load_camera_state(self.data_dir)
                state.pending.append(Pending(plant.name, due))
                save_camera_state(self.data_dir, state)
            log.info("after-watering photo of %s scheduled for %s",
                     plant.name, due.isoformat(" ", "minutes"))
        except Exception:
            log.exception("couldn't schedule after-watering photo for %s", plant.name)
