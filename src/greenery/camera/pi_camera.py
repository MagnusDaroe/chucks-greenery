"""Raspberry Pi Camera Module 3 (NoIR) via picamera2.

The camera is opened for each photo and closed right after, so it is never
held between runs (only one program can use it at a time).
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from picamera2 import Picamera2

from greenery.common.config import CameraConfig

log = logging.getLogger(__name__)

LORES = (320, 180)          # small extra stream, used only to measure brightness
SETTLE_AUTO_S = 2.0         # time for auto exposure / white balance to settle
SETTLE_FIXED_S = 0.5        # enough when everything is fixed


class PiCamera:
    def __init__(self, cfg: CameraConfig) -> None:
        self.cfg = cfg

    def _controls(self) -> dict:
        c = self.cfg
        controls: dict = {}
        if c.exposure_us is not None:
            controls.update(AeEnable=False, ExposureTime=c.exposure_us)
        if c.gain is not None:
            controls["AnalogueGain"] = c.gain
        if c.awb_gains is not None:
            controls.update(AwbEnable=False, ColourGains=c.awb_gains)
        if c.lens_position is not None:
            controls.update(AfMode=0, LensPosition=c.lens_position)  # 0 = manual focus
        return controls

    def capture(self, path: Path, width: int, height: int, quality: int) -> dict:
        """Take one JPEG at `path`; return the settings it was taken with."""
        c = self.cfg
        all_fixed = c.exposure_us is not None and c.awb_gains is not None
        path.parent.mkdir(parents=True, exist_ok=True)

        cam = Picamera2()
        try:
            cam.configure(cam.create_still_configuration(
                main={"size": (width, height)},
                lores={"size": LORES, "format": "YUV420"},
                display=None,
            ))
            cam.options["quality"] = quality
            cam.set_controls(self._controls())
            cam.start()
            time.sleep(SETTLE_FIXED_S if all_fixed else SETTLE_AUTO_S)
            if c.lens_position is None:
                cam.autofocus_cycle()

            request = cam.capture_request()
            try:
                request.save("main", str(path))
                meta = request.get_metadata()
                # YUV420: the first LORES[1] rows are the brightness (Y) plane.
                brightness = float(request.make_array("lores")[:LORES[1]].mean())
            finally:
                request.release()
            cam.stop()
        finally:
            cam.close()

        gains = meta.get("ColourGains") or (None, None)
        return {
            "exposure_us": meta.get("ExposureTime"),
            "gain": _round(meta.get("AnalogueGain"), 2),
            "awb_red": _round(gains[0], 3),
            "awb_blue": _round(gains[1], 3),
            "lens_position": _round(meta.get("LensPosition"), 2),
            "lux": _round(meta.get("Lux"), 1),
            "brightness": round(brightness, 1),
        }


def _round(value, digits):
    return None if value is None else round(float(value), digits)
