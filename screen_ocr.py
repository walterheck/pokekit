"""Read screenshots, independently recognizing the small health counter."""
from __future__ import annotations

from contextlib import nullcontext
import io
import json
import math
from pathlib import Path
import re
import subprocess
import tempfile

from PIL import Image, ImageOps

from appraisal_layout import LABELS, confident, locate_panel
from inline_gender import detect_nickname_gender
from species import known_species

ROOT = Path(__file__).resolve().parent
SIZE = (1080, 2404)
# Pixel 1080 x 2404, in top-left pixel coordinates. Keep the whole CP
# label within the crop, including both ends of the numeral string.
CP_BOX = (285, 110, 795, 255)
LABEL_BOX = (60, 1380, 380, 2260)
CP_LABEL = r'[CcСс][PpРр]\s*'
CP_TEXT = re.compile(CP_LABEL + r'([0-9]+)')
CP_PREFIX = re.compile(CP_LABEL + r'([0-9]+)([?^]?)')
HEALTH_BOX = (300, 1060, 800, 1160)
SCALE = 3
MARGIN = 90
HEALTH_TEXT = re.compile(r'([0-9]+)\s*/\s*([0-9]+)\s*[HН][PР]')
EDIT_ICON_NAME = re.compile(r'(.+?)(?: )?[•/.]')


def _recognize(path: Path) -> dict:
    try:
        result = subprocess.run([str(ROOT / 'tools/ocr'), str(path)],
                                capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f'Local OCR could not complete: {exc}') from exc
    if result.returncode:
        raise ValueError('Local OCR failed: ' + result.stderr.strip())
    try:
        data = json.loads(result.stdout)
    except (TypeError, ValueError) as exc:
        raise ValueError('Local OCR returned invalid JSON') from exc
    return validate_result(data)


def validate_result(data: dict) -> dict:
    """Apply the same untrusted OCR boundary to CLI and worker responses."""
    if not isinstance(data, dict) or not isinstance(data.get('entries'), list):
        raise ValueError('Local OCR returned an invalid result')
    width, height = data.get('width'), data.get('height')
    if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0
           for value in (width, height)):
        raise ValueError('Local OCR returned invalid image dimensions')

    def finite_number(value):
        try:
            return (not isinstance(value, bool) and isinstance(value, (int, float))
                    and math.isfinite(value))
        except OverflowError:
            return False

    for entry in data['entries']:
        if not isinstance(entry, dict) or not isinstance(entry.get('text'), str):
            raise ValueError('Local OCR returned invalid text')
        confidence = entry.get('confidence')
        if not finite_number(confidence) or not 0 <= confidence <= 1:
            raise ValueError('Local OCR returned invalid confidence')
        box = entry.get('bbox')
        if not isinstance(box, dict) or not all(
                finite_number(box.get(key)) for key in ('x', 'y', 'width', 'height')):
            raise ValueError('Local OCR returned an invalid bounding box')
        # Vision transforms normalized floating point coordinates into pixels;
        # allow subpixel roundoff at an image edge without accepting overflow.
        tolerance = 1e-6
        if not (box['x'] >= -tolerance and box['y'] >= -tolerance
                and box['width'] > 0 and box['height'] > 0
                and box['x'] + box['width'] <= width + tolerance
                and box['y'] + box['height'] <= height + tolerance):
            raise ValueError('Local OCR returned an invalid bounding box')
    return data


def _name_bounds(image, entry):
    box = entry['bbox']
    return (max(0, math.floor(box['x']) - 10), max(0, math.floor(box['y']) - 10),
            min(image.width, math.ceil(box['x'] + box['width']) + 10),
            min(image.height, math.ceil(box['y'] + box['height']) + 10))


def _file_crop(crop, kind):
    """Compatibility path for the one-shot helper used by doctor."""
    with tempfile.TemporaryDirectory(prefix=f'pokemon-{kind}-ocr-') as directory:
        path = Path(directory) / f'{kind}.png'
        crop.save(path)
        return _recognize(path)


