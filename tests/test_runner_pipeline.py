"""Simulate the complete run through the production capture and editor code."""
from contextlib import redirect_stdout
from collections import Counter
import hashlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from PIL import Image, ImageDraw, ImageOps

import rename
from rename import Runner, SIZE, Screen, StopRun
from tests.test_appraisal_button import button


def word(text, x, y, width=180, height=50):
    return {'text': text, 'confidence': 1.0,
            'bbox': dict(x=x, y=y, width=width, height=height)}


def frame(kind, *, old='Sudowoodo', saved='Sudowoodo♂78', medal=False, inline=False):
    image = button() if medal else Image.new('RGB', SIZE, 'white')
    draw = ImageDraw.Draw(image)
    if kind == 'confirm':
        rows = [word('Set Nickname', 320, 1120), word('OK', 360, 1400), word('CANCEL', 360, 1540)]
        for row in rows:
            box = row['bbox']
            draw.rectangle((380, box['y'] + 10, 450, box['y'] + 30), fill='black')
    elif kind == 'menu':
        rows = [word('APPRAISE', 260, 1540)]
    else:
        if inline:
            draw.rectangle((390, 975, 570, 1005), fill=(65, 110, 112))
            draw.rectangle((660, 975, 695, 1005), fill=(65, 110, 112))
            with Image.open(Path(__file__).parent / 'fixtures' / 'nickname_male.png') as mask:
                image.paste((65, 110, 112), (590, 965), ImageOps.invert(mask))
        else:
            draw.rectangle((390, 975, 685, 1005), fill=(65, 110, 112))
        with Image.open(Path(__file__).parent / 'fixtures' / 'gender_male.png') as mask:
            image.paste((186, 203, 207), (926, 1029), mask)
        rows = [word('CP881', 400, 140, height=70),
                word(saved if kind == 'saved' else old, 374, 963, 336, 66),
                word('69.08kg', 155, 1255), word('1.47m', 770, 1255)]
        if kind == 'panel':
            rows.append(word('This Sudowoodo was caught on', 75, 2015))
            for i, label in enumerate(('Attack', 'Defense', 'HP')):
                y = 1645 + 100 * i
                rows.append(word(label, 126, y, 120, 32))
                for j in range(3):
                    x = 126 + j * 128
                    fill = (242, 166, 74) if i == 2 or j < 2 else (226, 226, 224)
                    draw.rectangle((x, y + 50, x + 122, y + 62), fill=fill)
        else:
            rows.append(word('POWER UP', 500, 1750))
    data = io.BytesIO()
    image.save(data, format='PNG')
    return data.getvalue(), rows


def xml(name):
    return (f'<hierarchy><node class="android.widget.EditText" package="{rename.PACKAGE}" '
            f'focused="true" text="{name}"/><node class="android.widget.Button" '
            f'package="{rename.PACKAGE}" text="OK" bounds="[600,650][900,780]"/></hierarchy>').encode()


def read_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


class PipelineTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for override in (patch('rename.ROOT', self.root), patch('rename.time.sleep'),
                         patch('subprocess.Popen', side_effect=AssertionError('unexpected process'))):
            override.start()
            self.addCleanup(override.stop)
        self.args = SimpleNamespace(continuous=False, apply=True, limit=1, serial='fake')
        self.r = Runner(self.args)
        self.addCleanup(self.r.log.close)
        self.r.worker = Mock()
        self.control = MagicMock()
        self.queries = Mock()
        self.queries.activity.return_value = b'topResumedActivity=com.nianticlabs.pokemongo/.Main'
        self.kinds = ['plain', 'menu', 'panel', 'panel', 'plain', 'confirm',
                      'confirm', 'saved', 'confirm', 'saved']
        self.frames = {kind: frame(kind) for kind in set(self.kinds)}
        self.name_reads = iter(())
        self.cp_reads = iter(())

    def execute(self, persisted='Sudowoodo♂78', *, editor_reads=None):
        names = editor_reads or ['Sudowoodo', 'Sudowoodo♂78', persisted]
        self.queries.editor.side_effect = [xml(name) for name in names]
        current = None
        sequence = iter(self.kinds)

        def fake_adb(*args):
            nonlocal current
            if args == ('shell', 'input', 'keycombination', '113', '29'):
                return b''
            self.assertEqual(args, ('exec-out', 'screencap', '-p'))
            current = self.frames[next(sequence)]
            return current[0]

        def recognize(png):
            if png == current[0]:
                return {'entries': current[1], 'width': 1080, 'height': 2404}
            with Image.open(io.BytesIO(png)) as crop:
                if crop.size == (1200, 470):
                    return {'entries': [word(next(self.cp_reads), 252, 136, 556, 140)],
                            'width': crop.width, 'height': crop.height}
                if crop.size != (1680, 480):
                    return {'entries': [word(next(self.name_reads), 120, 120, 140, 150)],
                            'width': crop.width, 'height': crop.height}
            return {'entries': [word('96/96HP', 540, 195, 450, 75)], 'width': 1680, 'height': 480}

        self.r.adb = Mock(side_effect=fake_adb)
        self.r.worker.recognize.side_effect = recognize
        with patch('rename.DeviceQueries', return_value=self.queries), \
                patch('rename.ScrcpyClipboard', return_value=self.control), redirect_stdout(io.StringIO()):
            self.r.run()

    def test_complete_run_uses_fresh_reads_skips_unchanged_dialog_ocr_and_pastes_once(self):
        self.execute()
        self.assertEqual(self.r.counter, dict(visited=1, skipped=0, renamed=1, previewed=0))
        events = read_lines(self.r.run_dir / 'events.jsonl')
        self.assertEqual([e['status'] for e in events], [
            'started', 'proposed', 'save_pending', 'retry_read', 'verification_fallback',
            'renamed', 'batch_complete'])
        self.assertEqual(events[1]['ivs'], [10, 10, 15])
        self.assertEqual(events[1]['appraisal_route'], 'menu')
        # OCR text alone is insufficient without matching inline pixels.
        self.assertEqual(events[4]['reason'], 'glyph_unconfirmed')
        self.assertEqual(set(events[4]), {'time', 'status', 'reason'})
        self.assertEqual(events[5]['verification'], 'editor_fallback')
        self.assertEqual(events[5]['fallback_reason'], 'glyph_unconfirmed')
        self.assertEqual(events[3]['reason'], 'Nickname dialog still visible')
        self.assertAlmostEqual(self.r.post_save_delay, .40)
        self.control.paste.assert_called_once_with('Sudowoodo♂78')
        self.assertEqual(self.control.tap.call_count, 9)
        self.control.swipe.assert_not_called()
        self.assertEqual(self.queries.editor.call_count, 3)
        self.assertEqual(self.queries.activity.call_count, 24)
        self.queries.close.assert_called_once()
        self.r.worker.close.assert_called_once()
        self.control.close.assert_called_once()
        stats = read_lines(self.r.run_dir / 'timings.jsonl')
        stages = Counter(e['stage'] for e in stats)
        self.assertEqual((stages['capture'], stages['ocr.full'], stages['ocr.health']), (10, 9, 6))
        for stage in ('editor.original', 'editor.proposed', 'editor.persisted', 'editor.paste',
                      'save.ack', 'appraisal', 'rename'):
            self.assertEqual(stages[stage], 1)
        self.assertNotIn('Sudowoodo', str(stats))
        ocr = json.loads((self.r.run_dir / 'last.ocr.json').read_text())
        self.assertEqual(ocr['png_sha256'], hashlib.sha256(self.frames['saved'][0]).hexdigest())

    def test_default_shortcuts_use_the_medal_and_first_verified_detail_only(self):
        self.frames['plain'] = frame('plain', medal=True)
        self.frames['saved'] = frame('saved', inline=True, saved="Sudowoodoo'78")
        self.name_reads = iter(['Sudowoodo', '78'])
        self.kinds = ['plain', 'panel', 'panel', 'plain', 'confirm', 'saved']
        self.execute()
        events = read_lines(self.r.run_dir / 'events.jsonl')
        self.assertEqual([e['status'] for e in events],
                         ['started', 'proposed', 'save_pending', 'renamed', 'batch_complete'])
        self.assertEqual(events[1]['appraisal_route'], 'medal')
        self.assertEqual(events[3]['verification'], 'visual')
        self.assertNotIn('fallback_reason', events[3])
        self.assertEqual(self.r.counter['renamed'], 1)
        taps = [c.args for c in self.control.tap.call_args_list]
        self.assertEqual(taps, [(931, 2033), (350, 2250), (542, 996), (750, 715), (450, 1425)])
        self.control.paste.assert_called_once_with('Sudowoodo♂78')
        self.assertEqual(self.queries.editor.call_count, 2)
        stages = Counter(e['stage'] for e in read_lines(self.r.run_dir / 'timings.jsonl'))
        self.assertEqual((stages['capture'], stages['ocr.name'], stages['appraisal.bars']), (6, 2, 2))
        self.assertEqual((stages['editor.original'], stages['editor.proposed'], stages['editor.persisted']),
                         (1, 1, 0))

    def test_exact_mode_catches_invisible_extra_space_even_on_a_clear_match(self):
        self.args.verify = 'editor'
        self.frames['saved'] = frame('saved', inline=True)
        self.name_reads = iter(['Sudowoodo', '78'])
        with self.assertRaisesRegex(StopRun, 'verification failed'):
            self.execute(persisted='Sudowoodo♂78 ')
        self.assertEqual(self.queries.editor.call_count, 3)
        self.assertEqual(self.r.counter['renamed'], 0)
        self.control.paste.assert_called_once()
        self.assertEqual([c.args for c in self.control.tap.call_args_list].count((450, 1425)), 1)

    def test_next_visit_can_use_different_appraisal_and_verification_paths(self):
        self.args.limit = 2
        self.frames['medal'] = frame('plain', medal=True)
        self.frames['visual'] = frame('saved', inline=True)
        self.name_reads = iter(['Sudowoodo', '78'])
        self.kinds = ['medal', 'panel', 'panel', 'plain', 'confirm', 'visual', *self.kinds]
        self.execute(editor_reads=['Sudowoodo', 'Sudowoodo♂78', 'Sudowoodo', 'Sudowoodo♂78',
                                   'Sudowoodo♂78'])
        self.control.swipe.assert_called_once()
        self.assertEqual(self.control.paste.call_count, 2)
        self.assertEqual(self.queries.editor.call_count, 5)
        events = read_lines(self.r.run_dir / 'events.jsonl')
        self.assertEqual([e['appraisal_route'] for e in events if e['status'] == 'proposed'],
                         ['medal', 'menu'])
        self.assertEqual([e['verification'] for e in events if e['status'] == 'renamed'],
                         ['visual', 'editor_fallback'])
        self.assertEqual(self.r.counter['renamed'], 2)

    def test_forced_editor_verification_reopens_and_cancels_on_success(self):
        self.args.verify = 'editor'
        self.frames['saved'] = frame('saved', inline=True)
        self.name_reads = iter(['Sudowoodo', '78'] * 2)
        self.execute()
        events = read_lines(self.r.run_dir / 'events.jsonl')
        self.assertEqual(events[-2]['verification'], 'editor')
        self.assertNotIn('fallback_reason', events[-2])
        self.assertNotIn('verification_fallback', [e['status'] for e in events])
        self.assertEqual(self.queries.editor.call_count, 3)
        self.assertEqual(self.control.tap.call_args.args, (450, 1565))
        self.control.paste.assert_called_once()

    def test_disagreeing_crop_requires_the_editor_and_never_resaves(self):
        self.frames['uncertain'] = frame('saved', inline=True, saved='Sudowoodo♂73')
        self.kinds[7] = 'uncertain'
        self.name_reads = iter(['Sudowoodo', '78'])
        self.execute()
        events = read_lines(self.r.run_dir / 'events.jsonl')
        self.assertEqual(events[-2]['verification'], 'editor_fallback')
        self.assertEqual(events[-3]['reason'], 'percentage_disagrees')
        self.assertEqual(events[-2]['fallback_reason'], 'percentage_disagrees')
        self.assertEqual(self.queries.editor.call_count, 3)
        self.control.paste.assert_called_once()
        self.assertEqual([c.args for c in self.control.tap.call_args_list].count((450, 1425)), 1)

    def test_low_confidence_centered_name_only_locates_the_editor(self):
        self.frames['uncertain'] = frame('saved')
        self.frames['uncertain'][1][1]['confidence'] = .60
        self.kinds[7] = 'uncertain'
        self.execute()
        events = read_lines(self.r.run_dir / 'events.jsonl')
        self.assertEqual(events[-2]['verification'], 'editor_fallback')
        self.assertEqual(events[-2]['fallback_reason'], 'low_name_confidence')
        self.assertEqual(self.queries.editor.call_count, 3)
        self.control.paste.assert_called_once()

    def test_changed_card_after_save_never_opens_another_editor(self):
        self.frames['saved'][1][2]['text'] = '69.09kg'
        self.kinds[7:] = ['saved', 'saved']
        with self.assertRaisesRegex(StopRun, 'identity does not match'):
            self.execute()
        self.assertEqual(self.queries.editor.call_count, 2)
        self.assertEqual(self.r.counter['renamed'], 0)
        self.assertEqual(self.control.tap.call_count, 6)
        self.control.paste.assert_called_once()

    def split_after_dismissal(self, focused_cp):
        for _, entries in self.frames.values():
            if entries[0]['text'] == 'CP881':
                entries[0]['text'] = 'CP1189'
        png, rows = frame('plain')
        self.frames['split'] = (png, [word('CP1^', 363, 136, 161, 70),
                                      word('89', 535, 136, 105, 63), *rows[1:]])
        self.kinds[4] = 'split'
        self.cp_reads = iter([focused_cp] * 3)

    def test_split_cp_after_dismissal_must_confirm_the_pre_appraisal_identity(self):
        self.split_after_dismissal('CP1189')
        self.execute()
        self.assertEqual(self.r.counter['renamed'], 1)
        self.control.paste.assert_called_once()
        stages = Counter(e['stage'] for e in read_lines(self.r.run_dir / 'timings.jsonl'))
        self.assertEqual(stages['ocr.cp'], 1)

    def test_independent_crop_disagrees_on_obscured_digit_stops_before_editor(self):
        self.split_after_dismissal('CP1289')
        self.kinds[4:] = ['split'] * 3
        with self.assertRaisesRegex(StopRun, 'identity does not match'):
            self.execute()
        self.queries.editor.assert_not_called()
        self.control.paste.assert_not_called()
        self.assertNotIn('save_pending', [e['status'] for e in read_lines(self.r.run_dir / 'events.jsonl')])

    def test_uncertain_acknowledgement_never_repeats_a_save(self):
        self.kinds[7:] = ['confirm', 'confirm']
        with self.assertRaisesRegex(StopRun, 'did not settle'):
            self.execute()
        self.control.paste.assert_called_once()
        self.assertEqual(self.queries.editor.call_count, 2)
        self.assertEqual(self.control.tap.call_count, 6)
        self.assertEqual(self.r.counter['renamed'], 0)
        self.assertFalse(self.r.paused)
        self.control.close.assert_called_once()

    def test_fast_confirmation_tunes_delay_within_limits(self):
        screen = Screen(None, self.frames['saved'][1] + [word('96/96HP', 475, 1095)])
        self.r.snapshot = Mock(return_value=screen)
        for _ in range(10):
            self.r.wait_detail(expected_identity=screen.detail()[1], confirmation=Mock())
        self.assertAlmostEqual(self.r.post_save_delay, .20)
        self.assertTrue(all(.20 <= call.args[0] <= .30 for call in self.r.snapshot.call_args_list))

    def test_one_shot_adb_mode_does_not_create_persistent_shell(self):
        self.r.args.one_shot_adb = True
        self.r.adb = Mock(side_effect=[self.queries.activity.return_value, xml('Pikachu')])
        self.r._run_batches = lambda: self.assertEqual(self.r.editor()[0], 'Pikachu')
        with patch('rename.DeviceQueries') as queries:
            self.r.run()
        queries.assert_not_called()
        self.assertEqual(self.r.adb.call_count, 2)

    def test_incorrect_stored_unicode_is_fatal_with_unverified_pending_event(self):
        with self.assertRaisesRegex(StopRun, 'verification failed'):
            self.execute(persisted='Sudowoodo78')
        events = read_lines(self.r.run_dir / 'events.jsonl')
        self.assertEqual([e['status'] for e in events].count('save_pending'), 1)
        self.assertNotIn('renamed', [e['status'] for e in events])
        self.assertEqual(events[-1]['status'], 'verification_fallback')
        self.assertEqual(events[-1]['reason'], 'glyph_unconfirmed')
        self.control.paste.assert_called_once()
        self.control.close.assert_called_once()
        self.r.worker.close.assert_called_once()
        self.queries.close.assert_called_once()

    def test_failed_ocr_discards_stale_pair_and_warms_before_new_capture(self):
        bad, good = self.frames['plain'][0], self.frames['menu'][0]
        self.r.foreground = Mock()
        history = []
        self.r.worker.start.side_effect = lambda: history.append('warm')
        self.r.worker.close.side_effect = lambda: history.append('close')
        self.r.worker.recognize.side_effect = [ValueError('bad reply'),
                                              dict(width=1080, height=2404, entries=self.frames['menu'][1])]
        path = self.r.run_dir / 'last.ocr.json'
        path.write_text('{}')
        def capture(*args):
            history.append('capture')
            if history.count('capture') == 1:
                return bad
            self.assertFalse(path.exists())
            return good
        self.r.adb = capture
        with redirect_stdout(io.StringIO()):
            self.assertTrue(self.r.snapshot().has('APPRAISE'))
        self.assertEqual(history, ['warm', 'capture', 'close', 'warm', 'capture'])
        self.assertEqual((self.r.run_dir / 'last.png').read_bytes(), good)
        self.assertEqual(json.loads(path.read_text())['png_sha256'], hashlib.sha256(good).hexdigest())

    def test_stop_during_warmup_prevents_capture(self):
        self.r.worker.start.side_effect = lambda: (self.root / 'STOP').touch()
        self.r.adb = Mock()
        with self.assertRaisesRegex(StopRun, 'STOP'):
            self.r.snapshot()
        self.r.adb.assert_not_called()

    def test_dialog_match_must_include_all_labels_and_visible_ink(self):
        png, entries = self.frames['confirm']
        with Image.open(io.BytesIO(png)) as source:
            image = source.convert('RGB')
        dialog = Screen(image, entries)
        self.assertTrue(dialog.same_confirmation(image))
        changed = image.copy()
        changed.putpixel((400, 1555), (255, 255, 255))
        self.assertFalse(dialog.same_confirmation(changed))
        blank = Image.new('RGB', SIZE, 'white')
        self.assertFalse(Screen(blank, entries).same_confirmation(blank))


if __name__ == '__main__':
    unittest.main()
