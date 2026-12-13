"""Load and validate config/config.toml into typed objects."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field, replace
from datetime import datetime, time, timedelta
from pathlib import Path


class ConfigError(ValueError):
    """Raised when the config file is missing fields or inconsistent."""


# ---------------------------------------------------------------------------
# Watering
# ---------------------------------------------------------------------------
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


# ---------------------------------------------------------------------------
# Lamp and camera
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LampConfig:
    """When the grow lamp is on. The lamp has its own timer; the Pi only reads this."""
    on: time
    off: time

    def is_on(self, when: datetime) -> bool:
        t = when.time()
        if self.on < self.off:
            return self.on <= t < self.off
        return t >= self.on or t < self.off  # on-period crosses midnight


@dataclass(frozen=True)
class CameraConfig:
    name: str
    plants: tuple[str, ...] = ()          # plants in view; empty = all plants
    width: int = 4608
    height: int = 2592
    quality: int = 90
    # Fixed settings. None = let the camera decide automatically.
    exposure_us: int | None = None
    gain: float | None = None
    awb_gains: tuple[float, float] | None = None
    lens_position: float | None = None
    # Framing, applied before saving: see greenery/camera/framing.py
    crop: tuple[float, float, float, float] | None = None
    rotate: int = 0

    def sees(self, plant: str) -> bool:
        return not self.plants or plant in self.plants


@dataclass(frozen=True)
class PhotoSettings:
    """What every photo type has: which camera, what size, and what to do in the dark."""
    camera: str
    width: int
    height: int
    quality: int
    outside_lamp: str  # "skip" | "take"


@dataclass(frozen=True)
class TimelapseConfig:
    photo: PhotoSettings
    every: timedelta
    window: tuple[time, time] | None  # None = follow the lamp


@dataclass(frozen=True)
class HealthConfig:
    photo: PhotoSettings
    at: tuple[time, ...]


@dataclass(frozen=True)
class WateringPhotosConfig:
    photo: PhotoSettings
    before: bool
    after: timedelta | None


@dataclass(frozen=True)
class Config:
    pumps: dict[str, PumpConfig]
    plants: list[PlantConfig]
    lamp: LampConfig | None = None
    cameras: dict[str, CameraConfig] = field(default_factory=dict)
    timelapse: TimelapseConfig | None = None
    health: HealthConfig | None = None
    watering_photos: WateringPhotosConfig | None = None
    warnings: tuple[str, ...] = ()  # valid but probably not what you want

    def seconds_for(self, plant: PlantConfig) -> float:
        """How long the plant's pump must run to deliver plant.amount_ml."""
        return plant.amount_ml / self.pumps[plant.pump].flow_ml_per_s


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------
_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)([dhm])")
_UNITS = {"d": "days", "h": "hours", "m": "minutes"}
OUTSIDE_LAMP_CHOICES = ("skip", "take")


def parse_duration(text: str) -> timedelta:
    """Parse "2d", "6h", "30m" or combinations like "1d12h" into a timedelta."""
    if not isinstance(text, str):
        raise ConfigError(f"invalid duration {text!r} (use e.g. '2d', '6h', '1d12h')")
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
    except (TypeError, ValueError):
        raise ConfigError(f"invalid time {text!r} (use HH:MM, e.g. '07:00')") from None


def _require(entry: dict, key: str, where: str):
    if key not in entry:
        raise ConfigError(f"{where}: missing required field {key!r}")
    return entry[key]


