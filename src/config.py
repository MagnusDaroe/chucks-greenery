"""Load and validate config/config.toml into typed objects."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from datetime import time, timedelta
from pathlib import Path


class ConfigError(ValueError):
    """Raised when the config file is missing fields or inconsistent."""


@dataclass(frozen=True)
class PumpConfig:
    name: str
    pin: int
    flow_ml_per_s: float
    max_runtime: float = 30.0


@dataclass(frozen=True)
class PlantConfig:
    name: str
    pump: str
    amount_ml: float
    every: timedelta
    at: time | None = None


@dataclass(frozen=True)
class Config:
    pumps: dict[str, PumpConfig]
    plants: list[PlantConfig]

    def seconds_for(self, plant: PlantConfig) -> float:
        """How long the plant's pump must run to deliver plant.amount_ml."""
        return plant.amount_ml / self.pumps[plant.pump].flow_ml_per_s


_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)([dhm])")
_UNITS = {"d": "days", "h": "hours", "m": "minutes"}


def parse_duration(text: str) -> timedelta:
    """Parse "2d", "6h", "30m" or combinations like "1d12h" into a timedelta."""
    compact = text.replace(" ", "").lower()
    parts = _DURATION_PART.findall(compact)
    if not parts or "".join(n + u for n, u in parts) != compact:
        raise ConfigError(f"invalid duration {text!r} (use e.g. '2d', '6h', '1d12h')")
    delta = timedelta()
    for number, unit in parts:
        delta += timedelta(**{_UNITS[unit]: float(number)})
    if delta <= timedelta():
        raise ConfigError(f"duration {text!r} must be greater than zero")
    return delta


def parse_time_of_day(text: str) -> time:
    try:
        return time.fromisoformat(text)
    except ValueError:
        raise ConfigError(f"invalid time {text!r} (use HH:MM, e.g. '07:00')") from None


def _require(entry: dict, key: str, where: str):
    if key not in entry:
        raise ConfigError(f"{where}: missing required field {key!r}")
    return entry[key]


def _positive(value, field: str, where: str) -> float:
    if not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError(f"{where}: {field} must be a number greater than 0")
    return float(value)


def _parse_pump(entry: dict) -> PumpConfig:
    name = _require(entry, "name", "pump")
    where = f"pump {name!r}"
    pin = _require(entry, "pin", where)
    if not isinstance(pin, int) or pin < 0:
        raise ConfigError(f"{where}: pin must be a non-negative integer")
    return PumpConfig(
        name=name,
        pin=pin,
        flow_ml_per_s=_positive(_require(entry, "flow_ml_per_s", where), "flow_ml_per_s", where),
        max_runtime=_positive(entry.get("max_runtime", 30.0), "max_runtime", where),
    )


def _parse_plant(entry: dict) -> PlantConfig:
    name = _require(entry, "name", "plant")
    where = f"plant {name!r}"
    every = parse_duration(_require(entry, "every", where))
    at = parse_time_of_day(entry["at"]) if "at" in entry else None
    if at is not None and every % timedelta(days=1):
        raise ConfigError(f"{where}: 'at' only makes sense when 'every' is whole days")
    return PlantConfig(
        name=name,
        pump=_require(entry, "pump", where),
        amount_ml=_positive(_require(entry, "amount_ml", where), "amount_ml", where),
        every=every,
        at=at,
    )


def parse_config(data: dict) -> Config:
    pumps: dict[str, PumpConfig] = {}
    for entry in data.get("pumps", []):
        pump = _parse_pump(entry)
        if pump.name in pumps:
            raise ConfigError(f"duplicate pump name {pump.name!r}")
        pumps[pump.name] = pump

    plants: list[PlantConfig] = []
    seen: set[str] = set()
    for entry in data.get("plants", []):
        plant = _parse_plant(entry)
        if plant.name in seen:
            raise ConfigError(f"duplicate plant name {plant.name!r}")
        seen.add(plant.name)
        if plant.pump not in pumps:
            raise ConfigError(f"plant {plant.name!r}: unknown pump {plant.pump!r}")
        plants.append(plant)

    config = Config(pumps=pumps, plants=plants)

    # Fail loudly at load time rather than having the pump silently cap the run.
    for plant in plants:
        pump = pumps[plant.pump]
        needed = config.seconds_for(plant)
        if needed > pump.max_runtime:
            raise ConfigError(
                f"plant {plant.name!r}: {plant.amount_ml:g} ml needs {needed:.1f} s, "
                f"but pump {pump.name!r} max_runtime is {pump.max_runtime:g} s"
            )
    return config


def load_config(path: Path) -> Config:
    if not path.exists():
        raise ConfigError(
            f"config file not found: {path} "
            "(copy config/config.example.toml to config/config.toml)"
        )
    with path.open("rb") as f:
        return parse_config(tomllib.load(f))