def _crop_entries(crop, kind, reader, scale=SCALE, fill='white'):
    crop = crop.resize((crop.width * scale, crop.height * scale), Image.Resampling.LANCZOS)
    crop = ImageOps.expand(crop, border=MARGIN, fill=fill)
    result = reader(crop, kind)
    if (result.get('width'), result.get('height')) != crop.size:
        raise ValueError(f'Local OCR returned unexpected {kind} crop dimensions')
    return result['entries']


def _mapped(entry, bounds, kind, scale=SCALE):
    """Discard padding coordinates and validate the entire mapped box."""
    box = entry['bbox']
    mapped = {'x': bounds[0] + (box['x'] - MARGIN) / scale,
              'y': bounds[1] + (box['y'] - MARGIN) / scale,
              'width': box['width'] / scale,
              'height': box['height'] / scale}
    if not (bounds[0] <= mapped['x'] < bounds[2]
            and bounds[1] <= mapped['y'] < bounds[3]
            and mapped['width'] > 0 and mapped['height'] > 0
            and mapped['x'] + mapped['width'] <= bounds[2]
            and mapped['y'] + mapped['height'] <= bounds[3]):
        raise ValueError(f'Focused {kind} OCR returned an invalid bounding box')
    return {**entry, 'bbox': mapped}


def _focused_name(image, bounds, reader=_file_crop, *, scale=SCALE):
    """Read actual dark text from one bounded region; never infer characters."""
    if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
        return None
    # Names are dark ink; the pencil is light grey. Preserve real punctuation.
    crop = image.crop(bounds).convert('L').point(lambda value: 0 if value < 160 else 255)
    words = _crop_entries(crop, 'name', reader, scale)
    if len(words) != 1 or words[0]['confidence'] < .90:
        return None
    return _mapped(words[0], bounds, 'name', scale)


def _recover_pencil_name(image: Image.Image, entry: dict, reader=_file_crop) -> dict:
    """Require actual crop evidence before removing a misread edit icon."""
    match = EDIT_ICON_NAME.fullmatch(entry['text'])
    if match is None or entry['confidence'] < .90:
        return entry
    if entry['text'].endswith('.') and known_species(entry['text']) is not None:
        return entry  # The period in Mime Jr. belongs to the species name.
    bounds = _name_bounds(image, entry)
    name = _focused_name(image, bounds, reader)
    if name is None or name['text'] != match[1]:
        return entry
    if entry['text'].endswith('.'):
        # A tiny real period may itself disappear in OCR. Require pale pencil
        # ink beyond the focused word and reject any remaining dark marks.
        box = name['bbox']
        left = math.ceil(box['x'] + box['width']) + 3
        if left >= bounds[2]:
            return entry
        tail = image.crop((left, bounds[1], bounds[2], bounds[3])).convert('L').histogram()
        if sum(tail[:160]) or sum(tail[160:236]) < 20:
            return entry
    return {'text': name['text'], 'bbox': name['bbox'],
            'confidence': min(entry['confidence'], name['confidence'])}


def _glyph_conflict(text, prefix, symbol, percentage):
    """Only the inline symbol may be garbled in the full-screen reading."""
    if not text.startswith(prefix):
        return 'prefix_disagrees'
    if not text[len(prefix):].endswith(percentage):
        return 'percentage_disagrees'
    middle = text[len(prefix):-len(percentage)]
    # A separate "7" can be a glyph, but a digit attached to the percentage
    # might be part of a different number. Defer that case to the editor.
    if middle and middle[-1].isdigit():
        return 'percentage_disagrees'
    # These are observed OCR errors, never a source of gender evidence.
    if middle.strip() not in ('', symbol, '+', '†', 'f', 'd', 'o', '7', "o'", "0'", 'o’', '0’'):
        return 'glyph_disagrees'
    return None


