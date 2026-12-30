"""Reproduce full-screen OCR errors while reading real generated crops."""
from io import BytesIO
import unittest

from PIL import Image, ImageDraw, ImageFont

from rename import Screen
from screen_ocr import read_frame
from vision_worker import VisionWorker


def word(text, x, y, width, height):
    return {'text': text, 'confidence': 1,
            'bbox': dict(x=x, y=y, width=width, height=height)}


class RecoveryIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.worker = VisionWorker()
        self.addCleanup(self.worker.close)

    def card(self, name, *, observed_name=None):
        image = Image.new('RGB', (1080, 2404), 'white')
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, 1080, 350), fill=(34, 74, 89))
        draw.text((363, 118), 'CP1189', font=ImageFont.load_default(size=77), fill='white')
        draw.text((390, 962), name, font=ImageFont.load_default(size=64), fill=(65, 110, 112))
        draw.text((400, 1080), '110 / 110 HP', font=ImageFont.load_default(size=40), fill='black')
        if observed_name is not None:
            draw.line((655, 1025, 695, 980), fill=(217, 217, 217), width=12)
        data = BytesIO()
        image.save(data, 'PNG')
        frame = data.getvalue()

        def recognize(png):
            result = self.worker.recognize(png)
            if png is frame:
                # Replace only the incorrect region. All crops go to Vision unchanged.
                rows = result['entries']
                if observed_name is None:
                    rows[:] = [e for e in rows if e['bbox']['y'] >= 300]
                    rows.extend([word('89', 535, 136, 105, 63), word('CP1^', 363, 136, 161, 70)])
                else:
                    rows[:] = [e for e in rows if not 900 <= e['bbox']['y'] <= 1040]
                    rows.append(word(observed_name, 390, 960, 320, 82))
            return result

        return Screen(image, read_frame(image, frame, recognize)['entries'])

    def test_split_header_is_replaced_by_complete_cp_from_pixels(self):
        card = self.card('Staraptor')
        entry, identity = card.detail()
        self.assertEqual(entry['text'], 'Staraptor')
        self.assertEqual(identity[:2], ('CP1189', '110/110HP'))
        self.assertFalse(card.has('89') or card.has('CP1^'))

    def test_light_pencil_dot_is_removed_but_dark_period_is_preserved(self):
        for rendered, observed in [('Rolycoly', 'Rolycoly .'), ('Rolycoly', 'Rolycoly.'),
                                   ('Rolycoly.', 'Rolycoly.')]:
            with self.subTest(rendered=rendered, observed=observed):
                entry, identity = self.card(rendered, observed_name=observed).detail()
                self.assertEqual(entry['text'], rendered)
                self.assertEqual(identity[:2], ('CP1189', '110/110HP'))
