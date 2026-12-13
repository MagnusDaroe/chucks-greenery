"""Run a pump by hand, by volume or by time. Handy for calibration and testing.

    python3 src/dispense.py pump1 100            # dispense 100 ml
    python3 src/dispense.py pump1 --seconds 1    # run for exactly 1 s
    python3 src/dispense.py pump1 100 --dry-run  # show what would happen
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from greenery.common.config import ConfigError, load_config
from greenery.common.paths import DEFAULT_CONFIG, DEFAULT_DATA
from greenery.common.state import AlreadyRunning, run_lock

log = logging.getLogger("dispense")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run a pump by hand.")
    p.add_argument("pump", help="pump name from the config, e.g. pump1")
    p.add_argument("ml", type=float, nargs="?", help="amount to dispense in ml")
    p.add_argument("--seconds", type=float, help="run for this many seconds instead of ml")
    p.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    p.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)
    p.add_argument("--dry-run", action="store_true", help="don't touch GPIO")
    args = p.parse_args(argv)
    if (args.ml is None) == (args.seconds is None):
        p.error("give exactly one of: an amount in ml, or --seconds")
    if (args.ml if args.ml is not None else args.seconds) <= 0:
        p.error("amount must be greater than 0")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    try:
        config = load_config(args.config)
    except ConfigError as e:
        log.error("%s", e)
        return 2

    pump_cfg = config.pumps.get(args.pump)
    if pump_cfg is None:
        log.error("unknown pump %r (known: %s)", args.pump, ", ".join(config.pumps) or "none")
        return 2

    seconds = args.seconds if args.seconds is not None else args.ml / pump_cfg.flow_ml_per_s
    if seconds > pump_cfg.max_runtime:
        log.error("%.2f s exceeds %s max_runtime of %g s (= %g ml); refusing",
                  seconds, pump_cfg.name, pump_cfg.max_runtime,
                  pump_cfg.max_runtime * pump_cfg.flow_ml_per_s)
        return 2

    if args.dry_run:
        from greenery.watering.fake_pump import FakePump as Pump
    else:
        from greenery.watering.pump import WaterPump as Pump

    try:
        # Same lock as the scheduled run, so the two can never drive pumps at once.
        with run_lock(args.data_dir / "greenery.lock"):
            with Pump(pin=pump_cfg.pin, name=pump_cfg.name,
                      max_runtime=pump_cfg.max_runtime) as pump:
                ran = pump.run(seconds)
    except AlreadyRunning as e:
        log.error("%s; try again in a moment", e)
        return 1

    print(f"{pump_cfg.name}: ran {ran:.2f} s ≈ {ran * pump_cfg.flow_ml_per_s:.0f} ml "
          f"(at {pump_cfg.flow_ml_per_s:g} ml/s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
