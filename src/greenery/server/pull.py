"""Pull the Pi's outbox into the server's archive, over SSH with rsync.

    python3 src/pull.py              # pull now
    python3 src/pull.py --check      # validate server.toml and show where it pulls from
    python3 src/pull.py --status     # when the last pull ran and what it got

Run every 15 min by deploy/server/greenery-pull.timer.

What happens to what:
  images/**.jpg            moved: deleted on the Pi once safely copied
  telemetry/*/<day>.csv    days before yesterday are finished: moved
                           today's and yesterday's may still grow: copied, kept on the Pi
  *.tmp                    never touched (a photo still being written)
"""

from __future__ import annotations

import argparse
import logging
import shlex
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from greenery.common.config import ConfigError
from greenery.common.paths import DEFAULT_DATA, DEFAULT_SERVER_CONFIG
from greenery.common.state import AlreadyRunning, read_json, run_lock, write_json_atomic
from greenery.server.settings import ServerSettings, load_server_settings

log = logging.getLogger("pull")

SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
               "-o", "StrictHostKeyChecking=accept-new"]
RSYNC_TIMEOUT_S = 1800
STATUS_FILE = "pull_status.json"


class PullError(RuntimeError):
    pass


def _rsync(settings: ServerSettings, args: list[str]) -> list[str]:
    """Run rsync; return the files it transferred."""
    cmd = ["rsync", "-a", "--exclude", "*.tmp", "--out-format=%n", *args]
    if settings.pi_host:
        cmd[1:1] = ["-e", shlex.join(["ssh", *SSH_OPTIONS])]
    log.debug("running %s", shlex.join(cmd))
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=RSYNC_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise PullError(f"rsync took longer than {RSYNC_TIMEOUT_S} s") from None
    # 24 = some source files vanished during transfer: harmless here
    if result.returncode not in (0, 24):
        raise PullError(f"rsync exit {result.returncode}: {result.stderr.strip()}")
    return [line for line in result.stdout.splitlines() if line and not line.endswith("/")]


def _remove_empty_day_folders(settings: ServerSettings) -> None:
    """--remove-source-files leaves empty images/<day>/ folders on the Pi."""
    images = f"{settings.pi_outbox}/images"
    cmd = ["find", images, "-mindepth", "1", "-type", "d", "-empty", "-delete"]
    if settings.pi_host:
        cmd = ["ssh", *SSH_OPTIONS, settings.ssh_target, shlex.join(cmd)]
    subprocess.run(cmd, capture_output=True, timeout=60)   # best effort


def pull(settings: ServerSettings, today: date) -> dict:
    archive = settings.archive_dir
    archive.mkdir(parents=True, exist_ok=True)
    source = settings.remote(settings.pi_outbox) + "/"
    recent = [f"{d:%Y-%m-%d}.csv" for d in (today, today - timedelta(days=1))]

    # 1. Everything finished: images and old CSVs. Moved.
    keep_on_pi = [arg for name in recent for arg in ("--exclude", name)]
    moved = _rsync(settings, ["--remove-source-files", *keep_on_pi, source, f"{archive}/"])

    # 2. Today's and yesterday's CSVs: copied, the Pi keeps appending to them.
    only_recent = ["--include", "*/", *[a for n in recent for a in ("--include", n)],
                   "--exclude", "*", "--prune-empty-dirs"]
    copied = _rsync(settings, [*only_recent, source, f"{archive}/"])

    _remove_empty_day_folders(settings)
    return {
        "images": sum(1 for f in moved if f.endswith(".jpg")),
        "csv_moved": sum(1 for f in moved if f.endswith(".csv")),
        "csv_copied": len(copied),
    }


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Pull photos and CSVs from the Pi.")
    p.add_argument("--server-config", type=Path, default=DEFAULT_SERVER_CONFIG)
    p.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)
    p.add_argument("--check", action="store_true", help="validate server.toml, then exit")
    p.add_argument("--status", action="store_true", help="show the last pull, then exit")
    p.add_argument("--print-target", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        settings = load_server_settings(args.server_config, args.data_dir)
    except ConfigError as e:
        log.error("%s", e)
        return 2

    if args.print_target:          # used by deploy/setup.sh
        print(settings.ssh_target if settings.pi_host else "")
        return 0
    if args.check:
        log.info("server config OK: pulling %s -> %s",
                 settings.remote(settings.pi_outbox), settings.archive_dir)
        return 0
    status_path = args.data_dir / STATUS_FILE
    if args.status:
        status = read_json(status_path)
        if not status:
            print("no pull has run yet")
        for key, value in status.items():
            print(f"{key:<14} {value}")
        return 0

    status = read_json(status_path)
    status["last_attempt"] = datetime.now().isoformat(timespec="seconds")
    try:
        with run_lock(args.data_dir / "pull.lock"):
            result = pull(settings, date.today())
    except AlreadyRunning:
        log.info("a pull is already running; skipping")
        return 0
    except PullError as e:
        status["error"] = str(e)
        write_json_atomic(status_path, status)
        log.error("pull failed: %s", e)
        return 1

    status.update(last_success=status["last_attempt"], error=None, **result)
    write_json_atomic(status_path, status)
    log.info("pulled %d photo(s), moved %d finished CSV(s), refreshed %d recent CSV(s)",
             result["images"], result["csv_moved"], result["csv_copied"])
    return 0
