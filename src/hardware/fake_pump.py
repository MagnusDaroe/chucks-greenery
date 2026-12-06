"""A stand-in for WaterPump that only logs. Used by --dry-run (no GPIO needed)."""

import logging

log = logging.getLogger(__name__)


class FakePump:
    def __init__(self, pin: int, name: str = "pump", max_runtime: float = 30.0) -> None:
        self.name = name
        self.pin = pin
        self.max_runtime = max_runtime

    def run(self, seconds: float) -> float:
        seconds = min(max(seconds, 0.0), self.max_runtime)
        log.info("[dry-run] %s (pin %d) would run for %.1f s", self.name, self.pin, seconds)
        return seconds

    def close(self) -> None:
        pass

    def __enter__(self) -> "FakePump":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
