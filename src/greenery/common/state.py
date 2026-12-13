"""Small files the Pi remembers between runs, and the locks that guard them.

data/state.json         when each plant was last watered
data/camera_state.json  when each photo type was last taken + pending photos
"""

from __future__ import annotations

import fcntl
import json
import os
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

State = dict[str, datetime]


def read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open() as f:
        return json.load(f)


def write_json_atomic(path: Path, payload: dict) -> None:
    """Write atomically, so a power cut can never leave a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as f:
        json.dump(payload, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def load_state(path: Path) -> State:
    raw = read_json(path)
    return {name: datetime.fromisoformat(ts) for name, ts in raw.get("last_watered", {}).items()}


def save_state(path: Path, state: State) -> None:
    write_json_atomic(path, {"last_watered": {
        name: ts.isoformat(timespec="seconds") for name, ts in state.items()}})


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def run_lock(path: Path, timeout: float = 0.0) -> Iterator[None]:
    """Hold an exclusive lock on `path`. Waits up to `timeout` seconds for it,
    then raises AlreadyRunning. Used so two runs never drive the same hardware."""
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    with path.open("a") as f:
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise AlreadyRunning(f"another run holds {path}") from None
                time.sleep(0.2)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
