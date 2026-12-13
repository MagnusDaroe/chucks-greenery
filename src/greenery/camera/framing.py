"""Crop and rotate a photo before it is saved.

crop   = [x, y, width, height] as fractions (0-1) of the full, unrotated frame,
         i.e. measured on an uncropped test shot. [0.4, 0, 0.47, 1] keeps a
         band from 40% to 87% of the width, full height.
rotate = 0 | 90 | 180 | 270 degrees clockwise, applied after cropping.
"""

from __future__ import annotations

Crop = tuple[float, float, float, float]


def crop_box(width: int, height: int, crop: Crop) -> tuple[int, int, int, int]:
    """Fractions -> pixel box (left, top, right, bottom)."""
    x, y, w, h = crop
    left, top = round(x * width), round(y * height)
    right, bottom = round((x + w) * width), round((y + h) * height)
    return left, top, min(right, width), min(bottom, height)


def output_size(width: int, height: int, crop: Crop | None, rotate: int) -> tuple[int, int]:
    """Size of the saved photo for a capture of width x height."""
    if crop:
        left, top, right, bottom = crop_box(width, height, crop)
        width, height = right - left, bottom - top
    return (height, width) if rotate in (90, 270) else (width, height)


def apply(image, crop: Crop | None, rotate: int):
    """Crop then rotate a PIL image. Returns a new image (or the same if no-op)."""
    from PIL import Image

    if crop:
        image = image.crop(crop_box(image.width, image.height, crop))
    if rotate:
        image = image.transpose({90: Image.Transpose.ROTATE_270,
                                 180: Image.Transpose.ROTATE_180,
                                 270: Image.Transpose.ROTATE_90}[rotate])
    return image
