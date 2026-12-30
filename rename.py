#!/usr/bin/env python3
"""Local, deterministic Pokémon GO nickname automation for the calibrated Pixel.

No model/API calls. Start on a Pokémon detail page, or use --continuous to wait.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, nullcontext
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import tempfile
import unicodedata
import xml.etree.ElementTree as ET

from PIL import Image

from appraisal import AppraisalError, parse_appraisal
from appraisal_button import medal_center
from appraisal_layout import confident, locate_panel
from device_queries import DeviceQueries, editor_command
from gender import GenderError, detect_gender
from nickname import make_nickname
from run_lock import DeviceLock
from run_metrics import RunMetrics
from species import known_species
from tools.scrcpy_unicode import ScrcpyClipboard
from terminal_log import color_enabled, format_event
from screen_ocr import CP_BOX, CP_TEXT, HEALTH_BOX, cp_candidates, read_frame
from vision_worker import VisionWorker

ROOT = Path(__file__).resolve().parent
PACKAGE = 'com.nianticlabs.pokemongo'
SIZE = (1080, 2404)
APPRAISAL_MAX_READS = 16
APPRAISAL_READ_TIMEOUT = 30
APPRAISAL_RETRY_DELAYS = (.45, .8, 1.2, .65, 1.05)


class StopRun(RuntimeError):
    pass


class ReadError(StopRun):
    """A failed observation that can be retried without sending input."""


class DetailUnavailable(StopRun):
    """Three recognition attempts failed; the screen may permit navigation only."""
    def __init__(self, reason, screen):
        super().__init__(reason)
        self.screen = screen


class AppraisalUnavailable(StopRun):
    """Observation retries exhausted before any rename was attempted."""
    def __init__(self, reason, screen):
        super().__init__(reason)
        self.screen = screen


class GenderUnavailable(StopRun):
    """Three gender observations failed on the same verified plain detail."""
    def __init__(self, reason, screen):
        super().__init__(reason)
        self.screen = screen


class AppraisalIdentityMismatch(StopRun):
    pass


class PanelUnreadable(StopRun):
    """The appraisal column is missing, ambiguous or on a different screen."""


class MissingAnchors(StopRun):
    """The CP or HP counter is unreadable, with no positive identity match."""


class ManualRecovery(StopRun):
    """No edit underway. Release control before waiting for a different card."""


class NavigationLost(StopRun):
    """The next page is unsafe to navigate after a completed visit."""


class DialogUnchanged(StopRun):
    """Negative evidence only. A matching dialog can delay, never confirm."""


class BatchLimitReached(Exception):
    pass


class ForegroundInterrupted(StopRun):
    """App recovery invalidated an active batch; observation retries must stop."""


class ScreenTimeout(StopRun):
    def __init__(self, context, screen):
        super().__init__(f'Timed out waiting for {context}')
        self.screen = screen


class EndOfCollection(Exception):
    """Navigation no longer exposes a distinct next Pokémon."""


def normalized(text):
    return unicodedata.normalize('NFC', text)


def visual_name_match(entry, proposed):
    """Require the exact rendered name and independent evidence from its pixels."""
    source = 'inline_glyph' if '♂' in proposed or '♀' in proposed else 'crop'
    return (confident(entry) and entry['text'] == proposed
            and entry.get('name_source') == source)


def visual_fallback_reason(screen, entry, identity, proposed):
    """Return the first failed visual check after validating card identity."""
    if len(identity[2]) != 2:
        return 'incomplete_dimensions'
    if not screen.has_card_action():
        return 'missing_card_action'
    if not confident(entry):
        return 'low_name_confidence'
    if visual_name_match(entry, proposed):
        return None
    gendered = '♂' in proposed or '♀' in proposed
    if screen.name_issue and (gendered or screen.name_issue != 'glyph_unconfirmed'):
        return screen.name_issue
    if entry['text'] != proposed:
        return 'name_mismatch'
    if gendered:
        return 'glyph_unconfirmed'
    return 'name_crop_unconfirmed'


def pokemon_foreground(activity):
    """Prefer Android's top resumed activity and match the exact package."""
    lines = activity.splitlines()
    resumed = [line for line in lines if 'topResumedActivity' in line]
    if not resumed:
        resumed = [line for line in lines if 'mResumedActivity' in line]
    return any(re.search(r'(?<![\w.])' + re.escape(PACKAGE) + r'/', line)
               for line in resumed)


def appraisal_species(screen):
    """Require a single, confident catch statement independent of nickname."""
    top = locate_panel(screen.entries).text_top
    entries = sorted([e for e in screen.entries if e['bbox']['y'] >= top],
                     key=lambda e: (e['bbox']['y'], e['bbox']['x']))
    paragraph = ' '.join(e['text'] for e in entries)
    matches = list(re.finditer(r'\bThis (.+?) was (?:caught|hatched)\b', paragraph))
    if len(matches) != 1 or not known_species(matches[0][1]):
        raise StopRun('Cannot independently identify species from the appraisal')
    match = matches[0]
    offset = 0
    for entry in entries:
        end = offset + len(entry['text'])
        if offset < match.end() and end > match.start() and not confident(entry):
            raise StopRun('Appraisal species evidence has low confidence')
        offset = end + 1
    return match[1]