def _recover_formatted_name(image: Image.Image, entry: dict, reader=_file_crop, *, diagnostics=None) -> dict:
    """Corroborate a numeric nickname with independent readings of its pixels.

    Inline symbols are not inferred from OCR lookalikes or from the Pokémon's
    separate gender icon. Uncertain symbols or text leave the original intact.
    """
    def unconfirmed(reason, reading=entry):
        # A diagnostic must never turn failed recovery into a new reading.
        if diagnostics is not None:
            diagnostics['name_issue'] = reason
        return reading

    if entry['confidence'] < .90 or not re.search(r'[0-9]', entry['text']):
        return entry
    detected = detect_nickname_gender(image, entry['bbox'])
    if detected is None:
        # A genderless name has no glyph to split on. Never take this path
        # after a positive glyph detection, even when the split crops fail.
        if re.fullmatch(r'[^♂♀0-9]+(?<!\s)[0-9]{1,3}', entry['text']):
            name = _focused_name(image, _name_bounds(image, entry), reader)
            if name is None:
                return unconfirmed('name_crop_unreadable')
            if name['text'] != entry['text']:
                return unconfirmed('name_crop_disagrees')
            return {**entry, 'confidence': min(entry['confidence'], name['confidence']),
                    'name_source': 'crop'}
        return unconfirmed('glyph_unconfirmed')
    symbol, glyph = detected
    left, top, right, bottom = _name_bounds(image, entry)
    prefix = _focused_name(image, (left, top, int(glyph['x']), bottom), reader)
    if prefix is None or not prefix['text'] or prefix['text'] != prefix['text'].strip():
        return unconfirmed('prefix_unreadable')
    percent_bounds = (int(glyph['x'] + glyph['width']), top, right, bottom)
    percentage = _focused_name(image, percent_bounds, reader)
    if percentage is None:
        # Very short numeric crops can disappear at one enlargement. Retry
        # the same actual pixels at another scale; never infer missing digits.
        percentage = _focused_name(image, percent_bounds, reader, scale=2)
    if percentage is None:
        return unconfirmed('percentage_unreadable')
    if not re.fullmatch(r'(?:100|[1-9]?[0-9])', percentage['text']):
        return unconfirmed('percentage_invalid')
    boxes = (prefix['bbox'], glyph, percentage['bbox'])
    x = min(box['x'] for box in boxes)
    y = min(box['y'] for box in boxes)
    edge_x = max(box['x'] + box['width'] for box in boxes)
    edge_y = max(box['y'] + box['height'] for box in boxes)
    result = {'text': prefix['text'] + symbol + percentage['text'],
              'confidence': min(entry['confidence'], prefix['confidence'], percentage['confidence']),
              'bbox': {'x': x, 'y': y, 'width': edge_x-x, 'height': edge_y-y}}
    # Keep ordinary name recovery, but conflicting readings cannot verify a save.
    conflict = _glyph_conflict(entry['text'], prefix['text'], symbol, percentage['text'])
    if conflict:
        return unconfirmed(conflict, result)
    result['name_source'] = 'inline_glyph'
    return result


def _recover_name(image, entry, reader, diagnostics):
    formatted = _recover_formatted_name(image, entry, reader, diagnostics=diagnostics)
    if formatted is not entry:
        return formatted
    return _recover_pencil_name(image, entry, reader)


def read_screen(path: Path) -> dict:
    """Preserve full-frame text, replacing HP only with an actual crop reading.

    A missing crop reading removes full-frame HP so menus remain readable.
    Ambiguous crop readings fail closed; digits are never synthesized.
    Only the calibrated screenshot dimensions are supported.
    """
    with Image.open(path) as source:
        if source.size != SIZE:
            raise ValueError(f'Unsupported screenshot size: {source.size}')
        image = source.convert('RGB')
    return _interpret(image, _recognize(path), _file_crop)


def read_frame(image: Image.Image, png: bytes, recognize, measure=None, *, focused=False) -> dict:
    """Process one fresh screenshot in memory. All crops use these same pixels."""
    if image.size != SIZE or image.mode != 'RGB':
        raise ValueError(f'Unsupported screenshot size or mode: {image.size} {image.mode}')
    if measure is None:
        measure = nullcontext

    def read_crop(crop, kind):
        with measure('ocr.' + kind):
            data = io.BytesIO()
            crop.save(data, format='PNG', compress_level=1)
            return validate_result(recognize(data.getvalue()))

    with measure('ocr.full'):
        result = validate_result(recognize(png))
    return _interpret(image, result, read_crop, recover_cp=True, focused=focused)


