"""Synthetic event histories only. No device, OCR or existing runs needed."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app_history import CombinedVisits, read_run, recent_runs


class HistoryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def log(self, *rows, name='20261229-003744-abcdef_1'):
        path = self.root / name / 'events.jsonl'
        path.parent.mkdir()
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        return path

    def test_merge_stages_and_hide_private_fields(self):
        names = dict(old_name='Eevee', new_name='Eevee♀98', identity=['PRIVATE'])
        self.log(dict(status='started', time='2026-12-29T00:37:44Z', apply=True,
                      serial='PRIVATE', run_dir='/PRIVATE'),
                 dict(status='proposed', ivs=[15, 14, 15], **names),
                 dict(status='save_pending', **names),
                 dict(status='retry_read', reason='PRIVATE'),
                 dict(status='verification_fallback', reason='PRIVATE'),
                 dict(status='renamed', **names),
                 dict(status='skipped_gender', name='PRIVATE'),
                 dict(status='batch_complete', time='2026-12-29T00:38:00Z'))
        result, = recent_runs(self.root)
        self.assertNotIn('PRIVATE', json.dumps(result))
        self.assertEqual(result['duration'], 16)
        self.assertFalse(result['batch'])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual((result['visited'], result['changed'], result['skipped']), (2, 1, 1))
        self.assertEqual(result['items'], [
            dict(status='skipped', before='Pokémon', after='', ivs=None),
            dict(status='renamed', before='Eevee', after='Eevee♀98', ivs=[15, 14, 15])])

    def test_mismatched_identity_does_not_clear_pending_save(self):
        names = dict(old_name='Pikachu', new_name='Pikachu♂93')
        self.log(dict(status='save_pending', identity=[1], **names),
                 dict(status='renamed', identity=[2], **names),
                 dict(status='stopped', visited=3))
        result, = recent_runs(self.root)
        self.assertEqual(result['pending'], 1)
        self.assertEqual(result['status'], 'unverified')
        self.assertEqual(result['visited'], 3)
        self.assertIsNone(result['duration'])
        self.assertEqual([row['status'] for row in result['items']], ['renamed', 'unverified'])

    def test_numeric_species_suffix(self):
        self.log(dict(status='proposed', old_name='Porygon2', new_name='Porygon20'))
        self.assertEqual(recent_runs(self.root)[0]['items'][0]['after'], 'Porygon20')

    def test_limit_breaks_ties_by_time_instead_of_random_suffix(self):
        self.log(dict(status='started', time='2026-12-29T00:37:44.100Z'), name='20261229-003744-z')
        self.log(dict(status='started', time='2026-12-29T00:37:44.200Z'), name='20261229-003744-a')
        self.assertEqual(recent_runs(self.root, 1)[0]['id'], '20261229-003744-a')

    def test_preview_and_legacy_directories_and_limit(self):
        self.log(dict(status='started', apply=False),
                 *[dict(status='proposed', old_name='Mew', new_name='Mew100') for _ in range(101)],
                 dict(status='stopped'), name='20260905-182315')
        self.log(dict(status='started'), dict(status='proposed', old_name='Mew', new_name='PRIVATE'))
        latest, old = recent_runs(self.root)
        self.assertEqual(recent_runs(self.root, 1), [latest])
        self.assertEqual(recent_runs(self.root, 0), [])
        self.assertEqual(latest['status'], 'incomplete')
        self.assertEqual(latest['items'][0]['after'], '')
        self.assertEqual(latest['changed'], 0)
        self.assertEqual(old['status'], 'stopped')
        self.assertTrue(old['preview'])
        self.assertEqual(len(old['items']), 100)
        self.assertEqual(old['changed'], 101)
        self.assertEqual(old['items'][0]['status'], 'previewed')

    def test_gift_results_and_no_recipient_data(self):
        self.log(dict(status='started', tool='send', sticker=True, recipient='PRIVATE'),
                 dict(status='gift_pending'), dict(status='gift_verified', name='PRIVATE'),
                 dict(status='batch_complete'))
        self.log(dict(status='started', tool='open'), dict(status='gift_pending'),
                 dict(status='stopped'), name='20260905-182315')
        sent, opened = recent_runs(self.root)
        self.assertFalse(sent['batch'])
        self.assertTrue(sent['sticker'])
        self.assertEqual(sent['changed'], 1)
        self.assertEqual(sent['items'][0]['after'], 'Sent')
        self.assertNotIn('PRIVATE', str(sent))
        self.assertEqual(opened['tool'], 'open')
        self.assertEqual(opened['status'], 'unverified')
        self.assertEqual(opened['changed'], 0)

    def test_legacy_send_logs_show_visits_without_inventing_names_or_stickers(self):
        self.log(dict(status='started', tool='send', batch=True, sticker=True,
                      time='2026-12-29T00:37:44Z'),
                 dict(status='gift_pending', recipient='PRIVATE'),
                 dict(status='gift_verified', postcard='PRIVATE'),
                 dict(status='next_friend', name='PRIVATE'),
                 dict(status='gift_skipped', reason='not_eligible'),
                 dict(status='gift_skipped', reason='PRIVATE'),
                 dict(status='gift_pending'), dict(status='retry_read'), dict(status='gift_verified'),
                 dict(status='batch_complete', visited=4, skipped=2, time='2026-12-29T00:38:44Z'))
        run, = recent_runs(self.root)
        self.assertTrue(run['batch'])
        self.assertTrue(run['sticker'])
        self.assertEqual((run['visited'], run['changed'], run['skipped'], run['pending']), (4, 2, 2, 0))
        self.assertEqual((run['status'], run['duration'], run['count']), ('completed', 60, 4))
        self.assertEqual([(i['status'], i['after']) for i in run['items']],
                         [('verified', 'Sent'), ('skipped', ''), ('skipped', 'The Send Gift button was disabled'),
                          ('verified', 'Sent')])
        self.assertEqual(run['items'][0]['before'], 'Visit 4')
        self.assertNotIn('sticker_attached', run['items'][0])
        self.assertNotIn('PRIVATE', str(run))

    def test_send_preparation_and_receipt_form_one_visit_per_friend(self):
        self.log(dict(status='started', tool='send', batch=True, sticker=True),
                 dict(status='gift_friend', friend='Finch'),
                 dict(status='gift_dismiss', friend='Finch'),
                 dict(status='gift_pick', friend='Finch', address='PRIVATE'),
                 dict(status='gift_sticker', friend='Finch'),
                 dict(status='gift_ready', friend='Finch', sticker_attached=True),
                 dict(status='gift_pending', friend='Finch', sticker_attached=True),
                 dict(status='gift_verified', friend='Finch', sticker_attached=True),
                 dict(status='gift_swipe'),
                 dict(status='gift_friend', friend='Robin'),
                 dict(status='gift_dismiss', friend='Robin'),
                 dict(status='gift_skipped', friend='Robin', reason='not_eligible'),
                 dict(status='gift_swipe'),
                 dict(status='gift_friend', friend='Lark'),
                 dict(status='gift_sticker', friend='Lark', sticker_attached=True),
                 dict(status='stopped', reason='Could not verify the sticker on the same postcard. Nothing sent.'))
        run, = recent_runs(self.root)
        self.assertEqual((run['visited'], run['skipped'], run['pending'], run['changed']), (3, 1, 0, 1))
        self.assertEqual([(i['before'], i['status'], i.get('sticker_attached')) for i in run['items']],
                         [('Lark', 'checked', None), ('Robin', 'skipped', None), ('Finch', 'verified', True)])
        self.assertIn('Nothing sent', run['stop_reason'])
        self.assertNotIn('PRIVATE', str(run))

    def test_send_does_not_verify_a_different_recipient_or_leak_arbitrary_stop_text(self):
        self.log(dict(status='started', tool='send', batch=True),
                 dict(status='gift_friend', friend='Finch'),
                 dict(status='gift_pending', friend='Finch', sticker_attached=False),
                 dict(status='gift_verified', friend='Robin', sticker_attached=True),
                 dict(status='stopped', reason='PRIVATE'))
        run, = recent_runs(self.root)
        self.assertEqual((run['changed'], run['pending']), (0, 1))
        self.assertEqual(run['items'], [dict(before='Finch', after='', status='unverified',
                                             sticker_attached=False, ivs=None)])
        self.assertNotIn('PRIVATE', str(run))

    def test_batch_open_pending_and_terminal_visit_before_action(self):
        self.log(dict(status='started', tool='open', batch=True, sticker=True),
                 dict(status='gift_pending'), dict(status='gift_verified'),
                 dict(status='gift_skipped', reason='no_gift'),
                 dict(status='gift_pending'), dict(status='stopped', visited=3, skipped=1))
        self.log(dict(status='started', tool='send', batch=True),
                 dict(status='gift_skipped', reason=['PRIVATE']),
                 dict(status='stopped', visited=2, skipped=1), name='20260905-182315')
        opened, sent = recent_runs(self.root)
        self.assertFalse(opened['sticker'])
        self.assertEqual((opened['changed'], opened['skipped'], opened['pending']), (1, 1, 1))
        self.assertEqual(opened['status'], 'unverified')
        self.assertEqual([i['after'] for i in opened['items']], ['', 'No incoming postcard was visible', 'Opened'])
        self.assertEqual([i['before'] for i in opened['items']], ['Visit 3', 'Visit 2', 'Visit 1'])
        self.assertEqual((sent['status'], sent['visited'], sent['count']), ('stopped', 2, 1))
        self.assertNotIn('PRIVATE', str(sent))

    def test_open_visits_keep_names_separate_and_require_a_matching_confirmation(self):
        self.log(dict(status='started', tool='open', batch=True),
                 dict(status='gift_friend', friend='Robin'),
                 dict(status='gift_pending', friend='Robin'),
                 dict(status='gift_verified', friend='Finch'),
                 dict(status='gift_friend', friend='Lark'),
                 dict(status='stopped', visited=2))
        run, = recent_runs(self.root)
        self.assertEqual((run['visited'], run['changed'], run['skipped'], run['pending']), (2, 0, 0, 1))
        self.assertEqual([(i['before'], i['status']) for i in run['items']],
                         [('Lark', 'checked'), ('Robin', 'unverified')])

    def test_open_stop_shows_the_verification_failure_and_preserves_pending_attempt(self):
        reason = 'The returning profile name did not match the expected trainer.'
        self.log(dict(status='started', tool='open', batch=True),
                 dict(status='gift_friend', friend='FinchO'),
                 dict(status='gift_pending', friend='FinchO'),
                 dict(status='stopped', reason=reason, visited=1, skipped=0))
        run, = recent_runs(self.root)
        self.assertEqual(run['stop_reason'], reason)
        self.assertEqual((run['changed'], run['skipped'], run['pending']), (0, 0, 1))
        self.assertEqual(run['status'], 'unverified')

    def test_completed_batch_keeps_mismatch_after_another_gift_verifies(self):
        self.log(dict(status='started', tool='open', batch=True),
                 dict(status='gift_friend', friend='Finch'),
                 dict(status='gift_pending', friend='Finch'),
                 dict(status='gift_unverified', friend='Finch', attempted=True, observed_name='Wren',
                      reason='name_mismatch', postcard='PRIVATE'),
                 dict(status='gift_swipe'),
                 dict(status='gift_friend', friend='Robin'),
                 dict(status='gift_pending', friend='Robin'),
                 dict(status='gift_verified', friend='Robin'),
                 dict(status='batch_complete', visited=2))
        run, = recent_runs(self.root)
        self.assertEqual((run['status'], run['count'], run['visited']), ('completed', 2, 2))
        self.assertEqual((run['changed'], run['skipped'], run['unverified'], run['pending']), (1, 0, 1, 0))
        verified, mismatch = run['items']
        self.assertEqual(verified['status'], 'verified')
        self.assertEqual(mismatch, dict(before='Finch', observed_name='Wren', attempted=True,
                                        after='Trainer names did not match.', status='unverified', ivs=None))
        self.assertNotIn('PRIVATE', str(run))

    def test_pre_send_mismatch_and_unconfirmed_delivery_are_distinct_from_interrupted_tap(self):
        self.log(dict(status='started', tool='send', batch=True, sticker=True),
                 dict(status='gift_friend', friend='Finch'), dict(status='gift_dismiss', friend='Finch'),
                 dict(status='gift_unverified', friend='Finch', attempted=False, observed_name='Wren',
                      reason='name_mismatch'),
                 dict(status='gift_friend', friend='Robin'),
                 dict(status='gift_pending', friend='Robin', sticker_attached=True),
                 dict(status='gift_unverified', friend='Robin', attempted=True, observed_name='Lark',
                      reason='name_mismatch', sticker_attached=True),
                 dict(status='gift_friend', friend='Jay'),
                 dict(status='gift_pending', friend='Jay', sticker_attached=True),
                 dict(status='stopped', visited=3))
        run, = recent_runs(self.root)
        self.assertEqual((run['status'], run['count'], run['visited']), ('unverified', 3, 3))
        self.assertEqual((run['changed'], run['skipped'], run['unverified'], run['pending']), (0, 0, 2, 1))
        interrupted, sent, dismissed = run['items']
        self.assertNotIn('observed_name', interrupted)
        self.assertTrue(sent['sticker_attached'] and sent['attempted'])
        self.assertFalse(dismissed['attempted'])
        self.assertNotIn('sticker_attached', dismissed)
        self.assertTrue(all(i['status'] == 'unverified' for i in run['items']))

    def test_wrong_unverified_event_cannot_clear_an_interrupted_tap(self):
        self.log(dict(status='started', tool='send', batch=True),
                 dict(status='gift_pending', friend='Finch'),
                 dict(status='gift_unverified', friend='Robin', attempted=True, observed_name='Wren',
                      reason='name_mismatch'),
                 dict(status='batch_complete'))
        run, = recent_runs(self.root)
        self.assertEqual((run['pending'], run['unverified'], run['status']), (1, 0, 'unverified'))

    def test_alternate_spelling_cannot_join_separate_log_events_or_expose_other_text(self):
        self.log(dict(status='started', tool='open', batch=True),
                 dict(status='gift_friend', friend='FinchO'),
                 dict(status='gift_pending', friend='FinchO', alternate_name='PRIVATE'),
                 dict(status='gift_verified', friend='Finch0'),
                 dict(status='stopped'))
        run, = recent_runs(self.root)
        self.assertEqual((run['changed'], run['pending'], run['visited']), (0, 1, 1))
        self.assertNotIn('PRIVATE', str(run))

    def test_malformed_friend_or_skip_reason_is_never_used_as_display_text(self):
        self.log(dict(status='started', tool='open', batch=True),
                 dict(status='gift_skipped', friend=['PRIVATE'], reason='PRIVATE'),
                 dict(status='gift_skipped', friend='PRIVATE\nmessage', reason='no_gift'),
                 dict(status='gift_skipped', friend='PRIVATE' * 10, reason=None),
                 dict(status='gift_pending', friend='Renée', address='PRIVATE'),
                 dict(status='gift_verified', friend='Renée'))
        run, = recent_runs(self.root)
        self.assertNotIn('PRIVATE', str(run))
        self.assertEqual([i['before'] for i in run['items']], ['Renée', 'Visit 3', 'Visit 2', 'Visit 1'])
        self.assertEqual(run['changed'], 1)

    def test_batch_history_caps_items_without_truncating_counts(self):
        self.log(dict(status='started', tool='open', batch=True),
                 *[dict(status='gift_skipped', reason='no_gift') for _ in range(101)],
                 dict(status='gift_pending'), dict(status='gift_verified'))
        run, = recent_runs(self.root)
        self.assertEqual((run['count'], run['visited'], run['skipped'], run['changed']), (102, 102, 101, 1))
        self.assertEqual(len(run['items']), 100)
        self.assertEqual(run['items'][0]['after'], 'Opened')

    def test_daily_limits_resolve_single_gift_attempts_including_an_unnamed_send(self):
        self.log(dict(status='started', tool='send', sticker=True),
                 dict(status='gift_pending', sticker_attached=True),
                 dict(status='gift_limited', reason='daily_limit', address='PRIVATE'),
                 dict(status='batch_complete'))
        self.log(dict(status='started', tool='open'),
                 dict(status='gift_pending', friend='Robin'),
                 dict(status='gift_limited', friend='Robin', reason='daily_limit'),
                 dict(status='batch_complete'), name='20260905-182315')
        sent, opened = recent_runs(self.root)
        for run in (sent, opened):
            self.assertEqual((run['status'], run['pending'], run['changed']), ('completed', 0, 0))
            self.assertEqual((run['count'], run['visited'], run['skipped']), (1, 1, 1))
            self.assertEqual(run['limits'], [run['tool']])
            self.assertNotIn('out_of_gifts', run)
            self.assertEqual(run['items'][0]['status'], 'skipped')
        self.assertEqual(sent['items'][0]['before'], 'Recipient not shown')
        self.assertEqual(sent['items'][0]['after'], 'Daily sending limit reached')
        self.assertTrue(sent['items'][0]['sticker_attached'])
        self.assertNotIn('PRIVATE', str(sent))
        self.assertEqual(opened['items'][0]['before'], 'Robin')
        self.assertEqual(opened['items'][0]['after'], 'Daily opening limit reached')

    def test_standalone_limit_during_preparation_keeps_one_visit(self):
        self.log(dict(status='started', tool='send', batch=True),
                 dict(status='gift_friend', friend='Jay'),
                 dict(status='gift_pick', friend='Jay'),
                 dict(status='gift_limited', friend='Jay', reason='daily_limit'),
                 dict(status='batch_complete'))
        run, = recent_runs(self.root)
        self.assertEqual(run['limits'], ['send'])
        self.assertEqual((run['count'], run['skipped'], run['changed'], run['pending']), (1, 1, 0, 0))
        self.assertEqual(run['items'][0]['after'], 'Daily sending limit reached')
        self.assertNotIn('sticker_attached', run['items'][0])

    def test_standalone_limit_must_match_the_friend_and_action(self):
        self.log(dict(status='started', tool='open', batch=True),
                 dict(status='gift_pending', friend='Jay'),
                 dict(status='gift_limited', friend='Finch', reason='daily_limit'),
                 dict(status='gift_pending', friend='Robin'),
                 dict(status='gift_limited', friend='Robin', action='send', reason='daily_limit'),
                 dict(status='gift_pending', friend='Wren'),
                 dict(status='gift_limited', friend='Wren', reason='out_of_gifts'),
                 dict(status='stopped'))
        run, = recent_runs(self.root)
        self.assertNotIn('limits', run)
        self.assertEqual((run['status'], run['pending'], run['skipped']), ('unverified', 3, 0))

    def test_combined_daily_limits_resolve_pending_actions_and_preserve_successes(self):
        self.log(dict(status='started', tool='combined', batch=True, sticker=True),
                 dict(status='gift_friend', friend='Jay'),
                 dict(status='gift_pending', friend='Jay', action='open'),
                 dict(status='gift_limited', friend='Jay', action='open', reason='daily_limit'),
                 dict(status='gift_dismiss', friend='Jay', action='send'),
                 dict(status='gift_pending', friend='Jay', action='send', sticker_attached=True),
                 dict(status='gift_verified', friend='Jay', action='send'),
                 dict(status='gift_friend', friend='Finch'),
                 dict(status='gift_skipped', friend='Finch', action='open', reason='daily_limit'),
                 dict(status='gift_pending', friend='Finch', action='send', sticker_attached=True),
                 dict(status='gift_limited', friend='Finch', action='send', reason='daily_limit'),
                 dict(status='batch_complete'))
        run, = recent_runs(self.root)
        self.assertEqual(run['limits'], ['open', 'send'])
        self.assertEqual((run['status'], run['pending'], run['unverified']), ('completed', 0, 0))
        self.assertEqual((run['count'], run['skipped'], run['opened'], run['sent']), (2, 1, 0, 1))
        finch, jay = run['items']
        self.assertEqual(jay['open'], dict(status='skipped', reason='Daily opening limit reached'))
        self.assertEqual(finch['open'], jay['open'])
        self.assertEqual(jay['send'], dict(status='verified', sticker_attached=True))
        self.assertEqual(finch['send'], dict(status='skipped', sticker_attached=True,
                                             reason='Daily sending limit reached'))

    def test_combined_send_limit_before_tap_keeps_the_opened_gift(self):
        self.log(dict(status='started', tool='combined', batch=True),
                 dict(status='gift_friend', friend='Jay'),
                 dict(status='gift_pending', friend='Jay', action='open'),
                 dict(status='gift_verified', friend='Jay', action='open'),
                 dict(status='gift_pick', friend='Jay', action='send'),
                 dict(status='gift_limited', friend='Jay', action='send', reason='daily_limit'),
                 dict(status='gift_friend', friend='Finch'),
                 dict(status='gift_skipped', friend='Finch', action='open', reason='no_gift'),
                 dict(status='gift_skipped', friend='Finch', action='send', reason='daily_limit'),
                 dict(status='batch_complete'))
        run, = recent_runs(self.root)
        self.assertEqual(run['limits'], ['send'])
        self.assertEqual((run['opened'], run['sent'], run['skipped'], run['pending']), (1, 0, 1, 0))
        self.assertEqual(run['items'][1]['send'], dict(status='skipped', reason='Daily sending limit reached'))

    def test_combined_open_limit_can_be_followed_by_a_mismatched_trainer(self):
        self.log(dict(status='started', tool='combined', batch=True),
                 dict(status='gift_friend', friend='Robin'),
                 dict(status='gift_limited', friend='Robin', action='open', reason='daily_limit'),
                 dict(status='gift_dismiss', friend='Robin', action='send'),
                 dict(status='gift_unverified', friend='Robin', action='send', attempted=False,
                      observed_name='Wren', reason='name_mismatch'),
                 dict(status='batch_complete'))
        run, = recent_runs(self.root)
        self.assertEqual(run['limits'], ['open'])
        self.assertEqual((run['pending'], run['skipped'], run['unverified']), (0, 0, 1))
        self.assertEqual(run['items'][0]['send'], dict(status='unverified', attempted=False,
                                                       observed_name='Wren', reason='Trainer names did not match.'))

    def test_empty_inventory_has_a_distinct_reason_and_does_not_inhibit_opening(self):
        self.log(dict(status='started', tool='combined', batch=True),
                 dict(status='gift_friend', friend='Jay'),
                 dict(status='gift_skipped', friend='Jay', action='open', reason='no_gift'),
                 dict(status='gift_pick', friend='Jay', action='send'),
                 dict(status='gift_limited', friend='Jay', action='send', reason='out_of_gifts'),
                 dict(status='gift_friend', friend='Finch'),
                 dict(status='gift_pending', friend='Finch', action='open'),
                 dict(status='gift_verified', friend='Finch', action='open'),
                 dict(status='gift_skipped', friend='Finch', action='send', reason='out_of_gifts'),
                 dict(status='batch_complete'))
        self.log(dict(status='started', tool='send', batch=True),
                 dict(status='gift_friend', friend='Jay'),
                 dict(status='gift_limited', friend='Jay', reason='out_of_gifts'),
                 dict(status='batch_complete'), name='20260905-182315')
        combined, standalone = recent_runs(self.root)
        for run in (combined, standalone):
            self.assertEqual(run['limits'], ['send'])
            self.assertTrue(run['out_of_gifts'])
            self.assertEqual((run['pending'], run['skipped']), (0, 1))
        self.assertEqual((combined['opened'], combined['sent']), (1, 0))
        for item in combined['items']:
            self.assertEqual(item['send'], dict(status='skipped', reason='No gifts left to send'))
        self.assertEqual(standalone['items'][0]['after'], 'No gifts left to send')

    def test_combined_daily_limit_requires_matching_visit_and_action(self):
        self.log(dict(status='started', tool='combined', batch=True),
                 dict(status='gift_friend', friend='Jay'),
                 dict(status='gift_pending', friend='Jay', action='open'),
                 dict(status='gift_limited', friend='Jay', action='send', reason='daily_limit'),
                 dict(status='gift_friend', friend='Wren'),
                 dict(status='gift_skipped', friend='Wren', action='open', reason='daily_limit'),
                 dict(status='gift_pending', friend='Wren', action='send'),
                 dict(status='gift_limited', friend='Finch', action='send', reason='daily_limit'),
                 dict(status='gift_friend', friend='Robin'),
                 dict(status='gift_pending', friend='Robin', action='open'),
                 dict(status='gift_limited', friend='Robin', action='open', reason='PRIVATE'),
                 dict(status='stopped'))
        run, = recent_runs(self.root)
        self.assertNotIn('limits', run)
        self.assertNotIn('PRIVATE', str(run))
        self.assertEqual((run['status'], run['pending'], run['skipped']), ('unverified', 3, 0))

    def test_combined_groups_actions_per_friend_and_retains_observed_sticker(self):
        self.log(dict(status='started', tool='combined', batch=True, sticker=True),
                 dict(status='gift_friend', friend='FinchO'),
                 dict(status='gift_pending', friend='FinchO', action='open', sticker_attached=True),
                 dict(status='gift_verified', friend='FinchO', action='open', alternate_name='Finch0'),
                 dict(status='gift_pick', friend='FinchO', action='send', address='PRIVATE'),
                 dict(status='gift_sticker', friend='FinchO', action='send'),
                 dict(status='gift_ready', friend='FinchO', action='send', sticker_attached=True),
                 dict(status='gift_pending', friend='FinchO', action='send', sticker_attached=True),
                 dict(status='gift_verified', friend='FinchO', action='send'),
                 dict(status='gift_swipe'),
                 dict(status='gift_friend', friend='Lark'),
                 dict(status='gift_skipped', friend='Lark', action='open', reason='no_gift'),
                 dict(status='gift_skipped', friend='Lark', action='send', reason='not_eligible'),
                 dict(status='batch_complete'))
        run, = recent_runs(self.root)
        self.assertEqual((run['tool'], run['status'], run['sticker']), ('combined', 'completed', True))
        self.assertEqual((run['visited'], run['count'], run['skipped']), (2, 2, 1))
        self.assertEqual((run['opened'], run['sent'], run['changed'], run['pending']), (1, 1, 2, 0))
        skipped, both = run['items']
        self.assertEqual(both, dict(before='FinchO', alternate_name='Finch0', open=dict(status='verified'),
                                    send=dict(status='verified', sticker_attached=True)))
        self.assertEqual(skipped['open'], dict(status='skipped', reason='No incoming postcard was visible'))
        self.assertEqual(skipped['send'], dict(status='skipped', reason='The Send Gift button was disabled'))
        self.assertNotIn('PRIVATE', str(run))

    def test_combined_mismatches_keep_the_correct_action_and_continue(self):
        self.log(dict(status='started', tool='combined', batch=True),
                 dict(status='gift_friend', friend='Robin'),
                 dict(status='gift_pending', friend='Robin', action='open'),
                 dict(status='gift_unverified', friend='Robin', action='open', attempted=True,
                      observed_name='Wren', reason='name_mismatch'),
                 dict(status='gift_skipped', friend='Robin', action='send', reason='name_mismatch'),
                 dict(status='gift_friend', friend='Jay'),
                 dict(status='gift_skipped', friend='Jay', action='open', reason='no_gift'),
                 dict(status='gift_pending', friend='Jay', action='send', sticker_attached=False),
                 dict(status='gift_unverified', friend='Jay', action='send', attempted=True,
                      observed_name='Lark', reason='name_mismatch'),
                 dict(status='gift_friend', friend='Finch'),
                 dict(status='gift_pending', friend='Finch', action='open'),
                 dict(status='gift_verified', friend='Finch', action='open'),
                 dict(status='gift_skipped', friend='Finch', action='send', reason='not_eligible'),
                 dict(status='batch_complete'))
        run, = recent_runs(self.root)
        self.assertEqual((run['status'], run['visited'], run['skipped']), ('completed', 3, 0))
        self.assertEqual((run['opened'], run['sent'], run['unverified'], run['pending']), (1, 0, 2, 0))
        finch, jay, robin = run['items']
        self.assertEqual(finch['open']['status'], 'verified')
        self.assertEqual(jay['send'], dict(status='unverified', attempted=True, observed_name='Lark',
                                           reason='Trainer names did not match.', sticker_attached=False))
        self.assertEqual(robin['open']['observed_name'], 'Wren')
        self.assertEqual(robin['send'], dict(status='skipped', reason='Could not verify the recipient after opening'))

    def test_combined_stop_during_sticker_selection_preserves_the_opening(self):
        reason = 'Could not verify the sticker on the same postcard. Nothing sent.'
        self.log(dict(status='started', tool='combined', batch=True, sticker=True),
                 dict(status='gift_friend', friend='Wren'),
                 dict(status='gift_pending', friend='Wren', action='open'),
                 dict(status='gift_verified', friend='Wren', action='open'),
                 dict(status='gift_sticker', friend='Wren', action='send'),
                 dict(status='stopped', reason=reason))
        run, = recent_runs(self.root)
        self.assertEqual((run['status'], run['stop_reason']), ('stopped', reason))
        self.assertEqual((run['visited'], run['opened'], run['sent'], run['pending']), (1, 1, 0, 0))
        self.assertEqual(run['items'], [dict(before='Wren', open=dict(status='verified'),
                                             send=dict(status='checked'))])

    def test_combined_wrong_friend_action_or_gap_cannot_resolve_a_pending_tap(self):
        self.log(dict(status='started', tool='combined', batch=True),
                 dict(status='gift_friend', friend='Wren'),
                 dict(status='gift_pending', friend='Wren', action='open'),
                 dict(status='gift_verified', friend='Wren', action='send'),
                 dict(status='gift_friend', friend='Jay'),
                 dict(status='gift_pending', friend='Jay', action='open'),
                 None, dict(status='gift_verified', friend='Jay', action='open'),
                 dict(status='gift_friend', friend='Lark'),
                 dict(status='gift_skipped', friend='Lark', action='open', reason='PRIVATE'),
                 dict(status='gift_pending', friend='Lark', action='send', sticker_attached=True),
                 dict(status='gift_verified', friend='Wren', action='send'),
                 dict(status='stopped'))
        run, = recent_runs(self.root)
        self.assertEqual((run['status'], run['pending'], run['changed']), ('unverified', 3, 0))
        lark, jay, wren = run['items']
        self.assertEqual(lark['send'], dict(status='pending', sticker_attached=True))
        self.assertEqual(jay['open']['status'], 'pending')
        self.assertNotIn('send', wren)
        self.assertNotIn('PRIVATE', str(run))

    def test_combined_limit_is_per_visit_and_full_detail_includes_earliest_friend(self):
        rows = [dict(status='started', tool='combined', batch=True)]
        for i in range(101):
            name = f'Finch{i}'
            rows.extend([dict(status='gift_friend', friend=name),
                         dict(status='gift_skipped', friend=name, action='open', reason='no_gift'),
                         dict(status='gift_pending', friend=name, action='send', sticker_attached=False),
                         dict(status='gift_verified', friend=name, action='send')])
        self.log(*rows, dict(status='batch_complete'))
        run, = recent_runs(self.root)
        self.assertEqual((run['count'], run['visited'], run['skipped'], run['sent']), (101, 101, 0, 101))
        self.assertEqual(len(run['items']), 100)
        full = read_run(self.root, run['id'], all_friends=True)
        self.assertEqual(len(full['items']), 101)
        self.assertEqual(full['items'][-1]['before'], 'Finch0')
        self.assertEqual(full['items'][:-1], run['items'])

    def test_combined_live_snapshots_do_not_change_as_more_events_arrive(self):
        visits = CombinedVisits(limit=1)
        visits.observe(dict(status='gift_friend', friend='Robin'))
        visits.observe(dict(status='gift_pending', friend='Robin', action='open'))
        previous = list(visits.items)
        visits.observe(dict(status='gift_verified', friend='Robin', action='open'))
        self.assertEqual(previous[0]['open']['status'], 'pending')
        self.assertEqual(visits.items[0]['open']['status'], 'verified')
        visits.observe(dict(status='gift_friend', friend='Finch'))
        self.assertEqual(list(visits.items), [dict(before='Finch')])

    def test_missing_torn_malformed_and_symlinked_logs(self):
        self.assertEqual(recent_runs(self.root / 'absent'), [])
        other = self.log(dict(status='started'), name='other')
        (self.root / '20261229-100000').symlink_to(other.parent)
        link = self.root / '20261229-100001'
        link.mkdir()
        (link / 'events.jsonl').symlink_to(other)
        self.log(None, dict(status=[]), name='20261229-100002')
        names = dict(old_name='Mew', new_name='Mew100')
        path = self.log(dict(status='proposed', ivs=[1, 2, False], time='bad', **names),
                        dict(status='save_pending', **names),
                        dict(status='renamed'))
        with path.open('a') as stream:
            stream.write('{"status":')
        result, = recent_runs(self.root)
        self.assertEqual(result['pending'], 1)
        self.assertIsNone(result['items'][0]['ivs'])
        self.assertTrue(result['time'])
