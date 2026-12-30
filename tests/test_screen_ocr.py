import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from screen_ocr import _recognize, read_screen


def entry(text, *, x=390, y=150, width=420, height=75, confidence=1.0):
    return {'text': text, 'confidence': confidence,
            'bbox': {'x': x, 'y': y, 'width': width, 'height': height}}


def full_frame():
    return {'width': 1080, 'height': 2404, 'entries': [
        entry('Tandemaus', y=970), entry('7/77HP', y=1090),
        entry('HР', y=1960), entry('HР', y=970), entry('Attack', y=1760)]}


class ScreenOCRTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'screen.png'
        Image.new('RGB', (1080, 2404), 'white').save(self.path)

    def read_crop(self, entries):
        with patch('screen_ocr._recognize', side_effect=[full_frame(), {'width': 1680, 'height': 480, 'entries': entries}]):
            return read_screen(self.path)

    def test_independent_health_reading_maps_box_and_preserves_name(self):
        result = self.read_crop([entry('77 / 77 HР')])
        health = result['entries'][-1]
        self.assertEqual(health['text'], '77/77HP')
        self.assertEqual(health['bbox'], {'x': 400, 'y': 1080, 'width': 140, 'height': 25})
        texts = [item['text'] for item in result['entries']]
        self.assertIn('Tandemaus', texts)
        self.assertIn('HР', texts)  # A name at name height is never canonicalized.
        self.assertIn('HP', texts)
        self.assertNotIn('7/77HP', texts)

    def test_preserves_actual_non_full_health_digits(self):
        self.assertEqual(self.read_crop([entry('7/77HP')])['entries'][-1]['text'], '7/77HP')

    def test_rejects_ambiguous_digits(self):
        with self.assertRaisesRegex(ValueError, 'one clear HP'):
            self.read_crop([entry('77/77HP'), entry('7/77HP')])

    def test_missing_uncertain_or_guessed_digits_remove_untrusted_health(self):
        for entries in ([], [entry('77/77HP', confidence=.89)], [entry('7?/77HP')],
                        [entry('７７/７７HP')]):
            with self.subTest(entries=entries):
                result = self.read_crop(entries)
                self.assertFalse(any('/' in e['text'] and 'HP' in e['text']
                                     for e in result['entries']))
                self.assertIn('Tandemaus', [e['text'] for e in result['entries']])

    def test_menu_text_remains_available_without_health_reading(self):
        menu = {'width': 1080, 'height': 2404, 'entries': [entry('APPRAISE', y=1800)]}
        with patch('screen_ocr._recognize', return_value=menu) as recognize:
            self.assertEqual(read_screen(self.path)['entries'], menu['entries'])
            recognize.assert_called_once_with(self.path)

    def test_rejects_box_outside_crop(self):
        with self.assertRaisesRegex(ValueError, 'bounding box'):
            self.read_crop([entry('77/77HP', x=0)])

    def test_rejects_unsupported_dimensions_before_ocr(self):
        Image.new('RGB', (540, 1202), 'white').save(self.path)
        with patch('screen_ocr._recognize') as recognize:
            with self.assertRaisesRegex(ValueError, 'Unsupported screenshot'):
                read_screen(self.path)
            recognize.assert_not_called()

    def test_each_ocr_call_is_bounded_and_failure_is_recoverable(self):
        for failure in (subprocess.TimeoutExpired('ocr', 15), FileNotFoundError('ocr')):
            with self.subTest(failure=failure), patch('screen_ocr.subprocess.run', side_effect=failure) as run:
                with self.assertRaisesRegex(ValueError, 'could not complete'):
                    _recognize(self.path)
                self.assertEqual(run.call_args.kwargs['timeout'], 15)

    def test_rejects_invalid_helper_output(self):
        for stdout in ('not json', json.dumps({'entries': None})):
            completed = subprocess.CompletedProcess([], 0, stdout, '')
            with self.subTest(stdout=stdout), patch('screen_ocr.subprocess.run', return_value=completed):
                with self.assertRaises(ValueError):
                    _recognize(self.path)


    def test_rejects_malformed_nested_helper_output(self):
        cases = [None, {}, {'text': 3}, entry('ok', confidence=True),
                 entry('ok', confidence=float('nan')), entry('ok', confidence=1.1),
                 entry('ok', x=float('inf')), entry('ok', y=-1),
                 entry('ok', width=0), entry('ok', x=1000),
                 entry('ok', height=False), {**entry('ok'), 'bbox': []}]
        for item in cases:
            data = {'width': 1080, 'height': 2404, 'entries': [item]}
            completed = subprocess.CompletedProcess([], 0, json.dumps(data), '')
            with self.subTest(item=item), patch('screen_ocr.subprocess.run', return_value=completed):
                with self.assertRaises(ValueError):
                    _recognize(self.path)

    def test_rejects_invalid_helper_dimensions(self):
        for width in (None, True, 0, -1, 1080.0, float('inf')):
            data = {'width': width, 'height': 2404, 'entries': []}
            completed = subprocess.CompletedProcess([], 0, json.dumps(data), '')
            with self.subTest(width=width), patch('screen_ocr.subprocess.run', return_value=completed):
                with self.assertRaises(ValueError):
                    _recognize(self.path)

    def test_accepts_floating_point_roundoff_at_image_edges(self):
        data = {'width': 1080, 'height': 2404, 'entries': [
            entry('ok', x=-1e-10, y=0, width=1080 + 2e-10, height=2404)]}
        completed = subprocess.CompletedProcess([], 0, json.dumps(data), '')
        with patch('screen_ocr.subprocess.run', return_value=completed):
            self.assertEqual(_recognize(self.path), data)

    def test_rejects_wrong_crop_dimensions(self):
        with patch('screen_ocr._recognize', side_effect=[full_frame(),
                   {'width': 1080, 'height': 2404, 'entries': []}]):
            with self.assertRaisesRegex(ValueError, 'crop dimensions'):
                read_screen(self.path)


if __name__ == '__main__':
    unittest.main()
