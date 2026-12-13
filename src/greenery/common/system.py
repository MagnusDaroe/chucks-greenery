"""How a machine is doing: CPU, memory, temperatures, disk, uptime.

Reads /proc and /sys directly (Linux only), so no extra packages are needed.
Every reading is optional: a missing file just leaves that value out.
"""

from __future__ import annotations

import os
import shutil
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path

PROC = Path("/proc")
SYS = Path("/sys")


@dataclass
class Temperature:
    chip: str        # e.g. coretemp, nvme, acpitz, cpu_thermal
    label: str       # e.g. "Package id 0", "Composite", "temp1"
    celsius: float


@dataclass
class SystemInfo:
    hostname: str
    uptime_s: float | None = None
    cpu_percent: float | None = None
    cores: int | None = None
    load: tuple[float, float, float] | None = None
    mem_total: int | None = None       # bytes
    mem_used: int | None = None
    swap_total: int | None = None
    swap_used: int | None = None
    disk_path: str | None = None
    disk_total: int | None = None
    disk_used: int | None = None
    temperatures: list[Temperature] = field(default_factory=list)


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _cpu_times(proc: Path) -> tuple[int, int] | None:
    """(idle, total) jiffies from the first line of /proc/stat."""
    line = (_read(proc / "stat") or "").splitlines()[:1]
    if not line or not line[0].startswith("cpu "):
        return None
    values = [int(v) for v in line[0].split()[1:]]
    idle = values[3] + (values[4] if len(values) > 4 else 0)   # idle + iowait
    return idle, sum(values[:8])                                 # excl. guest (already in user)


def cpu_percent(proc: Path = PROC, interval: float = 0.25) -> float | None:
    first = _cpu_times(proc)
    time.sleep(interval)
    second = _cpu_times(proc)
    if not first or not second or second[1] == first[1]:
        return None
    busy = (second[1] - first[1]) - (second[0] - first[0])
    return round(100.0 * busy / (second[1] - first[1]), 1)


def memory(proc: Path = PROC) -> dict[str, int]:
    """MemTotal/MemAvailable/SwapTotal/SwapFree in bytes."""
    out = {}
    for line in (_read(proc / "meminfo") or "").splitlines():
        key, _, rest = line.partition(":")
        if key in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
            out[key] = int(rest.split()[0]) * 1024
    return out


def temperatures(sys_dir: Path = SYS) -> list[Temperature]:
    """All plausible temperature sensors (hwmon first, thermal zones as fallback)."""
    temps: list[Temperature] = []
    seen: set[tuple[str, str, float]] = set()

    def add(chip: str, label: str, raw: str | None):
        try:
            c = int(raw) / 1000.0
        except (TypeError, ValueError):
            return
        if not 0 < c < 150:               # unused sensors report 0, -128, 255 ...
            return
        key = (chip, label, c)
        if key not in seen:
            seen.add(key)
            temps.append(Temperature(chip, label, round(c, 1)))

    for hw in sorted((sys_dir / "class" / "hwmon").glob("hwmon*")):
        chip = _read(hw / "name") or hw.name
        for inp in sorted(hw.glob("temp*_input"), key=lambda p: int(p.name[4:-6] or 0)):
            stem = inp.name[:-6]                                     # "temp1"
            add(chip, _read(hw / f"{stem}_label") or stem, _read(inp))

    if not temps:                                                    # e.g. some ARM boards
        for zone in sorted((sys_dir / "class" / "thermal").glob("thermal_zone*")):
            add(_read(zone / "type") or zone.name, zone.name, _read(zone / "temp"))
    return temps


def gather(disk_path: Path, proc: Path = PROC, sys_dir: Path = SYS,
           cpu_interval: float = 0.25) -> SystemInfo:
    info = SystemInfo(hostname=socket.gethostname(), cores=os.cpu_count())

    uptime = _read(proc / "uptime")
    if uptime:
        info.uptime_s = float(uptime.split()[0])
    load = _read(proc / "loadavg")
    if load:
        info.load = tuple(float(v) for v in load.split()[:3])
    info.cpu_percent = cpu_percent(proc, cpu_interval)

    mem = memory(proc)
    if "MemTotal" in mem and "MemAvailable" in mem:
        info.mem_total, info.mem_used = mem["MemTotal"], mem["MemTotal"] - mem["MemAvailable"]
    if "SwapTotal" in mem and "SwapFree" in mem:
        info.swap_total, info.swap_used = mem["SwapTotal"], mem["SwapTotal"] - mem["SwapFree"]

    # the archive folder may not exist yet: measure the nearest existing parent
    path = disk_path
    while not path.exists() and path != path.parent:
        path = path.parent
    try:
        usage = shutil.disk_usage(path)
        info.disk_path, info.disk_total, info.disk_used = str(disk_path), usage.total, usage.used
    except OSError:
        pass

    info.temperatures = temperatures(sys_dir)
    return info


def from_dict(data: dict) -> SystemInfo:
    """Rebuild a SystemInfo from dataclasses.asdict() output (e.g. the Pi's status JSON)."""
    known = {f for f in SystemInfo.__dataclass_fields__}
    values = {k: v for k, v in data.items() if k in known}
    values.setdefault("hostname", "?")
    if values.get("load") is not None:
        values["load"] = tuple(values["load"])
    values["temperatures"] = [Temperature(**t) for t in values.get("temperatures") or []]
    return SystemInfo(**values)
