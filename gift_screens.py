"""Read-only Pixel layout checks used by the gift batch controller."""
from __future__ import annotations

from dataclasses import dataclass
import re

import numpy as np

from appraisal_layout import confident
from gift_log import trainer_name
from rename import SIZE, StopRun


def label(entry):
    return ' '.join(entry['text'].lower().split())


def center(entry):
    box = entry['bbox']
    return tuple(round(box[axis] + box[extent] / 2)
                 for axis, extent in (('x', 'width'), ('y', 'height')))


@dataclass(frozen=True)
class Friend:
    name: str
    send: tuple[int, int] | None
    disabled: bool


@dataclass(frozen=True)
class Choice:
    point: tuple[int, int]
    key: tuple


def screen_error(entries):
    # Keep multistep phrases in reading order even if OCR confidence was too
    # low to classify a notice. A grey Send button alone cannot override one.
    words = [label(e) for e in sorted(entries, key=lambda e: center(e)[::-1])]
    text = ' '.join(words)
    if (re.search(r"\b(limit|full|error|unable|cannot|can not|can['’]t|failed|try again|"
                  r"out of gifts|no (?:more )?gifts|already sent (?:a )?gift)\b", text)
            or ('gifts' in text and re.search(r"\b(maximum|today|tomorrow|don['’]t|do not have)\b", text))):
        return 'A limit or game error is visible. Check your bag and gift availability.'
    if set(words) & {'ok', 'yes', 'no', 'cancel', 'confirm', 'buy', 'purchase', 'exchange'}:
        return 'A dialog interrupted the gift run. Check the phone.'
    return None


def _limit_wording(action):
    """Keep opening and sending wording distinct, including the second line of a notice."""
    activity = action + 'ing'
    past = 'opened' if action == 'open' else 'sent'
    tomorrow = rf' (?:you (?:can|may) )?{action} more (?:gifts )?tomorrow'
    subject = (rf'daily (?:gift (?:{activity} )?limit|limit (?:for|on|of) {activity} gifts'
               rf'|limit of gifts|limit (?:of|for|on) (?:the number of )?gifts (?:that )?you can {action})')
    return re.compile(
        rf"(?:daily limit reached"
        rf"|you(?:'ve| have)? (?:already )?reached (?:your|the) daily limit"
        rf"|you(?:'ve| have)? (?:already )?(?:reached|hit) (?:your|the) {subject}"
        rf"|(?:(?:your|the) )?{subject} (?:has been )?reached"
        rf"|you (?:can't|cannot|can not) {action} (?:any )?more gifts today"
        rf"|you(?:'ve| have)? (?:already )?{past} the maximum (?:number|amount) of gifts (?:for )?today)"
        rf"(?:{tomorrow})?")


_DAILY_NOTICES = {action: _limit_wording(action) for action in ('open', 'send')}
_EMPTY_STOCK = re.compile(
    r"(?:(?:you(?:'re| are|'ve run| have run) )?out of gifts(?: to send)?"
    r"|you (?:have no|(?:don't|do not) have any)(?: more)? gifts(?: left)?(?: to send| in your item bag)?"
    r"|(?:there are )?no (?:more )?gifts(?: left)? to send)"
    r"(?: (?:(?:visit|spin) pok[ée]stops|spin photo discs(?: at pok[ée]stops(?: and gyms)?)?)"
    r" to (?:collect|get) more(?: gifts)?)?")


def _adjacent_lines(upper, lower):
    x, y = center(upper)
    nx, ny = center(lower)
    return 12 <= ny - y <= 90 and abs(x - nx) <= 180


def _gift_notice(entries, pattern):
    """Require one complete, unambiguous notification on the calibrated Pixel."""
    rows = sorted(entries, key=lambda e: center(e)[::-1])
    words = [' '.join(re.sub(r"[.,!:;-]", ' ', label(e).replace('’', "'")).split()) for e in rows]
    for start in range(len(rows)):
        # Vision can split a notice into several lines. Never assemble one from
        # distant labels, a second notification, or uncertain OCR fragments.
        for i in range(start, min(start + 3, len(rows))):
            if not confident(rows[i]) or not 110 <= center(rows[i])[1] < 2350:
                break
            if i > start and not _adjacent_lines(rows[i-1], rows[i]):
                break
            if not pattern.fullmatch(' '.join(words[start:i+1])):
                continue
            # Never discard a qualifier such as "for trades" or "to [friend]"
            # just because the first line already looks like a complete notice.
            if (i + 1 < len(rows) and _adjacent_lines(rows[i], rows[i+1]) and
                    re.match(r'^(?:to|for|of|on|with|per|from|when|while|in)\b', words[i+1])):
                continue
            other = rows[:start] + rows[i+1:]
            rest = ' '.join(words[:start] + words[i+1:])
            if screen_error(other) or reward_visible(other):
                continue
            if re.search(r'\b(daily|go pass|go points?|today|tomorrow|this (?:friend|trainer)|already|'
                         r'to open|opening|sending|collecting|receiving|you (?:can|may) (?:open|send)|gift sent|gift opened|'
                         r'sent a gift|\d+ gifts|gifts [×x]?\d+)\b', rest):
                continue
            return True
    return False