@dataclass
class Screen:
    image: Image.Image
    entries: list
    name_issue: str | None = None

    def find(self, text):
        matches = [e for e in self.entries if e['text'] == text and confident(e)]
        if len(matches) != 1:
            raise StopRun(f'Expected one visible {text!r}, found {len(matches)}')
        return matches[0]

    def has(self, text):
        return any(e['text'] == text for e in self.entries)

    def panel(self):
        return locate_panel(self.entries)

    def same_confirmation(self, image):
        """Only short-circuit OCR when all three dialog labels are unchanged."""
        for label in ('Set Nickname', 'CANCEL', 'OK'):
            box = self.find(label)['bbox']
            if box['width'] < 4 or box['height'] < 4:
                return False
            bounds = (box['x'], box['y'], box['x'] + box['width'], box['y'] + box['height'])
            previous = self.image.crop(bounds).convert('L')
            low, high = previous.getextrema()
            if high - low < 40 or previous != image.crop(bounds).convert('L'):
                return False
        return True

    def has_card_action(self):
        return any(confident(e) and e['text'] in {'POWER UP', 'PURIFY', 'EVOLVE'}
                   and 1400 < e['bbox']['y'] < 2200 for e in self.entries)

    def detail(self, *, appraisal=False, expected_cp=None, editor_target=False):
        panel = self.panel()
        if panel.blocked:
            raise StopRun('Expected Pokémon detail page, found a dialog/menu')
        if not appraisal and (panel.visible or panel.greeting):
            raise StopRun('Expected plain Pokémon detail page, found appraisal/leader overlay')
        if appraisal and not panel.can_close:
            raise PanelUnreadable('Missing or ambiguous appraisal labels')
        hp = [e for e in self.entries if re.fullmatch(r'\d+\s*/\s*\d+\s*HP', e['text'])
              and 800 < e['bbox']['y'] < 1250]
        # Vision occasionally recognizes the decorative C/P as their identical
        # Cyrillic glyphs. Normalize only this fixed UI label, never names.
        header = cp_candidates(self.entries)
        if len(header) > 1:
            raise MissingAnchors('Detail page CP/HP anchors are missing or ambiguous')
        cp = [e for e in header if CP_TEXT.fullmatch(e['text'])]
        # Appraisal sparkles can hide the decorative CP label while leaving the
        # digits legible. Only accept the already-known CP in its calibrated
        # position, on an appraisal, with one unambiguous numeric reading.
        if not cp and appraisal and expected_cp is not None:
            numbers = [e for e in self.entries if re.fullmatch(r'[0-9]+', e['text'])
                       and 300 < e['bbox']['x'] < 800
                       and 110 < e['bbox']['y'] < 230 and e['bbox']['height'] > 45]
            if len(numbers) == 1 and 'CP' + numbers[0]['text'] == expected_cp:
                cp = numbers
            elif len(numbers) == 1 and confident(numbers[0]):
                raise AppraisalIdentityMismatch('Observed appraisal CP does not match expected CP')
        if len(hp) != 1 or len(cp) != 1 or not all(confident(e) for e in hp + cp):
            raise MissingAnchors('Detail page CP/HP anchors are missing or ambiguous')
        names = [e for e in self.entries
                 if hp[0]['bbox']['y'] - 220 < e['bbox']['y'] < hp[0]['bbox']['y'] - 45
                 and 180 < e['bbox']['x'] < 850 and e['bbox']['height'] > 35]
        uncertain = not names or not all(confident(e) for e in names)
        if uncertain:
            # Only after a save may a single centered box locate the editor
            # without trusting its contents. All four identity anchors below
            # must still match before the caller can tap it.
            if appraisal or not editor_target or len(names) != 1 or not self.has_card_action():
                raise StopRun('Cannot confidently read the Pokémon name')
            box = names[0]['bbox']
            if not (480 <= box['x'] + box['width'] / 2 <= 600
                    and 920 <= box['y'] <= 1000 and box['height'] <= 100):
                raise StopRun('Cannot locate the nickname editor safely')
        if len(names) > 1:
            names.sort(key=lambda e: e['bbox']['x'])
            if any(left['bbox']['x'] + left['bbox']['width'] > right['bbox']['x']
                   or abs(left['bbox']['y'] - right['bbox']['y']) > 20
                   for left, right in zip(names, names[1:])):
                raise StopRun('Pokémon name candidates overlap or disagree')
            left = min(e['bbox']['x'] for e in names)
            top = min(e['bbox']['y'] for e in names)
            right = max(e['bbox']['x'] + e['bbox']['width'] for e in names)
            bottom = max(e['bbox']['y'] + e['bbox']['height'] for e in names)
            names = [{'text': ' '.join(e['text'] for e in names),
                      'confidence': min(e['confidence'] for e in names),
                      'bbox': {'x': left, 'y': top, 'width': right-left, 'height': bottom-top}}]
        # Weight and height distinguish Pokémon on plain detail pages. The
        # appraisal's trainer overlay obscures them, so appraisal identity uses
        # the previously verified name, CP and HP without reading dimensions.
        dimensions = []
        if not appraisal:
            candidates = [e for e in self.entries if 1180 < e['bbox']['y'] < 1380
                          and re.search(r'(kg|m)$', e['text'])]
            for unit in ('kg', 'm'):
                values = [e for e in candidates if e['text'].endswith(unit)]
                if (len(values) > 1 or any(not confident(e) or not re.fullmatch(
                        r'\d+(?:\.\d+)?\s*' + unit, e['text']) for e in values)):
                    raise StopRun('Detail page dimensions are low-confidence or ambiguous')
                dimensions.extend(re.sub(r'\s+', '', e['text']) for e in values)
        dimensions = tuple(dimensions)
        if uncertain and len(dimensions) != 2:
            raise StopRun('Incomplete detail identity for nickname editor fallback')
        identity = ('CP' + re.search(r'\d+', cp[0]['text'])[0], hp[0]['text'].replace(' ', ''), dimensions)
        return names[0], identity

    def navigation_detail(self):
        """Recognize a plain card for skipping only, never for rename eligibility."""
        panel = self.panel()
        if panel.blocked or panel.visible or panel.greeting:
            raise StopRun('Cannot safely navigate a dialog, menu or appraisal')
        if not self.has_card_action():
            raise StopRun('Cannot safely recognize a plain detail card for navigation')
        hp = [e for e in self.entries if confident(e)
              and re.fullmatch(r'\d+\s*/\s*\d+\s*HP', e['text'])
              and 800 < e['bbox']['y'] < 1250]
        dimensions = [e for e in self.entries if confident(e)
                      and 1180 < e['bbox']['y'] < 1380
                      and re.fullmatch(r'\d+(?:\.\d+)?\s*(?:kg|m)', e['text'])]
        complete_dimensions = (len(dimensions) == 2
                               and sum(e['text'].endswith('kg') for e in dimensions) == 1)
        if len(hp) > 1 or (not hp and not complete_dimensions):
            raise StopRun('Insufficient detail anchors for safe navigation')
        # With HP available, retain the same name region used by detail().
        low, high = ((hp[0]['bbox']['y'] - 220, hp[0]['bbox']['y'] - 45)
                     if hp else (850, 1040))
        names = [e for e in self.entries if low < e['bbox']['y'] < high
                 and 180 < e['bbox']['x'] < 850 and e['bbox']['height'] > 35]
        if len(names) != 1 or not confident(names[0]):
            raise StopRun('Cannot confidently read a navigation-only Pokémon name')
        return names[0], (hp[0]['text'].replace(' ', '') if hp else None,
                          tuple(sorted(re.sub(r'\s+', '', e['text']) for e in dimensions)))

    def navigation_fingerprint(self):
        name, anchors = self.navigation_detail()
        return ('navigation', normalized(name['text']), anchors)


