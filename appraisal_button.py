"""Recognize the direct Appraise button on a verified Pixel detail card."""

from __future__ import annotations

import numpy as np
from PIL import Image


_CENTER = (931, 2033)
_Y, _X = np.ogrid[-69:70, -69:70]
_RADIUS = np.hypot(_X, _Y)
_MEDAL = np.hypot(_X, _Y + 12)


def medal_center(image: Image.Image) -> tuple[int, int] | None:
    """Return a tap target only for the calibrated teal button and medal glyph."""
    if (not isinstance(image, Image.Image) or image.size != (1080, 2404)
            or image.mode not in ('RGB', 'RGBA')):
        return None

    x, y = _CENTER
    try:
        pixels = np.asarray(image.crop((x - 69, y - 69, x + 70, y + 70)))
    except (OSError, ValueError):
        return None
    if image.mode == 'RGBA' and np.any(pixels[:, :, 3] != 255):
        return None
    r, g, b = pixels[:, :, :3].transpose(2, 0, 1)
    teal = (r < 50) & (g > 115) & (g < 150) & (b > 126) & (b < 170)
    mint = (r >= 65) & (r <= 190) & (g >= 190) & (b >= 145) & (b <= 220)

    # The button rim has teal on both sides. The medal is a second, hollow
    # ring above the center, with two outlined ribbons extending below it.
    if (mint[(_RADIUS >= 60) & (_RADIUS < 62)].mean() < .90
            or teal[(_RADIUS >= 65) & (_RADIUS < 69)].mean() < .95
            or teal[(_RADIUS >= 31) & (_RADIUS < 56)].mean() < .98
            or mint[(_MEDAL >= 12) & (_MEDAL < 15)].mean() < .90
            or teal[_MEDAL < 9].mean() < .95):
        return None

    dx = np.abs(_X)
    ribbon = (_Y >= 7) & (_Y <= 15)
    if (mint[ribbon & (dx >= 2) & (dx <= 3)].mean() < .90
            or teal[ribbon & (dx >= 7) & (dx <= 10)].mean() < .75
            or mint[ribbon & (np.abs(dx - (9 + .4 * _Y)) <= 1.2)].mean() < .85
            or mint[(_Y >= 18) & (_Y <= 20) & (dx >= 5) & (dx <= 15)].mean() < .80):
        return None
    return _CENTER
