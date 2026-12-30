"""Fail-closed gender-symbol recognition for the calibrated 1080x2404 Pixel.

The two binary templates contain only the actual UI glyphs, extracted from
local screenshots. They contain no Pokémon, account, or other screenshot data.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from functools import lru_cache
import zlib

import numpy as np
from PIL import Image


class GenderError(ValueError):
    """The detail screenshot does not support a confident gender reading."""


_TEMPLATES = {
    "♂": ((61, 61), "c$_s+$&JG>45Z<Qo+^Q*s5EJ@g={MV^2jqSC`bd!YxU5IJ3~2!jWI{VLqidfWYz%D%qkGD00G$dsTGj}FfW>F1qz?jhNF5i!sTJ|WTusUiezQjsMJ4WrEhx-_WPN+vc26FLz~)J->Q9i7^a`r^h7h8heboF76+;YEBTI|I?t6cS?>B;Y+Q0e80PWjpxV#Ki7-yaMCarSx(QW+dVc94t^!9DI9GvFs=%=pxNs%wPIfwuP3J19i~sZT7%HGPKOLM8bc0XystVnsA+EGvH`BJ|w0c}tm%R!1^yB<q1a7()aBTJ;`v1fx"),
    "♀": ((61, 39), "c$`g-u?@o@6hzOWpkxG(LN>#l$H*#lDYF7m7C=hlD2U6Ql_JfPfaCr9zy(0!1{78VvST%huuzEnu&062az}1T<_Cd%8^XQo-?a)whN=67!#E(99wVFeO01rdl>i+ZQ;D~->1EMVDErW-IFUx0C_Qm!P3o`-x^=BcxgzIJ4@;qwghDvH%;AZen+<($-lH1cZ>Zhb?98eiR<%R6sNmnWI1!u(di(<SaD6K"),
}


@lru_cache(maxsize=2)
def _template(symbol: str) -> np.ndarray:
    shape, encoded = _TEMPLATES[symbol]
    packed = np.frombuffer(zlib.decompress(base64.b85decode(encoded)), dtype=np.uint8)
    result = np.unpackbits(packed)[:shape[0] * shape[1]].reshape(shape).astype(bool)
    result.flags.writeable = False
    return result


def _best_iou(candidate: np.ndarray, template: np.ndarray) -> float:
    """Compare all foreground pixels, permitting three pixels of translation."""
    padding = 3
    height = max(candidate.shape[0], template.shape[0]) + 2 * padding
    width = max(candidate.shape[1], template.shape[1]) + 2 * padding
    canvas = np.zeros((height, width), dtype=bool)
    canvas[padding:padding + candidate.shape[0], padding:padding + candidate.shape[1]] = candidate
    best = 0.0
    candidate_count = int(candidate.sum())
    template_count = int(template.sum())
    for dy in range(-padding, padding + 1):
        for dx in range(-padding, padding + 1):
            y, x = padding + dy, padding + dx
            intersection = int(np.count_nonzero(
                canvas[y:y + template.shape[0], x:x + template.shape[1]] & template
            ))
            union = candidate_count + template_count - intersection
            best = max(best, intersection / union)
    return best


def _dilate(mask: np.ndarray) -> np.ndarray:
    padded = np.pad(mask, 2)
    result = np.zeros_like(mask)
    for dy in range(5):
        for dx in range(5):
            result |= padded[dy:dy + mask.shape[0], dx:dx + mask.shape[1]]
    return result


def _name_box(name_bbox: Mapping[str, float] | tuple[float, float, float, float]) -> tuple[int, int, int, int]:
    try:
        if isinstance(name_bbox, Mapping):
            x, y, width, height = (float(name_bbox[key]) for key in ("x", "y", "width", "height"))
        else:
            x, y, right, bottom = (float(value) for value in name_bbox)
            width, height = right - x, bottom - y
    except (KeyError, TypeError, ValueError) as error:
        raise GenderError("Invalid Pokémon name bounding box") from error
    if not all(np.isfinite(value) for value in (x, y, width, height)):
        raise GenderError("Invalid Pokémon name bounding box")
    if not (40 <= width <= 850 and 35 <= height <= 100 and 600 <= y <= 1400):
        raise GenderError("Name bounding box is outside calibrated detail geometry")
    if not (0 <= x and x + width <= 1080 and 370 <= x + width / 2 <= 710):
        raise GenderError("Name bounding box is not centered on the detail card")
    return round(x), round(y), round(x + width), round(y + height)


def detect_gender(
    image: Image.Image,
    name_bbox: Mapping[str, float] | tuple[float, float, float, float],
) -> str | None:
    """Return ``♂``, ``♀``, or ``None`` for a visibly blank gender region.

    ``name_bbox`` accepts the OCR ``{x,y,width,height}`` mapping or a PIL-style
    ``(left,top,right,bottom)`` tuple, in screenshot pixels. Only the calibrated
    1080x2404 layout is supported. The caller should accept a blank region only
    for species independently known to be genderless. Unexpected colors,
    shapes, overlays, and ambiguous template matches raise ``GenderError``.
    """
    if image.size != (1080, 2404):
        raise GenderError("Gender detector requires the calibrated 1080x2404 screenshot")
    left, top, right, bottom = _name_box(name_bbox)
    rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    name_pixels = rgb[top:bottom, left:right]
    ink = (name_pixels.min(axis=-1) < 160) & (name_pixels.max(axis=-1) < 210)
    if int(ink.sum()) < max(20, name_pixels.shape[0] * name_pixels.shape[1] * 0.025):
        raise GenderError("Name bounding box does not contain visible detail text")

    # The reference name OCR starts at y=962.590; the icon region starts at
    # y=1010. Anchor to the name so small vertical movement remains supported.
    region_top = top + 47
    region = rgb[region_top:region_top + 100, 900:1010]
    near_white = (region.min(axis=-1) >= 250) & (np.ptp(region, axis=-1) <= 8)
    if int(np.count_nonzero(~near_white)) <= 2:
        return None
    r, g, b = region[..., 0], region[..., 1], region[..., 2]
    mask = (r < 240) & (g - r > 5) & (b - r > 5)
    if not np.any(mask):
        raise GenderError("Gender region is occupied by an unrecognized color or overlay")
    if int(np.count_nonzero(~near_white & ~_dilate(mask))) > 2:
        raise GenderError("Gender region contains unexpected additional content")
    ys, xs = np.where(mask)
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    if not (32 <= x1 - x0 <= 66 and 56 <= y1 - y0 <= 66):
        raise GenderError("Gender symbol has unexpected dimensions")
    # A device-observed female glyph has a 40px raster width and center 68;
    # retain the position gate while allowing that one-pixel edge variation.
    if not (46 <= (x0 + x1) / 2 <= 68 and 9 <= y0 <= 29):
        raise GenderError("Gender symbol is outside its expected position")
    candidate = mask[y0:y1, x0:x1]
    scores = sorted((_best_iou(candidate, _template(symbol)), symbol) for symbol in _TEMPLATES)
    (runner_up, _), (best, symbol) = scores
    if best < 0.90 or best - runner_up < 0.10:
        raise GenderError(f"Ambiguous gender symbol (best overlap {best:.3f})")
    return symbol