def daily_gift_limit(entries, action):
    """Generic daily limits are meaningful only after a known Open or Send input."""
    return action in ('open', 'send') and _gift_notice(entries, _DAILY_NOTICES[action])


def out_of_gifts(entries):
    """Only explicit stock notices qualify, never a missing or unreadable gift tile."""
    return _gift_notice(entries, _EMPTY_STOCK)


def identity(entries):
    """Match the printed address even as the picker moves the card upward."""
    heading = [e for e in entries if label(e) == 'greetings from']
    if len(heading) != 1 or not confident(heading[0]):
        raise StopRun('Missing postcard heading.')
    _, top = center(heading[0])
    rows = [e for e in entries if center(e)[0] > 460 and 18 < center(e)[1] - top < 360]
    if not rows or not all(confident(e) for e in rows):
        raise StopRun('Unclear postcard text.')
    return tuple(sorted(e['text'].strip() for e in rows))


def close_button(image):
    """Find a single close disk with an X and rim, in either Pixel palette."""
    if image.size != SIZE:
        raise StopRun('Expected a 1080 × 2404 Pixel in portrait.')
    pixels = np.asarray(image.crop((475, 2110, 605, 2350)), dtype=np.int16)
    r, g, b = pixels.transpose(2, 0, 1)
    dark = (r < 65) & (g > 100) & (g < 165) & (b > 115) & (b < 180)
    bright = (g >= 185) & (g - r > 45) & (b >= 125)
    light = (g >= 220) & (r > 200) & (b > 190)
    teal = (r < 110) & (g > 100) & (g <= 185) & (b > 110) & (b < 195)
    y, x = np.indices(dark.shape)
    x -= 65
    centers = []
    for cy in range(60, 180):
        if not (bright[cy, 65] or teal[cy, 65]):
            continue
        dy = y - cy
        radius = x*x + dy*dy
        cross = (np.abs(np.abs(x) - np.abs(dy)) <= 1) & (radius < 19**2)
        ring = (radius >= 49**2) & (radius <= 52**2)
        field = (radius >= 24**2) & (radius < 45**2)
        if ((dark[field].mean() > .85 and bright[cross].mean() > .65 and bright[ring].mean() > .4) or
                (light[field].mean() > .85 and teal[cross].mean() > .65 and teal[ring].mean() > .4)):
            centers.append(cy + 2110)
    if not centers or max(centers) - min(centers) > 6:
        raise StopRun('Could not verify the close button. No tap sent.')
    return 540, round(float(np.median(centers)))


def _check_inventory(image, entries):
    if image.size != SIZE or screen_error(entries):
        raise StopRun('Expected the gift inventory.')
    header = [e for e in entries if label(e) == 'which gift do you want to send?']
    if len(header) != 1 or not confident(header[0]) or any(
            abs(a-b) > 55 for a, b in zip(center(header[0]), (540, 275))):
        raise StopRun('Open the gift inventory.')
    if any(label(e) in {'send', 'open', 'add sticker', 'change sticker', 'greetings from',
                         'send gift', 'friendship level'} for e in entries):
        raise StopRun('Another action obscures the gift list.')


@dataclass(frozen=True)
class GiftList:
    close: tuple[int, int]


def gift_list(image, entries):
    """After an explicit stock notice, the list may have no selectable tile."""
    _check_inventory(image, entries)
    return GiftList(close_button(image))


def gift_choice(image, entries):
    """The first full tile of the two-column gift inventory, away from pin controls."""
    _check_inventory(image, entries)
    rows = [e for e in entries if 90 < center(e)[0] < 470 and 925 <= center(e)[1] <= 1100]
    photo = np.asarray(image.crop((65, 700, 260, 850)), dtype=np.int16)
    paper = np.asarray(image.crop((365, 705, 464, 835)))
    ribbon = np.asarray(image.crop((200, 465, 350, 600)), dtype=np.int16)
    pink = (ribbon[:, :, 0] - ribbon[:, :, 1] > 70) & (ribbon[:, :, 2] - ribbon[:, :, 1] > 55)
    if (len(rows) < 2 or not all(confident(e) for e in rows) or photo.std(axis=(0, 1)).max() < 9
            or (paper > 195).all(axis=2).mean() < .6 or pink.mean() < .05):
        raise StopRun('The first gift tile is unclear or empty.')
    return Choice((276, 760), tuple(sorted(e['text'] for e in rows)))