def _positive(value, field_name: str, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError(f"{where}: {field_name} must be a number greater than 0")
    return float(value)


def _int_in(value, field_name: str, where: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ConfigError(f"{where}: {field_name} must be a whole number from {lo} to {hi}")
    return value


def _time_pair(value, field_name: str, where: str) -> tuple[time, time]:
    if not isinstance(value, list) or len(value) != 2:
        raise ConfigError(f"{where}: {field_name} must be [\"HH:MM\", \"HH:MM\"]")
    start, end = (parse_time_of_day(v) for v in value)
    if start == end:
        raise ConfigError(f"{where}: {field_name} start and end can't be the same time")
    return start, end


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------
def _parse_pump(entry: dict) -> PumpConfig:
    name = _require(entry, "name", "pump")
    where = f"pump {name!r}"
    pin = _require(entry, "pin", where)
    if isinstance(pin, bool) or not isinstance(pin, int) or pin < 0:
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


def _parse_lamp(entry: dict) -> LampConfig:
    on = parse_time_of_day(_require(entry, "on", "lamp"))
    off = parse_time_of_day(_require(entry, "off", "lamp"))
    if on == off:
        raise ConfigError("lamp: 'on' and 'off' can't be the same time")
    return LampConfig(on=on, off=off)


def _parse_camera(entry: dict, plant_names: set[str]) -> CameraConfig:
    name = _require(entry, "name", "camera")
    where = f"camera {name!r}"
    plants = entry.get("plants", [])
    if not isinstance(plants, list):
        raise ConfigError(f"{where}: plants must be a list of plant names")
    for plant in plants:
        if plant not in plant_names:
            raise ConfigError(f"{where}: unknown plant {plant!r}")

    awb = entry.get("awb_gains")
    if awb is not None:
        if not isinstance(awb, list) or len(awb) != 2:
            raise ConfigError(f"{where}: awb_gains must be [red, blue], e.g. [1.6, 1.3]")
        awb = (_positive(awb[0], "awb_gains", where), _positive(awb[1], "awb_gains", where))
    lens = entry.get("lens_position")
    if lens is not None and (isinstance(lens, bool) or not isinstance(lens, (int, float)) or lens < 0):
        raise ConfigError(f"{where}: lens_position must be a number >= 0 (0 = infinity)")

    crop = entry.get("crop")
    if crop is not None:
        if (not isinstance(crop, list) or len(crop) != 4
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in crop)):
            raise ConfigError(f"{where}: crop must be [x, y, width, height] as fractions 0-1")
        x, y, w, h = (float(v) for v in crop)
        if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1
                and x + w <= 1.0001 and y + h <= 1.0001):
            raise ConfigError(f"{where}: crop must stay inside the frame "
                              "(x + width <= 1 and y + height <= 1)")
        crop = (x, y, w, h)
    rotate = entry.get("rotate", 0)
    if rotate not in (0, 90, 180, 270):
        raise ConfigError(f"{where}: rotate must be 0, 90, 180 or 270")

    return CameraConfig(
        name=name,
        plants=tuple(plants),
        width=_int_in(entry.get("width", 4608), "width", where, 64, 4608),
        height=_int_in(entry.get("height", 2592), "height", where, 64, 2592),
        quality=_int_in(entry.get("quality", 90), "quality", where, 1, 100),
        exposure_us=(_int_in(entry["exposure_us"], "exposure_us", where, 1, 10_000_000)
                     if "exposure_us" in entry else None),
        gain=_positive(entry["gain"], "gain", where) if "gain" in entry else None,
        awb_gains=awb,
        lens_position=float(lens) if lens is not None else None,
        crop=crop,
        rotate=rotate,
    )


def _parse_photo(entry: dict, where: str, cameras: dict[str, CameraConfig],
                 lamp: LampConfig | None) -> PhotoSettings:
    if "camera" in entry:
        cam_name = entry["camera"]
    elif len(cameras) == 1:
        cam_name = next(iter(cameras))
    else:
        raise ConfigError(f"{where}: say which camera to use (camera = \"...\")")
    camera = cameras.get(cam_name)
    if camera is None:
        raise ConfigError(f"{where}: unknown camera {cam_name!r}")

    outside_lamp = entry.get("outside_lamp", "skip")
    if outside_lamp not in OUTSIDE_LAMP_CHOICES:
        raise ConfigError(f"{where}: outside_lamp must be one of {OUTSIDE_LAMP_CHOICES}")
    if outside_lamp == "skip" and lamp is None:
        raise ConfigError(f"{where}: outside_lamp = \"skip\" needs a [lamp] section")

    return PhotoSettings(
        camera=cam_name,
        width=_int_in(entry.get("width", camera.width), "width", where, 64, 4608),
        height=_int_in(entry.get("height", camera.height), "height", where, 64, 2592),
        quality=_int_in(entry.get("quality", camera.quality), "quality", where, 1, 100),
        outside_lamp=outside_lamp,
    )


