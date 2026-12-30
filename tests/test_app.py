"""Loopback HTTP, app actions and shutdown. Tests never reach ADB or Apple Vision."""
from contextlib import ExitStack
from http.client import HTTPConnection
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

import app
from rename import Runner, StopRun
from run_lock import DeviceLock


OPTIONS = dict(serial='mock-phone', limit=10, preview=True, continuous=False, verify='visual')
INTENT = dict(serial='mock-phone', tool='send', sticker=True)
CONFIRM = dict(**INTENT, token='ticket', action='send', confirm=True)
BATCH = dict(**INTENT, limit=10, confirm=True)


class AppTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        for module in ('app', 'rename', 'gifts'):
            stack.enter_context(patch(module + '.ROOT', self.root))
        stack.enter_context(patch('app.selected_device', side_effect=lambda serial: serial))
        self.run = stack.enter_context(patch.object(Runner, 'run', autospec=True))
        self.gift_runner = stack.enter_context(patch('app.gift_runner'))
        self.batch = self.gift_runner.return_value
        self.batch.counter = dict(visited=0, changed=0, skipped=0)
        self.batch.log = io.StringIO()
        self.batch.event.side_effect = lambda status, **fields: self.batch.on_event(dict(status=status, **fields))
        self.review = stack.enter_context(patch('app.Review.scan')).return_value
        self.review.valid.return_value = True
        self.review.serial = 'mock-phone'
        self.review.tool = 'send'
        self.review.sticker = True
        self.review.token = 'ticket'
        self.review.card.action = 'send'
        self.review.card.thumbnail.return_value = 'private'
        self.review.apply.return_value = 'verified'
        self.app = app.App()
        self.addCleanup(self.app.close)

    def test_device_states_and_local_check(self):
        with patch('app.command', return_value='List of devices attached\nA device model:Pixel_10 device:example\n'
                                               'B unauthorized\nC offline\n'):
            phones = app.devices()
        self.assertEqual(phones[0], dict(serial='A', state='device', model='Pixel 10'))
        self.assertEqual([p['state'] for p in phones], ['device', 'unauthorized', 'offline'])
        with patch('app.subprocess.run', return_value=Mock(returncode=1, stdout='[FAIL] Python\n[WARN] No phone\n')) as check:
            result = self.app.api('/api/check', {})
            self.assertIn('--local', check.call_args.args[0])
            self.assertEqual([row['status'] for row in result['checks']], ['FAIL', 'WARN'])
            self.assertFalse(result['ok'])
            self.app.api('/api/check', {'serial': 'mock-phone'})
            self.assertEqual(check.call_args.args[0][-2:], ['--serial', 'mock-phone'])

    def test_preview_explicit_settings_and_confirmation_required(self):
        omitted = OPTIONS.copy()
        del omitted['limit']
        with self.assertRaises(RuntimeError):
            self.app.start(omitted)
        for invalid in [dict(preview=False), dict(preview=False, confirm=1), dict(preview='false'),
                        dict(limit=True), dict(limit=-1), dict(limit=10001), dict(limit=0),
                        dict(continuous=1), dict(serial='-s'), dict(verify='skip')]:
            with self.subTest(invalid=invalid), self.assertRaises(RuntimeError):
                self.app.start({**OPTIONS, **invalid})
        self.run.assert_not_called()
        preview = app.rename_options(OPTIONS, 'mock-phone')
        self.assertEqual((preview.apply, preview.limit, preview.continuous), (False, 10, False))
        actual = app.rename_options(dict(OPTIONS, preview=False, confirm=True, continuous=True,
                                         verify='editor', limit=None), 'mock-phone')
        self.assertEqual((actual.apply, actual.verify, actual.continuous, actual.limit), (True, 'editor', True, None))
        (self.root / 'STOP').touch()
        with self.assertRaisesRegex(RuntimeError, 'STOP'):
            self.app.start(OPTIONS)
        self.assertTrue(self.app.state()['stop'])

    def test_run_lock_cancellation_and_log(self):
        ready = threading.Event()

        def run(runner):
            runner.event('started', apply=False, serial='do not show', run_dir='private')
            runner.counter.update(visited=1, previewed=1)
            runner.event('proposed', old_name='Eevee', new_name='Eevee♀98', ivs=[15, 14, 15])
            ready.set()
            runner.cancelled.wait(3)
            runner.check_stop()

        self.run.side_effect = run
        job = self.app.api('/api/rename', OPTIONS)
        self.assertTrue(ready.wait(2))
        self.assertEqual((job['tool'], job['sticker']), ('rename', False))
        with self.assertRaisesRegex(RuntimeError, 'Another runner'):
            with DeviceLock(self.root / 'runs' / '.locks', 'mock-phone'):
                self.fail('Duplicate access')
        for action, data in [('rename', OPTIONS), ('gift/batch', BATCH), ('gift/scan', INTENT),
                             ('check', {}), ('stop', {'id': 'wrong'})]:
            with self.subTest(action=action), self.assertRaises(RuntimeError):
                self.app.api('/api/' + action, data)
        self.assertTrue(self.app.state()['job']['active'])
        self.app.api('/api/stop', dict(id=job['id']))
        self.app.job.thread.join(2)
        result = self.app.state()['job']
        self.assertFalse(result['active'])
        self.assertEqual(result['counts']['previewed'], 1)
        self.assertEqual(result['status'], 'stopped')
        self.assertNotIn('private', json.dumps(result))
        self.assertNotIn('do not show', json.dumps(result))
        self.assertFalse((self.root / 'STOP').exists())
        self.assertEqual(self.app.api('/api/history', {})[0]['items'][0]['after'], 'Eevee♀98')
        with DeviceLock(self.root / 'runs' / '.locks', 'mock-phone'):
            pass

    def test_job_marks_pending_save_on_interruption(self):
        def interrupted(runner):
            runner.event('save_pending', old_name='Eevee', new_name='Eevee♀98')
            raise StopRun('Interrupted')
        self.run.side_effect = interrupted
        self.app.start(dict(OPTIONS, preview=False, confirm=True))
        self.app.job.thread.join(2)
        self.assertTrue(self.app.state()['job']['pending'])
        self.assertEqual(self.app.api('/api/history', {})[0]['status'], 'unverified')

    def test_batch_requires_explicit_mode_device_limit_and_approval(self):
        for key in BATCH:
            missing = BATCH.copy()
            del missing[key]
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                self.app.api('/api/gift/batch', missing)
        for changes in [dict(serial='-s'), dict(tool='rename'), dict(tool='open', sticker=True),
                        dict(confirm=1), dict(confirm=False), dict(sticker='yes'), dict(limit=True),
                        dict(limit=0), dict(limit=-1), dict(limit=1001), dict(limit=1.5)]:
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                self.app.api('/api/gift/batch', {**BATCH, **changes})
        with patch('app.selected_device', side_effect=RuntimeError('Phone unavailable')):
            with self.assertRaisesRegex(RuntimeError, 'unavailable'):
                self.app.api('/api/gift/batch', BATCH)
        (self.root / 'STOP').touch()
        with self.assertRaisesRegex(RuntimeError, 'STOP'):
            self.app.api('/api/gift/batch', BATCH)
        self.gift_runner.assert_not_called()
        self.run.assert_not_called()
        self.assertIsNone(self.app.state()['job'])

    def test_batch_uses_device_lock_and_keeps_interrupted_gift_pending(self):
        ready = threading.Event()

        def sending():
            self.batch.event('started', serial='private')
            self.batch.counter['visited'] = 1
            self.batch.event('gift_pending', recipient='private', old_name='private', friend='Robin',
                             sticker_attached=True)
            ready.set()
            self.batch.cancelled.wait(3)
            raise StopRun('Interrupted')

        self.app.scan(INTENT)
        self.batch.run.side_effect = sending
        job = self.app.api('/api/gift/batch', BATCH)
        self.assertTrue(ready.wait(2))
        self.assertIsNone(self.app.review)
        self.assertEqual((job['tool'], job['sticker'], job['limit']), ('send', True, 10))
        args, = self.gift_runner.call_args.args
        self.assertEqual((args.serial, args.tool, args.sticker, args.limit), ('mock-phone', 'send', True, 10))
        self.assertTrue(self.app.state()['job']['pending'])
        with self.assertRaisesRegex(RuntimeError, 'Another runner'):
            with DeviceLock(self.root / 'runs' / '.locks', 'mock-phone'):
                self.fail('Duplicate access')
        for path, data in [('rename', OPTIONS), ('gift/batch', BATCH), ('gift/scan', INTENT),
                           ('gift/confirm', CONFIRM), ('check', {}), ('stop', dict(id='wrong'))]:
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                self.app.api('/api/' + path, data)
        self.app.api('/api/stop', dict(id=job['id']))
        self.app.job.thread.join(2)
        result = self.app.state()['job']
        self.assertFalse(result['active'])
        self.assertTrue(result['pending'])
        self.assertTrue(self.batch.log.closed)
        self.assertEqual(result['events'][1], dict(status='gift_pending', friend='Robin', sticker_attached=True))
        self.assertNotIn('private', json.dumps(result))
        self.batch.event.assert_called_with('stopped', reason='Interrupted', visited=1, changed=0, skipped=0)
        self.review.apply.assert_not_called()
        self.run.assert_not_called()
        with DeviceLock(self.root / 'runs' / '.locks', 'mock-phone'):
            pass

    def test_open_batch_progress_and_completion(self):
        def opening():
            self.batch.event('started')
            self.batch.counter.update(visited=1, skipped=1)
            self.batch.event('gift_skipped', friend='Finch', reason='no_gift', postcard='private')
            self.batch.counter['visited'] = 2
            self.batch.event('gift_pending', friend='Robin', recipient='private')
            self.batch.counter['changed'] = 1
            self.batch.event('gift_verified', friend='Robin', address='private')
            self.batch.event('batch_complete', reason='End of list')

        self.batch.run.side_effect = opening
        self.app.api('/api/gift/batch', dict(BATCH, tool='open', sticker=False, limit=None))
        self.app.job.thread.join(2)
        result = self.app.state()['job']
        self.assertEqual(result['counts'], dict(visited=2, changed=1, skipped=1))
        self.assertEqual((result['tool'], result['limit'], result['sticker']), ('open', None, False))
        self.assertEqual(result['status'], 'batch_complete')
        self.assertEqual(result['message'], 'End of list')
        self.assertEqual(result['events'][1:4], [
            dict(status='gift_verified', friend='Robin'),
            dict(status='gift_pending', friend='Robin'),
            dict(status='gift_skipped', friend='Finch', reason='No incoming postcard was visible')])
        self.assertNotIn('private', json.dumps(result))
        self.assertFalse(result['pending'] or result['active'] or result['preview'])

    def test_send_batch_progress_keeps_observed_sticker_and_disabled_reason(self):
        def sending():
            self.batch.event('started')
            self.batch.event('gift_friend', friend='Finch')
            self.batch.event('gift_pick', friend='Finch', address='private')
            self.batch.event('gift_pending', friend='Finch', sticker_attached=False)
            self.batch.event('gift_verified', friend='Finch', sticker_attached=False, postcard='private')
            self.batch.event('gift_skipped', friend='Lark', reason='not_eligible', sticker_attached=True)
            self.batch.event('batch_complete', reason='End of list')

        self.batch.run.side_effect = sending
        self.app.api('/api/gift/batch', dict(BATCH, sticker=False))
        self.app.job.thread.join(2)
        result = self.app.state()['job']
        self.assertEqual(result['events'][1:5], [
            dict(status='gift_skipped', friend='Lark', reason='The Send Gift button was disabled'),
            dict(status='gift_verified', friend='Finch', sticker_attached=False),
            dict(status='gift_pending', friend='Finch', sticker_attached=False),
            dict(status='gift_pick', friend='Finch')])
        self.assertNotIn('private', json.dumps(result))

    def test_combined_requires_batch_approval_and_never_uses_single_gift_scan(self):
        data = dict(BATCH, tool='combined')
        with self.assertRaises(RuntimeError):
            self.app.api('/api/gift/scan', data)
        for changes in (dict(confirm=False), dict(limit=0), dict(sticker=1)):
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                self.app.api('/api/gift/batch', {**data, **changes})
        self.gift_runner.assert_not_called()
        app.Review.scan.assert_not_called()
        options = app.gift_options(dict(data, sticker=False, limit=None))
        self.assertEqual((options.tool, options.sticker, options.limit), ('combined', False, None))

    def test_combined_progress_groups_actions_and_preserves_a_partial_visit(self):
        snapshots = []

        def combined():
            def emit(status, **fields):
                self.batch.event(status, friend='Robin', address='private', **fields)

            self.batch.counter.update(visited=1, opened=0, sent=0, unverified=0)
            emit('gift_friend')
            emit('gift_pending', action='open')
            self.batch.counter.update(changed=1, opened=1)
            emit('gift_verified', action='open', sticker_attached=True)
            snapshots.append(self.app.state()['job'])
            emit('gift_pick', action='send')
            emit('gift_pending', action='send', sticker_attached=True)
            raise StopRun('Interrupted')

        self.batch.run.side_effect = combined
        self.app.api('/api/gift/batch', dict(BATCH, tool='combined', limit=1))
        self.app.job.thread.join(2)
        job = self.app.state()['job']
        self.assertEqual((job['tool'], job['limit'], job['sticker']), ('combined', 1, True))
        self.assertFalse(snapshots[0]['pending'])
        self.assertNotIn('send', snapshots[0]['items'][0])
        self.assertTrue(job['pending'])
        self.assertFalse(job['active'])
        self.assertEqual((job['counts']['opened'], job['counts']['sent']), (1, 0))
        item, = job['items']
        self.assertEqual(item['before'], 'Robin')
        self.assertEqual(item['open']['status'], 'verified')
        self.assertNotIn('sticker_attached', item['open'])
        self.assertEqual(item['send']['status'], 'pending')
        self.assertTrue(item['send']['sticker_attached'])
        self.assertEqual(job['events'][1]['action'], 'send')
        self.assertNotIn('private', json.dumps(job))

    def test_combined_unsafe_recipient_is_reported_in_live_and_saved_log(self):
        events = [
            dict(status='started', tool='combined', batch=True),
            dict(status='gift_friend', friend='Robin'),
            dict(status='gift_pending', friend='Robin', action='open'),
            dict(status='gift_unverified', friend='Robin', action='open', reason='name_mismatch',
                 observed_name='Jay', attempted=True),
            dict(status='gift_skipped', friend='Robin', action='send', reason='name_mismatch'),
            dict(status='batch_complete', reason='Friend limit reached'),
        ]
        run_id = '20261229-001234-pair'
        path = self.root / 'runs' / run_id / 'events.jsonl'
        path.parent.mkdir(parents=True)
        path.write_text(''.join(json.dumps(e) + '\n' for e in events))

        def combined():
            for record in events:
                self.batch.on_event(record)

        self.batch.run.side_effect = combined
        self.app.api('/api/gift/batch', dict(BATCH, tool='combined', limit=1))
        self.app.job.thread.join(2)
        job = self.app.state()['job']
        run = self.app.api('/api/history/friends', dict(id=run_id))
        self.assertFalse(job['pending'])
        self.assertEqual(job['items'], run['items'])
        item, = run['items']
        self.assertEqual(item['open']['observed_name'], 'Jay')
        self.assertEqual(item['send']['status'], 'skipped')
        self.assertIn('verify the recipient', item['send']['reason'])

    def test_live_limits_clear_the_pending_tap_and_keep_safe_reasons(self):
        def combined():
            self.batch.event('gift_friend', friend='Robin')
            self.batch.event('gift_pending', action='open', friend='Robin')
            self.batch.event('gift_limited', action='open', friend='Robin', reason='daily_limit',
                             raw_notice='private')
            self.batch.event('gift_pick', action='send', friend='Robin')
            self.batch.event('gift_limited', action='send', friend='Robin', reason='out_of_gifts')
            self.batch.event('batch_complete', reason='Finished')

        self.batch.run.side_effect = combined
        self.app.api('/api/gift/batch', dict(BATCH, tool='combined'))
        self.app.job.thread.join(2)
        job = self.app.state()['job']
        self.assertEqual(job['limits'], ['open', 'send'])
        self.assertTrue(job['out_of_gifts'])
        self.assertFalse(job['pending'])
        self.assertNotIn('private', json.dumps(job))
        item, = job['items']
        self.assertEqual(item['open'], dict(status='skipped', reason='Daily opening limit reached'))
        self.assertEqual(item['send'], dict(status='skipped', reason='No gifts left to send'))

    def test_only_the_active_combined_log_shows_a_pending_action_as_in_progress(self):
        ready = threading.Event()
        runs = self.root / 'runs'
        current = runs / '20261229-001234-live'
        self.batch.run_dir = current
        for directory in (current, runs / '20261229-001233-previous'):
            directory.mkdir(parents=True)
            (directory / 'events.jsonl').write_text(
                '{"status":"started","tool":"combined","batch":true}\n'
                '{"status":"gift_friend","friend":"Robin"}\n'
                '{"status":"gift_pending","friend":"Robin","action":"open"}\n')

        def wait_for_stop():
            ready.set()
            self.batch.cancelled.wait(3)

        self.batch.run.side_effect = wait_for_stop
        job = self.app.api('/api/gift/batch', dict(BATCH, tool='combined'))
        self.assertTrue(ready.wait(2))
        live, previous = self.app.api('/api/history', {})
        self.assertEqual((live['status'], previous['status']), ('active', 'unverified'))
        self.assertEqual(self.app.api('/api/history/friends', dict(id=current.name))['status'], 'active')
        self.app.api('/api/stop', dict(id=job['id']))
        self.app.job.thread.join(2)
        self.assertEqual(self.app.api('/api/history/friends', dict(id=current.name))['status'], 'unverified')

    def test_unverified_visit_finishes_pending_action_and_exposes_only_matching_fields(self):
        def sending():
            self.batch.event('gift_pending', friend='Robin', sticker_attached=True)
            self.batch.counter.update(visited=1, unverified=1)
            self.batch.event('gift_unverified', friend='Robin', observed_name='Finch', attempted=True,
                             reason='name_mismatch', sticker_attached=True, address='private')
            self.batch.event('gift_swipe')
            self.batch.counter.update(visited=2, skipped=1)
            self.batch.event('gift_skipped', friend='Jay', reason='not_eligible')
            self.batch.event('batch_complete', reason='Friend limit reached')

        self.batch.run.side_effect = sending
        self.app.api('/api/gift/batch', BATCH)
        self.app.job.thread.join(2)
        job = self.app.state()['job']
        self.assertFalse(job['pending'])
        self.assertEqual(job['status'], 'batch_complete')
        self.assertEqual(job['counts']['unverified'], 1)
        self.assertEqual(job['events'][3], dict(status='gift_unverified', friend='Robin', observed_name='Finch',
                                                reason='Trainer names did not match.', attempted=True,
                                                sticker_attached=True))
        self.assertNotIn('private', json.dumps(job))

    def test_app_shutdown_cancels_gift_batch(self):
        ready = threading.Event()

        def waiting():
            ready.set()
            if self.batch.cancelled.wait(3):
                raise StopRun('Stopping')

        self.batch.run.side_effect = waiting
        self.app.api('/api/gift/batch', dict(BATCH, limit=1000, sticker=False))
        self.assertTrue(ready.wait(2))
        self.app.close()
        self.assertTrue(self.batch.cancelled.is_set())
        self.assertFalse(self.app.job.thread.is_alive())
        self.assertEqual(self.app.state()['job']['status'], 'stopped')
        self.assertTrue(self.batch.log.closed)

    def test_long_gift_logs_list_all_visits_on_request(self):
        run_id = '20261229-001234-abc'
        path = self.root / 'runs' / run_id / 'events.jsonl'
        path.parent.mkdir(parents=True)
        with path.open('w') as stream:
            print(json.dumps(dict(status='started', tool='open', batch=True)), file=stream)
            for n in range(130):
                print(json.dumps(dict(status='gift_friend', friend=f'Finch{n}')), file=stream)
                print(json.dumps(dict(status='gift_skipped', friend=f'Finch{n}', reason='no_gift')), file=stream)
        summary, = self.app.api('/api/history', {})
        self.assertEqual(len(summary['items']), 100)
        run = self.app.api('/api/history/friends', dict(id=run_id))
        self.assertEqual((run['visited'], run['skipped'], len(run['items'])), (130, 130, 130))
        self.assertEqual(run['items'][-1]['before'], 'Finch0')
        path.write_text(path.read_text().replace('"open"', '"send"').replace('no_gift', 'not_eligible'))
        run = self.app.api('/api/history/friends', dict(id=run_id))
        self.assertEqual((run['tool'], len(run['items'])), ('send', 130))
        self.assertEqual(run['items'][-1]['after'], 'The Send Gift button was disabled')
        link = path.parent.with_name('20261229-001234-link')
        link.symlink_to(path.parent)
        for invalid in [None, [], '../runs/' + run_id, str(path.parent), link.name]:
            with self.subTest(invalid=invalid), self.assertRaises(RuntimeError):
                self.app.api('/api/history/friends', dict(id=invalid))

    def test_gift_confirmation_is_exact_expires_and_cannot_be_replayed(self):
        for changes in [dict(confirm=False), dict(token='stale'), dict(serial='other'), dict(tool='open'),
                        dict(sticker=False), dict(action='add sticker')]:
            self.app.scan(INTENT)
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                self.app.confirm({**CONFIRM, **changes})
            with self.assertRaises(RuntimeError):
                self.app.confirm(CONFIRM)
        self.app.scan(INTENT)
        self.review.valid.return_value = False
        with self.assertRaises(RuntimeError):
            self.app.confirm(CONFIRM)
        self.review.apply.assert_not_called()
        self.review.valid.return_value = True
        response = self.app.api('/api/gift/scan', INTENT)
        self.assertEqual(response, dict(token='ticket', image='private', action='send'))
        self.assertNotIn('private', json.dumps(self.app.state()))
        self.assertEqual(self.app.api('/api/gift/confirm', CONFIRM), dict(outcome='verified'))
        with self.assertRaises(RuntimeError):
            self.app.confirm(CONFIRM)
        self.review.apply.assert_called_once_with(self.app.closing)

    def test_failed_attempt_discards_review_and_releases_app(self):
        self.review.apply.side_effect = RuntimeError('Disconnected')
        self.app.scan(INTENT)
        with self.assertRaisesRegex(RuntimeError, 'Disconnected'):
            self.app.confirm(CONFIRM)
        with self.assertRaisesRegex(RuntimeError, 'valid'):
            self.app.confirm(CONFIRM)
        self.review.apply.assert_called_once()
        self.app.scan(INTENT)
        self.app.close()
        self.assertIsNone(self.app.review)
        with self.assertRaises(RuntimeError):
            self.app.scan(INTENT)

    def test_expiry_and_discard_drop_the_right_preview(self):
        self.app.scan(INTENT)
        self.app.api('/api/gift/discard', {'token': 'stale'})
        self.assertIsNotNone(self.app.review)
        self.app.api('/api/gift/discard', {'token': 'ticket'})
        self.assertIsNone(self.app.review)
        self.app.scan(INTENT)
        self.review.valid.return_value = False
        self.app.expire_review()
        self.assertIsNone(self.app.review)
        self.review.apply.assert_not_called()