def profile(image, entries):
    """Match the whole action row, trainer heading and friendship label together."""
    if image.size != SIZE or screen_error(entries) or any(
            label(e) in {'open', 'send', 'greetings from', 'add sticker', 'change sticker'} for e in entries):
        raise StopRun('Expected an unobstructed friend profile.')
    extended = any(label(e) in ('local', 'remote') for e in entries)
    if extended:
        anchors = [('send gift', 161, 1745), ('battle', 919, 1745), ('local', 412, 1745),
                   ('remote', 668, 1745), ('trade', 414, 1787), ('trade', 666, 1785)]
        tx, ty = 161, 1650
    else:
        anchors = [('send gift', 208, 1789), ('trade', 542, 1791), ('battle', 879, 1791)]
        tx, ty = 208, 1670
    anchors.append(('friendship level', 612, 1319))
    for text, x, y in anchors:
        matches = [e for e in entries if label(e) == text and
                   (text != 'trade' or abs(center(e)[0] - x) <= 55)]
        if len(matches) != 1 or not confident(matches[0]):
            raise StopRun('The friend profile controls are unclear.')
        cx, cy = center(matches[0])
        if abs(cx - x) > 32 or abs(cy - y) > 32:
            raise StopRun('The friend profile moved.')
    names = [e for e in entries if 195 <= center(e)[1] <= 260 and e['bbox']['x'] < 105]
    if len(names) != 1 or not confident(names[0]) or not names[0]['text'].strip():
        raise StopRun('Cannot identify the current friend.')
    close_button(image)
    glyph = np.asarray(image.crop((tx-65, ty-65, tx+65, ty+65)), dtype=np.int16)
    r, g, b = glyph.transpose(2, 0, 1)
    pink = ((r - g > 65) & (b - g > 45)).mean()
    label_y = anchors[0][2]
    caption = np.asarray(image.crop((tx-115, label_y-25, tx+115, label_y+25)), dtype=np.int16)
    r, g, b = caption.transpose(2, 0, 1)
    green = ((g - r > 65) & (b - r > 45) & (g >= 170)).mean()
    enabled = pink > .045 and green > .045
    gray = ((np.ptp(glyph, axis=2) < 25) & (glyph[:, :, 1] < 215)).mean()
    disabled = pink < .005 and gray > .1 and green < .015
    return Friend(names[0]['text'].strip(), (tx, ty) if enabled else None, disabled)


def reward_visible(entries):
    """Require both a recognizable reward and an associated quantity."""
    if screen_error(entries) or any(label(e) in {'open', 'send', 'greetings from'} for e in entries):
        return False
    item = r'(?:stardust|p[oó]k[eé] ball|great ball|ultra ball|(?:super |hyper |max )?potion|(?:max )?revive|pinap berry|razz berry)'
    quantity = r'[x×+] ?[1-9]\d{0,4}'
    rows = [e for e in entries if confident(e) and 250 < center(e)[1] < 2050]
    for row in rows:
        if re.fullmatch(f'{quantity} {item}|{item} {quantity}', label(row)):
            return True
        if re.fullmatch(item, label(row)):
            x, y = center(row)
            if any(re.fullmatch(quantity, label(e)) and abs(center(e)[0]-x) < 260
                   and abs(center(e)[1]-y) < 180 for e in rows):
                return True
    return False


def sent_to(entries, name):
    """A send notification may appear over the restored profile's Send Gift label."""
    if screen_error(entries) or any(label(e) in {'send', 'open', 'gift opened!'} for e in entries):
        return False
    expected = {'gift sent!', f'gift sent to {name.lower()}!', f'you sent a gift to {name.lower()}!'}
    messages = [e for e in entries if 'gift sent' in label(e) or 'sent a gift to' in label(e)]
    return len(messages) == 1 and confident(messages[0]) and label(messages[0]) in expected


def named_recipient(entries):
    """Single postcards can hide the recipient. Use only a specific send receipt."""
    for row in entries:
        message = ' '.join(row['text'].split())
        match = re.fullmatch(r'(?:gift sent to|you sent a gift to) ([\w-]{1,64})!', message, re.I)
        if match and sent_to(entries, match[1]):
            return trainer_name(match[1])
    return None