def _interpret(image, result, reader, *, recover_cp=False, focused=False):
    if (result.get('width'), result.get('height')) != SIZE:
        raise ValueError('Local OCR returned unexpected screenshot dimensions')
    # Detail recognition explicitly rejects these menus. Their consumers only
    # need the menu text, so no health crop is needed or used for identity here.
    if any(entry['text'] in ('APPRAISE', 'Set Nickname') for entry in result['entries']):
        return result
    matches = []
    for entry in _crop_entries(image.crop(HEALTH_BOX), 'health', reader):
        # Normalize only the fixed HP label, never names or numeric readings.
        match = HEALTH_TEXT.fullmatch(entry['text'].strip())
        if match and entry['confidence'] >= .90:
            mapped = _mapped(entry, HEALTH_BOX, 'health')
            matches.append({**mapped, 'text': f'{match[1]}/{match[2]}HP'})
    if len(matches) > 1:
        raise ValueError(f'Focused health OCR expected one clear HP reading, found {len(matches)}')
    entries = []
    for entry in result['entries']:
        # Only the local crop readers can establish visual name evidence.
        if 'name_source' in entry:
            entry = {key: value for key, value in entry.items() if key != 'name_source'}
        y = entry['bbox']['y']
        if 800 <= y <= 1250 and HEALTH_TEXT.fullmatch(entry['text'].strip()):
            continue
        # This is a fixed UI label on the appraisal card, not a Pokémon name.
        if LABEL_BOX[1] <= y < LABEL_BOX[3] and entry['text'] == 'HР':
            entry = {**entry, 'text': 'HP'}
        entries.append(entry)
    diagnostics = {}
    if matches:
        hp_y = matches[0]['bbox']['y']
        names = [(index, entry) for index, entry in enumerate(entries)
                 if hp_y - 220 < entry['bbox']['y'] < hp_y - 45
                 and 180 < entry['bbox']['x'] < 850 and entry['bbox']['height'] > 35]
        if len(names) == 1:
            index, name = names[0]
            entries[index] = _recover_name(image, name, reader, diagnostics)
        elif names:
            # Vision can also return the pencil as a separate text fragment.
            # Use the same baseline/non-overlap constraints as Screen.detail,
            # and replace fragments only after an independent crop recovery.
            ordered = sorted(names, key=lambda item: item[1]['bbox']['x'])
            fragments = [entry for _, entry in ordered]
            if ((fragments[-1]['text'] in ('•', '/', '.')
                 or any(re.search(r'[0-9]', entry['text']) for entry in fragments))
                    and all(entry['confidence'] >= .90 for entry in fragments)
                    and all(left['bbox']['x'] + left['bbox']['width'] <= right['bbox']['x']
                            and abs(left['bbox']['y'] - right['bbox']['y']) <= 20
                            for left, right in zip(fragments, fragments[1:]))):
                left = min(entry['bbox']['x'] for entry in fragments)
                top = min(entry['bbox']['y'] for entry in fragments)
                right = max(entry['bbox']['x'] + entry['bbox']['width'] for entry in fragments)
                bottom = max(entry['bbox']['y'] + entry['bbox']['height'] for entry in fragments)
                combined = {'text': ' '.join(entry['text'] for entry in fragments),
                            'confidence': min(entry['confidence'] for entry in fragments),
                            'bbox': {'x': left, 'y': top, 'width': right-left, 'height': bottom-top}}
                recovered = _recover_name(image, combined, reader, diagnostics)
                if recovered is not combined:
                    removed = {index for index, _ in names}
                    entries = [entry for index, entry in enumerate(entries) if index not in removed]
                    entries.append(recovered)
        if recover_cp:
            entries = _recover_cp(image, entries, reader)
    if focused:
        entries = _recover_labels(image, entries, reader)
    return {**result, 'entries': [*entries, *matches], 'name_issue': diagnostics.get('name_issue')}


def cp_candidates(entries):
    """Include partial numeric fragments so no one fragment can identify a card."""
    return [e for e in entries if e['bbox']['y'] < 300
            and (CP_TEXT.fullmatch(e['text']) or
                 (300 < e['bbox']['x'] < 800 and 110 < e['bbox']['y'] < 230
                  and re.search(r'\d', e['text'])))]


