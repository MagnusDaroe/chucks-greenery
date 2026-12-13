"""Where the repo, config and data live (defaults for every command)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]          # src/greenery/common/paths.py -> repo
DEFAULT_CONFIG = ROOT / "config" / "config.toml"
DEFAULT_DATA = ROOT / "data"