class Runner:
    args = None
    appraisal_route = None
    metrics = None
    worker = None
    queries = None
    post_save_delay = .30
    paused = False
    on_event = None
    cancelled = None

    def __init__(self, args):
        self.args = args
        self.base = ['adb', '-s', args.serial]
        runs = ROOT / 'runs'
        runs.mkdir(parents=True, exist_ok=True)
        self.run_dir = Path(tempfile.mkdtemp(prefix=datetime.now().strftime('%Y%m%d-%H%M%S-'), dir=runs))
        self.log = (self.run_dir / 'events.jsonl').open('a', encoding='utf-8', buffering=1)
        self.counter = {'visited': 0, 'renamed': 0, 'skipped': 0, 'previewed': 0}
        self.clipboard = None
        self.current = None
        self.worker = VisionWorker()

    def measure(self, stage):
        return self.metrics.measure(stage) if self.metrics is not None else nullcontext()

    def sleep(self, seconds, stage='wait'):
        with self.measure(stage):
            time.sleep(seconds)

    def adb(self, *args, timeout=15):
        return subprocess.check_output(self.base + list(args), timeout=timeout)

    def check_stop(self):
        if self.cancelled is not None and self.cancelled.is_set():
            raise StopRun('Stopped from the app')
        if (ROOT / 'STOP').exists():
            raise StopRun('STOP file detected')

    def foreground(self):
        self.check_stop()
        with self.measure('foreground'):
            activity = (self.queries.activity() if self.queries else
                        self.adb('shell', 'dumpsys', 'activity', 'activities')).decode()
        self.check_stop()
        if pokemon_foreground(activity):
            return
        if self.paused:
            raise ForegroundInterrupted('Pokémon GO lost focus during manual recovery')
        self.event('restoring_app')
        deadline = time.monotonic() + 20

        def recover_adb(*args):
            self.check_stop()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise StopRun('Timed out bringing Pokémon GO to the foreground; unlock the phone and open the game')
            try:
                return self.adb(*args, timeout=min(15, remaining))
            except (subprocess.SubprocessError, OSError) as error:
                raise StopRun('Could not bring Pokémon GO to the foreground; check installation and device access') from error

        # Use the launcher intent to resume an existing task or start the game.
        # NEW_TASK plus SINGLE_TOP avoids force-stopping or clearing its state.
        recover_adb('shell', 'am', 'start', '--user', 'current',
                    '-a', 'android.intent.action.MAIN',
                    '-c', 'android.intent.category.LAUNCHER',
                    '-f', '0x10000000', '--activity-single-top', PACKAGE)
        while True:
            activity = recover_adb('shell', 'dumpsys', 'activity', 'activities').decode()
            self.check_stop()
            if pokemon_foreground(activity):
                self.event('app_restored')
                # Before control starts, the next operation reads a fresh
                # screenshot. During a batch, prior coordinates/selection and
                # navigation evidence are stale even if the app came back.
                if self.clipboard is not None:
                    raise ForegroundInterrupted('Pokémon GO was restored; the interrupted batch stopped before further input. '
                                                'Open the intended Pokémon detail screen and restart')
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise StopRun('Timed out bringing Pokémon GO to the foreground; unlock the phone and open the game')
            self.sleep(min(.5, remaining))

    def event(self, status, **fields):
        record = {'time': datetime.now(timezone.utc).isoformat(), 'status': status, **fields}
        self.log.write(json.dumps(record, ensure_ascii=False) + '\n')
        self.log.flush()
        if self.on_event is not None:
            self.on_event(record)
            return
        display = {**record, 'clock': datetime.now().strftime('%H:%M:%S')}
        print(format_event(display, color_enabled(getattr(self.args, 'color', 'auto'))), flush=True)

    def snapshot(self, delay=0, *, focused=False, confirmation=None):
        self.check_stop()
        if delay:
            self.sleep(delay)
        for attempt in range(3):
            try:
                return self._snapshot_once(focused=focused, confirmation=confirmation)
            except ReadError as error:
                if attempt == 2:
                    raise
                self.event('retry_read', context='screenshot OCR', attempt=attempt + 1, reason=str(error))
                self.sleep(.5)

    def _snapshot_once(self, *, focused=False, confirmation=None):
        # Warm before capture so a cold launch cannot age the next observation.
        self.check_stop()
        if self.worker is not None:
            try:
                with self.measure('ocr.ready'):
                    self.worker.start()
            except ValueError as error:
                raise ReadError(str(error)) from error
        self.foreground()
        with self.measure('capture'):
            png = self.adb('exec-out', 'screencap', '-p')
        with self.measure('decode'):
            with Image.open(io.BytesIO(png)) as source:
                if source.size != SIZE:
                    raise StopRun(f'Display changed: expected {SIZE}, got {source.size}')
                image = source.convert('RGB')
        self.check_stop()
        if confirmation is not None and confirmation.same_confirmation(image):
            raise DialogUnchanged('Nickname dialog still visible')
        # OCR uses the in-memory frame. The private pair is for replay only.
        result = None
        try:
            result = read_frame(image, png, self.worker.recognize, self.measure, focused=focused)
        except (ValueError, subprocess.SubprocessError) as error:
            self.worker.close()
            raise ReadError('Local OCR failed: ' + str(error)) from error
        finally:
            with self.measure('diagnostics'):
                path = self.run_dir / 'last.ocr.json'
                if result is None:
                    path.unlink(missing_ok=True)
                (self.run_dir / 'last.png').write_bytes(png)
                if result is not None:
                    path.write_text(json.dumps({**result, 'png_sha256': hashlib.sha256(png).hexdigest()},
                                               ensure_ascii=False), encoding='utf-8')
        self.check_stop()
        self.current = Screen(image, result['entries'], result.get('name_issue'))
        return self.current

    def press(self, x, y):
        self.foreground()
        with self.measure('tap'):
            self.clipboard.tap(round(x), round(y), hold=.20)

    def wait_screen(self, ready, context, timeout=6, *, appraisal=False):
        """Proceed as soon as the expected UI appears, without repeating input."""
        deadline = time.monotonic() + timeout
        screen = None
        for attempt in range(8):
            if appraisal and attempt:
                screen = self.snapshot(.25, focused=True)
            else:
                screen = self.snapshot(.15 if attempt == 0 else .25)
            if ready(screen):
                return screen
            if time.monotonic() >= deadline:
                break
        raise ScreenTimeout(context, screen)

    def wait_detail(self, *, screen=None, expected_name=None, expected_identity=None, confirmation=None):
        """Retry observations, never taps, while retaining exact identity checks."""
        last_error = None
        after_save = confirmation is not None
        delay = self.post_save_delay if after_save else .15
        for attempt in range(3):
            if screen is None:
                try:
                    if after_save and not attempt:
                        screen = self.snapshot(delay, confirmation=confirmation)
                    else:
                        screen = self.snapshot(delay)
                except DialogUnchanged as error:
                    self.post_save_delay = min(.65, self.post_save_delay + .1)
                    self.event('retry_read', context='detail page', attempt=attempt + 1, reason=str(error))
                    delay = .25
                    continue
            try:
                entry, identity = screen.detail(editor_target=True) if after_save else screen.detail()
                if ((expected_name is not None and entry['text'] != expected_name) or
                        (expected_identity is not None and identity != expected_identity)):
                    raise StopRun('Pokémon identity does not match the expected detail page')
                if after_save and not attempt:
                    self.post_save_delay = max(.20, self.post_save_delay - .025)
                return screen
            except StopRun as error:
                last_error = error
                if attempt == 2:
                    break
                self.event('retry_read', context='detail page', attempt=attempt + 1, reason=str(error))
                delay = .5
                if after_save and screen.has('Set Nickname'):
                    # The game's acknowledgement is still pending. Give the
                    # next save more time before spending a full observation.
                    self.post_save_delay = min(.65, self.post_save_delay + .1)
                    delay = .25 if not attempt else .75
                screen = None
        reason = f'Detail page did not settle: {last_error}'
        if expected_name is not None or expected_identity is not None:
            raise StopRun(reason)
        raise DetailUnavailable(reason, screen)

    def wait_for_open_detail(self, excluded=()):
        """Wait without control input for two matching, new plain detail frames.

        Only failure to recognize detail means keep waiting. Errors capturing
        a screen, STOP, device loss, or exhausted OCR retries remain fatal.
        Excluded input/output identities survive transient unreadable frames.
        """
        reason = ('Waiting for a different Pokémon detail page' if excluded
                  else 'Waiting for a Pokémon detail page')
        self.event('waiting_detail', reason=reason)
        candidate = None
        unreadable_key = None
        unreadable_count = 0
        while True:
            screen = self.snapshot()
            try:
                entry, identity = screen.detail()
                if self.paused:
                    # A manual restart requires a plain-card action as well.
                    screen.navigation_detail()
            except StopRun:
                candidate = None
                try:
                    key = screen.navigation_fingerprint() if isinstance(screen, Screen) else None
                except StopRun:
                    key = None
                if self.paused or key is None or key in excluded:
                    unreadable_key, unreadable_count = None, 0
                else:
                    unreadable_count = unreadable_count + 1 if key == unreadable_key else 1
                    unreadable_key = key
                    if unreadable_count == 3:
                        return screen
            else:
                unreadable_key, unreadable_count = None, 0
                key = (normalized(entry['text']), identity)
                nav_excluded = False
                if isinstance(screen, Screen):
                    try:
                        nav_excluded = screen.navigation_fingerprint() in excluded
                    except StopRun:
                        pass
                same_card = self.paused and any(
                    len(k) == 2 and identity[:2] == k[1][:2] for k in excluded)
                if key in excluded or nav_excluded or same_card:
                    candidate = None
                elif key == candidate:
                    self.current = screen
                    self.event('detail_ready', name=entry['text'])
                    return screen
                else:
                    candidate = key
            self.sleep(1, 'wait.idle')

    def press_entry(self, entry):
        b = entry['bbox']
        self.press(b['x'] + b['width'] / 2, b['y'] + b['height'] / 2)

    def editor(self):
        self.foreground()
        with self.measure('editor.dump'):
            xml = self.queries.editor() if self.queries else self.adb('shell', editor_command())
        try:
            root = ET.fromstring(xml)
        except ET.ParseError as error:
            raise StopRun('Invalid native editor dump') from error
        edits = [n for n in root.iter('node') if n.get('class') == 'android.widget.EditText'
                 and n.get('package') == PACKAGE and n.get('focused') == 'true']
        buttons = [n for n in root.iter('node') if n.get('class') == 'android.widget.Button'
                   and n.get('package') == PACKAGE and n.get('text') == 'OK']
        if len(edits) != 1 or edits[0].get('text') is None or len(buttons) != 1:
            raise StopRun('Expected the focused Pokémon nickname editor')
        return edits[0].get('text'), buttons[0]

    def native_ok(self, button):
        match = re.fullmatch(r'\[([0-9]+),([0-9]+)\]\[([0-9]+),([0-9]+)\]', button.get('bounds', ''))
        if not match:
            raise StopRun('Native editor button has no valid bounds')
        left, top, right, bottom = map(int, match.groups())
        if not (0 <= left < right <= SIZE[0] and 0 <= top < bottom <= SIZE[1]):
            raise StopRun('Native editor button is outside the calibrated display')
        self.press((left + right) / 2, (top + bottom) / 2)

    def read_gender(self, name_entry, identity):
        """Retry observations before opening any menus or sending input."""
        screen = self.current
        for attempt in range(3):
            entry, observed = screen.detail()
            if entry['text'] != name_entry['text'] or observed != identity:
                raise StopRun('Pokémon identity changed while reading gender')
            try:
                with self.measure('gender'):
                    return detect_gender(screen.image, entry['bbox'])
            except GenderError as error:
                if attempt == 2:
                    raise GenderUnavailable(str(error), screen) from error
                self.event('retry_read', context='gender', attempt=attempt + 1,
                           reason=str(error))
            # Keep capture failures outside the recognition catch. STOP,
            # foreground interruption and device/OCR errors remain fatal.
            screen = self.snapshot(.5)
            self.current = screen

    def _wait_for_panel(self):
        def appraisal_visible(screen):
            panel = locate_panel(screen.entries)
            return panel.visible or panel.greeting

        screen = self.wait_screen(appraisal_visible, 'appraisal or team-leader greeting',
                                  appraisal=True)
        for _ in range(2):
            panel = locate_panel(screen.entries)
            if panel.visible or panel.blocked or not panel.greeting:
                break
            self.press(540, 2250)
            # Observe early. A second tap requires a greeting captured at
            # least two seconds after the first one, even under slow OCR.
            settle = time.monotonic() + 2
            for _ in range(6):
                earliest_capture = time.monotonic() + .35
                screen = self.snapshot(.35)
                if locate_panel(screen.entries).visible or earliest_capture >= settle:
                    break
        return screen

    def _appraise_from_menu(self):
        self.press(930, 2260)
        try:
            menu = self.wait_screen(lambda s: s.has('APPRAISE'), 'appraisal menu', timeout=3)
        except ScreenTimeout as error:
            return error.screen
        self.press_entry(menu.find('APPRAISE'))
        return self._wait_for_panel()

    def _open_appraisal(self, name_entry, identity):
        # read_gender verified this exact plain card, including any re-capture.
        medal = medal_center(self.current.image)
        for attempt in range(3):
            direct = medal is not None and attempt == 0
            if direct:
                self.press(*medal)
                try:
                    screen = self._wait_for_panel()
                except ScreenTimeout as error:
                    screen = error.screen
            else:
                screen = self._appraise_from_menu()
            if locate_panel(screen.entries).visible:
                self.appraisal_route = 'medal' if direct else 'menu'
                if medal and not direct:
                    self.appraisal_route = 'menu_fallback'
                return screen
            # Never repeat a medal tap. Only an unchanged plain card with a
            # visible action can switch to the menu after an ignored shortcut.
            try:
                entry, observed = screen.detail()
            except StopRun as error:
                raise ManualRecovery('Unknown screen while opening appraisal') from error
            if entry['text'] != name_entry['text'] or observed != identity:
                raise StopRun('Unexpected screen while opening appraisal')
            if direct and not screen.has_card_action():
                raise ManualRecovery('Cannot verify a plain card after the medal tap')
            self.event('retry_appraisal', attempt=attempt + 1, name=entry['text'])
        raise StopRun('Could not open appraisal after three verified retries')

    def read_appraisal(self, name_entry, identity):
        # Read gender before the team-leader overlay tints the detail card.
        gender = self.read_gender(name_entry, identity)
        screen = self._open_appraisal(name_entry, identity)
        # Retry only screenshots of the already-open appraisal. Never reopen
        # menus or weaken identity checks to recover a bad OCR frame.
        def verify_frame(frame, changed_message):
            original, observed = frame.detail(appraisal=True, expected_cp=identity[0])
            if original['text'] != name_entry['text'] or observed[:2] != identity[:2]:
                raise AppraisalIdentityMismatch(changed_message)
            with self.measure('appraisal.bars'):
                reading = parse_appraisal(frame.image, frame.entries)
            return reading, appraisal_species(frame)

        deadline = time.monotonic() + APPRAISAL_READ_TIMEOUT
        identity_mismatch = None
        layout_failures = 0
        last_counters = None
        identical_counters = 0
        focused = False
        for attempt in range(APPRAISAL_MAX_READS):
            if time.monotonic() >= deadline:
                if identity_mismatch:
                    raise identity_mismatch
                raise AppraisalUnavailable('Timed out waiting for a stable appraisal reading', screen)
            try:
                reading, species = verify_frame(screen, 'Pokémon changed while opening appraisal')
            except (ForegroundInterrupted, ReadError):
                raise
            except (StopRun, AppraisalError) as failure:
                error = failure
                if isinstance(failure, AppraisalIdentityMismatch):
                    identity_mismatch = failure
            else:
                # Capture outside the recognition catches: STOP, foreground
                # loss, device errors and OCR execution failures are fatal.
                second = self.snapshot(.35, focused=True) if focused else self.snapshot(.35)
                try:
                    other, actual_species = verify_frame(second, 'Pokémon changed in the second appraisal frame')
                    if reading.ivs != other.ivs:
                        raise StopRun('Appraisal bars are still moving')
                    if actual_species != species:
                        raise StopRun('Appraisal species changed between frames')
                    if time.monotonic() >= deadline:
                        raise StopRun('Timed out waiting for a stable appraisal reading')
                    return reading, gender, actual_species
                except (ForegroundInterrupted, ReadError):
                    raise
                except (StopRun, AppraisalError) as failure:
                    error = failure
                    if isinstance(failure, AppraisalIdentityMismatch):
                        identity_mismatch = failure
                    screen = second
            remaining = deadline - time.monotonic()
            panel = locate_panel(screen.entries)
            # Missing labels benefit from a focused strip. Two fresh crop
            # failures need not consume the full animation/CP budget.
            bad_layout = (isinstance(error, PanelUnreadable) or panel.blocked or
                          (isinstance(error, AppraisalError) and not panel.complete))
            layout_failures = layout_failures + 1 if bad_layout else 0
            focused = focused or bad_layout
            # Keep the long retry window for sparkles and moving bars. Only
            # give up early on counters that are pixel-for-pixel unchanged.
            if isinstance(error, MissingAnchors) and panel.complete and screen.image is not None:
                counters = tuple(screen.image.crop(box).tobytes() for box in (CP_BOX, HEALTH_BOX))
                identical_counters = identical_counters + 1 if counters == last_counters else 1
                last_counters = counters
            else:
                identical_counters, last_counters = 0, None
            self.check_stop()
            if (attempt == APPRAISAL_MAX_READS - 1 or remaining <= 0
                    or layout_failures >= 3 or identical_counters >= 8):
                if identity_mismatch:
                    raise identity_mismatch
                raise AppraisalUnavailable(str(error), screen) from error
            self.event('retry_read', context='appraisal', attempt=attempt + 1, reason=str(error),
                       labels=panel.diagnostics(), focused=focused)
            # Vary the delay to avoid repeatedly sampling the same phase of
            # pulsing sparkles or movement. Retry observations, never taps.
            delay = APPRAISAL_RETRY_DELAYS[attempt % len(APPRAISAL_RETRY_DELAYS)]
            if focused:
                screen = self.snapshot(min(delay, remaining), focused=True)
            else:
                screen = self.snapshot(min(delay, remaining))

    def rename(self, old, proposed, identity):
        # Appraisal has been measured and verified before dismissal.
        self.press(350, 2250)
        detail = self.wait_detail(expected_name=old, expected_identity=identity)
        entry, observed = detail.detail()
        if entry['text'] != old or observed != identity:
            raise StopRun('Pokémon identity changed before rename')
        self.press_entry(entry)
        self.sleep(.15)
        with self.measure('editor.original'):
            actual, _ = self.editor()
        if normalized(actual) != normalized(old):
            raise StopRun(f'Native name differs from OCR: {actual!r} != {old!r}')
        self.foreground()
        with self.measure('editor.select'):
            self.adb('shell', 'input', 'keycombination', '113', '29')
        self.foreground()
        with self.measure('editor.paste'):
            self.clipboard.paste(proposed)
        with self.measure('editor.proposed'):
            actual, button = self.editor()
        if actual != proposed:
            raise StopRun('Nickname input does not exactly match the proposed text')
        self.native_ok(button)
        confirm = self.wait_screen(lambda s: all(s.has(text) for text in ('Set Nickname', 'CANCEL', 'OK')),
                                   'nickname confirmation')
        confirm.find('Set Nickname')
        confirm.find('CANCEL')
        save_button = confirm.find('OK')
        self.event('save_pending', old_name=old, new_name=proposed, identity=identity)
        self.press_entry(save_button)
        with self.measure('save.ack'):
            saved = self.wait_detail(expected_identity=identity, confirmation=confirm)
        saved_entry, saved_identity = saved.detail(editor_target=True)
        if saved_identity != identity:
            raise StopRun('Pokémon identity changed after saving')
        visual = getattr(self.args, 'verify', 'visual') == 'visual'
        reason = visual_fallback_reason(saved, saved_entry, identity, proposed) if visual else None
        if visual and reason is None:
            verification = 'visual'
        else:
            # The editor is read-only here. Never paste or confirm a save again.
            verification = 'editor_fallback' if visual else 'editor'
            if reason:
                # Persist the reason even if the native read subsequently fails.
                self.event('verification_fallback', reason=reason)
            self.press_entry(saved_entry)
            self.sleep(.15)
            with self.measure('editor.persisted'):
                persisted, button = self.editor()
            if persisted != proposed:
                raise StopRun(f'Saved nickname verification failed: {persisted!r}')
        self.counter['renamed'] += 1
        self.event('renamed', old_name=old, new_name=proposed, identity=identity,
                   verification=verification, **({'fallback_reason': reason} if reason else {}))
        if verification == 'visual':
            return saved
        self.native_ok(button)
        cancel = self.wait_screen(lambda s: s.has('Set Nickname') and s.has('CANCEL'),
                                  'nickname confirmation after verification')
        cancel.find('Set Nickname')
        self.press_entry(cancel.find('CANCEL'))
        result = self.wait_detail(expected_identity=identity)
        result.detail()
        return result

    def skip_unreadable(self, screen):
        entry, _ = screen.navigation_detail()
        self.counter['visited'] += 1
        self.counter['skipped'] += 1
        self.event('skipped_unreadable', name=entry['text'],
                   reason='Detail page unreadable after three observations')
        if self.args.limit is not None and self.counter['visited'] >= self.args.limit:
            raise BatchLimitReached()

    def advance(self, screen):
        """Swipe from a verified card; skip only recognizable plain unreadable cards."""
        while True:
            try:
                entry, identity = screen.detail()
                previous = (entry['text'], identity)
            except StopRun:
                previous = None
                screen.navigation_detail()
            self.foreground()
            with self.measure('swipe'):
                self.clipboard.swipe(900, 1170, 170, 1170)
            unchanged = False
            for settle in range(2):
                try:
                    next_screen = self.wait_detail(screen=self.snapshot(.2 if settle == 0 else 2))
                except DetailUnavailable as error:
                    next_screen = error.screen
                    try:
                        next_screen.navigation_detail()
                    except StopRun as unsafe:
                        # The previous Pokémon is already fully handled.
                        # Never swipe again from an unknown screen.
                        raise NavigationLost('Unknown screen after swiping') from unsafe
                    same = next_screen.navigation_fingerprint() == screen.navigation_fingerprint()
                    unreadable = True
                else:
                    next_entry, next_identity = next_screen.detail()
                    same = ((next_entry['text'], next_identity) == previous if previous is not None
                            else next_screen.navigation_fingerprint() == screen.navigation_fingerprint())
                    unreadable = False
                if not same:
                    unchanged = False
                    break
                unchanged = True
            if unchanged:
                end = EndOfCollection('No further distinct Pokémon detected')
                end.screen = next_screen
                raise end
            if not unreadable:
                return next_screen
            self.skip_unreadable(next_screen)
            screen = next_screen

    def process_one(self, screen):
        """Process one observed Pokémon and return its verified final detail."""
        entry, identity = screen.detail()
        old = entry['text']
        self.counter['visited'] += 1
        species = known_species(old)
        if species is None:
            self.counter['skipped'] += 1
            self.event('skipped', name=old, reason='not_exact_original_species_name')
            return screen
        try:
            with self.measure('appraisal'):
                reading, gender, actual_species = self.read_appraisal(entry, identity)
        except ScreenTimeout as error:
            # Only pre-editor timeouts qualify. A timed-out confirmation is
            # always fatal, even in continuous mode.
            raise ManualRecovery(str(error)) from error
        except GenderUnavailable as error:
            # The failed observations preceded appraisal input. Navigate only
            # from the final frame with the original full plain identity.
            detail = error.screen
            actual, observed = detail.detail()
            if actual['text'] != old or observed != identity:
                raise StopRun('Pokémon identity changed while reading gender') from error
            self.counter['skipped'] += 1
            self.event('skipped_gender', name=old, reason=str(error))
            return detail
        except AppraisalUnavailable as error:
            # Dismiss only a recognized appraisal, then require the original
            # full plain identity before navigation. No save has been attempted.
            latest = error.screen
            if not isinstance(latest, Screen) or not latest.panel().can_close:
                raise ManualRecovery('Cannot safely close unreadable appraisal') from error
            self.press(350, 2250)
            detail = self.wait_detail(expected_name=old, expected_identity=identity)
            self.counter['skipped'] += 1
            self.event('skipped_appraisal', name=old, reason=str(error))
            return detail
        if normalized(actual_species) != normalized(old):
            self.counter['skipped'] += 1
            self.event('skipped', name=old, species=actual_species,
                       reason='custom_nickname_matching_another_species')
            self.press(350, 2250)
            return self.wait_detail(expected_name=old, expected_identity=identity)
        rate = species['gender_rate']
        if (gender is None) != (rate == -1) or (rate == 0 and gender != '♂') or (rate == 8 and gender != '♀'):
            raise StopRun('Detected gender contradicts species data')
        base = old[:-1] if old.endswith(('♂', '♀')) else old
        proposed = make_nickname(base, gender, *reading.ivs)
        self.event('proposed', old_name=old, new_name=proposed, ivs=reading.ivs,
                   gender=gender, bars=[asdict(b) for b in reading.bars], identity=identity,
                   appraisal_route=self.appraisal_route)
        if self.args.apply:
            with self.measure('rename'):
                return self.rename(old, proposed, identity)
        self.counter['previewed'] += 1
        self.press(350, 2250)
        return self.wait_detail(expected_name=old, expected_identity=identity)

    def run(self):
        with ExitStack() as cleanup:
            if self.worker is not None:
                self.metrics = RunMetrics(self.run_dir)
                cleanup.callback(self.metrics.close)
                cleanup.callback(self.worker.close)
                if not getattr(self.args, 'one_shot_adb', False):
                    self.queries = DeviceQueries(self.base)
                    cleanup.callback(self.queries.close)
            self._run_batches()

    def _run_batches(self):
        continuous = getattr(self.args, 'continuous', False)
        excluded = ()
        if continuous:
            self.event('started', apply=self.args.apply, limit=self.args.limit,
                       serial=self.args.serial, run_dir=str(self.run_dir), continuous=True)
        while True:
            pause_reason = None
            try:
                screen = self.wait_for_open_detail(excluded) if continuous else self.wait_detail()
            except DetailUnavailable as error:
                screen = error.screen
                screen.navigation_detail()
            if not continuous:
                self.event('started', apply=self.args.apply, limit=self.args.limit,
                           serial=self.args.serial, run_dir=str(self.run_dir))
            self.check_stop()
            self.clipboard = ScrcpyClipboard(self.args.serial)
            try:
                self.clipboard.__enter__()
                try:
                    screen.detail()
                except StopRun:
                    # Control setup takes time; never swipe stale coordinates.
                    previous = screen.navigation_fingerprint()
                    screen = self.snapshot()
                    if screen.navigation_fingerprint() != previous:
                        raise StopRun('Pokémon changed while starting navigation control')
                    self.skip_unreadable(screen)
                    excluded = (previous,)
                    screen = self.advance(screen)
                    startup_unreadable = True
                else:
                    startup_unreadable = False
                if continuous and not startup_unreadable:
                    # Control startup takes time. Revalidate the accepted page
                    # before any action in case the user navigated meanwhile.
                    entry, identity = screen.detail()
                    screen = self.wait_detail(expected_name=entry['text'], expected_identity=identity)
                    if self.paused:
                        screen.navigation_detail()
                        self.paused = False
                while True:
                    entry, identity = screen.detail()
                    before = (normalized(entry['text']), identity)
                    try:
                        screen = self.process_one(screen)
                    except ManualRecovery as error:
                        if not continuous:
                            raise
                        self.counter['skipped'] += 1
                        self.event('skipped_recovery', name=entry['text'], reason=str(error))
                        if self.args.limit is not None and self.counter['visited'] >= self.args.limit:
                            raise BatchLimitReached()
                        pause_reason = str(error)
                        excluded = (before,)
                        break
                    if self.args.limit is not None and self.counter['visited'] >= self.args.limit:
                        self.event('batch_complete', reason='Requested limit reached', **self.counter)
                        return
                    entry, identity = screen.detail()
                    after = (normalized(entry['text']), identity)
                    excluded = (before, after)
                    try:
                        screen = self.advance(screen)
                    except EndOfCollection as end:
                        if not continuous:
                            self.event('batch_complete', reason=str(end), **self.counter)
                            return
                        if isinstance(getattr(end, 'screen', None), Screen):
                            try:
                                excluded += (end.screen.navigation_fingerprint(),)
                            except StopRun:
                                pass
                        break
            except NavigationLost as error:
                # Navigation after a completed or skipped visit. No visit or
                # pending save belongs to the new, unrecognized screen.
                if not continuous:
                    raise
                pause_reason = str(error)
            except BatchLimitReached:
                self.event('batch_complete', reason='Requested limit reached', **self.counter)
                return
            except EndOfCollection as end:
                if not continuous:
                    self.event('batch_complete', reason=str(end), **self.counter)
                    return
                excluded = (end.screen.navigation_fingerprint(),)
            finally:
                self.clipboard.close()
                self.clipboard = None
            if pause_reason:
                self.paused = True
                self.event('paused', reason=pause_reason)