def _parse_timelapse(entry: dict, cameras, lamp) -> TimelapseConfig:
    where = "timelapse"
    photo = _parse_photo(entry, where, cameras, lamp)
    every = parse_duration(entry.get("every", "1h"))
    if every < timedelta(minutes=1):
        raise ConfigError(f"{where}: every must be at least 1m")
    during = entry.get("during", "lamp")
    if during == "lamp":
        if lamp is None:
            raise ConfigError(f"{where}: during = \"lamp\" needs a [lamp] section")
        window = None
    else:
        window = _time_pair(during, "during", where)
    return TimelapseConfig(photo=photo, every=every, window=window)


def _parse_health(entry: dict, cameras, lamp) -> HealthConfig:
    where = "health"
    photo = _parse_photo(entry, where, cameras, lamp)
    at = _require(entry, "at", where)
    if not isinstance(at, list) or not at:
        raise ConfigError(f"{where}: at must be a list of times, e.g. [\"08:00\", \"12:00\"]")
    return HealthConfig(photo=photo, at=tuple(sorted(parse_time_of_day(t) for t in at)))


def _parse_watering_photos(entry: dict, cameras, lamp) -> WateringPhotosConfig:
    where = "watering_photos"
    photo = _parse_photo(entry, where, cameras, lamp)
    before = entry.get("before", True)
    if not isinstance(before, bool):
        raise ConfigError(f"{where}: before must be true or false")
    after = entry.get("after", "30m")
    return WateringPhotosConfig(
        photo=photo,
        before=before,
        after=None if after is False else parse_duration(after),
    )


def _lamp_warnings(config: Config) -> list[str]:
    """Photos that are configured but will always be skipped because the lamp is off."""
    lamp, out = config.lamp, []
    if lamp is None:
        return out
    day = datetime(2000, 1, 1)

    if config.health and config.health.photo.outside_lamp == "skip":
        for t in config.health.at:
            if not lamp.is_on(datetime.combine(day, t)):
                out.append(f"health photo at {t:%H:%M} will be skipped: the lamp is off then")

    wp = config.watering_photos
    if wp and wp.photo.outside_lamp == "skip":
        camera = config.cameras[wp.photo.camera]
        for plant in config.plants:
            if plant.at is None or not camera.sees(plant.name):
                continue
            when = datetime.combine(day, plant.at)
            if wp.before and not lamp.is_on(when):
                out.append(f"before-watering photo for {plant.name!r} at {plant.at:%H:%M} "
                           "will be skipped: the lamp is off then")
            if wp.after and not lamp.is_on(when + wp.after):
                out.append(f"after-watering photo for {plant.name!r} at "
                           f"{when + wp.after:%H:%M} will be skipped: the lamp is off then")
    return out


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

    # Fail loudly at load time rather than having the pump silently cap the run.
    for plant in plants:
        pump = pumps[plant.pump]
        needed = plant.amount_ml / pump.flow_ml_per_s
        if needed > pump.max_runtime:
            raise ConfigError(
                f"plant {plant.name!r}: {plant.amount_ml:g} ml needs {needed:.1f} s, "
                f"but pump {pump.name!r} max_runtime is {pump.max_runtime:g} s"
            )

    lamp = _parse_lamp(data["lamp"]) if "lamp" in data else None

    cameras: dict[str, CameraConfig] = {}
    for entry in data.get("cameras", []):
        camera = _parse_camera(entry, seen)
        if camera.name in cameras:
            raise ConfigError(f"duplicate camera name {camera.name!r}")
        cameras[camera.name] = camera

    photo_sections = {"timelapse": _parse_timelapse, "health": _parse_health,
                      "watering_photos": _parse_watering_photos}
    parsed = {}
    for key, parse in photo_sections.items():
        if key in data:
            if not cameras:
                raise ConfigError(f"{key}: needs at least one [[cameras]] entry")
            parsed[key] = parse(data[key], cameras, lamp)

    config = Config(pumps=pumps, plants=plants, lamp=lamp, cameras=cameras, **parsed)
    return replace(config, warnings=tuple(_lamp_warnings(config)))


def load_config(path: Path) -> Config:
    if not path.exists():
        raise ConfigError(f"config file not found: {path}")
    with path.open("rb") as f:
        try:
            data = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"{path}: {e}") from None
    return parse_config(data)
