"""One reviewed English Pokémon GO postcard at a time, on the calibrated Pixel."""
from __future__ import annotations

import base64
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import re
import secrets
import tempfile
import time

import numpy as np
from PIL import Image

from appraisal_layout import confident
from doctor import command, require
from gift_log import trainer_name
from gift_screens import center, daily_gift_limit, label, named_recipient, out_of_gifts, profile, screen_error
from rename import ROOT, SIZE, pokemon_foreground
from run_lock import DeviceLock
from screen_ocr import validate_result
from vision_worker import VisionWorker


REVIEW_SECONDS = 60
MAX_OBSERVATION_SECONDS = 4
CONTROLS = {'open', 'send', 'add sticker', 'change sticker'}
BLOCKERS = {'ok', 'cancel', 'yes', 'no', 'send gift', 'open gift', 'exchange',
            'remove sticker', 'purchase', 'buy', 'try again', 'battle', 'trade'}
RECEIPTS = {'open': 'gift opened!', 'send': 'gift sent!'}


def blocked(word):
    return word in BLOCKERS or re.search(
        r"\b(limit|full|error|unable|cannot|failed|could not|can't|reached)\b", word)


def button_color(image, x, y, mint=False):
    """Reject dimmed, covered or misplaced controls even if their text is legible."""
    patch = image.crop((x - 4, y - 4, x + 5, y + 5))
    red, green, blue = np.median(np.asarray(patch), axis=(0, 1))
    if mint:
        return 165 <= red <= 220 and green >= 230 and 190 <= blue <= 240
    return 40 <= red <= 180 and 190 <= green <= 235 and 125 <= blue <= 185 and green - red >= 35


@dataclass
class Postcard:
    action: str
    point: tuple[int, int]
    text: tuple[str, ...]
    image: Image.Image
    sender: str | None = None
    sticker_attached: bool | None = None

    def matches(self, other):
        if (self.action != other.action or self.text != other.text or self.sender != other.sender
                or self.sticker_attached != other.sticker_attached
                or any(abs(a - b) > 8 for a, b in zip(self.point, other.point))):
            return False
        # A sticker or the photo can change without altering a single OCR label.
        # Compare small regions as well as overall appearance. Ignore status bars.
        def pixels(image):
            return np.asarray(image.crop((0, 110, 1080, 2350)).resize((216, 448)), dtype=np.int16)
        delta = np.abs(pixels(self.image) - pixels(other.image))
        if delta.mean() >= 5:
            return False
        if self.action == 'open':
            # Only the incoming decoration above the address animates.
            delta[92:150, 100:] = 0
        return delta.reshape(28, 16, 12, 18, 3).mean(axis=(1, 3, 4)).max() < 24

    def thumbnail(self):
        buffer = io.BytesIO()
        self.image.crop((0, 110, 1080, 2350)).resize((486, 1008)).save(buffer, 'JPEG', quality=88)
        return 'data:image/jpeg;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')