def select_device(serial=None):
    if serial:
        return serial
    output = subprocess.check_output(['adb', 'devices', '-l'], text=True, timeout=15)
    devices = []
    for line in output.splitlines():
        if not line.strip() or line.startswith(('List of devices attached', '*')):
            continue
        fields = line.split()
        if len(fields) >= 2:
            devices.append((fields[0], fields[1]))
    if not devices:
        raise StopRun('No Android devices found. Connect your phone and enable USB debugging.')
    if len(devices) != 1:
        listed = ', '.join(f'{name} ({state})' for name, state in devices)
        raise StopRun(f'Multiple Android devices found: {listed}. Choose one with --serial.')
    name, state = devices[0]
    if state != 'device':
        raise StopRun(f'Android device {name} is {state}. Unlock the phone and authorize USB debugging, then reconnect if needed.')
    return name


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', help='ADB serial (automatically selected when exactly one device is attached)')
    parser.add_argument('--limit', type=int, help='Optional maximum Pokémon to visit (default: until the end)')
    parser.add_argument('--continuous', action='store_true',
                        help='Wait for detail pages and automatically swipe through each collection until stopped; --limit is cumulative')
    parser.add_argument('--one-shot-adb', action='store_true',
                        help='Use separate ADB calls for foreground and editor reads')
    parser.add_argument('--verify', choices=('visual', 'editor'), default='visual',
                        help='Check the detail page with editor fallback (visual, default) '
                             'or always reopen the editor for exact Unicode verification (editor)')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true', dest='apply', help='Save names (default)')
    mode.add_argument('--dry-run', '--preview', action='store_false', dest='apply', help='Preview names without saving')
    parser.set_defaults(apply=True)
    parser.add_argument('--color', choices=['auto', 'always', 'never'], default='auto', help='Terminal colors (default: auto)')
    args = parser.parse_args(argv)
    if (args.limit is not None and args.limit < 1) or (args.serial is not None and (not args.serial or args.serial.startswith('-'))):
        parser.error('limit must be positive and serial must be valid')
    return parser, args


def main():
    parser, args = parse_args()
    try:
        args.serial = select_device(args.serial)
    except (StopRun, subprocess.SubprocessError, OSError) as error:
        parser.error(str(error))
    runner = None
    try:
        with DeviceLock(ROOT / 'runs' / '.locks', args.serial):
            runner = Runner(args)
            runner.run()
    except KeyboardInterrupt:
        if runner is not None:
            runner.event('stopped', reason='Keyboard interrupt', **runner.counter)
        return 130
    except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as error:
        if runner is not None:
            runner.event('stopped', reason=str(error), **runner.counter)
        else:
            print(f'Cannot start: {error}', file=sys.stderr)
        return 1
    finally:
        if runner is not None:
            runner.log.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
