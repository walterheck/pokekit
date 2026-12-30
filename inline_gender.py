"""Read a nickname's gender glyph directly from calibrated detail pixels.

Templates contain only binary inline glyph masks, with no screenshot content.
They deliberately differ from the separate, pale gender icon on the card.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from functools import lru_cache
import zlib

import numpy as np
from PIL import Image

from gender import _best_iou


_TEMPLATES = {
    "♂": ((54, 53), "c$`I$K?=h#5CdiQkfVRl{3QNX51|S4U&T-H6VlrrLbfZFQZQymW@RA&HR1pe5gnK!u7oD7q_!uap1iRQ-WG!9U+99D;C%=xm&{kelS_8Y0=Ql#F139TltV9EGRLYH8+Ikk*v<xcMs!$LoZByNVYWJqmRAlLexwiZ05Y!)p0wcMA9wH%YO6F(u8DDSTIBFwqUO?=ZQkjc=Cvy*YpULc+9G6wgc9es7&TW^*$4TSU-J"),
    "♀": ((63, 46), "c$}?{F%AMD5Jex^VoPoy*RXOgW?XJ2N8t$DxrK53pH5?9vy<?FH}C*T2d3DR#hD^Razul*t(CO13N)T@^Db>now=D^bPIO4nyHhkJHq)lE@o26Gj}&jC3m|^)6CMM>fsPz{2|2)r@!fASf`SXp<@_7@uEez?(tQRk(KGc<Pdxs_^j~;3-Vw+"),
}


@lru_cache(maxsize=2)
def _template(symbol: str) -> np.ndarray:
    shape, encoded = _TEMPLATES[symbol]
    packed = np.frombuffer(zlib.decompress(base64.b85decode(encoded)), dtype=np.uint8)
    mask = np.unpackbits(packed)[:shape[0] * shape[1]].reshape(shape).astype(bool)
    mask.flags.writeable = False
    return mask


def _components(mask: np.ndarray):
    """Yield tight masks and bounds for four-neighbour foreground components."""
    remaining = mask.copy()
    height, width = remaining.shape
    for y, x in zip(*np.nonzero(mask)):
        if not remaining[y, x]:
            continue
        remaining[y, x] = False
        pending = [(int(y), int(x))]
        pixels = []
        while pending:
            cy, cx = pending.pop()
            pixels.append((cy, cx))
            for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                if 0 <= ny < height and 0 <= nx < width and remaining[ny, nx]:
                    remaining[ny, nx] = False
                    pending.append((ny, nx))
        ys, xs = zip(*pixels)
        left, top = min(xs), min(ys)
        right, bottom = max(xs) + 1, max(ys) + 1
        component = np.zeros((bottom - top, right - left), dtype=bool)
        component[np.asarray(ys) - top, np.asarray(xs) - left] = True
        yield component, left, top


def detect_nickname_gender(image: Image.Image, name_bbox: dict) -> tuple[str, dict] | None:
    """Return ``(symbol, glyph_bbox)`` only for one confident inline glyph.

    Both boxes use absolute screenshot ``x, y, width, height`` pixels. Only
    1080x2404 screenshots and a plausible detail name box are supported. Invalid
    boxes, blank text, unknown shapes, and multiple matching glyphs return None.
    No OCR characters are interpreted as gender, and no resizing is performed.
    """
    if not isinstance(image, Image.Image) or image.size != (1080, 2404):
        return None
    if not isinstance(name_bbox, Mapping):
        return None
    try:
        x, y, width, height = (float(name_bbox[key]) for key in ("x", "y", "width", "height"))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if not all(np.isfinite(v) for v in (x, y, width, height)):
        return None
    if not (40 <= width <= 850 and 35 <= height <= 100 and 600 <= y <= 1400):
        return None
    if not (0 <= x and x + width <= 1080 and 370 <= x + width / 2 <= 710):
        return None
    left, top = max(0, int(np.floor(x)) - 5), max(0, int(np.floor(y)) - 5)
    right = min(1080, int(np.ceil(x + width)) + 5)
    bottom = min(2404, int(np.ceil(y + height)) + 5)
    rgb = np.asarray(image.convert("RGB").crop((left, top, right, bottom)))
    ink = (rgb.min(axis=-1) < 160) & (rgb.max(axis=-1) < 210)
    if int(ink.sum()) < 100:
        return None
    matches = []
    for candidate, cx, cy in _components(ink):
        if not any(
            abs(candidate.shape[0] - shape[0]) <= 3 and abs(candidate.shape[1] - shape[1]) <= 3
            for shape, _ in _TEMPLATES.values()
        ):
            continue
        # A component touching the crop edge may have lost pixels to clipping.
        if cx == 0 or cy == 0 or cx + candidate.shape[1] == ink.shape[1] or cy + candidate.shape[0] == ink.shape[0]:
            continue
        scores = sorted((_best_iou(candidate, _template(symbol)), symbol) for symbol in _TEMPLATES)
        (runner_up, _), (best, symbol) = scores
        if best >= 0.90 and best - runner_up >= 0.10:
            matches.append((symbol, {
                "x": left + cx, "y": top + cy,
                "width": candidate.shape[1], "height": candidate.shape[0],
            }))
    return matches[0] if len(matches) == 1 else None
