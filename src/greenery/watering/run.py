"""Check every plant and water the ones that are due.

Meant to be run often (every 15 min by deploy/pi/greenery.timer). Each run
is short: it decides what is due, waters it, records it, and exits.

    python3 src/main.py              # real run (needs the Pi + gpiozero)
    python3 src/main.py --dry-run    # just log what would happen
    python3 src/main.py --status     # table: last watered / next due per plant
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

from greenery.camera.photos import WateringPhotographer
from greenery.common import outbox
from greenery.common.config import Config, ConfigError, load_config
from greenery.common.history import log_watering
from greenery.common.paths import DEFAULT_CONFIG, DEFAULT_DATA
from greenery.pi_status import write_status
from greenery.common.state import AlreadyRunning, load_state, run_lock, save_state
from greenery.watering.schedule import is_due, next_due

log = logging.getLogger("greenery")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Water the plants that are due.")
    p.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    p.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)
    p.add_argument("--dry-run", action="store_true", help="don't touch GPIO or save state")
    p.add_argument("--check-config", action="store_true",
                   help="only validate the config file, then exit")
    p.add_argument("--status", action="store_true",
                   help="show last/next watering per plant, then exit")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


def format_duration(delta: timedelta) -> str:
    """timedelta -> compact '4d 19h' / '1d12h'-style text (minute precision)."""
    minutes = int(delta.total_seconds() // 60)
    days, rest = divmod(minutes, 24 * 60)
    hours, mins = divmod(rest, 60)
    parts = [f"{n}{unit}" for n, unit in ((days, "d"), (hours, "h"), (mins, "m")) if n]
    return " ".join(parts) or "0m"


def print_status(config: Config, data_dir: Path, now: datetime) -> None:
    state = load_state(data_dir / "state.json")
    rows = [("PLANT", "PUMP", "AMOUNT", "SCHEDULE", "LAST WATERED", "NEXT DUE", "")]
    for plant in config.plants:
        last = state.get(plant.name)
        due = next_due(plant, last, now)
        schedule = format_duration(plant.every).replace(" ", "")
        if plant.at is not None:
            schedule += f" @ {plant.at:%H:%M}"
        rows.append((
            plant.name,
            plant.pump,
            f"{plant.amount_ml:g} ml",
            schedule,
            f"{last:%Y-%m-%d %H:%M}" if last else "never",
            f"{due:%Y-%m-%d %H:%M}",
            "DUE NOW" if now >= due else f"in {format_duration(due - now)}",
        ))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    for row in rows:
        print("  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip())
    print(f"\n(now {now:%Y-%m-%d %H:%M}; checks run at :00 :15 :30 :45)")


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

    for warning in config.warnings:
        log.warning("config: %s", warning)

    if args.check_config:
        log.info("config OK: %d pump(s), %d plant(s), %d camera(s)",
                 len(config.pumps), len(config.plants), len(config.cameras))
        return 0

    if args.status:
        print_status(config, args.data_dir, datetime.now())
        return 0

    if args.dry_run:
        from greenery.watering.fake_pump import FakePump as Pump
    else:
        from greenery.watering.pump import WaterPump as Pump

    def make_camera(cam_cfg):
        # Imported only when a photo is actually taken, so a missing or broken
        # camera library can never stop the watering.
        if args.dry_run:
            from greenery.camera.fake_camera import FakeCamera
            return FakeCamera(cam_cfg)
        from greenery.camera.pi_camera import PiCamera
        return PiCamera(cam_cfg)

    photographer = WateringPhotographer(config, args.data_dir, make_camera, args.dry_run)
    state_path = args.data_dir / "state.json"
    if not args.dry_run:
        moved = outbox.migrate_legacy_waterings(args.data_dir)
        if moved:
            log.info("moved %d rows from data/waterings.csv into data/outbox/", moved)
    try:
        with run_lock(args.data_dir / "greenery.lock"):
            state = load_state(state_path)
            now = datetime.now()

            for plant in config.plants:
                last = state.get(plant.name)
                if not is_due(plant, last, now):
                    log.info("%s: not due (next %s)", plant.name,
                             next_due(plant, last, now).isoformat(" ", "minutes"))
                    continue

                pump_cfg = config.pumps[plant.pump]
                seconds = config.seconds_for(plant)

                # Record *before* pumping: if something crashes mid-run we'd
                # rather skip one watering than retry every 15 min and flood.
                if not args.dry_run:
                    state[plant.name] = now
                    save_state(state_path, state)

                photographer.before(plant, datetime.now())

                log.info("%s: watering %g ml (%.1f s on %s)",
                         plant.name, plant.amount_ml, seconds, pump_cfg.name)
                with Pump(pin=pump_cfg.pin, name=pump_cfg.name,
                          max_runtime=pump_cfg.max_runtime) as pump:
                    ran = pump.run(seconds)

                if not args.dry_run:
                    log_watering(outbox.watering_csv(args.data_dir, now), now,
                                 plant.name, pump_cfg.name,
                                 amount_ml=ran * pump_cfg.flow_ml_per_s, seconds=ran)
                photographer.schedule_after(plant, datetime.now())
    except AlreadyRunning as e:
        log.warning("%s; skipping this run", e)
        return 1

    if not args.dry_run:
        write_status(config, args.data_dir, datetime.now())
    return 0


if __name__ == "__main__":
    sys.exit(main())
