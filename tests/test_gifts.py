"""Synthetic postcards. All phone commands and Vision calls are replaced."""
from contextlib import ExitStack
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

import gifts
from app_history import recent_runs
from run_lock import DeviceLock
from tests.test_gift_screens import friend_screen


def entry(text, y, x=540, confidence=1):
    return dict(text=text, confidence=confidence,
                bbox=dict(x=x - 68, y=y - 19, width=136, height=38))


def postcard(tool='open', attached=False):
    image = Image.new('RGB', gifts.SIZE, 'white')
    draw = ImageDraw.Draw(image)
    top = 1066 if tool == 'open' else 890
    rows = [entry('Greetings from', top, 660), entry('Private Park', top + 64, 715),
            entry('Private Town', top + 144, 695)]
    if tool == 'open':
        rows.append(entry('privateA', 1345, 900))
    if tool == 'send':
        rows.append(entry('CHANGE STICKER' if attached else 'ADD STICKER', 1852, 589))
        draw.rounded_rectangle((225, 1792, 855, 1912), radius=60, fill=(198, 250, 220))
    y = 2081 if tool == 'open' else 2062
    rows.append(entry(tool.upper(), y))
    draw.rounded_rectangle((290, y - 60, 790, y + 60), radius=60, fill=(130, 215, 155))
    return image, rows


class PostcardTests(unittest.TestCase):
    def test_incoming_button_and_animated_decoration(self):
        image, rows = postcard()
        rows.append(entry('art', 794, 919, .3))
        card = gifts.recognize_postcard(image, rows, 'open', False)
        self.assertEqual((card.action, card.point), ('open', (540, 2081)))
        moved = image.copy()
        ImageDraw.Draw(moved).rectangle((630, 670, 690, 710), fill='black')
        self.assertTrue(card.matches(gifts.recognize_postcard(moved, rows[:-1], 'open', False)))

    def test_reject_invalid_actions_or_incomplete_incoming_card(self):
        image, rows = postcard()
        for bad in (rows[:-1], rows + [rows[-1]], rows[:-1] + [entry('OPEN', 2081, confidence=.89)],
                    rows[:-1] + [entry('OPEN', 2081, 200)], rows[:-1] + [entry('OPEN', 1760)],
                    rows + [entry('Cancel', 1700)], rows + [entry('Your item bag is full', 600)],
                    rows[1:], [rows[-1]], rows + [entry('SEND', 1880)],
                    [rows[0], entry('Unclear', 1130, confidence=.7), rows[-1]]):
            with self.subTest(rows=bad), self.assertRaises(RuntimeError):
                gifts.recognize_postcard(image, bad, 'open', False)
        with self.assertRaises(RuntimeError):
            gifts.recognize_postcard(image.resize((720, 1600)), rows, 'open', False)
        with self.assertRaises(RuntimeError):
            gifts.recognize_postcard(image, rows, 'open', True)

    def test_outgoing_requires_unambiguous_sticker_state(self):
        image, rows = postcard('send')
        self.assertEqual(gifts.recognize_postcard(image, rows, 'send', False).action, 'send')
        for bad in (rows[1:], rows[:3] + rows[-1:], rows + [entry('CHANGE STICKER', 1852, 589)],
                    rows + [entry('Send Gift', 1800)], rows[:-1] + [entry('Send Gift', 2062)],
                    rows[:3] + [entry('ADD STICKER', 2062, 540), rows[-1]],
                    rows[:3] + [entry('ADD STICKER', 1852, 589, confidence=.5), rows[-1]]):
            with self.subTest(rows=bad), self.assertRaises(RuntimeError):
                gifts.recognize_postcard(image, bad, 'send', True)
        with self.assertRaises(RuntimeError):
            gifts.recognize_postcard(*postcard('send', True), 'send', False)

    def test_action_text_without_matching_button_pixels_cannot_be_tapped(self):
        for tool, remove_y in [('open', 2081), ('send', 2062), ('send', 1852)]:
            image, rows = postcard(tool)
            ImageDraw.Draw(image).rectangle((0, remove_y - 60, 1080, remove_y + 60), fill='white')
            with self.subTest(tool=tool, remove_y=remove_y), self.assertRaises(RuntimeError):
                gifts.recognize_postcard(image, rows, tool, tool == 'send')

    def test_receipt_requires_only_one_confident_matching_success_label(self):
        sent = entry('Gift sent!', 680)
        self.assertTrue(gifts.receipt([sent], 'send'))
        for rows in ([], [sent, sent], [dict(sent, confidence=.2)], [entry('Gift opened!', 680)],
                     [sent, entry('Gift opened!', 800)], [sent, entry('Daily limit reached', 900)],
                     [sent, entry('SEND', 2062)], [sent, entry('OK', 2081)]):
            with self.subTest(rows=rows):
                self.assertFalse(gifts.receipt(rows, 'send'))


class ReviewTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch('gifts.ROOT', self.root))
        stack.enter_context(patch('gifts.time.sleep'))
        self.worker = stack.enter_context(patch('gifts.VisionWorker')).return_value
        self.command = stack.enter_context(patch('gifts.command', side_effect=self.adb))
        self.frames = stack.enter_context(patch('gifts.capture', wraps=gifts.capture))
        self.foreground = True
        self.taps = []
        self.failure = None

    def adb(self, argv, **kwargs):
        self.assertEqual(argv[:3], ['adb', '-s', 'private-device'])
        if argv[3:] == ['shell', 'dumpsys', 'activity', 'activities']:
            return 'topResumedActivity: com.nianticlabs.pokemongo/.Main' if self.foreground else ''
        if argv[3:6] == ['shell', 'input', 'tap']:
            self.taps.append(tuple(map(int, argv[6:])))
            if self.failure:
                raise self.failure
            return ''
        self.assertEqual(argv[3:], ['exec-out', 'screencap', '-p'])
        return self.png

    def review(self, tool='open', sticker=False, attached=False):
        self.image, self.rows = postcard(tool, attached)
        self.frames.return_value = (self.image, self.rows)
        result = gifts.Review.scan('private-device', tool, sticker)
        self.assertEqual(self.taps, [])
        return result

    def events(self, friend=None):
        path, = (self.root / 'runs').glob('*/events.jsonl')
        events = [json.loads(line) for line in path.read_text().splitlines()]
        for event in events:
            expected = friend if event['status'] in ('gift_pending', 'gift_verified') else None
            self.assertEqual(event.pop('friend', None), expected)
        self.assertNotIn('private', json.dumps(events).lower())
        self.assertEqual(list(path.parent.iterdir()), [path])
        return [event['status'] for event in events]

    def test_sticker_choice_is_separate_from_sending(self):
        review = self.review('send', sticker=True)
        self.assertEqual(review.apply(), 'choose')
        self.assertEqual(self.taps, [(589, 1852)])
        self.assertEqual(list((self.root / 'runs').glob('*/events.jsonl')), [])
        self.taps.clear()
        review = self.review('send', sticker=True, attached=True)
        self.frames.side_effect = [(self.image, self.rows), (self.image, [entry('Gift sent!', 670)]),
                                   (self.image, []), (self.image, [])]
        self.assertEqual(review.apply(), 'verified')
        self.assertEqual(self.taps, [(540, 2062)])
        self.assertEqual(self.events(), ['started', 'gift_pending', 'gift_verified', 'batch_complete'])
        row, = recent_runs(self.root / 'runs')[0]['items']
        self.assertEqual(row['before'], 'Recipient not shown')
        self.assertIs(row['sticker_attached'], True)

    def test_single_send_can_identify_recipient_from_explicit_receipt(self):
        review = self.review('send')
        self.frames.side_effect = [(self.image, self.rows), (self.image, [entry('You sent a Gift to Finch!', 670)])]
        self.assertEqual(review.apply(), 'verified')
        run, = recent_runs(self.root / 'runs')
        self.assertEqual(run['items'], [dict(before='Finch', status='verified', after='Sent',
                                             sticker_attached=False, ivs=None)])
        self.assertEqual(self.taps, [(540, 2062)])

    def test_single_generic_receipt_needs_two_matching_disabled_profiles_for_name(self):
        review = self.review('send')
        profile = friend_screen(glyph='grey', caption=False)
        self.frames.side_effect = [(self.image, self.rows), (self.image, [entry('Gift sent!', 670)]),
                                   profile, profile]
        self.assertEqual(review.apply(), 'verified')
        row, = recent_runs(self.root / 'runs')[0]['items']
        self.assertEqual(row['before'], 'ExampleTrainer')
        self.assertIs(row['sticker_attached'], False)
        self.assertEqual(self.taps, [(540, 2062)])

    def test_single_generic_receipt_never_guesses_from_different_profiles(self):
        review = self.review('send')
        image, rows = friend_screen(glyph='grey', caption=False)
        other = [dict(rows[0], text='OtherFriend'), *rows[1:]]
        self.frames.side_effect = [(self.image, self.rows), (self.image, [entry('Gift sent!', 670)]),
                                   (image, rows), (image, other)]
        self.assertEqual(review.apply(), 'verified')
        row, = recent_runs(self.root / 'runs')[0]['items']
        self.assertEqual(row['before'], 'Recipient not shown')
        self.assertEqual(self.taps, [(540, 2062)])

    def test_unverified_send_retries_observation_only(self):
        review = self.review('send')
        self.assertEqual(review.apply(), 'unverified')
        self.assertEqual(self.taps, [(540, 2062)])
        self.assertEqual(self.events(), ['started', 'gift_pending', 'stopped'])

    def test_single_open_reports_daily_limit_with_one_attempt(self):
        review = self.review()
        self.frames.side_effect = [(self.image, self.rows), (self.image, [entry('Daily limit reached.', 369)])]
        self.assertEqual(review.apply(), 'daily_limit')
        self.assertEqual(self.taps, [(540, 2081)])
        run, = recent_runs(self.root / 'runs')
        self.assertEqual((run['limits'], run['changed'], run['pending']), (['open'], 0, 0))
        self.assertEqual(run['items'][0]['after'], 'Daily opening limit reached')

    def test_single_send_reports_empty_stock_without_claiming_delivery(self):
        review = self.review('send', sticker=True, attached=True)
        self.frames.side_effect = [(self.image, self.rows), (self.image, [entry('No Gifts to send!', 380)])]
        self.assertEqual(review.apply(), 'out_of_gifts')
        self.assertEqual(self.taps, [(540, 2062)])
        run, = recent_runs(self.root / 'runs')
        self.assertEqual((run['skipped'], run['pending'], run['changed']), (1, 0, 0))
        self.assertTrue(run['out_of_gifts'])
        self.assertIs(run['items'][0]['sticker_attached'], True)

    def test_ambiguous_success_and_limit_remains_unverified(self):
        review = self.review('send')
        self.frames.side_effect = [(self.image, self.rows), (self.image, [entry('Gift sent!', 670)]),
                                   (self.image, [entry('Daily limit reached!', 380)])]
        self.assertEqual(review.apply(), 'unverified')
        self.assertEqual(self.taps, [(540, 2062)])
        self.assertEqual(self.events(), ['started', 'gift_pending', 'stopped'])

    def test_open_uses_revalidated_position_and_waits_for_receipt(self):
        review = self.review()
        self.frames.side_effect = [(self.image, self.rows[:-1] + [entry('OPEN', 2081, 544)]),
                                   (self.image, []),
                                   (self.image, [entry('Gift opened!', 670)])]
        self.assertEqual(review.apply(), 'verified')
        self.assertEqual(self.taps, [(544, 2081)])
        self.assertEqual(self.events('privateA'), ['started', 'gift_pending', 'gift_verified', 'batch_complete'])

    def test_uncertain_tap_never_repeated(self):
        review = self.review()
        self.failure = RuntimeError('private adb error')
        self.assertEqual(review.apply(), 'unverified')
        self.assertEqual(self.taps, [(540, 2081)])
        self.assertEqual(self.events('privateA'), ['started', 'gift_pending', 'stopped'])

    def test_expired_review_and_changed_screen_send_no_input(self):
        review = self.review('send', sticker=True, attached=True)
        changed = self.image.copy()
        ImageDraw.Draw(changed).rectangle((160, 1000, 240, 1100), fill='black')
        for frame in ((changed, self.rows), (self.image, self.rows + [entry('Another park', 1300)]),
                      (self.image, self.rows[:-1] + [entry('SEND', 2062, 555)]), postcard('send')):
            self.frames.return_value = frame
            with self.assertRaises(RuntimeError):
                review.apply()
        self.frames.return_value = (self.image, self.rows)
        review.expires = 0
        with self.assertRaisesRegex(RuntimeError, 'expired'):
            review.apply()
        self.assertEqual(self.taps, [])

    def test_same_postcard_different_recipient_stops_before_send(self):
        image, rows = postcard('send')
        self.frames.return_value = (image, [entry('PrivateTrainerA', 500), *rows])
        review = gifts.Review.scan('private-device', 'send', False)
        self.frames.return_value = (image, [entry('PrivateTrainerB', 500), *rows])
        with self.assertRaises(RuntimeError):
            review.apply()
        self.assertEqual(self.taps, [])

    def test_lock_focus_and_stop_checked_before_input(self):
        review = self.review()
        with DeviceLock(self.root / 'runs' / '.locks', 'private-device'):
            with self.assertRaisesRegex(RuntimeError, 'Another runner'):
                review.apply()
        self.foreground = False
        with self.assertRaisesRegex(RuntimeError, 'foreground'):
            review.apply()
        self.foreground = True
        (self.root / 'STOP').touch()
        with self.assertRaisesRegex(RuntimeError, 'STOP'):
            review.apply()
        self.assertEqual(self.taps, [])

    def test_shutdown_or_slow_fresh_capture_prevents_any_tap(self):
        closed = threading.Event()
        closed.set()
        for tool, sticker in [('open', False), ('send', False), ('send', True)]:
            review = self.review(tool, sticker)
            with self.assertRaisesRegex(RuntimeError, 'Stopping'):
                review.apply(closed)
            with patch('gifts.time.monotonic', side_effect=[100, 105, 105]):
                review.expires = 160
                with self.assertRaisesRegex(RuntimeError, 'expired'):
                    review.apply()
        self.assertEqual(self.taps, [])
        self.assertEqual(list((self.root / 'runs').glob('*/events.jsonl')), [])

    def test_capture_rejects_mismatched_ocr_dimensions_and_malformed_boxes(self):
        image, rows = postcard()
        data = BytesIO()
        image.save(data, 'PNG')
        self.png = data.getvalue()
        for width, entries in [(720, rows), (1080, [entry('OPEN', 5000)])]:
            self.worker.recognize.return_value = dict(width=width, height=2404, entries=entries)
            with self.assertRaises((RuntimeError, ValueError)):
                gifts.Review.scan('private-device', 'open', False)
        self.assertEqual(self.taps, [])
