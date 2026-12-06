"""Remember when each plant was last watered (data/state.json)."""

from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

State = dict[str, datetime]


def load_state(path: Path) -> State:
    if not path.exists():
        return {}
    with path.open() as f:
        raw = json.load(f)
    return {name: datetime.fromisoformat(ts) for name, ts in raw.get("last_watered", {}).items()}


def save_state(path: Path, state: State) -> None:
    """Write atomically, so a power cut can never leave a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    payload = {"last_watered": {name: ts.isoformat(timespec="seconds") for name, ts in state.items()}}
    with tmp.open("w") as f:
        json.dump(payload, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def run_lock(path: Path) -> Iterator[None]:
    """Make sure only one watering run happens at a time."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AlreadyRunning(f"another run holds {path}") from None
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
