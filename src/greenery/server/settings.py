"""Load config/server.toml."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from greenery.common.config import ConfigError


@dataclass(frozen=True)
class ServerSettings:
    pi_host: str          # "" = the outbox is a local folder (used by the tests)
    pi_user: str
    pi_repo: str
    archive_dir: Path
    web_host: str
    web_port: int
    vision_counts: Path | None = None   # leaf counts from chucks-greenery-vision; None = off

    @property
    def pi_outbox(self) -> str:
        return f"{self.pi_repo.rstrip('/')}/data/outbox"

    @property
    def ssh_target(self) -> str:
        return f"{self.pi_user}@{self.pi_host}"

    def remote(self, path: str) -> str:
        """rsync source/target for a path on the Pi."""
        return f"{self.ssh_target}:{path}" if self.pi_host else path


def load_server_settings(path: Path, data_dir: Path) -> ServerSettings:
    if not path.exists():
        raise ConfigError(f"server config not found: {path}")
    with path.open("rb") as f:
        try:
            data = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"{path}: {e}") from None

    pi, archive, web = data.get("pi", {}), data.get("archive", {}), data.get("web", {})
    for key in ("host", "user", "repo"):
        if not isinstance(pi.get(key), str):
            raise ConfigError(f"server.toml [pi]: {key} must be text")
    if pi["host"] and not pi["user"]:
        raise ConfigError("server.toml [pi]: user is required when host is set")

    port = web.get("port", 8080)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ConfigError("server.toml [web]: port must be 1-65535")

    counts = data.get("vision", {}).get("counts", "")
    if not isinstance(counts, str):
        raise ConfigError("server.toml [vision]: counts must be text")

    archive_dir = archive.get("dir", "")
    if not isinstance(archive_dir, str):
        raise ConfigError("server.toml [archive]: dir must be text")
    return ServerSettings(
        pi_host=pi["host"], pi_user=pi["user"], pi_repo=pi["repo"],
        archive_dir=Path(archive_dir).expanduser() if archive_dir else data_dir / "archive",
        web_host=str(web.get("host", "0.0.0.0")), web_port=port,
        vision_counts=Path(counts).expanduser() if counts else None,
    )
