"""A stand-in for PiCamera. Used by --dry-run and the tests (no camera needed)."""

from __future__ import annotations

import logging
from pathlib import Path

from greenery.common.config import CameraConfig

log = logging.getLogger(__name__)


class FakeCamera:
    def __init__(self, cfg: CameraConfig, write_file: bool = False,
                 brightness: float = 120.0, fail: bool = False) -> None:
        self.cfg = cfg
        self.write_file = write_file   # tests: write a placeholder file
        self.brightness = brightness   # tests: simulate a dark photo
        self.fail = fail               # tests: simulate a broken camera

    def capture(self, path: Path, width: int, height: int, quality: int) -> dict:
        if self.fail:
            raise RuntimeError("fake camera failure")
        log.info("[dry-run] %s would take %dx%d q%d -> %s",
                 self.cfg.name, width, height, quality, path.name)
        if self.write_file:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fake jpeg")
        return {"exposure_us": self.cfg.exposure_us, "gain": self.cfg.gain,
                "awb_red": None, "awb_blue": None,
                "lens_position": self.cfg.lens_position, "lux": None,
                "brightness": self.brightness}
