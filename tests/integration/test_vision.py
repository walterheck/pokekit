"""Opt-in Apple Vision checks: make test-integration in a normal macOS terminal.

These tests use generated images, never a phone or private run screenshots.
Missing prerequisites fail explicitly instead of producing a misleading skip.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw, ImageFont, ImageOps

from doctor import ocr_probe
from screen_ocr import ROOT, _recover_formatted_name, _recover_pencil_name, read_screen


class VisionIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sys.platform != 'darwin':
            raise RuntimeError('Apple Vision integration checks require macOS')
        if not os.access(ROOT / 'tools/ocr', os.X_OK):
            raise RuntimeError('Build the Vision helper first: make build-ocr')

    def test_vision_recognizes_generated_probe(self):
        self.assertIn('recognized', ocr_probe())

    def test_health_crop_preserves_actual_digits(self):
        with tempfile.TemporaryDirectory(prefix='pokemon-vision-test-') as directory:
            path = Path(directory) / 'generated.png'
            image = Image.new('RGB', (1080, 2404), 'white')
            draw = ImageDraw.Draw(image)
            font = ImageFont.load_default(size=40)
            draw.text((400, 1080), '77 / 77 HP', font=font, fill='black')
            image.save(path)
            result = read_screen(path)
        health = [entry['text'] for entry in result['entries'] if '/' in entry['text']]
        self.assertEqual(health, ['77/77HP'])

    def test_name_crop_recovers_text_without_light_grey_edit_icon(self):
        image = Image.new('RGB', (1080, 2404), 'white')
        draw = ImageDraw.Draw(image)
        draw.text((400, 970), 'Ponyta', font=ImageFont.load_default(size=64),
                  fill=(65, 110, 112))
        draw.line((650, 1025, 690, 980), fill=(217, 217, 217), width=12)
        for misread in ('Ponyta •', 'Ponyta /', 'Ponyta/'):
            original = {'text': misread, 'confidence': 1,
                        'bbox': {'x': 400, 'y': 970, 'width': 300, 'height': 80}}
            with self.subTest(misread=misread):
                corrected = _recover_pencil_name(image, original)
                self.assertEqual(corrected['text'], 'Ponyta')
                self.assertGreaterEqual(corrected['confidence'], .90)

    def test_formatted_name_uses_pixel_symbol_and_separate_text_crops(self):
        for symbol, fixture in (('♂', 'male'), ('♀', 'female')):
            image = Image.new('RGB', (1080, 2404), 'white')
            draw = ImageDraw.Draw(image)
            font = ImageFont.load_default(size=64)
            draw.text((330, 970), 'Froakie', font=font, fill=(65, 110, 112))
            draw.text((656, 970), '87', font=font, fill=(65, 110, 112))
            with Image.open(ROOT / 'tests' / 'fixtures' / ('nickname_'+fixture+'.png')) as mask:
                image.paste((65, 110, 112), (590, 965), ImageOps.invert(mask))
            original = {'text': "Froakieo'87", 'confidence': 1,
                        'bbox': {'x': 330, 'y': 960, 'width': 430, 'height': 80}}
            with self.subTest(symbol=symbol):
                corrected = _recover_formatted_name(image, original)
                self.assertEqual(corrected['text'], 'Froakie'+symbol+'87')


if __name__ == '__main__':
    unittest.main()
