"""Check every plant and water the ones that are due.

Meant to be run often (e.g. every 15 min by deploy/greenery.timer). Each run
is short: it decides what is due, waters it, records it, and exits.

    python3 src/main.py              # real run (needs the Pi + gpiozero)
    python3 src/main.py --dry-run    # just log what would happen
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from config import ConfigError, load_config
from history import log_watering
from scheduler import is_due, next_due
from state import AlreadyRunning, load_state, run_lock, save_state

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("greenery")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Water the plants that are due.")
    p.add_argument("--config", type=Path, default=ROOT / "config" / "config.toml")
    p.add_argument("--data-dir", type=Path, default=ROOT / "data")
    p.add_argument("--dry-run", action="store_true", help="don't touch GPIO or save state")
    p.add_argument("--check-config", action="store_true",
                   help="only validate the config file, then exit")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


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

    if args.check_config:
        log.info("config OK: %d pump(s), %d plant(s)", len(config.pumps), len(config.plants))
        return 0

    if args.dry_run:
        from hardware.fake_pump import FakePump as Pump
    else:
        from hardware.pump import WaterPump as Pump

    state_path = args.data_dir / "state.json"
    history_path = args.data_dir / "waterings.csv"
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

                log.info("%s: watering %g ml (%.1f s on %s)",
                         plant.name, plant.amount_ml, seconds, pump_cfg.name)
                with Pump(pin=pump_cfg.pin, name=pump_cfg.name,
                          max_runtime=pump_cfg.max_runtime) as pump:
                    ran = pump.run(seconds)

                if not args.dry_run:
                    log_watering(history_path, now, plant.name, pump_cfg.name,
                                 amount_ml=ran * pump_cfg.flow_ml_per_s, seconds=ran)
    except AlreadyRunning as e:
        log.warning("%s; skipping this run", e)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
