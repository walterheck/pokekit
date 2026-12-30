"""One confirmed, cancellable pass through the current Pokémon GO friend order."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import time

from doctor import command
from gift_log import (BATCH_TOOLS, CONFLICTING_RESULT, FRIEND_EVENTS, LIMIT_RECOVERY, NO_PROFILE,
                      NO_REWARD, NO_SEND_CONFIRMATION, SKIP_LABELS, UNSTABLE_PROFILE,
                      same_trainer, trainer_name)
from gifts import (MAX_OBSERVATION_SECONDS, Postcard, capture, check_foreground,
                   gift_limit_reason, label, receipt, recognize_postcard)
from gift_screens import (Choice, GiftList, close_button, gift_choice, gift_list, identity, named_recipient,
                          profile, reward_visible, screen_error, sent_to)
from rename import ROOT, StopRun
from sticker_grid import pick_sticker
from vision_worker import VisionWorker


class GiftUnavailable(Exception):
    """A brief notice blocks the action that just triggered it."""


class ConflictingReceipt(Exception):
    """A success signal appeared after a rejection, before any more input."""


def friend_screen(image, entries):
    words = {label(e) for e in entries}
    if 'open' in words or 'greetings from' in words:
        card = recognize_postcard(image, entries, 'open', False)
        if not card.sender:
            raise StopRun('Cannot identify the incoming gift sender.')
        return card
    return profile(image, entries)


def same(left, right):
    if isinstance(left, Postcard):
        return isinstance(right, Postcard) and left.matches(right)
    return left == right


class GiftBatch:
    """RunJob owns the device lock, cancellation signal and log lifetime."""
    on_event = None
    cancelled = None

    def __init__(self, args):
        self.args = args
        self.counter = dict(visited=0, changed=0, skipped=0, unverified=0)
        runs = ROOT / 'runs'
        runs.mkdir(parents=True, exist_ok=True)
        self.run_dir = Path(tempfile.mkdtemp(prefix=datetime.now().strftime('%Y%m%d-%H%M%S-'), dir=runs))
        self.log = (self.run_dir / 'events.jsonl').open('w', encoding='utf-8', buffering=1)
        self.seen = set()
        self.limits = {}
        self.friend_name = None
        self.alternate_name = None

    def event(self, status, **fields):
        if self.friend_name and status in FRIEND_EVENTS:
            fields['friend'] = self.friend_name
            if self.args.tool == 'combined' and status != 'gift_friend':
                fields['action'] = self.action
            if self.alternate_name:
                fields['alternate_name'] = self.alternate_name
        record = dict(time=datetime.now(timezone.utc).isoformat(), status=status, **fields)
        self.log.write(json.dumps(record) + '\n')
        if self.on_event:
            self.on_event(record)

    def matches_friend(self, name):
        # A previous visit or a third spelling is not evidence for this friend.
        if name in self.seen:
            return False
        if self.alternate_name:
            return name in (self.friend_name, self.alternate_name)
        return same_trainer(self.friend_name, name)

    def remember_profile(self, name):
        # Only record an alternate after two identical profile observations.
        if name != self.friend_name:
            self.alternate_name = name

    def unverified(self, current, *, attempted, **fields):
        """A stable profile allows a swipe, even when it cannot verify this visit."""
        observed = trainer_name(current.name)
        if not observed:
            raise StopRun(NO_PROFILE)
        self.counter['unverified'] += 1
        self.event('gift_unverified', reason='name_mismatch', observed_name=observed,
                   attempted=attempted, **fields)
        return current

    def guard(self):
        if (self.cancelled and self.cancelled.is_set()) or (ROOT / 'STOP').exists():
            raise StopRun('Gift batch stopped')

    def wait(self, delay):
        if self.cancelled:
            self.cancelled.wait(delay)
        else:
            time.sleep(delay)
        self.guard()

    def observe(self):
        self.guard()
        self.captured = time.monotonic()
        image, entries = capture(self.args.serial, self.worker)
        self.guard()
        self.image, self.entries = image, entries
        return image, entries

    def stable(self, reader, context, *, timeout=10, after_action=False, watch_limits=False):
        """A transient notice can block an action. Input still needs two clean frames."""
        previous = None
        deadline = time.monotonic() + timeout
        if after_action:
            self.wait(.45)
        for _ in range(24):
            if time.monotonic() >= deadline:
                break
            image, entries = self.observe()
            if watch_limits:
                reason = gift_limit_reason(entries, self.action)
                if reason:
                    if self.action not in self.limits:
                        raise GiftUnavailable(reason)
                    if self.limits[self.action] != reason:
                        raise StopRun(LIMIT_RECOVERY)
                    # The notice can cover the postcard for several frames.
                    previous = None
                    self.wait(.25)
                    continue
            problem = screen_error(entries)
            if problem:
                raise StopRun(problem)
            try:
                current = reader(image, entries)
            except RuntimeError:
                current = None
            if current is not None and same(current, previous):
                return current
            previous = current
            self.wait(.25)
        raise StopRun(context() if callable(context) else context)

    def input(self, *args, pending=None):
        self.guard()
        check_foreground(self.args.serial)
        self.guard()
        if time.monotonic() - self.captured > MAX_OBSERVATION_SECONDS:
            raise StopRun('The last screen observation is too old. Check the phone.')
        if pending is not None:
            self.event('gift_pending', **pending)
        self.guard()
        command(['adb', '-s', self.args.serial, 'shell', 'input', *map(str, args)])

    def send(self, friend):
        def selected(image, entries):
            return recognize_postcard(image, entries, 'send', self.args.sticker)

        self.event('gift_pick')
        self.input('tap', *friend.send)
        try:
            choice = self.stable(gift_choice, 'No clear gift to select. Check the gift inventory.',
                                 watch_limits=True)
            self.input('tap', *choice.point)
            card = self.stable(selected, 'Could not confirm the selected postcard.', watch_limits=True)
        except GiftUnavailable as notice:
            return self.limited(str(notice))
        if self.args.sticker:
            if card.action != 'add sticker':
                raise StopRun('Expected an empty sticker slot on a newly selected gift.')
            original = identity(self.entries)
            self.event('gift_sticker')
            self.input('tap', *card.point)

            def picker(image, entries):
                if identity(entries) != original:
                    return None
                return pick_sticker(image, entries, self.worker.recognize)

            x, y, _ = self.stable(picker, 'No matching postcard with a readable sticker stack. Nothing sent.',
                                  after_action=True)
            self.input('tap', x, y)

            def attached(image, entries):
                candidate = selected(image, entries)
                if candidate.action == 'send' and identity(entries) == original:
                    return candidate

            card = self.stable(attached, 'Could not verify the sticker on the same postcard. Nothing sent.',
                               after_action=True)
        if card.action != 'send':
            raise StopRun('The final Send button was not confirmed.')
        return self.submit(card, friend)

    def submit(self, card, friend=None):
        fields = {}
        if friend is not None:
            fields['sticker_attached'] = card.sticker_attached
            self.event('gift_ready', **fields)
        self.input('tap', *card.point, pending=fields)
        evidence = False
        saw_expected = saw_other = False

        def result(image, entries):
            nonlocal evidence, saw_expected, saw_other
            if friend is not None:
                # Only test the postcard and profile spellings already confirmed on this visit.
                evidence = evidence or any(sent_to(entries, name) for name in {self.friend_name, friend.name})
            elif receipt(entries, 'open') or reward_visible(entries):
                evidence = True
            current = profile(image, entries)
            if not self.matches_friend(current.name):
                saw_other = True
                # Let stable() require two identical profiles before moving on.
                return current
            saw_expected = True
            # A formerly available Send Gift control must stay disabled on
            # both matching profile frames unless there was an explicit receipt.
            if friend is not None and current.disabled:
                return current
            return current if evidence else None

        def failure():
            if not saw_expected:
                return UNSTABLE_PROFILE if saw_other else NO_PROFILE
            if not evidence:
                return NO_SEND_CONFIRMATION if friend is not None else NO_REWARD
            return UNSTABLE_PROFILE

        try:
            current = self.stable(result, failure, timeout=30, watch_limits=True)
        except GiftUnavailable as notice:
            if evidence:
                raise StopRun(CONFLICTING_RESULT) from notice
            return self.limited(str(notice), card)
        if not self.matches_friend(current.name):
            return self.unverified(current, attempted=True, **fields)
        self.remember_profile(current.name)
        self.counter['changed'] += 1
        if self.args.tool == 'combined':
            self.counter['opened' if friend is None else 'sent'] += 1
        self.event('gift_verified', **fields)
        return current

    def at_friend_limit(self):
        return self.args.limit is not None and self.counter['visited'] >= self.args.limit

    def skip(self, reason, *, detected=False, **fields):
        if self.action == 'open':
            self.open_skipped = True
        if self.args.tool != 'combined' or (self.action == 'send' and self.open_skipped):
            self.counter['skipped'] += 1
        self.event('gift_limited' if detected else 'gift_skipped', reason=reason, **fields)

    def limited(self, reason, card=None):
        """Retire just this action for the rest of the pass. Never retry the tap."""
        self.limits[self.action] = reason
        try:
            if self.args.tool != 'combined' or len(self.limits) == 2:
                return None
            if self.action == 'send' and self.at_friend_limit():
                return None
            return self.recover_after_notice(card)
        except ConflictingReceipt as error:
            # Keep the original pending event unresolved in live and saved logs.
            del self.limits[self.action]
            raise StopRun(CONFLICTING_RESULT) from error
        finally:
            if self.action in self.limits:
                fields = {}
                if card is not None and self.action == 'send':
                    fields['sticker_attached'] = card.sticker_attached
                self.skip(reason, detected=True, **fields)

    def recover_after_notice(self, card):
        def after_notice(image, entries):
            words = {label(e) for e in entries}
            if words & {'gift opened!', 'gift sent!'} or named_recipient(entries) or reward_visible(entries):
                raise ConflictingReceipt()
            if self.action == 'send' and 'which gift do you want to send?' in words:
                if self.limits['send'] == 'out_of_gifts':
                    return gift_list(image, entries)
                return gift_choice(image, entries)
            if card is not None and 'greetings from' in words:
                current = recognize_postcard(image, entries, self.action,
                                             self.action == 'send' and self.args.sticker)
                return current if card.matches(current) else None
            return profile(image, entries)

        screen = self.stable(after_notice, LIMIT_RECOVERY, watch_limits=True)
        if self.action == 'open':
            # The normal send path can dismiss this same incoming card.
            return screen
        if isinstance(screen, Postcard):
            self.input('tap', *close_button(screen.image))
            screen = self.stable(after_notice, LIMIT_RECOVERY, after_action=True)
            if isinstance(screen, Postcard):
                raise StopRun(LIMIT_RECOVERY)
        if isinstance(screen, (Choice, GiftList)):
            close = screen.close if isinstance(screen, GiftList) else close_button(self.image)
            self.input('tap', *close)
            screen = self.stable(profile, LIMIT_RECOVERY, after_action=True)
        if self.matches_friend(screen.name):
            self.remember_profile(screen.name)
        return screen

    def process(self, screen):
        self.open_skipped = False
        if self.args.tool != 'send':
            self.action = 'open'
            if 'open' in self.limits:
                self.skip(self.limits['open'])
            elif isinstance(screen, Postcard):
                screen = self.submit(screen)
            else:
                self.skip('no_gift')
            if self.args.tool == 'open':
                return screen
            self.guard()

        self.action = 'send'
        if 'send' in self.limits:
            self.skip(self.limits['send'])
            return screen
        if isinstance(screen, Postcard):
            # Send-only and opening-limited visits leave incoming gifts unopened.
            self.event('gift_dismiss')
            self.input('tap', *close_button(screen.image))
            screen = self.stable(profile, 'Could not verify the friend after closing the incoming gift.',
                                 after_action=True)
        if not self.matches_friend(screen.name):
            if self.args.tool == 'combined' and not self.open_skipped:
                # The attempted opening is already unverified.
                self.skip('name_mismatch')
                return screen
            return self.unverified(screen, attempted=False)
        self.remember_profile(screen.name)
        if screen.send:
            return self.send(screen)
        if not screen.disabled:
            raise StopRun('Cannot determine whether this friend can receive a gift.')
        self.skip('not_eligible')
        return screen

    def run(self):
        if self.args.tool not in BATCH_TOOLS:
            raise StopRun('Choose a gift action first.')
        if self.args.tool == 'combined':
            self.counter.update(opened=0, sent=0)
        self.event('started', tool=self.args.tool, sticker=self.args.sticker, batch=True, limit=self.args.limit)
        try:
            self.guard()
            with closing(VisionWorker()) as self.worker:
                self.worker.start()
                self._run()
        except StopRun:
            raise
        except RuntimeError as error:
            raise StopRun(str(error)) from error

    def _run(self):
        def initial(image, entries):
            if self.args.tool == 'send' and any(label(e) == 'which gift do you want to send?' for e in entries):
                return gift_choice(image, entries)
            return friend_screen(image, entries)

        screen = self.stable(initial, 'Open the first friend or their incoming gift in Pokémon GO.')
        if isinstance(screen, Choice):
            # The gift list hides the recipient. Re-enter it from a known friend.
            self.input('tap', *close_button(self.image))
            screen = self.stable(friend_screen, 'Cannot identify the first friend.', after_action=True)
        reason = 'No further distinct friend detected'
        while True:
            key = screen.sender if isinstance(screen, Postcard) else screen.name
            if key in self.seen:
                break
            self.friend_name = trainer_name(key)
            self.alternate_name = None
            if not self.friend_name:
                raise StopRun('Cannot identify the current friend.')
            self.counter['visited'] += 1
            self.event('gift_friend')
            current = self.process(screen)
            if current is None:
                reason = '. '.join(SKIP_LABELS[pair] for pair in self.limits.items())
                break
            # Neither spelling should be processed again, even after a mismatch.
            already_visited = current.name in self.seen
            self.seen.update((key, current.name))
            if self.alternate_name:
                self.seen.add(self.alternate_name)
            if self.at_friend_limit():
                reason = 'Friend limit reached'
                break
            if already_visited:
                break
            self.event('gift_swipe')
            self.input('swipe', 940, 1435, 120, 1435, 275)
            screen = self.stable(friend_screen, 'Unknown screen after swiping. Check the phone.',
                                 after_action=True)
        self.event('batch_complete', reason=reason, **self.counter)
