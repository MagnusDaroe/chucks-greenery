"""Take the photos that are due: timelapse, health and after-watering.

Run every minute by deploy/pi/greenery-capture.timer. Quiet when nothing is due.

    python3 src/capture.py              # real run (needs the Pi camera)
    python3 src/capture.py --dry-run    # log what would be taken, touch nothing
    python3 src/capture.py --status     # what was taken last, what's pending
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from greenery.camera import photos
from greenery.common.config import Config, ConfigError, load_config
from greenery.common.paths import DEFAULT_CONFIG, DEFAULT_DATA
from greenery.common.state import AlreadyRunning

log = logging.getLogger("capture")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Take the photos that are due.")
    p.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    p.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)
    p.add_argument("--dry-run", action="store_true", help="don't use the camera or save anything")
    p.add_argument("--status", action="store_true", help="show photo status, then exit")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


def print_status(config: Config, data_dir: Path, now: datetime) -> None:
    if config.lamp:
        state = "ON" if config.lamp.is_on(now) else "off"
        print(f"lamp: {state} (schedule {config.lamp.on:%H:%M}-{config.lamp.off:%H:%M})")
    state = photos.load_camera_state(data_dir)
    print("last photos:")
    for key, when in sorted(state.last.items()):
        print(f"  {key:<20} {when:%Y-%m-%d %H:%M}")
    if not state.last:
        print("  (none yet)")
    print("after-watering photos pending:")
    for p in state.pending:
        print(f"  {p.plant:<20} at {p.due:%Y-%m-%d %H:%M}")
    if not state.pending:
        print("  (none)")
    jobs, _ = photos.due_jobs(config, state, now)
    print("due right now: " + (", ".join(
        f"{j.kind}{' (' + j.plant + ')' if j.plant else ''}"
        + ("" if photos.lamp_allows(config, j.photo, now) else " [skipped: lamp off]")
        for j in jobs) or "nothing"))


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        config = load_config(args.config)
    except ConfigError as e:
        log.error("%s", e)
        return 2

    if args.status:
        print_status(config, args.data_dir, datetime.now())
        return 0
    if not config.cameras:
        log.debug("no cameras configured")
        return 0

    if args.dry_run:
        from greenery.camera.fake_camera import FakeCamera as Camera
    else:
        from greenery.camera.pi_camera import PiCamera as Camera

    try:
        photos.run_captures(config, args.data_dir, datetime.now(), Camera, args.dry_run)
    except AlreadyRunning:
        log.info("camera busy (a watering photo?); trying again next minute")
    return 0


if __name__ == "__main__":
    sys.exit(main())
