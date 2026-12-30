"""Synthetic regressions for the edit pencil being mistaken for name text."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from rename import Runner, Screen, StopRun
from screen_ocr import _recover_pencil_name, read_screen


def entry(text, x=390, y=970, width=300, height=75, confidence=1):
    return {'text': text, 'confidence': confidence,
            'bbox': dict(x=x, y=y, width=width, height=height)}


class PencilNameTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new('RGB', (1080, 2404), 'white')
        draw = ImageDraw.Draw(self.image)
        draw.rectangle((390, 970, 630, 1030), fill=(65, 110, 112))
        draw.rectangle((650, 970, 680, 1000), fill=(217, 217, 217))
        self.original = entry('Ponyta •')

    def focused(self, path, entries=None):
        with Image.open(path) as crop:
            return {'width': crop.width, 'height': crop.height, 'entries': entries if entries is not None
                    else [entry('Ponyta', x=120, y=120, width=720, height=180)]}

    def test_recovers_exact_name_from_dark_pixels_and_maps_its_anchor(self):
        def recognize(path):
            with Image.open(path) as crop:
                self.assertEqual(crop.getpixel((150, 150)), 0)  # Real name ink.
                self.assertEqual(crop.getpixel((960, 150)), 255)  # Grey pencil.
            return self.focused(path)
        with patch('screen_ocr._recognize', side_effect=recognize):
            result = _recover_pencil_name(self.image, self.original)
        self.assertEqual(result['text'], 'Ponyta')
        self.assertEqual(result['bbox'], dict(x=390, y=970, width=240, height=60))
        self.assertEqual(self.original['text'], 'Ponyta •')

    def test_actual_dark_nickname_punctuation_is_preserved(self):
        ImageDraw.Draw(self.image).rectangle((637, 977, 643, 983), fill=(65, 110, 112))
        def recognize(path):
            with Image.open(path) as crop:
                self.assertEqual(crop.getpixel((870, 150)), 0)
            return self.focused(path, [entry('Ponyta •', x=120, y=120)])
        with patch('screen_ocr._recognize', side_effect=recognize):
            self.assertIs(_recover_pencil_name(self.image, self.original), self.original)

    def test_pencil_recovery_handles_slashes_and_joined_icon_readings(self):
        for text in ('Ponyta •', 'Ponyta•', 'Ponyta /', 'Ponyta/', 'Ponyta .', 'Ponyta.'):
            with self.subTest(text=text), patch('screen_ocr._recognize', side_effect=self.focused):
                corrected = _recover_pencil_name(self.image, entry(text))
                self.assertEqual(corrected['text'], 'Ponyta')

    def test_dot_requires_a_pale_pencil_and_no_extra_dark_ink_even_if_ocr_drops_a_period(self):
        blank = self.image.copy()
        ImageDraw.Draw(blank).rectangle((650, 970, 680, 1000), fill='white')
        punctuated = self.image.copy()
        ImageDraw.Draw(punctuated).rectangle((638, 1018, 644, 1024), fill=(65, 110, 112))
        for image in (blank, punctuated):
            for suffix in ('.', ' .'):
                original = entry('Ponyta' + suffix)
                with self.subTest(suffix=suffix), patch('screen_ocr._recognize', side_effect=self.focused):
                    self.assertIs(_recover_pencil_name(image, original), original)

    def test_period_in_a_name_or_confirmed_by_a_crop_is_preserved(self):
        for text in ('Mr. Mime', 'Mime Jr.', 'Rolycoly.', 'Rolycoly .', 'Rolycoly..'):
            original = entry(text)
            with self.subTest(text=text), patch('screen_ocr._recognize',
                    side_effect=lambda path: self.focused(path, [entry(text, x=120, y=120)])):
                self.assertIs(_recover_pencil_name(self.image, original), original)

    def test_real_slash_in_focused_name_is_not_removed(self):
        for text in ('Ponyta /', 'Ponyta/'):
            original = entry(text)
            with self.subTest(text=text), patch('screen_ocr._recognize',
                    side_effect=lambda path: self.focused(path, [entry(text, x=120, y=120)])):
                self.assertIs(_recover_pencil_name(self.image, original), original)

    def test_uncertain_ambiguous_or_different_crop_never_rewrites_a_name(self):
        readings = [[], [entry('Ponyta', x=120, y=120, confidence=.89)],
                    [entry('Ponyta98', x=120, y=120)], [entry('ponyta', x=120, y=120)],
                    [entry('Ponyta', x=120, y=120), entry('Ponyta', x=120, y=120)]]
        for reading in readings:
            with self.subTest(reading=reading), patch('screen_ocr._recognize',
                    side_effect=lambda path: self.focused(path, reading)):
                self.assertIs(_recover_pencil_name(self.image, self.original), self.original)

    def test_unaffected_and_low_confidence_names_need_no_extra_ocr(self):
        for original in (entry('Ponyta'), entry('Ponyta98'), entry('Ponyta♀84'), entry('Mime Jr.'),
                         entry('Ponyta •', confidence=.89), entry('Rolycoly .', confidence=.89)):
            with self.subTest(original=original), patch('screen_ocr._recognize') as recognize:
                self.assertIs(_recover_pencil_name(self.image, original), original)
                recognize.assert_not_called()

    def test_rejects_wrong_crop_dimensions_and_out_of_crop_anchor(self):
        with patch('screen_ocr._recognize', return_value={'width': 1, 'height': 1, 'entries': []}):
            with self.assertRaisesRegex(ValueError, 'name crop dimensions'):
                _recover_pencil_name(self.image, self.original)
        with patch('screen_ocr._recognize', side_effect=lambda path: self.focused(
                path, [entry('Ponyta', x=0, y=120)])):
            with self.assertRaisesRegex(ValueError, 'bounding box'):
                _recover_pencil_name(self.image, self.original)

    def test_full_reader_recovers_name_and_preserves_cp_and_health(self):
        full = {'width': 1080, 'height': 2404, 'entries': [self.original,
                entry('CP719', y=140), entry('78/78HP', y=1090)]}
        def recognize(path):
            if Path(path).name == 'screen.png':
                return full
            if Path(path).name == 'health.png':
                return {'width': 1680, 'height': 480,
                        'entries': [entry('78/78HP', y=150, width=420)]}
            return self.focused(path)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'screen.png'
            self.image.save(path)
            with patch('screen_ocr._recognize', side_effect=recognize):
                result = read_screen(path)
        name, identity = Screen(self.image, result['entries']).detail()
        self.assertEqual(name['text'], 'Ponyta')
        self.assertEqual(identity[:2], ('CP719', '78/78HP'))

    def test_reader_recovers_separate_pencil_fragment_but_not_name_ambiguity(self):
        for icon, icon_x, icon_y, confidence, corrected in (('/', 650, 970, 1, True),
                                                           ('.', 650, 970, 1, True),
                                                           ('.', 500, 970, 1, False),
                                                           ('/', 500, 970, 1, False),
                                                           ('/', 650, 995, 1, False),
                                                           ('/', 650, 970, .5, False)):
            full = {'width': 1080, 'height': 2404, 'entries': [
                    entry('Ponyta', width=240),
                    entry(icon, x=icon_x, y=icon_y, width=30, height=65, confidence=confidence),
                    entry('CP719', y=140)]}
            def recognize(path):
                if Path(path).name == 'screen.png':
                    return full
                if Path(path).name == 'health.png':
                    return {'width': 1680, 'height': 480,
                            'entries': [entry('78/78HP', y=150, width=420)]}
                return self.focused(path)
            with self.subTest(icon_x=icon_x, icon_y=icon_y, confidence=confidence), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'screen.png'
                self.image.save(path)
                with patch('screen_ocr._recognize', side_effect=recognize) as reader:
                    result = read_screen(path)
                if corrected:
                    self.assertEqual(Screen(self.image, result['entries']).detail()[0]['text'], 'Ponyta')
                    self.assertEqual(reader.call_count, 3)
                else:
                    self.assertEqual(reader.call_count, 2)
                    with self.assertRaises(StopRun):
                        Screen(self.image, result['entries']).detail()

    def test_native_nickname_with_real_bullet_is_never_overwritten(self):
        for actual in ('Ponyta •', 'Ponyta /', 'Ponyta/', 'Ponyta .', 'Ponyta.'):
            runner = object.__new__(Runner)
            identity = ('CP719', '78/78HP', ())
            detail = Mock(detail=Mock(return_value=({'text': 'Ponyta'}, identity)))
            runner.press = Mock()
            runner.press_entry = Mock()
            runner.wait_detail = Mock(return_value=detail)
            runner.editor = Mock(return_value=(actual, Mock()))
            runner.clipboard = Mock()
            runner.adb = Mock()
            with self.subTest(actual=actual), patch('rename.time.sleep'), self.assertRaisesRegex(StopRun, 'Native name differs'):
                runner.rename('Ponyta', 'Ponyta♀84', identity)
            runner.clipboard.paste.assert_not_called()
            runner.adb.assert_not_called()


if __name__ == '__main__':
    unittest.main()
