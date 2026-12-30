"""Read the eight fully visible sticker stacks in the English Pixel picker.

This module only observes one image. Its caller owns the fresh-frame comparison,
postcard identity, foreground verification and any subsequent input.
"""
from io import BytesIO
import re

from appraisal_layout import confident
from rename import SIZE, StopRun
from screen_ocr import validate_result


HEADINGS = {
    'greetings from': (662, 440),
    'featured': (115, 1377),
    'recent': (337, 1377),
    'messages': (563, 1377),
    'recently received': (182, 1476),
    'recently used': (149, 1800),
}
BLOCKED = re.compile(
    r"\b(ok|yes|no|cancel|close|retry|error|failed|unable|cannot|limit|full|"
    r"confirm|purchase|buy|shop|store|coins?|exchange|send|open|add sticker|change sticker)\b")
COUNT = re.compile(r'[x×] ?([1-9][0-9]*)')


def _center(row):
    box = row['bbox']
    return box['x'] + box['width'] / 2, box['y'] + box['height'] / 2


def _check_sheet(image, entries):
    if image.size != SIZE:
        raise StopRun('Expected the 1080 × 2404 Pixel sticker sheet')
    validate_result(dict(width=SIZE[0], height=SIZE[1], entries=entries))
    seen = set()
    for row in entries:
        word = ' '.join(row['text'].lower().split())
        if BLOCKED.search(word):
            raise StopRun('A dialog or another action is visible over the sticker picker')
        if word in HEADINGS:
            x, y = _center(row)
            target_x, target_y = HEADINGS[word]
            if (word in seen or not confident(row) or abs(x - target_x) > 40 or abs(y - target_y) > 22):
                raise StopRun('Unclear or displaced sticker headings')
            seen.add(word)
    if HEADINGS.keys() - seen - {'messages'}:
        raise StopRun('Expected the Recently Received and Recently Used sticker rows')
    # The right side of each section heading is blank on the white sheet.
    for y in (1476, 1800):
        background = image.crop((550, y - 12, 1000, y + 12)).convert('L').resize((1, 1))
        if background.getpixel((0, 0)) < 210:
            raise StopRun('The sticker sheet is dimmed or obscured')


def _quantity(row):
    match = COUNT.fullmatch(row['text'].strip())
    return int(match[1]) if match and confident(row) else None


def _read_count(image, entries, x, y, recognize):
    left, top, right, bottom = x - 55, y - 32, x + 75, y + 30
    badge = image.crop((left, top, right, bottom))
    badge = badge.resize((badge.width * 3, badge.height * 3))
    png = BytesIO()
    badge.save(png, 'PNG')
    result = validate_result(recognize(png.getvalue()))
    if (result['width'], result['height']) != badge.size:
        raise StopRun('Unexpected sticker count crop dimensions')
    rows = result['entries']
    if len(rows) != 1:
        return None
    cx, cy = _center(rows[0])
    if abs(cx / 3 - 55) > 40 or abs(cy / 3 - 32) > 21:
        return None
    count = _quantity(rows[0])
    if count is None:
        return None
    # Full-frame Vision often omits a small label. Any visible
    # reading there, including a zero, must agree with the crop.
    seen = False
    for row in entries:
        cx, cy = _center(row)
        if left <= cx <= right and top <= cy <= bottom:
            if seen or _quantity(row) != count:
                return None
            seen = True
    return count


def pick_sticker(image, entries, recognize) -> tuple[int, int, int]:
    """Return (tap x, tap y, count) for the largest clear stack, first on ties."""
    best = None
    try:
        _check_sheet(image, entries)
        for y in (1681, 2006):
            for x in (100, 355, 610, 863):
                count = _read_count(image, entries, x, y, recognize)
                if count is not None and (best is None or count > best[2]):
                    best = (x + 60, y - 75, count)
    except (ValueError, OSError) as exc:
        raise StopRun('Could not read the sticker picker reliably') from exc
    if best is None:
        raise StopRun('No readable sticker stack with a positive count')
    return best
