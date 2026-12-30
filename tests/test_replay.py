"""Offline diagnostic tests use generated screens and a local event history."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

import replay


def entry(text, x, y):
    return {'text': text, 'confidence': 1.0,
            'bbox': {'x': x, 'y': y, 'width': 100, 'height': 32}}


def generated_panel(path):
    frame = Image.new('RGB', (1080, 2404), 'white')
    draw = ImageDraw.Draw(frame)
    entries = [entry('Pikachu', 400, 960), entry('60/60HP', 415, 1095),
               entry('This Pikachu was caught on', 80, 2070),
               entry('PRIVATE LOCATION', 80, 2125)]
    for index, label in enumerate(('Attack', 'Defense', 'HP')):
        y = 1645 + index * 100
        entries.append(entry(label, 125, y))
        for segment in range(3):
            x = 125 + segment * 128
            shade = (242, 166, 74) if segment <= index else (226, 226, 224)
            draw.rectangle((x, y + 50, x + 122, y + 62), fill=shade)
    frame.save(path)
    return {'entries': entries, 'width': 1080, 'height': 2404,
            'png_sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


class ReplayTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.png = self.root / 'last.png'
        self.ocr = self.root / 'last.ocr.json'

    def replay(self, *args, expected=0):
        stream = io.StringIO()
        with redirect_stdout(stream), redirect_stderr(stream), patch(
                'subprocess.Popen', side_effect=AssertionError('unexpected command')):
            self.assertEqual(replay.main([str(self.root), *args]), expected, stream.getvalue())
        return stream.getvalue()

    def test_verified_cycles_exclude_wait_and_skip_time(self):
        events = [(0, 'save_pending'), (2, 'renamed'), (3, 'waiting_detail'),
                  (15, 'detail_ready'), (18, 'proposed'), (19, 'save_pending'),
                  (20, 'renamed'), (21, 'skipped_gender'), (24, 'proposed'),
                  (28, 'save_pending'), (29, 'renamed'), (36, 'proposed'),
                  (39, 'save_pending'), (40, 'retry_read'), (41, 'renamed'),
                  (44, 'proposed'), (46, 'save_pending')]
        with (self.root / 'events.jsonl').open('w') as stream:
            for sec, status in events:
                stream.write(json.dumps({'status': status, 'old_name': 'PRIVATE',
                                         'time': f'2026-03-04T00:00:{sec:02d}+00:00'}) + '\n')
            stream.write('{"status":')
        (self.root / 'timings.jsonl').write_text('{"stage":"capture","ms":7.5,"ok":true}\n')
        report = self.replay()
        self.assertIn('5 save_pending · 4 verified · 1 unverified', report)
        self.assertIn('manually', report)
        self.assertIn('1 skipped · 1 read retries', report)
        self.assertIn('renamed → renamed (1) · mean 12.00s', report)
        self.assertIn('renamed → proposed (2) · mean 5.00s', report)
        self.assertIn('1 invalid event', report)
        self.assertIn('capture', report)
        self.assertNotIn('PRIVATE', report)

    def test_conflicting_confirmation_never_clears_a_pending_save(self):
        events = [('renamed', 'a'), ('proposed', 'b'), ('save_pending', 'b'), ('renamed', 'c')]
        path = self.root / 'events.jsonl'
        path.write_text(''.join(json.dumps({'status': s, 'identity': i,
                                            'time': f'2026-03-04T00:00:0{n}Z'}) + '\n'
                                for n, (s, i) in enumerate(events)))
        report = self.replay()
        self.assertIn('1 unverified', report)
        self.assertNotIn('save_pending → renamed', report)
        self.assertNotIn('renamed → renamed', report)

    def test_report_counts_medal_and_visual_fallbacks_without_changing_cycles(self):
        events = []
        for route, check in [('medal', 'visual'), ('menu_fallback', 'editor_fallback'),
                             ('menu', 'editor'), ('medal', 'visual')]:
            events.extend([dict(status='proposed', appraisal_route=route),
                           dict(status='save_pending'), dict(status='renamed', verification=check)])
        path = self.root / 'events.jsonl'
        path.write_text(''.join(json.dumps(dict(event, time=f'2026-03-04T00:00:{n:02d}Z')) + '\n'
                                for n, event in enumerate(events)))
        report = self.replay()
        self.assertIn('Proposals · 2 medal · 1 menu · 1 menu fallback', report)
        self.assertIn('Verification · 2 visual · 1 editor · 1 editor fallback', report)
        self.assertIn('renamed → renamed (3) · mean 3.00s', report)
        self.assertIn('0 unverified', report)

    def test_fallback_diagnostics_preserve_cycle_times_and_failed_pending_save(self):
        events = [dict(status='save_pending'), dict(status='renamed'),
                  dict(status='proposed'), dict(status='save_pending'),
                  dict(status='verification_fallback', reason='prefix_unreadable'),
                  dict(status='renamed', verification='editor_fallback',
                       fallback_reason='prefix_unreadable'),
                  dict(status='save_pending'),
                  dict(status='verification_fallback', reason='prefix_unreadable'),
                  dict(status='stopped')]
        path = self.root / 'events.jsonl'
        path.write_text(''.join(json.dumps(dict(event, time=f'2026-03-04T00:00:{n:02d}Z')) + '\n'
                                for n, event in enumerate(events)))
        report = self.replay()
        self.assertIn('3 save_pending · 2 verified · 1 unverified', report)
        self.assertIn('Editor fallback · 2 × Name prefix crop unreadable', report)
        self.assertIn('1 editor fallback', report)
        self.assertIn('renamed → renamed (1) · mean 4.00s', report)
        self.assertIn('save_pending → renamed (2) · mean 1.50s', report)

    def test_replay_does_not_echo_unknown_fallback_details(self):
        events = [dict(status='verification_fallback', reason=reason)
                  for reason in ('PRIVATE DATA', ['PRIVATE DATA'], None)]
        (self.root / 'events.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in events))
        report = self.replay()
        self.assertIn('3 × Visual check inconclusive', report)
        self.assertNotIn('PRIVATE', report)

    def test_saved_panel_diagnoses_bars_independently_of_missing_cp(self):
        data = generated_panel(self.png)
        self.ocr.write_text(json.dumps(data))
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        report = self.replay()
        self.assertIn('matches the screenshot digest', report)
        self.assertIn('Detail check failed', report)
        self.assertIn('CP/HP', report)
        self.assertIn('Catch species · Pikachu', report)
        self.assertIn('Diagnostic IVs · 5/10/15', report)
        self.assertNotIn('PRIVATE', report)
        self.assertEqual({p: p.read_bytes() for p in self.root.iterdir()}, before)

    def test_plain_nickname_is_never_an_appraisal_label(self):
        data = generated_panel(self.png)
        name = entry('Attack', 430, 960)
        name['bbox']['height'] = 60
        data['entries'] = [name, entry('CP700', 400, 140), entry('60/60HP', 415, 1095)]
        self.ocr.write_text(json.dumps(data))
        report = self.replay()
        self.assertIn('Detail anchors recognized', report)
        self.assertNotIn('Panel ·', report)
        self.assertNotIn('Bar check', report)

    def test_legacy_ocr_and_mismatch_handling(self):
        data = generated_panel(self.png)
        del data['png_sha256']
        self.ocr.write_text(json.dumps(data))
        self.assertIn('unverified', self.replay())
        data['png_sha256'] = '0' * 64
        self.ocr.write_text(json.dumps(data))
        report = self.replay(expected=1)
        self.assertIn('mismatch', report)
        self.assertNotIn('Diagnostic IVs', report)
        del data['png_sha256']
        data['width'] = 920
        self.ocr.write_text(json.dumps(data))
        self.assertIn('dimensions', self.replay(expected=1))
        data['entries'][0]['confidence'] = float('nan')
        self.ocr.write_text(json.dumps(data))
        self.assertIn('Could not replay', self.replay(expected=1))

    def test_missing_artifacts_and_opt_in_reocr(self):
        self.assertIn('No last.png', self.replay())
        self.assertIn('No last.png', self.replay('--reocr', expected=1))
        data = generated_panel(self.png)
        self.assertIn('No saved OCR', self.replay())
        with patch('replay.read_fresh', return_value=data) as recognize:
            self.assertIn('Fresh local OCR', self.replay('--reocr'))
            recognize.assert_called_once()
            self.assertEqual(recognize.call_args.args[1], self.png.read_bytes())
        self.assertFalse(self.ocr.exists())

    def test_changed_frame_during_reocr_is_rejected(self):
        data = generated_panel(self.png)

        def change_frame(image, png):
            self.png.write_bytes(b'changed')
            return data

        with patch('replay.read_fresh', side_effect=change_frame):
            self.assertIn('changed during recognition', self.replay('--reocr', expected=1))

    def test_fresh_replay_uses_worker_and_rechecks_incomplete_panel(self):
        complete = generated_panel(self.png)
        partial = {**complete, 'entries': complete['entries'][:-1]}
        with patch('replay.VisionWorker') as worker, patch(
                'screen_ocr.read_frame', side_effect=[partial, complete]) as read:
            self.assertIn('Diagnostic IVs · 5/10/15', self.replay('--reocr'))
        self.assertEqual(read.call_count, 2)
        self.assertTrue(read.call_args.kwargs['focused'])
        self.assertEqual(read.call_args.args[2], worker.return_value.recognize)
        worker.return_value.close.assert_called_once()