def _split_cp(candidates):
    """Recognize two adjacent pieces of one header, without inferring a CP."""
    if len(candidates) != 2 or not all(confident(e) for e in candidates):
        return None
    left, right = sorted(candidates, key=lambda e: e['bbox']['x'])
    prefix = CP_PREFIX.fullmatch(left['text'])
    if not prefix or not re.fullmatch(r'[0-9]+', right['text']):
        return None
    a, b = left['bbox'], right['bbox']
    if not all(300 < box['x'] and box['x'] + box['width'] <= CP_BOX[2]
               and 110 < box['y'] and box['y'] + box['height'] <= CP_BOX[3]
               and box['height'] > 45 for box in (a, b)):
        return None
    if not (0 <= b['x'] - a['x'] - a['width'] <= 45 and abs(a['y'] - b['y']) <= 15
            and abs(a['height'] - b['height']) <= 25):
        return None
    # Each caret or question mark occupies one obscured position at the seam.
    # Only the independently recognized crop can supply the actual digits.
    return prefix[1], len(prefix[2]), right['text'], a, b


def _recover_cp(image, entries, reader):
    """Try a CP crop when the health counter survived but the header did not.

    A naked number is never promoted into a CP label. Only an independently
    recognized complete CP reading may replace an uncertain header, and any
    visible digits in the full-frame observation must agree exactly.
    """
    candidates = cp_candidates(entries)
    split = _split_cp(candidates)
    if len(candidates) > 1 and not split:
        return entries
    if len(candidates) == 1 and CP_TEXT.fullmatch(candidates[0]['text']):
        box = candidates[0]['bbox']
        if confident(candidates[0]) or not (300 < box['x'] < 800 and 110 < box['y'] < 230):
            return entries
    digits = re.findall(r'\d+', candidates[0]['text']) if len(candidates) == 1 else []
    if len(digits) > 1:
        return entries
    words = _crop_entries(image.crop(CP_BOX), 'cp', reader, scale=2, fill='black')
    if len(words) != 1 or words[0]['confidence'] < .90:
        return entries
    match = CP_TEXT.fullmatch(words[0]['text'])
    if not match or match[1].startswith('0'):
        return entries
    evidence = _mapped(words[0], CP_BOX, 'cp', scale=2)
    box = evidence['bbox']
    if not (300 < box['x'] < 800 and 110 < box['y'] < 230 and box['height'] > 45):
        return entries
    if split:
        prefix, obscured, suffix, left, right = split
        if (len(match[1]) != len(prefix) + obscured + len(suffix)
                or not match[1].startswith(prefix) or not match[1].endswith(suffix)
                or abs(box['x'] - left['x']) > 25
                or abs(box['x'] + box['width'] - right['x'] - right['width']) > 25
                or any(abs(box['y'] - part['y']) > 20 or abs(box['height'] - part['height']) > 25
                       for part in (left, right))):
            return entries
    if digits and digits[0] != match[1]:
        # A conflicting *numeric-only* frame could otherwise satisfy the
        # appraisal-specific fallback. Discard the whole observation.
        if candidates[0]['text'].isdigit() and candidates[0]['confidence'] >= .90:
            raise ValueError('Focused CP disagrees with visible digits')
        return entries
    return [e for e in entries if e not in candidates] + [evidence]


def _recover_labels(image, entries, reader):
    """On explicit appraisal retries, require a complete, aligned label strip."""
    panel = locate_panel(entries)
    if panel.complete or panel.blocked or panel.greeting:
        return entries
    if len({e['text'] for e in panel.labels}) != len(panel.labels):
        return entries  # Never hide ambiguous anchors from the appraisal parser.
    words = _crop_entries(image.crop(LABEL_BOX), 'labels', reader, scale=2)
    rows = [_mapped(e, LABEL_BOX, 'labels', scale=2) for e in words if e['text'] in LABELS]
    combined = [e for e in entries if e not in panel.labels] + rows
    recovered = locate_panel(combined)
    if not recovered.complete:
        return entries
    for old in panel.labels:
        row = recovered.labels[LABELS.index(old['text'])]
        if any(abs(old['bbox'][key] - row['bbox'][key]) > 15 for key in ('x', 'y')):
            return entries
    return combined