class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = app.Server(0)
        cls.thread = threading.Thread(target=cls.http.serve_forever)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.thread.join()
        cls.http.app.close()
        cls.http.server_close()

    def request(self, method, path, body=None, **headers):
        conn = HTTPConnection(self.http.host, timeout=3)
        try:
            conn.request(method, path, body, headers=headers)
            response = conn.getresponse()
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
            self.assertIsNone(response.getheader('Access-Control-Allow-Origin'))
            return response.status, response.read()
        finally:
            conn.close()

    def test_fixed_asset_list_only(self):
        self.assertTrue(app.already_running(self.http.server_port))
        self.assertEqual(self.http.server_address[0], '127.0.0.1')
        for path in app.FILES:
            status, body = self.request('GET', path)
            self.assertEqual(status, 200)
            self.assertTrue(body)
        for path in ['/api/state', '/api/rename', '/runs/example/events.jsonl', '/../../rename.py', '/tools/ocr']:
            self.assertEqual(self.request('GET', path)[0], 404)

    def test_api_origin_validation_and_json_boundary(self):
        headers = {'Host': self.http.host, 'Origin': 'http://' + self.http.host,
                   'Content-Type': 'application/json', 'X-PokeKit': '1'}
        for key in headers:
            status, _ = self.request('POST', '/api/examples', '{}', **{**headers, key: 'other'})
            self.assertEqual(status, 403)
        for invalid in ('[]', '', 'x' * 4097, 'not json'):
            self.assertEqual(self.request('POST', '/api/examples', invalid, **headers)[0], 400)
        status, body = self.request('POST', '/api/examples', '{}', **headers)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)[0]['after'], 'Eevee♀98')
        self.assertEqual(self.request('POST', '/api/not-an-action', '{}', **headers)[0], 400)