def recognize_postcard(image, entries, tool, sticker):
    """Use only the centers of unique, high-confidence labels, never fixed taps."""
    require(image.size == SIZE, 'Expected a 1080 × 2404 Pixel in portrait.')
    require(tool in ('open', 'send') and type(sticker) is bool and (tool == 'send' or not sticker),
            'Choose an incoming or outgoing gift.')
    require(not screen_error(entries), 'Close any dialogs and show only the selected postcard.')
    controls = {}
    anchors = []
    address = []
    for entry in entries:
        word = label(entry)
        x, y = center(entry)
        require(not blocked(word) and word not in RECEIPTS.values(),
                'Close any dialogs and show only the selected postcard.')
        if word in CONTROLS:
            box = entry['bbox']
            require(word not in controls and confident(entry) and 25 <= box['width'] <= 540
                    and 15 <= box['height'] <= 125 and 130 <= x <= 950 and 1000 <= y <= 2280,
                    'An action label is unclear or misplaced. Check the postcard.')
            controls[word] = (x, y)
        elif word and 110 <= y < 2350:
            if tool == 'open' and x > 750 and 660 <= y <= 850:
                continue  # Animated decoration above the incoming postcard.
            require(confident(entry), 'Postcard text is unclear. Wait for the card to settle and scan again.')
            anchors.append(entry['text'].strip())
            if 800 <= y <= 1550 and any(c.isalpha() for c in word):
                address.append(word)

    require(len(address) >= 2 and address.count('greetings from') == 1,
            'Show a full postcard with “Greetings from” visible before scanning.')
    require(tool in controls, f'Show the postcard with {tool.title()} visible.')
    x, y = controls[tool]
    primary_y = 2081 if tool == 'open' else 2062
    require(abs(x - 540) <= 60 and abs(y - primary_y) <= 65
            and all(button_color(image, x + dx, y) for dx in (-160, 160)),
            f'The {tool.title()} button is unclear or disabled.')
    action = tool
    if tool == 'open':
        require(set(controls) == {'open'}, 'Show an incoming gift postcard with Open visible.')
    else:
        require(set(controls) in ({'send', 'add sticker'}, {'send', 'change sticker'}),
                'Show the outgoing postcard with Send and Add Sticker or Change Sticker visible.')
        sx, sy = controls.get('add sticker') or controls['change sticker']
        require(abs(sx - 589) <= 65 and abs(sy - 1852) <= 65 and y - sy >= 125
                and button_color(image, 820, sy, mint=True), 'The sticker control is unclear or disabled.')
        if 'add sticker' in controls and sticker:
            action = 'add sticker'
        elif 'change sticker' in controls and not sticker:
            raise RuntimeError('A sticker is already attached. Remove it on the phone or enable the sticker option.')
    sender = None
    if tool == 'open':
        signatures = [e for e in entries if 1310 <= center(e)[1] <= 1380
                      and 925 <= e['bbox']['x'] + e['bbox']['width'] <= 1010]
        if len(signatures) == 1 and confident(signatures[0]):
            sender = signatures[0]['text'].strip()
    attached = 'change sticker' in controls if tool == 'send' else None
    return Postcard(action, controls[action], tuple(sorted(anchors)), image, sender, attached)


def check_foreground(serial):
    require(not (ROOT / 'STOP').exists(), 'STOP is set. No further input will be sent.')
    activity = command(['adb', '-s', serial, 'shell', 'dumpsys', 'activity', 'activities'])
    require(pokemon_foreground(activity), 'Unlock your phone and bring Pokémon GO to the foreground.')
    require(not (ROOT / 'STOP').exists(), 'STOP is set. No further input will be sent.')


def capture(serial, worker):
    worker.start()
    check_foreground(serial)
    png = command(['adb', '-s', serial, 'exec-out', 'screencap', '-p'], binary=True)
    with Image.open(io.BytesIO(png)) as source:
        require(source.size == SIZE, 'Expected a 1080 × 2404 Pixel in portrait.')
        image = source.convert('RGB')
    result = validate_result(worker.recognize(png))
    require((result['width'], result['height']) == SIZE, 'Unexpected OCR image dimensions.')
    return image, result['entries']


def receipt(entries, tool):
    words = [label(e) for e in entries]
    return (not any(blocked(word) or word in CONTROLS for word in words)
            and [word for word in words if word in RECEIPTS.values()] == [RECEIPTS[tool]]
            and confident(entries[words.index(RECEIPTS[tool])]))


def gift_limit_reason(entries, action):
    """Only call while observing the result of a specific gift input."""
    if action == 'send' and out_of_gifts(entries):
        return 'out_of_gifts'
    if daily_gift_limit(entries, action):
        return 'daily_limit'
    return None


