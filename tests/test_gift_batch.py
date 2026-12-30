"""Simulate the complete friend loop. Keep the actual postcard reader and run log."""
from contextlib import ExitStack
from itertools import chain, repeat
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import gift_batch
from app_history import recent_runs
from gift_log import same_trainer
from gift_screens import Choice, Friend, screen_error
from gifts import center
from rename import StopRun
from tests.test_gifts import entry, postcard
from tests.test_gift_screens import draw_close, pixel


SEND = (151, 1850)
GIFT = (451, 502)
CLOSE = (510, 2230)
STICKER = (208, 1532)


def frame(label):
    return None, [entry(label, 520)]


def tap(point):
    return ('tap', *point)


def incoming_from(name):
    image, rows = postcard()
    return image, [dict(row, text=name) if row['text'] == 'privateA' else row for row in rows]


class TrainerMatchTests(unittest.TestCase):
    def test_only_same_position_letter_digit_pairs_are_interchangeable(self):
        for a, b in [('A', 'A'), ('NorthO70', 'North070'), ('Robin', 'Rob1n'),
                     ('FirstI', 'First1'), ('cocoa', 'c0coa'), ('LakeO1', 'Lake0I')]:
            with self.subTest(a=a, b=b):
                self.assertTrue(same_trainer(a, b))
                self.assertTrue(same_trainer(b, a))

    def test_no_general_fuzzy_matching_or_short_ambiguous_names(self):
        for a, b in [(None, None), ('', ''), ('AB1', 'ABI'), ('LakeOII', 'Lake011'),
                     ('Robyn', 'Robin'), ('Robin', 'robin'), ('Robin', 'R0bin1'),
                     ('LakeO', 'LakeI'), ('Lake0', 'Lake1'), ('Lake0', 'Lake'),
                     ('LakeO', 'Lakeo'), ('LakeI', 'Lakel'), ('LakeO', 'Lake\u039f')]:
            with self.subTest(a=a, b=b):
                self.assertFalse(same_trainer(a, b))


class GiftBatchTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(gift_batch, 'ROOT', self.root))
        stack.enter_context(patch.object(gift_batch.time, 'sleep'))
        self.worker = stack.enter_context(patch.object(gift_batch, 'VisionWorker')).return_value
        self.foreground = stack.enter_context(patch.object(gift_batch, 'check_foreground'))
        self.command = stack.enter_context(patch.object(gift_batch, 'command'))
        self.capture = stack.enter_context(patch.object(gift_batch, 'capture'))
        self.problem = stack.enter_context(patch.object(gift_batch, 'screen_error', return_value=None))
        stack.enter_context(patch.object(gift_batch, 'profile', side_effect=self.profile))
        stack.enter_context(patch.object(gift_batch, 'close_button', return_value=CLOSE))
        stack.enter_context(patch.object(gift_batch, 'gift_choice', return_value=Choice(GIFT, ('park',))))
        stack.enter_context(patch.object(gift_batch, 'reward_visible',
                                         side_effect=lambda rows: rows[0]['text'] == 'rewards'))
        self.identity = stack.enter_context(patch.object(gift_batch, 'identity', return_value=('park',)))
        self.pick = stack.enter_context(patch.object(gift_batch, 'pick_sticker', return_value=(*STICKER, 12)))
        self.args = SimpleNamespace(serial='synthetic', tool='send', sticker=False, limit=1)
        self.batch = gift_batch.GiftBatch(self.args)
        stack.enter_context(self.batch.log)
        self.events = []
        self.batch.on_event = self.events.append

    @staticmethod
    def profile(image, entries):
        text = entries[0]['text']
        if not text.startswith('private'):
            raise RuntimeError('No profile visible')
        name, state = text.split()
        return Friend(name, SEND if state == 'eligible' else None, state == 'disabled')

    def screens(self, *frames):
        # Each stable state requires two fresh observations. Repeat only the last
        # display so timeouts exercise the real retry loop without extra input.
        self.capture.side_effect = chain((f for f in frames[:-1] for _ in range(2)), repeat(frames[-1]))

    def inputs(self):
        result = []
        for call in self.command.call_args_list:
            argv, = call.args
            self.assertEqual(argv[:5], ['adb', '-s', 'synthetic', 'shell', 'input'])
            result.append((argv[5], *map(int, argv[6:])))
        return result

    def statuses(self):
        return [event['status'] for event in self.events]

    def test_combined_opens_and_sends_with_sticker_before_one_swipe(self):
        self.args.tool = 'combined'
        self.args.limit = 2
        self.args.sticker = True
        incoming, plain, attached = incoming_from('privateO'), postcard('send'), postcard('send', True)
        self.screens(incoming, frame('rewards'), frame('private0 eligible'), frame('inventory'),
                     plain, frame('picker'), attached, frame('privateO disabled'), frame('privateB disabled'))
        self.batch.run()
        actions = self.inputs()
        self.assertEqual(actions[:-1], [tap(center(incoming[1][-1])), tap(SEND), tap(GIFT),
                                        tap(center(plain[1][-2])), tap(STICKER), tap(center(attached[1][-1]))])
        self.assertEqual(actions[-1][0], 'swipe')
        self.assertEqual(self.batch.counter, dict(visited=2, changed=2, opened=1, sent=1, skipped=1, unverified=0))
        self.assertEqual(self.batch.seen, {'privateO', 'private0', 'privateB'})
        self.assertEqual([(e['status'], e.get('action')) for e in self.events], [
            ('started', None), ('gift_friend', None), ('gift_pending', 'open'), ('gift_verified', 'open'),
            ('gift_pick', 'send'), ('gift_sticker', 'send'), ('gift_ready', 'send'), ('gift_pending', 'send'),
            ('gift_verified', 'send'), ('gift_swipe', None), ('gift_friend', None), ('gift_skipped', 'open'),
            ('gift_skipped', 'send'), ('batch_complete', None)])
        self.assertEqual([e['reason'] for e in self.events if e['status'] == 'gift_skipped'],
                         ['no_gift', 'not_eligible'])
        opened, sent = [e for e in self.events if e['status'] == 'gift_verified']
        self.assertEqual(opened['friend'], sent['friend'])
        self.assertNotIn('sticker_attached', opened)
        self.assertIs(sent['sticker_attached'], True)

    def test_combined_can_send_without_opening_and_open_without_sending(self):
        self.args.tool = 'combined'
        self.args.limit = 2
        outgoing, incoming = postcard('send'), incoming_from('privateB')
        self.screens(frame('privateA eligible'), frame('inventory'), outgoing, frame('privateA disabled'),
                     incoming, frame('rewards'), frame('privateB disabled'))
        self.batch.run()
        self.assertEqual(self.inputs()[:3], [tap(SEND), tap(GIFT), tap(center(outgoing[1][-1]))])
        self.assertEqual(self.inputs()[3][0], 'swipe')
        self.assertEqual(self.inputs()[4:], [tap(center(incoming[1][-1]))])
        self.assertEqual(self.batch.counter, dict(visited=2, changed=2, opened=1, sent=1, skipped=0, unverified=0))
        self.assertEqual([(e['friend'], e['action'], e.get('sticker_attached')) for e in self.events
                          if e['status'] == 'gift_verified'], [('privateA', 'send', False), ('privateB', 'open', None)])
        self.pick.assert_not_called()

    def test_combined_send_receipt_can_use_the_confirmed_postcard_spelling(self):
        self.args.tool = 'combined'
        self.screens(incoming_from('privateO'), frame('rewards'), frame('private0 eligible'),
                     frame('inventory'), postcard('send'), frame('Gift sent to privateO!'),
                     frame('privateO eligible'))
        self.batch.run()
        self.assertEqual(self.batch.counter['sent'], 1)
        self.assertEqual(self.batch.seen, {'privateO', 'private0'})
        self.assertEqual(len(self.inputs()), 4)

    def test_combined_another_spelling_on_a_receipt_cannot_confirm_send(self):
        self.args.tool = 'combined'
        self.screens(incoming_from('privateOI'), frame('rewards'), frame('private0I eligible'),
                     frame('inventory'), postcard('send'), frame('Gift sent to private01!'),
                     frame('private0I eligible'))
        with self.assertRaisesRegex(StopRun, 'could not confirm the gift was sent'):
            self.batch.run()
        self.assertEqual(self.batch.counter['sent'], 0)
        self.assertEqual(len(self.inputs()), 4)

    def test_combined_unverified_open_skips_send_and_continues(self):
        self.args.tool = 'combined'
        self.args.limit = 2
        self.screens(postcard(), frame('rewards'), frame('privateB eligible'), frame('privateC eligible'),
                     frame('inventory'), postcard('send'), frame('privateC disabled'))
        self.batch.run()
        self.assertEqual([a[0] for a in self.inputs()], ['tap', 'swipe', 'tap', 'tap', 'tap'])
        self.assertEqual([(e['friend'], e['action']) for e in self.events if e['status'] == 'gift_pending'],
                         [('privateA', 'open'), ('privateC', 'send')])
        mismatch, skipped = self.events[3:5]
        self.assertEqual((mismatch['status'], mismatch['action'], mismatch['observed_name']),
                         ('gift_unverified', 'open', 'privateB'))
        self.assertEqual((skipped['status'], skipped['action'], skipped['reason']),
                         ('gift_skipped', 'send', 'name_mismatch'))
        self.assertEqual(self.batch.counter, dict(visited=2, changed=1, opened=0, sent=1, skipped=0, unverified=1))

    def test_combined_unverified_send_preserves_verified_open_and_respects_visit_limit(self):
        self.args.tool = 'combined'
        self.screens(postcard(), frame('rewards'), frame('privateA eligible'), frame('inventory'),
                     postcard('send'), frame('privateB disabled'))
        self.batch.run()
        self.assertEqual([a[0] for a in self.inputs()], ['tap'] * 4)
        self.assertEqual(self.statuses()[-2:], ['gift_unverified', 'batch_complete'])
        self.assertEqual(self.events[-2]['action'], 'send')
        self.assertIs(self.events[-2]['sticker_attached'], False)
        self.assertEqual(self.batch.counter, dict(visited=1, changed=1, opened=1, sent=0, skipped=0, unverified=1))

    def test_combined_stop_after_open_blocks_send_and_swipe(self):
        self.args.tool = 'combined'
        self.args.limit = None
        self.screens(postcard(), frame('rewards'), frame('privateA eligible'))

        def stop_after_open(event):
            self.events.append(event)
            if event['status'] == 'gift_verified':
                (self.root / 'STOP').touch()

        self.batch.on_event = stop_after_open
        with self.assertRaisesRegex(StopRun, 'Gift batch stopped'):
            self.batch.run()
        self.command.assert_called_once()
        self.assertNotIn('gift_pick', self.statuses())
        self.assertEqual(self.batch.counter, dict(visited=1, changed=1, opened=1, sent=0, skipped=0, unverified=0))

    def test_combined_missing_sticker_retains_open_and_stops_before_send(self):
        self.args.tool = 'combined'
        self.args.sticker = True
        self.args.limit = None
        self.screens(postcard(), frame('rewards'), frame('privateA eligible'), frame('inventory'),
                     postcard('send'), frame('picker'), postcard('send'))
        with self.assertRaisesRegex(StopRun, 'Could not verify the sticker'):
            self.batch.run()
        self.assertEqual(self.inputs()[-1], tap(STICKER))
        self.assertEqual([e['action'] for e in self.events if e['status'] == 'gift_pending'], ['open'])
        self.assertEqual(self.batch.counter, dict(visited=1, changed=1, opened=1, sent=0, skipped=0, unverified=0))

    def test_combined_missing_reward_never_attempts_send_or_swipe(self):
        self.args.tool = 'combined'
        self.args.limit = None
        self.screens(postcard(), frame('privateA eligible'))
        with self.assertRaisesRegex(StopRun, 'no reward'):
            self.batch.run()
        self.command.assert_called_once()
        self.assertEqual(self.statuses()[-1], 'gift_pending')
        self.assertEqual(self.events[-1]['action'], 'open')

    def test_one_frame_opening_limit_dismisses_remaining_gifts_and_still_sends_stickers(self):
        self.args.tool = 'combined'
        self.args.limit = 2
        self.args.sticker = True
        incoming, plain, attached = postcard(), postcard('send'), postcard('send', True)
        # A single transient notice over the original card, then two clear frames.
        toast = incoming[0], incoming[1] + [entry('Daily limit reached!', 380)]
        after = [incoming, frame('privateA eligible'), frame('inventory'), plain, frame('picker'),
                 attached, frame('privateA disabled'), incoming_from('privateB'), frame('privateB disabled')]
        self.capture.side_effect = chain([incoming, incoming, toast], (f for f in after for _ in range(2)))
        self.batch.run()
        self.assertEqual(self.inputs()[:7], [tap(center(incoming[1][-1])), tap(CLOSE), tap(SEND),
                                            tap(GIFT), tap(center(plain[1][-2])), tap(STICKER),
                                            tap(center(attached[1][-1]))])
        self.assertEqual([a[0] for a in self.inputs()[7:]], ['swipe', 'tap'])
        self.assertEqual(self.inputs()[-1], tap(CLOSE))
        self.assertEqual(self.batch.counter, dict(visited=2, changed=1, skipped=1, unverified=0, opened=0, sent=1))
        self.assertEqual(self.statuses().count('gift_limited'), 1)
        run, = recent_runs(self.root / 'runs')
        self.assertEqual((run['limits'], run['pending'], run['status']), (['open'], 0, 'completed'))
        for item in run['items']:
            self.assertEqual(item['open'], dict(status='skipped', reason='Daily opening limit reached'))
        self.assertTrue(run['items'][1]['send']['sticker_attached'])
        self.assertNotIn('Private Park', (self.batch.run_dir / 'events.jsonl').read_text())

    def test_open_limit_recovery_does_not_send_to_a_different_trainer(self):
        self.args.tool = 'combined'
        self.args.limit = 2
        self.screens(postcard(), frame('Daily limit reached.'), frame('privateB eligible'),
                     frame('privateC disabled'))
        self.batch.run()
        self.assertEqual([a[0] for a in self.inputs()], ['tap', 'swipe'])
        run, = recent_runs(self.root / 'runs')
        self.assertEqual((run['unverified'], run['pending'], run['skipped']), (1, 0, 1))
        self.assertEqual(run['items'][1]['send']['observed_name'], 'privateB')
        self.assertIs(run['items'][1]['send']['attempted'], False)

    def test_empty_inventory_skips_current_and_future_sends_and_continues_opening(self):
        self.args.tool = 'combined'
        self.args.limit = 2
        incoming = incoming_from('privateB')
        self.screens(frame('privateA eligible'), frame('You don’t have any Gifts!'),
                     frame('privateA eligible'), incoming, frame('rewards'), frame('privateB eligible'))
        self.batch.run()
        self.assertEqual(self.inputs()[0], tap(SEND))
        self.assertEqual(self.inputs()[1][0], 'swipe')
        self.assertEqual(self.inputs()[2:], [tap(center(incoming[1][-1]))])
        self.assertEqual(self.batch.counter, dict(visited=2, changed=1, skipped=1, unverified=0, opened=1, sent=0))
        run, = recent_runs(self.root / 'runs')
        self.assertEqual(run['limits'], ['send'])
        self.assertTrue(run['out_of_gifts'])
        for item in run['items']:
            self.assertEqual(item['send'], dict(status='skipped', reason='No gifts left to send'))

    def test_send_limit_on_postcard_returns_through_inventory_then_opens_next_gift(self):
        self.args.tool = 'combined'
        self.args.limit = 2
        outgoing = postcard('send')
        self.screens(frame('privateA eligible'), frame('inventory'), outgoing,
                     frame('You cannot send any more Gifts today.'), outgoing,
                     frame('Which Gift do you want to send?'), frame('privateA eligible'),
                     incoming_from('privateB'), frame('rewards'), frame('privateB eligible'))
        self.batch.run()
        self.assertEqual(self.inputs()[:5], [tap(SEND), tap(GIFT), tap(center(outgoing[1][-1])),
                                            tap(CLOSE), tap(CLOSE)])
        self.assertEqual([a[0] for a in self.inputs()[5:]], ['swipe', 'tap'])
        run, = recent_runs(self.root / 'runs')
        self.assertEqual((run['limits'], run['opened'], run['sent'], run['pending']), (['send'], 1, 0, 0))
        self.assertNotIn('out_of_gifts', run)
        self.assertIs(run['items'][1]['send']['sticker_attached'], False)

    def test_open_only_finishes_at_limit_without_retry_or_swipe(self):
        self.args.tool = 'open'
        self.args.limit = None
        self.screens(postcard(), frame('Daily limit reached. Open more gifts tomorrow.'))
        self.batch.run()
        self.command.assert_called_once()
        self.assertEqual(self.statuses()[-2:], ['gift_limited', 'batch_complete'])
        self.assertEqual(self.events[-1]['reason'], 'Daily opening limit reached')
        self.assertEqual((self.batch.counter['skipped'], self.batch.counter['changed']), (1, 0))

    def test_send_only_empty_stock_ends_before_selecting_a_gift_or_sticker(self):
        self.args.limit = None
        self.args.sticker = True
        self.screens(frame('privateA eligible'), frame('You have no Gifts to send.'))
        self.batch.run()
        self.assertEqual(self.inputs(), [tap(SEND)])
        self.assertEqual(self.statuses()[-2:], ['gift_limited', 'batch_complete'])
        self.assertEqual(self.events[-1]['reason'], 'No gifts left to send')
        self.pick.assert_not_called()

    def test_both_actions_exhausted_ends_without_extra_navigation(self):
        self.args.tool = 'combined'
        self.args.limit = None
        self.screens(postcard(), frame('Daily limit reached.'), frame('privateA eligible'),
                     frame("You're out of Gifts!"))
        self.batch.run()
        self.assertEqual(len(self.inputs()), 2)
        self.assertEqual(self.inputs()[-1], tap(SEND))
        self.assertEqual(self.events[-1]['reason'], 'Daily opening limit reached. No gifts left to send')
        run, = recent_runs(self.root / 'runs')
        self.assertEqual((run['limits'], run['skipped'], run['pending']), (['open', 'send'], 1, 0))
        self.assertTrue(run['out_of_gifts'])

    def test_stock_runs_out_before_opening_limit_and_both_stop_the_pass(self):
        self.args.tool = 'combined'
        self.args.limit = None
        self.screens(frame('privateA eligible'), frame('No gifts to send!'), frame('privateA eligible'),
                     incoming_from('privateB'), frame('Daily limit reached!'))
        self.batch.run()
        self.assertEqual([a[0] for a in self.inputs()], ['tap', 'swipe', 'tap'])
        run, = recent_runs(self.root / 'runs')
        self.assertEqual((run['limits'], run['skipped'], run['pending']), (['send', 'open'], 2, 0))
        self.assertEqual(run['items'][0]['send']['reason'], 'No gifts left to send')

    def test_ambiguous_limit_or_full_bag_stops_without_assuming_daily_limit(self):
        self.args.tool = 'combined'
        self.problem.side_effect = screen_error
        self.screens(postcard(), frame('Your item bag is full!'))
        with self.assertRaisesRegex(StopRun, 'game error'):
            self.batch.run()
        self.command.assert_called_once()
        self.assertEqual(self.statuses()[-1], 'gift_pending')
        self.assertFalse(self.batch.limits)

    def test_limit_with_changed_card_never_taps_close_or_swipes(self):
        self.args.tool = 'combined'
        self.screens(postcard(), frame('Daily limit reached.'), incoming_from('privateB'))
        with self.assertRaisesRegex(StopRun, 'safely return'):
            self.batch.run()
        self.command.assert_called_once()
        self.assertEqual(self.statuses()[-1], 'gift_limited')

    def test_persistent_notice_cannot_authorize_navigation(self):
        self.args.tool = 'combined'
        self.screens(postcard(), frame('Daily limit reached.'))
        with self.assertRaisesRegex(StopRun, 'safely return'):
            self.batch.run()
        self.command.assert_called_once()
        self.assertEqual(self.statuses().count('gift_limited'), 1)

    def test_contradictory_reward_then_limit_keeps_tap_pending(self):
        self.args.tool = 'combined'
        self.screens(postcard(), frame('rewards'), frame('Daily limit reached.'))
        with self.assertRaisesRegex(StopRun, 'both a gift confirmation and a limit'):
            self.batch.run()
        self.command.assert_called_once()
        self.assertEqual(self.statuses()[-1], 'gift_pending')

    def test_limit_then_conflicting_reward_stops_before_sending(self):
        self.args.tool = 'combined'
        self.screens(postcard(), frame('Daily limit reached.'), frame('rewards'), frame('privateA eligible'))
        with self.assertRaisesRegex(StopRun, 'both a gift confirmation and a limit'):
            self.batch.run()
        self.command.assert_called_once()
        self.assertEqual(self.statuses()[-1], 'gift_pending')
        self.assertFalse(self.batch.limits)

    def test_confirmed_empty_stock_can_close_an_empty_list_without_selecting_anything(self):
        self.args.tool = 'combined'
        self.args.limit = 2
        image = pixel()
        draw_close(image)
        empty_list = image, [entry('Which Gift do you want to send?', 275)]
        self.screens(frame('privateA eligible'), frame('You have no gifts!'), empty_list,
                     frame('privateA eligible'), incoming_from('privateB'), frame('rewards'),
                     frame('privateB eligible'))
        self.batch.run()
        self.assertEqual(self.inputs()[0], tap(SEND))
        self.assertEqual(self.inputs()[1][:2], ('tap', 540))
        self.assertAlmostEqual(self.inputs()[1][2], 2250, delta=2)
        self.assertEqual([a[0] for a in self.inputs()[2:]], ['swipe', 'tap'])
        self.assertEqual((self.batch.counter['opened'], self.batch.counter['sent']), (1, 0))

    def test_open_then_swipe_skip_and_stop_at_limit_without_extra_swipe(self):
        self.args.tool = 'open'
        self.args.limit = 2
        incoming = postcard()
        self.screens(incoming, frame('rewards'), frame('privateA eligible'), frame('privateB disabled'))
        self.batch.run()
        actions = self.inputs()
        self.assertEqual([a[0] for a in actions], ['tap', 'swipe'])
        self.assertEqual(actions[0], tap(center(incoming[1][-1])))
        self.assertGreater(actions[1][1], actions[1][3])
        self.assertEqual(self.batch.counter, dict(visited=2, changed=1, skipped=1, unverified=0))
        self.assertEqual(self.statuses(), ['started', 'gift_friend', 'gift_pending', 'gift_verified',
                                          'gift_swipe', 'gift_friend', 'gift_skipped', 'batch_complete'])
        self.assertEqual(self.events[-2]['reason'], 'no_gift')
        log = (self.batch.run_dir / 'events.jsonl').read_text()
        self.assertEqual([json.loads(line) for line in log.splitlines()], self.events)
        self.assertEqual([(event['status'], event['friend']) for event in self.events if 'friend' in event],
                         [('gift_friend', 'privateA'), ('gift_pending', 'privateA'),
                          ('gift_verified', 'privateA'), ('gift_friend', 'privateB'),
                          ('gift_skipped', 'privateB')])
        for value in ('Private Park', 'Private Town', 'synthetic'):
            self.assertNotIn(value, log)
        history, = recent_runs(self.root / 'runs')
        self.assertEqual(history['count'], 2)
        self.assertEqual([(row['before'], row['status'], row['after']) for row in history['items']],
                         [('privateB', 'skipped', 'No incoming postcard was visible'),
                          ('privateA', 'verified', 'Opened')])
        self.assertTrue(self.events[0]['batch'])
        self.worker.close.assert_called_once()

    def test_send_with_sticker_then_skip_logs_each_friend_and_only_one_attachment(self):
        self.args.sticker = True
        self.args.limit = 2
        plain = postcard('send')
        attached = postcard('send', True)
        self.screens(frame('privateA eligible'), frame('inventory'), plain, frame('picker'),
                     attached, frame('privateA disabled'), frame('privateB disabled'))
        self.batch.run()
        actions = self.inputs()
        self.assertEqual(actions[:-1], [tap(SEND), tap(GIFT), tap(center(plain[1][-2])),
                                        tap(STICKER), tap(center(attached[1][-1]))])
        self.assertEqual(actions[-1][0], 'swipe')
        self.assertGreaterEqual(self.pick.call_count, 2)
        self.assertEqual(self.batch.counter, dict(visited=2, changed=1, skipped=1, unverified=0))
        self.assertEqual(self.foreground.call_count, len(actions))
        log = (self.batch.run_dir / 'events.jsonl').read_text()
        self.assertEqual([json.loads(line) for line in log.splitlines()], self.events)
        stages = ('gift_friend', 'gift_pick', 'gift_sticker', 'gift_pending', 'gift_verified', 'gift_skipped')
        self.assertEqual([(e['status'], e['friend']) for e in self.events if e['status'] in stages],
                         [('gift_friend', 'privateA'), ('gift_pick', 'privateA'), ('gift_sticker', 'privateA'),
                          ('gift_pending', 'privateA'), ('gift_verified', 'privateA'),
                          ('gift_friend', 'privateB'), ('gift_skipped', 'privateB')])
        for event in self.events:
            if 'friend' in event:
                self.assertIn(event['friend'], ('privateA', 'privateB'))
            if event['status'] in ('gift_pending', 'gift_verified'):
                self.assertIs(event['sticker_attached'], True)
            if event['status'] == 'gift_skipped':
                self.assertEqual(event['reason'], 'not_eligible')
                self.assertNotIn('sticker_attached', event)
            public = json.dumps({k: v for k, v in event.items() if k != 'friend'}).lower()
            for value in ('private', 'synthetic', 'greetings from', 'park'):
                self.assertNotIn(value, public)

    def test_send_only_dismisses_incoming_and_uses_plain_card(self):
        outgoing = postcard('send')
        self.screens(postcard(), frame('privateA eligible'), frame('inventory'), outgoing,
                     frame('Gift sent!'), frame('privateA disabled'))
        self.batch.run()
        self.assertEqual(self.inputs(), [tap(CLOSE), tap(SEND), tap(GIFT), tap(center(outgoing[1][-1]))])
        self.assertIn('gift_dismiss', self.statuses())
        for event in self.events:
            if event['status'] in ('gift_dismiss', 'gift_pending', 'gift_verified'):
                self.assertEqual(event['friend'], 'privateA')
            if event['status'] in ('gift_pending', 'gift_verified'):
                self.assertIs(event['sticker_attached'], False)
        self.pick.assert_not_called()
        self.assertEqual(self.batch.counter['changed'], 1)

    def test_skip_disabled_friends_until_swipe_stays_on_same_friend(self):
        self.args.limit = None
        self.screens(frame('privateA disabled'), frame('privateB disabled'), frame('privateB disabled'))
        self.batch.run()
        self.assertEqual([a[0] for a in self.inputs()], ['swipe', 'swipe'])
        self.assertEqual(self.batch.counter, dict(visited=2, changed=0, skipped=2, unverified=0))
        self.assertEqual([e['reason'] for e in self.events if e['status'] == 'gift_skipped'],
                         ['not_eligible', 'not_eligible'])
        self.assertEqual(self.statuses()[-1], 'batch_complete')

    def test_uncertain_eligibility_does_not_skip_or_send(self):
        self.screens(frame('privateA unknown'))
        with self.assertRaises(StopRun):
            self.batch.run()
        self.command.assert_not_called()

    def test_alternating_friends_do_not_trigger_input(self):
        a = frame('privateA eligible')
        b = frame('privateB eligible')
        self.capture.side_effect = iter([a, b] * 25)
        with self.assertRaises(StopRun):
            self.batch.run()
        self.command.assert_not_called()
        self.assertEqual(self.batch.counter['visited'], 0)

    def test_lost_acknowledgement_keeps_one_pending_tap(self):
        self.args.tool = 'open'
        self.screens(postcard())
        self.command.side_effect = RuntimeError('Disconnected')
        with self.assertRaisesRegex(StopRun, 'Disconnected'):
            self.batch.run()
        self.command.assert_called_once()
        self.assertEqual(self.statuses()[-1], 'gift_pending')
        self.assertEqual(self.events[-1]['friend'], 'privateA')
        history, = recent_runs(self.root / 'runs')
        self.assertEqual(history['items'], [dict(before='privateA', status='unverified', after='', ivs=None)])
        self.assertEqual(self.batch.counter['changed'], 0)

    def test_open_without_reward_or_receipt_stops_after_one_attempt(self):
        self.args.tool = 'open'
        self.args.limit = None
        incoming = postcard()
        self.screens(incoming, frame('privateA eligible'))
        with self.assertRaisesRegex(StopRun, 'no reward'):
            self.batch.run()
        self.assertEqual(self.inputs(), [tap(center(incoming[1][-1]))])
        self.assertEqual(self.statuses()[-1], 'gift_pending')
        self.assertEqual(self.batch.counter['changed'], 0)
        self.worker.close.assert_called_once()

    def test_letter_o_vs_zero_with_reward_continues_and_records_one_visit(self):
        self.args.tool = 'open'
        self.args.limit = 2
        self.screens(incoming_from('privateO70'), frame('rewards'), frame('private070 eligible'),
                     frame('privateB disabled'))
        self.batch.run()
        self.assertEqual([a[0] for a in self.inputs()], ['tap', 'swipe'])
        self.assertEqual(self.batch.counter, dict(visited=2, changed=1, skipped=1, unverified=0))
        verified, = [e for e in self.events if e['status'] == 'gift_verified']
        self.assertEqual((verified['friend'], verified['alternate_name']), ('privateO70', 'private070'))
        history, = recent_runs(self.root / 'runs')
        self.assertEqual((history['pending'], history['count']), (0, 2))
        skipped, opened = history['items']
        self.assertEqual(opened['alternate_name'], 'private070')
        self.assertEqual(opened['status'], 'verified')
        self.assertNotIn('alternate_name', skipped)

    def test_lookalike_name_alone_cannot_confirm_open(self):
        self.args.tool = 'open'
        self.screens(incoming_from('privateI'), frame('private1 eligible'))
        with self.assertRaisesRegex(StopRun, 'no reward'):
            self.batch.run()
        self.command.assert_called_once()
        self.assertEqual(self.statuses()[-1], 'gift_pending')

    def test_alternating_return_spellings_are_not_two_stable_frames(self):
        self.args.tool = 'open'
        self.capture.side_effect = chain([incoming_from('privateO')] * 2, [frame('rewards')],
                                         [frame('private0 eligible'), frame('privateO eligible')] * 12)
        with self.assertRaisesRegex(StopRun, 'two consecutive'):
            self.batch.run()
        self.command.assert_called_once()
        self.assertNotIn('gift_verified', self.statuses())

    def test_send_tolerates_i_vs_one_after_dismissal_and_remembers_both_spellings(self):
        self.args.limit = None
        self.screens(incoming_from('privateI'), frame('private1 eligible'), frame('inventory'),
                     postcard('send'), frame('privateI disabled'), frame('private1 eligible'))
        self.batch.run()
        self.assertEqual([a[0] for a in self.inputs()], ['tap', 'tap', 'tap', 'tap', 'swipe'])
        self.assertEqual(self.batch.counter, dict(visited=1, changed=1, skipped=0, unverified=0))
        self.assertEqual(self.batch.seen, {'privateI', 'private1'})
        history, = recent_runs(self.root / 'runs')
        self.assertEqual(history['count'], 1)
        self.assertEqual(history['items'][0]['alternate_name'], 'private1')

    def test_send_return_profile_tolerates_zero_vs_o_with_confirmed_disabled_button(self):
        self.screens(frame('private0 eligible'), frame('inventory'), postcard('send'), frame('privateO disabled'))
        self.batch.run()
        self.assertEqual(self.statuses().count('gift_verified'), 1)
        self.assertEqual(self.events[-2]['alternate_name'], 'privateO')

    def test_third_spelling_cannot_extend_a_match_after_sending(self):
        self.screens(incoming_from('privateOI'), frame('private0I eligible'), frame('inventory'),
                     postcard('send'), frame('private01 disabled'))
        self.batch.run()
        self.assertEqual(self.statuses()[-2:], ['gift_unverified', 'batch_complete'])
        self.assertEqual(self.events[-2]['observed_name'], 'private01')
        self.assertEqual(self.batch.counter, dict(visited=1, changed=0, skipped=0, unverified=1))

    def test_previously_visited_profile_is_not_a_valid_lookalike_after_dismissal(self):
        self.args.limit = None
        self.screens(frame('private0 disabled'), incoming_from('privateO'), frame('private0 eligible'))
        self.batch.run()
        self.assertEqual([a[0] for a in self.inputs()], ['swipe', 'tap'])
        self.assertEqual(self.inputs()[-1], tap(CLOSE))
        self.assertNotIn('gift_pick', self.statuses())
        self.assertEqual(self.statuses()[-2:], ['gift_unverified', 'batch_complete'])
        self.assertEqual(self.batch.counter, dict(visited=2, changed=0, skipped=1, unverified=1))

    def test_incoming_requires_a_signature_before_opening(self):
        image, rows = postcard()
        self.args.tool = 'open'
        self.screens((image, [row for row in rows if row['text'] != 'privateA']))
        with self.assertRaises(StopRun):
            self.batch.run()
        self.command.assert_not_called()

    def test_mismatched_open_logs_once_and_continues_to_a_verified_open(self):
        self.args.tool = 'open'
        self.args.limit = 2
        self.screens(postcard(), frame('rewards'), frame('privateB disabled'),
                     incoming_from('privateC'), frame('rewards'), frame('privateC eligible'))
        self.batch.run()
        self.assertEqual([a[0] for a in self.inputs()], ['tap', 'swipe', 'tap'])
        self.assertEqual(self.statuses(), ['started', 'gift_friend', 'gift_pending', 'gift_unverified',
                                          'gift_swipe', 'gift_friend', 'gift_pending', 'gift_verified',
                                          'batch_complete'])
        self.assertEqual(self.batch.counter, dict(visited=2, changed=1, skipped=0, unverified=1))
        log = (self.batch.run_dir / 'events.jsonl').read_text()
        mismatch, = [e for e in map(json.loads, log.splitlines()) if e['status'] == 'gift_unverified']
        self.assertEqual((mismatch['friend'], mismatch['observed_name']), ('privateA', 'privateB'))
        self.assertEqual(mismatch['reason'], 'name_mismatch')
        self.assertIs(mismatch['attempted'], True)
        self.assertNotIn('sticker_attached', mismatch)
        self.assertEqual(self.events[-2]['friend'], 'privateC')
        self.assertNotIn('observed_name', self.events[-2])
        self.assertEqual(self.events[-1]['unverified'], 1)

    def test_one_mismatched_frame_does_not_skip_a_late_matching_profile(self):
        self.args.tool = 'open'
        self.capture.side_effect = chain([postcard()] * 2, [frame('rewards'), frame('privateB disabled')],
                                         repeat(frame('privateA eligible')))
        self.batch.run()
        self.command.assert_called_once()
        self.assertNotIn('gift_unverified', self.statuses())
        self.assertEqual(self.batch.counter['changed'], 1)

    def test_one_mismatch_followed_by_unknown_screen_cannot_trigger_swipe(self):
        self.args.tool = 'open'
        self.args.limit = None
        self.capture.side_effect = chain([postcard()] * 2, [frame('rewards'), frame('privateB disabled')],
                                         repeat(frame('unknown')))
        with self.assertRaises(StopRun):
            self.batch.run()
        self.command.assert_called_once()
        self.assertEqual(self.statuses()[-1], 'gift_pending')

    def test_mismatch_before_send_moves_on_without_selecting_a_gift(self):
        self.args.limit = 2
        self.screens(postcard(), frame('privateB eligible'), frame('privateC eligible'),
                     frame('inventory'), postcard('send'), frame('privateC disabled'))
        self.batch.run()
        self.assertEqual([a[0] for a in self.inputs()], ['tap', 'swipe', 'tap', 'tap', 'tap'])
        self.assertEqual(self.inputs()[0], tap(CLOSE))
        mismatch, = [e for e in self.events if e['status'] == 'gift_unverified']
        self.assertEqual((mismatch['friend'], mismatch['observed_name']), ('privateA', 'privateB'))
        self.assertEqual(mismatch['reason'], 'name_mismatch')
        self.assertIs(mismatch['attempted'], False)
        self.assertNotIn('sticker_attached', mismatch)
        self.assertEqual([e['friend'] for e in self.events if e['status'] == 'gift_pending'], ['privateC'])
        self.assertEqual(self.batch.counter, dict(visited=2, changed=1, skipped=0, unverified=1))

    def test_stop_after_mismatch_blocks_next_swipe(self):
        self.args.limit = None
        self.screens(postcard(), frame('privateB eligible'))

        def stop_after_mismatch(event):
            self.events.append(event)
            if event['status'] == 'gift_unverified':
                (self.root / 'STOP').touch()

        self.batch.on_event = stop_after_mismatch
        with self.assertRaisesRegex(StopRun, 'Gift batch stopped'):
            self.batch.run()
        self.assertEqual(self.inputs(), [tap(CLOSE)])
        self.assertEqual(self.batch.counter['unverified'], 1)

    def test_existing_gift_inventory_returns_to_profile_before_sending(self):
        outgoing = postcard('send')
        self.screens(frame('Which Gift do you want to send?'), frame('privateA eligible'),
                     frame('inventory'), outgoing, frame('privateA disabled'))
        self.batch.run()
        self.assertEqual(self.inputs(), [tap(CLOSE), tap(SEND), tap(GIFT), tap(center(outgoing[1][-1]))])
        self.assertEqual(self.batch.counter['changed'], 1)

    def test_wrong_friend_after_send_cannot_confirm_even_with_receipt_or_repeat_the_send(self):
        self.args.limit = None
        outgoing = postcard('send')
        self.screens(frame('privateA eligible'), frame('inventory'), outgoing,
                     frame('Gift sent!'), frame('privateB disabled'), frame('privateB eligible'))
        self.batch.run()
        self.assertEqual(self.inputs()[:-1], [tap(SEND), tap(GIFT), tap(center(outgoing[1][-1]))])
        self.assertEqual(self.inputs()[-1][0], 'swipe')
        self.assertEqual(self.statuses()[-3:], ['gift_unverified', 'gift_swipe', 'batch_complete'])
        self.assertEqual(self.batch.seen, {'privateA', 'privateB'})
        self.assertEqual(self.events[-3]['friend'], 'privateA')
        self.assertEqual(self.events[-3]['observed_name'], 'privateB')
        self.assertIs(self.events[-3]['attempted'], True)
        self.assertIs(self.events[-3]['sticker_attached'], False)
        self.assertEqual(self.batch.counter, dict(visited=1, changed=0, skipped=0, unverified=1))

    def test_unverified_send_preserves_sticker_but_never_counts_as_verified(self):
        self.args.sticker = True
        self.screens(frame('privateA eligible'), frame('inventory'), postcard('send'),
                     frame('picker'), postcard('send', True), frame('privateB disabled'))
        self.batch.run()
        self.assertEqual(self.statuses()[-2:], ['gift_unverified', 'batch_complete'])
        self.assertIs(self.events[-2]['sticker_attached'], True)
        self.assertEqual(self.command.call_count, 5)
        self.assertEqual(self.batch.counter, dict(visited=1, changed=0, skipped=0, unverified=1))

    def test_lost_send_acknowledgement_preserves_recipient_and_confirmed_sticker(self):
        self.args.sticker = True
        self.screens(frame('privateA eligible'), frame('inventory'), postcard('send'),
                     frame('picker'), postcard('send', True))
        self.command.side_effect = [None, None, None, None, RuntimeError('Disconnected')]
        with self.assertRaisesRegex(StopRun, 'Disconnected'):
            self.batch.run()
        self.assertEqual(self.command.call_count, 5)
        pending, = [e for e in self.events if e['status'] == 'gift_pending']
        self.assertEqual(pending['friend'], 'privateA')
        self.assertIs(pending['sticker_attached'], True)
        self.assertNotIn('gift_verified', self.statuses())
        self.assertEqual(self.batch.counter, dict(visited=1, changed=0, skipped=0, unverified=0))

    def test_one_transient_disabled_frame_cannot_prove_a_send(self):
        outgoing = postcard('send')
        eligible = frame('privateA eligible')
        self.capture.side_effect = chain([eligible] * 2, [frame('inventory')] * 2, [outgoing] * 2,
                                         [frame('privateA disabled')], repeat(eligible))
        with self.assertRaises(StopRun):
            self.batch.run()
        self.assertEqual(self.inputs(), [tap(SEND), tap(GIFT), tap(center(outgoing[1][-1]))])
        self.assertEqual(self.statuses()[-1], 'gift_pending')
        self.assertEqual(self.batch.counter['changed'], 0)

    def test_changed_card_in_picker_never_selects_or_sends(self):
        self.args.sticker = True
        outgoing = postcard('send')
        self.screens(frame('privateA eligible'), frame('inventory'), outgoing, frame('picker'))
        self.identity.side_effect = lambda entries: ('different',) if entries[0]['text'] == 'picker' else ('park',)
        with self.assertRaises(StopRun):
            self.batch.run()
        self.assertEqual(self.inputs(), [tap(SEND), tap(GIFT), tap(center(outgoing[1][-2]))])
        self.pick.assert_not_called()
        self.assertNotIn('gift_pending', self.statuses())

    def test_unattached_sticker_does_not_fall_back_to_plain_send(self):
        self.args.sticker = True
        outgoing = postcard('send')
        self.screens(frame('privateA eligible'), frame('inventory'), outgoing, frame('picker'), outgoing)
        with self.assertRaises(StopRun):
            self.batch.run()
        self.assertEqual(self.inputs(), [tap(SEND), tap(GIFT), tap(center(outgoing[1][-2])), tap(STICKER)])
        self.assertNotIn('gift_pending', self.statuses())
        self.assertFalse(any(e.get('sticker_attached') for e in self.events))
        self.assertEqual([e['friend'] for e in self.events if e['status'] == 'gift_sticker'], ['privateA'])

    def test_unreadable_sticker_inventory_stops_without_a_plain_send(self):
        self.args.sticker = True
        outgoing = postcard('send')
        self.screens(frame('privateA eligible'), frame('inventory'), outgoing, frame('picker'))
        self.pick.side_effect = StopRun('Unreadable sticker inventory')
        with self.assertRaises(StopRun):
            self.batch.run()
        self.assertEqual(self.inputs(), [tap(SEND), tap(GIFT), tap(center(outgoing[1][-2]))])
        self.assertNotIn('gift_pending', self.statuses())

    def test_slow_foreground_check_invalidates_observation_before_input(self):
        self.screens(frame('privateA eligible'))
        with patch.object(gift_batch.time, 'monotonic', return_value=100) as clock:
            def slow_probe(serial):
                clock.return_value += gift_batch.MAX_OBSERVATION_SECONDS + 1
            self.foreground.side_effect = slow_probe
            with self.assertRaisesRegex(StopRun, 'too old'):
                self.batch.run()
        self.command.assert_not_called()

    def test_stop_marker_and_cancellation_during_foreground_check_block_input(self):
        marker = self.root / 'STOP'
        marker.touch()
        with self.assertRaises(StopRun):
            self.batch.run()
        self.capture.assert_not_called()
        marker.unlink()
        self.batch.cancelled = threading.Event()
        self.screens(frame('privateA eligible'))
        self.foreground.side_effect = lambda serial: self.batch.cancelled.set()
        with self.assertRaises(StopRun):
            self.batch.run()
        self.command.assert_not_called()

    def test_screen_error_stops_before_another_observation_or_input(self):
        self.problem.return_value = 'Daily limit reached'
        self.screens(postcard())
        with self.assertRaisesRegex(StopRun, 'Daily limit'):
            self.batch.run()
        self.capture.assert_called_once()
        self.command.assert_not_called()