@dataclass
class Review:
    serial: str
    tool: str
    sticker: bool
    card: Postcard
    token: str
    expires: float

    @classmethod
    def scan(cls, serial, tool, sticker):
        with DeviceLock(ROOT / 'runs' / '.locks', serial), closing(VisionWorker()) as worker:
            card = recognize_postcard(*capture(serial, worker), tool, sticker)
            check_foreground(serial)
            return cls(serial, tool, sticker, card, secrets.token_urlsafe(24), time.monotonic() + REVIEW_SECONDS)

    def valid(self):
        return time.monotonic() < self.expires

    def apply(self, cancelled=None):
        """Caller consumes this review before entry, even on timeout or a failed tap."""
        with DeviceLock(ROOT / 'runs' / '.locks', self.serial), closing(VisionWorker()) as worker:
            worker.start()
            started = time.monotonic()
            fresh = recognize_postcard(*capture(self.serial, worker), self.tool, self.sticker)
            require(self.card.matches(fresh), 'The postcard changed. Check the friend and scan again.')
            argv = ['adb', '-s', self.serial, 'shell', 'input', 'tap', *map(str, fresh.point)]
            check_foreground(self.serial)

            def guard():
                require(not (ROOT / 'STOP').exists() and not (cancelled and cancelled.is_set()),
                        'Stopping. No further input will be sent.')
                require(self.valid() and time.monotonic() - started <= MAX_OBSERVATION_SECONDS,
                        'This preview expired. Scan the postcard again.')

            guard()
            if fresh.action == 'add sticker':
                command(argv)
                return 'choose'
            return self._submit(argv, worker, guard)

    def _submit(self, argv, worker, guard):
        # The fresh scan already matched the reviewed postcard, including its sender.
        friend = trainer_name(self.card.sender) if self.tool == 'open' else None
        runs = ROOT / 'runs'
        path = Path(tempfile.mkdtemp(prefix=datetime.now().strftime('%Y%m%d-%H%M%S-'), dir=runs))
        with (path / 'events.jsonl').open('w', encoding='utf-8', buffering=1) as log:
            def event(status, **fields):
                if status in ('gift_pending', 'gift_verified', 'gift_limited'):
                    if friend:
                        fields['friend'] = friend
                    if self.tool == 'send':
                        fields['sticker_attached'] = self.card.sticker_attached
                log.write(json.dumps(dict(time=datetime.now(timezone.utc).isoformat(),
                                          status=status, **fields)) + '\n')

            event('started', tool=self.tool, sticker=self.sticker)
            guard()
            event('gift_pending')
            confirmed = False
            previous = None
            try:
                command(argv)
                for delay in (.12, .5, .73):
                    time.sleep(delay)
                    image, entries = capture(self.serial, worker)
                    reason = gift_limit_reason(entries, self.tool)
                    if reason:
                        if confirmed:
                            confirmed = False
                            break
                        event('gift_limited', reason=reason)
                        event('batch_complete')
                        return reason
                    if screen_error(entries):
                        confirmed = False
                        break
                    if self.tool == 'send':
                        friend = named_recipient(entries)
                        if friend:
                            confirmed = True
                            break
                    confirmed = confirmed or receipt(entries, self.tool)
                    if not confirmed:
                        continue
                    if self.tool == 'open':
                        break
                    # A generic receipt confirms the action, but not who received it.
                    # Within the existing observation budget, look for a stable return
                    # to one disabled Send Gift button. Never guess from postcard text.
                    if not any(label(row) == 'friendship level' for row in entries):
                        previous = None
                        continue
                    try:
                        current = profile(image, entries)
                    except RuntimeError:
                        previous = None
                        continue
                    if current.disabled and current == previous:
                        friend = trainer_name(current.name)
                        break
                    previous = current
            except (OSError, RuntimeError, ValueError):
                # A failed command may still have reached the phone.
                pass
            if confirmed:
                event('gift_verified')
                event('batch_complete')
                return 'verified'
            event('stopped')
            return 'unverified'
